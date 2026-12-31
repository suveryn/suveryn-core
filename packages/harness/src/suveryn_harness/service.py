"""The chat surface: plain answers, or answers grounded in the user's documents.

Conversation state is kept by the client for now (it sends the earlier turns with each request);
nothing about a conversation is stored server-side.
"""

import asyncio
import logging
import re
import time
import uuid
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from contextlib import aclosing
from dataclasses import dataclass

from .audit import audit
from .calc import Calculator
from .grounding import (
    _MARKER,
    PLAIN_INSTRUCTIONS,
    answer_in,
    cited_numbers,
    grounded_messages,
    question_language,
    without_earlier_markers,
)
from .guard import instruction_like
from .language import english_name, written_in
from .lines import apart
from . import models
from .llm import FIT_MARGIN, BackendError, EmptyAnswer, LlamaServerClient, OverSlot, StreamChunk, TooLong, Tools, UnreadableAnswer
from .pool import STOP_HOLD_SECONDS, WAIT_SECONDS, Busy, Share, TokenPool
from .thinking import THINKING_SLACK, THINKING_TOKENS
from .tools import MAX_EXPRESSION, ToolCall, expression_of, listed, turns_of
from .schemas import (
    Calculation,
    ChatMessage,
    ChatRequest,
    ChatResponse,
    Citation,
    CitationIssue,
    SupportSpan,
    Usage,
)
from .marking import Meaning, cited_style, needs_meaning, support_spans
from .support import answer_warnings, citation_issues, misplaced_names, stated_values, states_words, unverified_figures
from .values import read
from suveryn_limits import limits

log = logging.getLogger("suveryn.harness")

# The calculator in one answer (``ChatService._pieces``): turns, calculations per turn, and the room the answer keeps.
MAX_ROUNDS = limits.answer.calculation_tries
MAX_CALLS = limits.answer.calculator_requests
LEAST_AFTER = limits.answer.least_after_calculating_tokens
TURN_TOKENS = limits.answer.calculator_turn_tokens

# Said to the model when its answer wrote figures in no passage that the server didn't compute (``_asked_again``).
AGAIN = ("\n\nYour previous answer to this wrote figures that are in none of the excerpts: {figures}. Never work out a figure "
         "yourself. Call the calculate tool for every sum, difference, product or count, with the figures as the excerpts write "
         "them, or quote the figure exactly as an excerpt writes it. Answer the question again.")
# Said to the model when it asked the calculator and its answer doesn't give the result (``_unstated``).
AGAIN_RESULT = ("\n\nYour previous answer to this didn't give what the calculate tool found: {calculations}. Write each "
                "calculation and its result exactly as the tool gives them. Answer the question again.")
# Said to the model when its answer cited an excerpt for a name that the excerpt doesn't hold while another excerpt
# it was given does (``_asked_again``, suveryn-tracker#109). On real documents (11 November 2026) 46 of
# the 47 names the citation check flagged were in another passage the model had: it had the name and pointed at the
# wrong source. A general line in the instructions about citing lists was tried on 12 and 13 November and cost clean
# answers (Qwen 93 to 86 of 106 passing), so the model is told once, after the fact, what is where.
AGAIN_CITED = ("\n\nYour previous answer to this cited an excerpt that doesn't contain what the sentence says: {misplaced}. "
               "Cite each statement with the excerpt that itself contains it. Answer the question again.")
# Said to the model when its answer is in another language than the question (``_asked_again``, suveryn-tracker#371),
# both as ``_other_language`` reads them: Qwen4 answered 11 of 26 English questions in Dutch (14 December 2026).
AGAIN_LANGUAGE = ("\n\nYour previous answer to this was written in {said}, but the question is written in {asked}. "
                  "Write the whole answer in {asked}. Answer the question again.")

# Passages to answer a question from, within the given documents of one user or case:
# (question, document_ids, k, owner, case_id) -> ([(citation, filename), ...], complete). The retriever
# must refuse documents outside the scope: ``owner``'s personal space when ``case_id`` is None, else
# the case ``case_id`` (which the caller has checked ``owner`` may read). ``complete`` is True when
# the passages are the documents' whole text in reading order (small documents), False when they
# are a selection: the best-matching passages that fit the whole-document budget, at least ``k``. A read asking for a
# smaller budget (``ChatRequest.excerpt_chars``) passes it as the keyword ``max_chars``, only then.
Retriever = Callable[[str | list[str], list[str], int, str, str | None], Awaitable[tuple[list[tuple[Citation, str]], bool]]]
# Per claim, its cosine similarity to each sentence (the embedding model: marking by meaning, suveryn-tracker#25).
Similarity = Callable[[list[str], list[str]], Awaitable[list[list[float]]]]
# Marking by meaning waits at most this long for the embedding model (busy reading a document, say): the answer
# isn't held up, and its sources are marked by their words only.
MEANING_SECONDS = limits.answer.meaning_wait_seconds

# A request too long for its model's slot (``_retrieve``, suveryn-tracker#187): its passages taken again in a smaller
# budget at most this many times, and never below this many characters (a few passages: fewer can't answer).
FIT_TRIES = limits.fit.smaller_read_tries
FIT_MIN_CHARS = limits.fit.fewest_read_chars
# Characters of passages a token of room is taken to hold when a request asks for its share's worth (``_retrieve``):
# Dutch and French run to about 3.4 (48,000 characters were ~14,000 tokens), so 3 seldom needs a second search.
READ_CHARS_PER_TOKEN = limits.fit.estimate_chars_per_token

# The fewest passages a larger document gives (the budget usually allows far more): the right passage
# was in the top 3 for all 19 real-deed questions.
PASSAGES = limits.read.fewest_passages


def search_text(messages) -> str:
    """What to search the documents for: the last question, after the user's question before it.

    A follow-up ("calculate it", "and the second plot?") names nothing to search for on its own;
    searching for it alone gave the model unrelated passages. The earlier question brings its
    subject along; the last question comes last, so its own terms still count.
    """
    asked = [m.content for m in messages if m.role == "user"]
    return "\n".join(asked[-2:])


@dataclass
class Delta:
    """A piece of answer text as it is generated."""

    text: str


@dataclass
class Thinking:
    """A piece of the model's reasoning before the answer (*Thorough* only), never answer text."""

    text: str


class _NeedsMore(Exception):
    """A request too long for its share of the pool while others were at work, which would fit the room one person
    alone gets (N): it waits for that room and is asked again (``ChatService.answer``, suveryn-tracker#187). Raised
    before the answer's first word, never seen outside the service."""


@dataclass
class Status:
    """A pipeline step before the first word (see ``StreamStatus``)."""

    step: str
    passages: int | None = None
    complete: bool | None = None
    model: str | None = None


@dataclass
class Sources:
    """The passages a grounded answer is written from, before its first word (see ``StreamSources``).
    A person who stops the answer still has what its markers point to."""

    citations: list[Citation]


@dataclass
class Done:
    """The complete answer, with its citations."""

    response: ChatResponse


class ChatService:
    """Answers chat requests; grounds them in documents when ``document_ids`` is set.

    Without ``document_ids`` the answer is a plain model answer and its ``citations`` list is
    empty (unsourced). With them, the documents' passages (all of them for small documents, else
    the best search hits) are numbered, the model is told to cite them as [n], and ``citations``
    holds the passages so that [n] is ``citations[n-1]``.
    """

    def __init__(self, llm: LlamaServerClient, retriever: Retriever | None = None,
                 similarity: Similarity | None = None, meaning: Meaning | None = None):
        self.llm = llm
        self.retriever = retriever
        self.similarity = similarity  # with ``meaning``: a source sentence saying a claim in other words is marked too
        self.meaning = meaning
        self.answering = 0  # answers being written now (Administration › Status: a count, nothing else)
        self.pool = TokenPool()  # the model server's shared cache, shared out by the load (suveryn-tracker#187)

    async def _support_spans(self, answer: str, citations: list[Citation]) -> list[SupportSpan]:
        """What each marker's passage says for its claim (``marking``): by words and facts, and for the claims no
        sentence supports that way, by meaning when that is on. Logs counts and seconds only."""
        similarities: dict[int, list[float]] = {}
        if self.similarity and self.meaning and (needed := needs_meaning(answer, citations)):
            sentences = list(dict.fromkeys(s for _, _, ss in needed for s in ss))
            began = time.monotonic()
            try:
                scores = await asyncio.wait_for(self.similarity([c for _, c, _ in needed], sentences), MEANING_SECONDS)
            except Exception as e:  # noqa: BLE001 - marking by words still stands
                log.warning("marking by meaning skipped: %s", type(e).__name__)
            else:
                at = {s: i for i, s in enumerate(sentences)}
                similarities = {occ: [scores[k][at[s]] for s in ss] for k, (occ, _, ss) in enumerate(needed)}
                log.info("marking by meaning: claims=%d sentences=%d seconds=%.2f", len(needed), len(sentences),
                         time.monotonic() - began)
        return support_spans(answer, citations, similarities, self.meaning)

    async def _retrieve(self, req: ChatRequest, owner: str,
                        share: Share | None = None) -> tuple[ChatRequest, list[Citation], bool, str | None]:
        """The grounded request, its passages, whether they are the documents' complete text, and the one
        document read when the question named it (the retriever may say so as a third value).

        It fits the most one request may hold (``LlamaServerClient.fit``, suveryn-tracker#187). When it doesn't, the
        conversation's oldest turns go first, a question and its answer at a time (the founder's choice, 22 December
        2026); then the passages are taken again within a smaller budget, as a read that asks for one does
        (``excerpt_chars``), at most ``FIT_TRIES`` times and never below ``FIT_MIN_CHARS``. Raises ``TooLong`` when
        even that doesn't fit, or ``_NeedsMore`` when it would with the room one person alone gets (``share``: the
        request's share of the pool, which it is counted against; its unused part is given back once counted)."""
        messages = list(req.messages)
        limit = share.limit if share else None

        def fitted(fit) -> None:
            if share and fit:
                share.shrink(fit.prompt + fit.answer)

        def too_long(message: str) -> Exception:
            return _NeedsMore() if share and share.busy else TooLong(message)
        if not req.document_ids:
            while True:
                prepared = _with_register(req.model_copy(update={"messages": messages}))
                fit = await self.llm.fit(prepared, limit)
                if fit is None or fit.over <= 0:
                    _log_dropped(req.messages, messages)
                    fitted(fit)
                    return prepared, [], False, None
                if not (messages := _without_oldest_turn(messages)):
                    log.info("request too long for its model: %d tokens over, no documents to read less of", fit.over)
                    raise too_long("the conversation is too long to ask in")
        if self.retriever is None:
            raise DocumentsUnavailable("document search is not available on this server")
        excerpt, shrunk, searched = req.excerpt_chars, 0, None
        if share and not excerpt:
            # the room this request's share leaves for passages, at a careful ``READ_CHARS_PER_TOKEN``: alone, far more
            # than the whole-document budget, so a long deed is read whole; with others at work, less
            bare = await self.llm.fit(_with_register(req), limit)
            if bare:
                excerpt = max(FIT_MIN_CHARS, int(-bare.over * READ_CHARS_PER_TOKEN))
        while True:
            *history, last = messages
            if searched is None or searched[0] != excerpt:  # a turn left out needs no new search: the same passages
                budget = {"max_chars": excerpt} if excerpt else {}  # only when asked: retrievers without it work
                searched = (excerpt, await self.retriever(req.search or search_text(req.messages), req.document_ids,
                                                          PASSAGES, owner, req.case_id, **budget))
            hits, complete, *named = searched[1]
            citations = [c for c, _ in hits]
            grounded = grounded_messages(history, last.content, citations, [name for _, name in hits], complete,
                                         say_language=req.json_schema is None, spotlight=self.llm.settings.spotlight,
                                         calculates=_calculates(req))
            prepared = req.model_copy(update={"messages": grounded})
            fit = await self.llm.fit(prepared, limit, Tools() if _calculates(req) else None)
            if fit is None or fit.over <= 0:
                _log_dropped(req.messages, messages)
                fitted(fit)
                if shrunk:
                    log.info("passages read in a smaller budget to fit the request's model: %d characters", excerpt)
                return prepared, citations, complete, (named[0] if named else None)
            if fewer := _without_oldest_turn(messages):
                messages = fewer  # the oldest turn goes before any passage does
                continue
            passages = sum(len(c.text) for c in citations)
            chars = sum(len(m.content) for m in grounded)
            # what the passages may still take, by the prompt's own characters per token, a tenth less to be sure
            smaller = int((passages - fit.over * chars / max(1, fit.prompt)) * 0.9)
            if smaller < FIT_MIN_CHARS or shrunk == FIT_TRIES or (excerpt is not None and smaller >= excerpt):
                log.info("request too long for its model: %d tokens over with %d characters of passages", fit.over, passages)
                raise too_long("the conversation is too long to ask in, even with less of its documents")
            excerpt, shrunk = smaller, shrunk + 1

    async def _prepare(self, req: ChatRequest, owner: str,
                       share: Share | None = None) -> tuple[ChatRequest, list[Citation], bool, str | None]:
        return await self._retrieve(req, owner, share)

    async def _model_to_load(self, req: ChatRequest) -> str | None:
        """The model that must be loaded before this answer can start, or None if it is loaded."""
        try:
            models = await self.llm.list_models()
        except (BackendError, UnreadableAnswer):
            return None  # the request itself will report the problem
        wanted = req.model or self.llm.settings.default_model
        for m in models:
            if m.id == wanted:
                return None if m.loaded else m.id
        return None

    def _pooled(self, req: ChatRequest) -> models.LanguageModel | None:
        """The request's model when its pool is shared out here (``TokenPool.shared``), else None."""
        spec = models.find(req.model or self.llm.settings.default_model)
        return spec if self.pool.shared(spec) else None

    async def _share(self, spec: models.LanguageModel | None, full: bool = False,
                     limit: float | None = None) -> AsyncIterator[Status | Share]:
        """The request's share of its model's pool, waited for: ``Status("waiting")`` once if it has to, then the
        share. ``full``: what one person alone gets, for a request too long for a smaller share; newcomers wait
        behind it. ``limit``: seconds to wait at most, then ``Busy``. Nothing without a shared pool."""
        if spec is None:
            return
        said, until = False, (time.monotonic() + limit) if limit else None
        if full:
            self.pool.want_full(spec, True)
        try:
            while True:
                changed = self.pool.changed()  # taken before asking: a share given back meanwhile isn't missed
                share = self.pool.full(spec) if full else self.pool.offer(spec)
                if share is not None:
                    if said or share.busy:
                        log.info("share of the model's pool: %d tokens of %d (in use by others %d)", share.tokens,
                                 spec.slot_tokens, self.pool.in_use(spec.id) - share.tokens)
                    yield share
                    return
                if not said:
                    said = True
                    yield Status("waiting")
                try:
                    await asyncio.wait_for(changed.wait(), None if until is None else max(0.0, until - time.monotonic()))
                except TimeoutError:
                    log.info("no share of the model's pool within %d s: in use by others %d tokens", limit, self.pool.in_use(spec.id))
                    raise Busy("the model was busy with others' requests") from None
        finally:
            if full:
                self.pool.want_full(spec, False)

    async def answer(self, req: ChatRequest, owner: str) -> ChatResponse:
        """Whole answer at once (``_answer``), counted in ``answering`` while it is written, within its share of the
        model's pool (``TokenPool``). A playbook's read asks this way: it waits for its share without saying so, at
        most ``WAIT_SECONDS`` (then ``Busy``)."""
        self.answering += 1
        share = None
        try:
            spec = self._pooled(req)
            async with aclosing(self._share(spec, limit=WAIT_SECONDS)) as shares:
                async for got in shares:
                    share = got if isinstance(got, Share) else share
            try:
                return await self._answer(req, owner, share)
            except _NeedsMore:
                share.release()
                share = None
                async for got in self._share(spec, full=True, limit=WAIT_SECONDS):
                    share = got if isinstance(got, Share) else share
                return await self._answer(req, owner, share)
        except asyncio.CancelledError:
            if share:  # a run stopped while it read: the model server may still be working on it (as in ``answer_stream``)
                asyncio.get_running_loop().call_later(STOP_HOLD_SECONDS, share.release)
                share = None
            raise
        finally:
            if share:
                share.release()
            self.answering -= 1

    async def answer_stream(self, req: ChatRequest, owner: str) -> AsyncIterator[Status | Sources | Thinking | Delta | Done]:
        """The streamed answer (``_answer_stream``), counted in ``answering`` until it ends or is stopped, within its
        share of the model's pool (``TokenPool``): ``Status("waiting")`` while it waits for one, as long as the person
        lets it. The share is given back when the answer has ended; stopped by the person, a moment later
        (``STOP_HOLD_SECONDS``), as the model server still works on it until it notices."""
        self.answering += 1
        share, ended = None, False
        try:
            spec = self._pooled(req)
            async for got in self._share(spec):
                if isinstance(got, Share):
                    share = got
                else:
                    yield got
            try:
                async with aclosing(self._answer_stream(req, owner, share)) as events:
                    async for event in events:
                        yield event
            except _NeedsMore:  # raised before the first word: asked again, with the room one person alone gets
                share.release()
                share = None
                async for got in self._share(spec, full=True):
                    if isinstance(got, Share):
                        share = got
                    else:
                        yield got
                async with aclosing(self._answer_stream(req, owner, share)) as events:
                    async for event in events:
                        yield event
            ended = True
        except (BackendError, UnreadableAnswer, EmptyAnswer, TooLong, DocumentsUnavailable):
            ended = True  # the model server has answered or refused: nothing of this request is at work there
            raise
        finally:
            if share and ended:
                share.release()
            elif share:  # stopped, or broken off nobody knows where: the model server may still be working on it
                asyncio.get_running_loop().call_later(STOP_HOLD_SECONDS, share.release)
            self.answering -= 1

    async def _answer(self, req: ChatRequest, owner: str, share: Share | None = None) -> ChatResponse:
        """Whole answer at once, grounded only in ``owner``'s documents."""
        prepared, citations, complete, named = await self._prepare(req, owner, share)
        calc = Calculator(_source(citations), _written(citations), _asked(req))
        began = time.monotonic()
        response = await self.llm.gathered(self._pieces(prepared, calc, owner, share), prepared)
        took = time.monotonic() - began
        cut = False
        if prepared.thinking and response.reasoning and not response.answer.strip():
            # Thought to the end of its budget with no word of answer: asked again without thinking, as the stream
            # does (VM regression 9c97d76, finding 1: the non-streamed path still returned nothing).
            log.info("thinking past its allowance without an answer: asked again without thinking (reasoning_chars=%d)",
                     len(response.reasoning))
            reasoning = response.reasoning
            calc = Calculator(calc.source, calc.written, calc.asked)
            response = await self.llm.gathered(self._pieces(prepared.model_copy(update={"thinking": False}), calc, owner, share), prepared)
            response, cut = response.model_copy(update={"reasoning": reasoning}), True
        if response.reasoning:
            # A whole answer at once has no moment when the thinking ended: its part of the call's time, by the
            # length of what was written (finding 9: ``thought_seconds`` was empty without streaming).
            thought = 1.0 if cut else len(response.reasoning) / max(1, len(response.reasoning) + len(response.answer))
            response = response.model_copy(update={"thought_seconds": round(took * thought, 1)})
        response = response.model_copy(update={"thinking_cut": cut})
        if not req.document_ids:
            return response
        response = response.model_copy(update={"narrowed_to": named, "complete": complete,
                                                "busy": bool(share and share.busy and not complete)})
        first = await self._grounded(response, calc, citations, req, owner)
        return await self._asked_again(prepared, first, calc, citations, req, owner, share) if _ask_again(first, req) else first

    async def _pieces(self, prepared: ChatRequest, calc: Calculator, owner: str, share: Share | None = None, must: bool = False) -> AsyncGenerator[StreamChunk]:
        """The model's answer as it is generated. A question about documents is offered the calculator (``tools``): when
        the model calls it, ``calc`` makes the calculation and the model goes on from its result, at most
        ``MAX_ROUNDS`` times. ``must``: it has to begin with a calculation (``_asked_again``). After its first call it no longer thinks
        first: it has thought. The usage given is all the turns' together.

        A turn is asked only when it fits the room the request reserved (``_room_after``). When it doesn't, or the model
        still calls after its last turn, the answer ends there, and the calculations are written into it (``_finish``)."""
        if not _calculates(prepared):
            async with aclosing(self.llm.stream(prepared, user=owner, kind="chat")) as chunks:
                async for chunk in chunks:
                    yield chunk
            return
        turns: list[dict] = []
        used, wrote = Usage(), False
        for turn in range(MAX_ROUNDS + 1):
            text, thought, calls, tools = "", "", [], Tools(turns, must)
            first = tools.first
            arguments = ""
            async with aclosing(self.llm.stream(prepared, user=owner, kind="chat", tools=tools)) as chunks:
                async for chunk in chunks:
                    if first:  # what it writes is the call, not an answer
                        arguments += chunk.text
                        chunk.text, chunk.finish_reason = "", None
                    if turn < MAX_ROUNDS:
                        calls = [c for c in chunk.tool_calls if listed(c)][:MAX_CALLS] or calls
                    if calls:
                        chunk.finish_reason = None  # the answer goes on after the calculation
                    if chunk.usage:
                        used = Usage(prompt_tokens=used.prompt_tokens + chunk.usage.prompt_tokens,
                                     completion_tokens=used.completion_tokens + chunk.usage.completion_tokens)
                        chunk.usage = used
                    if chunk.text and not text and wrote:
                        chunk.text = "\n\n" + chunk.text.lstrip()  # it had begun its answer before it calculated
                    text, thought = text + chunk.text, thought + chunk.reasoning
                    if chunk.text or chunk.reasoning or chunk.finish_reason or chunk.usage:
                        yield chunk
            if first:
                calls = [ToolCall(name="calculate", arguments=arguments)]
            if not calls:
                return
            wrote = wrote or bool(text.strip())
            before = len(calc.calculations)
            results = [await asyncio.to_thread(_calculated, calc, c) for c in calls]
            log.info("the model calculated: %d call(s) in turn %d, %d made", len(calls), turn + 1,
                     sum(c.result is not None for c in calc.calculations[before:]))
            for i, c in enumerate(calls):
                # an id of our own: llama-server's has 32 characters, and Mistral's chat template refuses any but nine
                c.id = f"calc{turn:03d}{i:02d}"
            added = turns_of(text, thought.strip(), calls, results)
            turns += added
            prepared = prepared.model_copy(update={"thinking": False})
            room = await self._room_after(prepared, turns, len(added), share)
            if room < LEAST_AFTER:
                log.info("no room left for an answer after the calculations: %d tokens", room)
                yield StreamChunk(finish_reason="length")
                return
            prepared = prepared.model_copy(update={"max_tokens": room})

    async def _room_after(self, prepared: ChatRequest, turns: list[dict], added: int, share: Share | None) -> int:
        """The tokens left for the answer once the calculator's turns (the last ``added`` new) are in the prompt, at most what it had: counted by
        the model server against the request's share of the pool, or the most one request may hold; estimated, on the
        safe side, when it can't be counted."""
        fit = await self.llm.fit(prepared, share.tokens if share else None, Tools(turns))
        if fit is None:  # a figure may take a token per character, and the template wraps every call and result
            said = [t["content"] + "".join(c["function"]["arguments"] for c in t.get("tool_calls", ())) for t in turns[-added:]]
            return prepared.max_tokens - sum(TURN_TOKENS + len(text) for text in said)
        return min(prepared.max_tokens, prepared.max_tokens - fit.over)

    async def _grounded(self, response: ChatResponse, calc: Calculator, citations: list[Citation], req: ChatRequest, owner: str) -> ChatResponse:
        """A grounded answer's checks: its calculations' figures, its own and its citations checked against the passages."""
        # in a worker thread: the name recogniser takes seconds to load the first time, and the service answers others meanwhile
        text, calculations, unverified, issues = await asyncio.to_thread(_finish, calc, response.answer, citations, req)
        suspicious = _suspicious(citations, owner, response.model)
        return response.model_copy(update={"answer": text, "citations": citations, "calculations": calculations,
                                           "unverified_figures": unverified, "citation_issues": issues,
                                           "support_spans": await self._support_spans(text, citations),
                                           "instruction_like_sources": suspicious,
                                           "warnings": answer_warnings(calculations, unverified, issues, suspicious)})

    async def _asked_again(self, prepared: ChatRequest, first: ChatResponse, calc: Calculator, citations: list[Citation], req: ChatRequest,
                           owner: str, share: Share | None = None) -> ChatResponse:
        """Ask the model once more, told what was wrong with its first answer, and keep the second only when it is
        better by the same rules. ``asked_again`` says it was asked. Four reasons, the first that applies:

        - **Figures in no passage** that sūveryn didn't compute: the model worked them out or made them up, which it
          must never do (the GPU round of 10 November 2026: 2 answers in 53). It is told which figures, and that a
          sum, a difference or a count is the calculator's; unless it only
          copied a result wrong, it now has to begin with a calculation (``Tools.first``: Mistral worked out 8 of 21 small sums itself, and again when asked again, on 31
          December 2026). A date in no passage counts as such a figure when nothing was calculated ("within 30 days").
          The second answer is kept when it has no such figure, or when it has no more of them and its result is the
          server's while the first's was the model's own; else the first stays, with its warning. A second answer that
          gives a result of the server's and leaves out another it made is kept too: that one is added under it.
        - **A result the answer doesn't give** (suveryn-tracker#403): the model asked the calculator and then left its
          result out, or copied it wrong. It is told the calculation with its result. The second answer is kept when it
          gives every result and has no figure in no passage; else the first stays, with the result added to it. What was
          calculated for the first answer holds for the second too, unless that one makes a calculation itself.
        - **A name cited to the wrong passage** (suveryn-tracker#109): a name the cited passage doesn't hold while
          another passage it was given does (``support.misplaced_names``). It is told, per name, which passage holds
          it. The second answer is kept when it has fewer citation issues, no figure in no passage, and still states
          every name that was misplaced (a name dropped is no fix); else the first stays, with its flags.
        - **Another language than the question's** (suveryn-tracker#371), both as ``_other_language`` reads them, and
          only when both are clear. It is told which language. The second answer is kept when it is in the
          question's language, cites every passage the first cited, still states its names and figures
          (``_keeps_facts``), has no figure in no passage and no more citation issues; else the first stays.

        The second answer is written without thinking, as the first retry always was: a *Thorough* answer that is
        replaced is one written without thinking, and the first answer's reasoning goes with it.
        """
        unknown = _worked_out(first)
        figures = bool(unknown)
        unstated = [] if figures else _unstated(first)
        misplaced = [] if figures or unstated else _misplaced(first)
        language = None if figures or unstated or misplaced else _other_language(first, req)
        if figures:
            told = AGAIN.format(figures=", ".join(unknown))
            log.info("answer asked again: figures in no passage and not computed by the server (count=%d)",
                     len(unknown))
        elif unstated:
            told = AGAIN_RESULT.format(calculations="; ".join(unstated))
            log.info("answer asked again: a calculation's result isn't in it (count=%d)", len(unstated))
        elif misplaced:
            told = AGAIN_CITED.format(misplaced="; ".join(misplaced))
            log.info("answer asked again: names cited to a passage that doesn't hold them (count=%d)", len(misplaced))
        else:
            asked, said = language
            told = AGAIN_LANGUAGE.format(asked=english_name(asked), said=english_name(said))
            log.info("answer asked again: written in another language than the question (question=%s answer=%s)", asked, said)
        *history, last = prepared.messages
        again = prepared.model_copy(update={"messages": [*history, last.model_copy(update={"content": last.content + told})]})
        again = again.model_copy(update={"thinking": False})
        fit = await self.llm.fit(again, share.tokens if share else None, Tools() if _calculates(req) else None)
        if fit and fit.over > FIT_MARGIN:  # the margin is there for the words added; more would be room others may be using
            log.info("answer not asked again: %d tokens too many", fit.over - FIT_MARGIN)
            return first
        made, calc = calc, Calculator(calc.source, calc.written, calc.asked)
        try:
            response = await self.llm.gathered(self._pieces(again, calc, owner, share, must=figures and not _unstated(first)), again)
        except (BackendError, UnreadableAnswer, OverSlot) as e:  # the first answer stands, with its warning (OverSlot: the
            # words added to ask again weren't counted, suveryn-tracker#187)
            log.warning("answer asked again: no second answer (%s); the first stands", type(e).__name__)
            return first.model_copy(update={"asked_again": True})
        if not any(c.result for c in calc.calculations):  # it answered from what was made before, or left it out again
            calc = made.for_another_try()
        else:
            calc.keep_from(made)
        second = await self._grounded(response.model_copy(update={"narrowed_to": first.narrowed_to, "complete": first.complete}),
                                      calc, citations, req, owner)
        if figures or unstated or misplaced:
            left = _worked_out(second)
            servers = figures and len(left) <= len(unknown) and _has_a_result(second) and not _has_a_result(first)
            better = (bool(second.answer.strip()) and (not left or servers)
                      and (not _unstated(second) or figures and any(c.result is not None and c.stated for c in second.calculations))
                      and (not misplaced or _better_cited(first, second)))
        else:  # in the question's language now, citing every passage the first did, and no worse
            cited = set(cited_numbers(first.answer, len(citations)))
            better = (bool(second.answer.strip()) and written_in(_plain_text(second.answer)) == language[0]
                      and cited <= set(cited_numbers(second.answer, len(citations))) and _keeps_facts(first, second, citations)
                      and not second.unverified_figures and len(second.citation_issues) <= len(first.citation_issues))
        log.info("answer asked again: the second answer %s (figures in no passage %d, then %d; citation issues %d, then %d)",
                 "is kept" if better else "isn't better; the first stands", len(first.unverified_figures),
                 len(second.unverified_figures), len(first.citation_issues), len(second.citation_issues))
        return (second if better else first).model_copy(update={"asked_again": True})

    async def _answer_stream(self, req: ChatRequest, owner: str,
                             share: Share | None = None) -> AsyncIterator[Status | Sources | Thinking | Delta | Done]:
        """Status steps, then for a grounded answer its passages, then in *Thorough* the reasoning, then
        answer text as it is generated, then the complete answer with citations.

        Status steps are the pipeline's real stages, so a UI can say what is happening: searching
        the documents, loading a model, reading the passages or writing. Raises ``BackendError``
        or ``UnreadableAnswer`` (possibly after some deltas) or ``DocumentsUnavailable``, and ``EmptyAnswer`` when the
        model finished without a word of answer: never ``Done`` with nothing in it. Closing the generator stops the
        model (``LLMClient.stream``).
        """
        loading = await self._model_to_load(req)
        # counting the request (``_retrieve``) loads a model that isn't loaded yet: said before it, not after (#187)
        if early := bool(loading and self.llm.counts(req)):
            yield Status("loading_model", model=loading)
            await self.llm.fit(_with_register(req))  # the load happens here, while the screen says so
        if req.document_ids:
            yield Status("searching")
        prepared, citations, complete, named = await self._retrieve(req, owner, share)
        if req.document_ids:
            yield Sources(citations)
        if loading and not early:
            yield Status("loading_model", model=loading)
        elif req.document_ids:
            yield Status("reading", passages=len(citations), complete=complete)
        else:
            yield Status("writing")
        calc = Calculator(_source(citations), _written(citations), _asked(req))
        parts: list[str] = []
        thought: list[str] = []
        began = ended = None  # when the reasoning began, and when the answer's first word came
        finish_reason, usage = None, Usage()
        cut = False
        for attempt in (prepared, prepared.model_copy(update={"thinking": False})):
            async with aclosing(self._pieces(attempt, calc, owner, share)) as chunks:
                async for chunk in chunks:
                    if chunk.reasoning:
                        if began is None:
                            began = time.monotonic()
                            yield Status("thinking")
                        thought.append(chunk.reasoning)
                        yield Thinking(chunk.reasoning)
                        # each streamed piece of reasoning is about a token. llama-server ends the reasoning at the
                        # allowance and the model answers from it (suveryn-tracker#320); past the allowance and its
                        # slack with no answer yet, a server that didn't: stop and ask again without thinking
                        # (VM regression 03c8f74, finding 1)
                        if not parts and len(thought) > THINKING_TOKENS + THINKING_SLACK:
                            cut = True
                            break
                    if chunk.text and began is not None and ended is None:
                        ended = time.monotonic()
                    if chunk.text:
                        parts.append(chunk.text)
                        yield Delta(chunk.text)
                    finish_reason = chunk.finish_reason or finish_reason
                    usage = chunk.usage or usage
            # thought, and finished with no word of answer (at the end of its length, or of its own accord): the same,
            # as an answer asked for whole does (``_answer``)
            if not cut and thought and not "".join(parts).strip() and attempt is prepared:
                cut = True
            if not cut or attempt is not prepared:
                break
            log.info("thinking past its allowance without an answer: asked again without thinking (reasoning_chars=%d)",
                     sum(len(x) for x in thought))
            yield Status("writing")
            parts, finish_reason, calc = [], None, Calculator(calc.source, calc.written, calc.asked)
        answer = "".join(parts)
        answer, calculations, unverified, issues = (await asyncio.to_thread(_finish, calc, answer, citations, req) if req.document_ids
                                                    else (answer, [], [], []))
        if not answer.strip():
            # Finished, and nothing to show (after the second try, when it thought first; also when all it wrote was a
            # marker that is taken out): said as its own message, never as an answer with nothing in it
            # (suveryn-tracker#234). Counts only.
            log.info("the model finished without a word of answer: thinking=%s reasoning_chars=%d finish_reason=%s",
                     bool(thought), sum(len(x) for x in thought), finish_reason)
            raise EmptyAnswer("the model finished without a word of answer")
        model = await self.llm.model_name(req.model)
        if citations and not cited_numbers(answer, len(citations)):
            _log_uncited(req, citations, complete, answer, bool(thought))
        if began is not None and ended is None:
            ended = time.monotonic()
        if finish_reason == "length":  # counts only: how often Thorough thinks past its budget (Pod check of a318b65)
            log.info("answer stopped at the length limit: thinking=%s reasoning_chars=%d answer_chars=%d",
                     bool(thought), sum(len(x) for x in thought), len(answer))
        suspicious = _suspicious(citations, owner, model)
        done = ChatResponse(id=f"chat-{uuid.uuid4().hex}", model=model, answer=answer,
                                citations=citations, calculations=calculations, unverified_figures=unverified,
                                citation_issues=issues, support_spans=await self._support_spans(answer, citations) if citations else [],
                                instruction_like_sources=suspicious,
                                warnings=answer_warnings(calculations, unverified, issues, suspicious),
                                finish_reason=finish_reason, usage=usage, reasoning="".join(thought).strip(),
                                thought_seconds=round(ended - began, 1) if began is not None else None, thinking_cut=cut, narrowed_to=named,
                                complete=complete if req.document_ids else None,
                                busy=bool(req.document_ids and share and share.busy and not complete))
        if req.document_ids and _ask_again(done, req):
            # the streamed text is replaced by ``Done``'s answer, as the added citation markers already are
            yield Status("writing")
            done = await self._asked_again(prepared, done, calc, citations, req, owner, share)
        yield Done(done)


def _calculates(req: ChatRequest) -> bool:
    """Whether a request is offered the calculator: a question about documents. Not a plain answer, which has no
    figures to check a calculation against, nor a playbook's read, whose answer has a fixed shape."""
    return bool(req.document_ids) and req.json_schema is None


def _unstated(answer: ChatResponse) -> list[str]:
    """The calculations whose result the model's answer didn't give."""
    return [f"{c.expression} = {c.result}" for c in answer.calculations if c.result is not None and not (c.stated or c.step or c.part)]


def _calculated(calc: Calculator, call: ToolCall) -> str:
    """What the model is told of a call to the calculator: the calculation with its result, or why there is none."""
    expression = expression_of(call)
    if expression is None:
        return f"Not calculated: give one calculation of at most {MAX_EXPRESSION} characters as the text \"expression\"."
    return calc.run(expression)


def _has_a_result(answer: ChatResponse) -> bool:
    """Whether the server made a calculation for this answer."""
    return any(c.result is not None for c in answer.calculations)


def _worked_out(answer: ChatResponse) -> list[str]:
    """What the model worked out or made up in an answer: its figures in no passage, and, when the server calculated
    nothing, a date that the passage it cites doesn't hold, nor any other."""
    dates = [] if _has_a_result(answer) else [
        i.item for i in answer.citation_issues if not i.found_in and any(f.kind == "date" for f in read(i.item))]
    return list(dict.fromkeys([*answer.unverified_figures, *dates]))


def _ask_again(first: ChatResponse, req: ChatRequest) -> bool:
    """Whether a grounded answer is asked for once more (``ChatService._asked_again``). A playbook's read (an answer
    of a fixed shape, ``json_schema``) never is: its values are checked one by one."""
    return req.json_schema is None and bool(_worked_out(first) or _unstated(first) or _misplaced(first) or _other_language(first, req))


_WORD = re.compile(r"[^\W\d_]+")


def _keeps_facts(first: ChatResponse, second: ChatResponse, citations: list[Citation]) -> bool:
    """The second answer still states the first's figures and dates (by value, ``support.stated_values``) and its names: a capitalised word of the first
    that its passages write, and never in lower case (as ``support`` takes a name), as a word of its own. Words of
    one language that a translation changes ("De", "Le") are written in lower case somewhere, so they don't count."""
    held = set(_WORD.findall(" ".join(c.text for c in citations)))
    lower = {w for w in held if w.islower()}
    names = {w for w in _WORD.findall(_plain_text(first.answer)) if w[0].isupper() and w in held and w.lower() not in lower}
    return stated_values(first.answer) <= stated_values(second.answer) and states_words(second.answer, names)


def _plain_text(answer: str) -> str:
    """An answer's words without its citation markers, as its language is read."""
    return _MARKER.sub(" ", answer)


def _other_language(response: ChatResponse, req: ChatRequest) -> tuple[str, str] | None:
    """(the question's language, the answer's) when both are clear (``grounding.question_language``,
    ``language.written_in``) and they differ."""
    *earlier, last = req.messages or [ChatMessage(role="user", content="")]
    asked = question_language(last.content, [m.content for m in earlier if m.role == "user"])
    said = written_in(_plain_text(response.answer)) if asked else None
    return (asked, said) if asked and said and said != asked else None


def _misplaced(response: ChatResponse) -> list[str]:
    """The names the answer cited to a passage that doesn't hold them while another passage it was given does
    (``support.misplaced_names``), as told to the model: ``"Peeters" is in [2], not in [1]``."""
    where: dict[str, tuple[set[int], set[int]]] = {}
    for issue in misplaced_names(response.citation_issues):
        cited, held = where.setdefault(issue.item, (set(), set()))
        cited.add(issue.n)
        held.update(issue.found_in)
    return [f'"{item}" is in {" or ".join(f"[{n}]" for n in sorted(held))}, not in {" or ".join(f"[{n}]" for n in sorted(cited))}'
            for item, (cited, held) in where.items()]


def _better_cited(first: ChatResponse, second: ChatResponse) -> bool:
    """The second answer cites better: fewer citation issues, and every name the first misplaced is still stated, as
    a word of its own. That is all a rule can see: a second answer that leaves out another, rightly cited fact can
    still be kept (docs/harness.md)."""
    told = {i.item for i in misplaced_names(first.citation_issues)}
    return len(second.citation_issues) < len(first.citation_issues) and states_words(second.answer, told)


def _finish(calc: Calculator, answer: str, citations: list[Citation],
            req: ChatRequest) -> tuple[str, list[Calculation], list[str], list[CitationIssue]]:
    """Make every calculation's result the server's and cite its figures' sources (``calc.write_into``), check every calculation
    figure, list figures in the text that are in no passage and no calculation's result, and check
    each citation against its own passage (``support.citation_issues``).

    The streamed text doesn't have the added markers yet; the ``Done`` answer does, and replaces it.
    A [*] the model copied from an earlier answer is taken out first (``without_earlier_markers``).
    """
    answer = without_earlier_markers(answer)
    answer = calc.without_names(answer)
    calc.settle()
    answer = calc.write_into(answer, [c.text for c in citations], set(cited_numbers(answer, len(citations))))
    calculations = calc.check_figures(_cited_sources(answer, citations))
    return (answer, calculations, unverified_figures(answer, calculations, _source(citations), _asked(req), cited_style(citations)),
            citation_issues(answer, citations, calculations))


def _without_oldest_turn(messages: list[ChatMessage]) -> list[ChatMessage] | None:
    """The messages without the conversation's oldest turn (a question and its answer, suveryn-tracker#187), a system
    message kept; None when only the question being asked is left."""
    kept = [m for m in messages if m.role == "system"]
    turns = [m for m in messages if m.role != "system"]
    if len(turns) <= 1:
        return None
    drop = 2 if len(turns) > 2 and turns[0].role == "user" and turns[1].role == "assistant" else 1
    return kept + turns[drop:]


def _log_dropped(before: list[ChatMessage], after: list[ChatMessage]) -> None:
    if len(after) < len(before):
        log.info("oldest turns left out to fit the request's model: %d messages", len(before) - len(after))


def _with_register(req: ChatRequest) -> ChatRequest:
    """A plain answer, told how to address the person (``grounding.REGISTER``) and, when it is clear, the question's
    language (``grounding.answer_in``), unless the request already has a system message: the harness's own call that
    maps a person's words to facts brings one (``facts.map_answer``). A request never comes from the browser as it is:
    the gateway builds it from stored turns, which hold no system message."""
    if any(m.role == "system" for m in req.messages):
        return req
    *earlier, last = req.messages or [ChatMessage(role="user", content="")]
    language = answer_in(last.content, [m.content for m in earlier if m.role == "user"])
    told = f"{PLAIN_INSTRUCTIONS} {language}" if language else PLAIN_INSTRUCTIONS
    return req.model_copy(update={"messages": [ChatMessage(role="system", content=told), *req.messages]})


def _log_uncited(req: ChatRequest, citations: list[Citation], complete: bool, answer: str, thinking: bool) -> None:
    """A grounded answer with passages that cites none of them (suveryn-tracker#54): counts only, so the
    cause can be found on real documents without any of their text, the question's or the answer's."""
    earlier = [m for m in req.messages[:-1] if m.role == "assistant"]
    log.info("grounded answer cites no passage: passages=%d complete=%s earlier_answers=%d earlier_markers=%d "
             "answer_chars=%d thinking=%s", len(citations), complete, len(earlier),
             sum(len(_MARKER.findall(m.content)) for m in earlier), len(answer), thinking)


def _suspicious(citations: list[Citation], owner: str, model: str) -> list[int]:
    """Passages given to the model whose text addresses an AI (suveryn-tracker#21): their numbers, for
    the reader, and an audit event with where they are (never what they say)."""
    found = {n: kinds for n, c in enumerate(citations, 1) if (kinds := instruction_like(c.text))}
    if found:
        audit("instruction_like_passages", user=owner, model=model,
              documents=sorted({c.source.document_id for n, c in enumerate(citations, 1) if n in found and c.source}),
              pages=sorted({c.source.page for n, c in enumerate(citations, 1) if n in found and c.source and c.source.page}),
              kinds=sorted({k for kinds in found.values() for k in kinds}), passages=len(found))
    return sorted(found)


def _written(citations: list[Citation]) -> list[tuple[str, str | None]]:
    """Each passage with its document's way of writing decimals, for a figure that reads either way."""
    return [(c.text, c.source.decimals if c.source else None) for c in citations]


def _asked(req: ChatRequest) -> str:
    """All the person's messages: a figure they wrote themselves is no unknown one."""
    return apart(m.content for m in req.messages if m.role == "user")


def _source(citations: list[Citation]) -> str:
    """All passages' text (sets the decimal style of whole-number calculation results)."""
    return apart(c.text for c in citations)


def _cited_sources(answer: str, citations: list[Citation]) -> list[str]:
    """The passages calculation figures are checked against: the ones the answer cites.

    An answer that cites nothing (rarer since earlier answers reach the model with [*] markers, see
    grounding.CITE_AGAIN) is checked against every passage it was given:
    a figure that is in none of them is still reported, and the UI already says no source is cited.
    """
    cited = [citations[n - 1].text for n in cited_numbers(answer, len(citations))]
    return cited or [c.text for c in citations]


class DocumentsUnavailable(RuntimeError):
    """A grounded answer was requested but document search isn't available on this server."""
