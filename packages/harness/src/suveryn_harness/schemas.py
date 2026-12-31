"""Public request/response shapes for chat completions.

Every answer carries a ``citations`` list. Plain answers have ``citations: []``. Answers to a
request with ``document_ids`` are grounded in retrieved passages (``suveryn_harness``) and carry
those passages as citations with ``source`` filled in (document, page, location).

Review invariant: clients must treat ``source: null`` (and an empty ``citations`` list) as
"unsourced" and show the answer as unverified. A number or fact without a source must never be
presented as established: in the hardware benchmark the model miscalculated a figure once and
misspelled names it had read correctly
(https://github.com/suveryn/suveryn-docs/blob/main/benchmarks/2026-10-hardware-benchmark.md).
"""

import json
from decimal import Decimal
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic.json_schema import SkipJsonSchema

from suveryn_limits import limits

Role = Literal["system", "user", "assistant"]


class Answer(BaseModel):
    """What the gateway answers, for a model of a strictly described area: a member with a default is always
    sent, and is described as always there, so generated code doesn't call it optional (pydantic's switch for
    exactly that). Without it only the members without a default are. Here, so that the shapes this package owns
    and the gateway sends (a run's facts) say it too; the gateway's models take it from ``description.Answer``."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

# All the messages of one request together, in characters (about 37,000 tokens): what a conversation
# may bring along, before the documents' passages are added (up to ``WHOLE_DOCUMENT_CHARS``, 48,000).
# Checked before any search or model call, so an oversized request costs nothing (audit of
# 21 October 2026, finding 6). A conversation the server keeps brings at most ``HISTORY_CHARS`` of earlier turns (history.py).
MAX_TOTAL_CHARS = limits.request.chars


class ChatMessage(BaseModel):
    """One turn of the conversation, in OpenAI chat format."""

    role: Role
    content: str = Field(max_length=limits.request.message_chars)


MAX_SCHEMA_CHARS = limits.request.schema_chars
# A request's searches (``ChatRequest.search``): each one ranks every passage of the documents, so they are bounded.
MAX_SEARCHES = limits.request.searches
MAX_SEARCH_CHARS = limits.request.search_chars


class ChatRequest(BaseModel):
    """What the model is asked: a question, the turns before it, and the documents it is answered from. The gateway
    builds it from a question asked in a conversation and the turns it stored (suveryn-tracker#251), and a playbook
    from its read step.

    Limits are deliberately bounded: ``max_tokens`` up to 8192 keeps one request from occupying
    the GPU for minutes, and ``temperature`` defaults to 0 because notarial answers should be
    reproducible rather than creative. The last message must be the user's question; the
    conversation is limited to 200 messages, each message to 100,000 characters, and all of them
    together to ``MAX_TOTAL_CHARS``.
    """

    messages: list[ChatMessage] = Field(min_length=1, max_length=limits.request.messages)
    max_tokens: int = Field(default=1024, ge=1, le=limits.request.answer_most_tokens)
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    # Stored documents to answer from. Empty: a plain, unsourced answer. Set: the answer is grounded
    # in passages from these documents and cites them as [n] (see ChatResponse).
    document_ids: list[str] = Field(default_factory=list, max_length=limits.request.documents)
    # The case the documents are in (suveryn-tracker#10). None: the user's personal space. The
    # gateway checks the user may read the case; the documents must all be in it.
    case_id: str | None = Field(default=None, pattern=r"^[0-9a-fA-F-]{36}$")
    # Which installed model answers (an id from GET /v1/models). None: the appliance's default model.
    model: str | None = Field(default=None, pattern=rf"^[\w.:-]{{1,{limits.request.model_name_chars}}}$")
    # Think before answering (*Thorough*, docs/design/chat-ui.md §5): slower, for a model that can
    # (``ModelInfo.thinks``); ignored for one that can't. False: *Fast*, the appliance's default.
    thinking: bool = False
    # The shape the answer must have, as JSON Schema (a playbook's read step, ``suveryn_playbooks.read_schema``):
    # the model server holds the model to it by grammar, so the answer parses by construction. None: free text.
    # Bounded: a schema is a grammar the server compiles per request.
    json_schema: dict[str, Any] | None = None
    # What to search the documents for, when it isn't the question (a playbook's read: its facts' questions and labels,
    # not its instructions, which name no fact the documents contain). None: the question, as ``search_text`` takes it.
    # A list: several searches, each document's best passages for any of them (a read searches per fact,
    # suveryn-tracker#343). At most ``MAX_SEARCH_CHARS`` in all, and ``MAX_SEARCHES`` searches.
    search: str | list[str] | None = Field(default=None)
    # The documents' text to give, at most, in characters, when less than the whole-document budget: a read asking once
    # more for one fact it couldn't find gives that fact's best passages only (suveryn-tracker#348). None: the budget.
    excerpt_chars: int | None = Field(default=None, ge=limits.request.excerpt_least_chars, le=limits.read.usual_chars)

    @field_validator("search")
    @classmethod
    def _search_size(cls, v: str | list[str] | None) -> str | list[str] | None:
        parts = [v] if isinstance(v, str) else v or []
        if sum(len(p) for p in parts) > MAX_SEARCH_CHARS or len(parts) > MAX_SEARCHES or \
                (isinstance(v, list) and not all(p.strip() for p in v)):
            raise ValueError(f"search is too large: at most {MAX_SEARCH_CHARS:,} characters and {MAX_SEARCHES} searches, none empty")
        return v

    @field_validator("json_schema")
    @classmethod
    def _schema_size(cls, v: dict[str, Any] | None) -> dict[str, Any] | None:
        if v is not None and len(json.dumps(v)) > MAX_SCHEMA_CHARS:
            raise ValueError(f"json_schema is too large: at most {MAX_SCHEMA_CHARS:,} characters")
        return v

    @model_validator(mode="after")
    def _ends_with_question(self) -> "ChatRequest":
        if self.messages[-1].role != "user":
            raise ValueError("the last message must be the user's question")
        if sum(len(m.content) for m in self.messages) > MAX_TOTAL_CHARS:
            raise ValueError(f"the conversation is too long to send at once: at most {MAX_TOTAL_CHARS:,} characters")
        return self


class SourceRef(Answer):
    """Where a cited passage comes from: a stored document, and a position inside it."""

    document_id: str
    page: int | None = Field(default=None, ge=1, description="1-based page number in the source document")
    location: str | None = Field(default=None, description="Finer position, e.g. 'p. 3-4 · Article 2 - Price', 'Article 2 › Price' or 'Prices!A2:D31'")
    # How the document writes decimals, read once from its whole text (``values.decimal_style``): settles a figure that
    # reads either way in a calculation. None when unknown.
    decimals: Literal["comma", "point", "mixed"] | None = None


class PassageContext(Answer):
    """The text around a cited passage on the same page (board G11): ``text`` holds the passage itself at
    ``[start, end)``, with a few sentences before and after it, for the source panel to dim around it."""

    text: str
    start: int = Field(ge=0)
    end: int = Field(ge=0)


class Citation(Answer):
    """A passage the answer relies on. ``source`` is null when the passage can't be traced to a document."""

    text: str = Field(description="The passage or claim that is being cited")
    source: SourceRef | None = Field(default=None, description="null means unsourced; show as unverified")
    context: PassageContext | None = Field(default=None, description="The passage with the sentences around it on its page; "
                                                                     "null on a short page, a spreadsheet or a scan without text around it")


class Usage(Answer):
    """Token counts reported by the model server, for capacity monitoring (no content)."""

    prompt_tokens: int = 0
    completion_tokens: int = 0


class ModelInfo(BaseModel):
    """An installed model, as listed by ``GET /v1/models``."""

    # a member with a default is always sent: the gateway's description says so (its description.py, ``Answer``)
    model_config = ConfigDict(json_schema_serialization_defaults_required=True)

    id: str                 # what to send as ``ChatRequest.model``
    loaded: bool            # in GPU memory now; otherwise the first answer waits for it to load
    default: bool = False   # the appliance's default model
    thinks: bool = False    # the model can think before answering: *Thorough* is possible (docs/design/chat-ui.md §5)
    name: str = ""          # the name a person sees (the manifest's; the id for a model it doesn't know)
    files: list[str] = Field(default_factory=list)  # its files, the first served: an earlier answer may name a file


class Message(Answer):
    """A message as it travels inside an answer or is stored: a code of the registry (``messages.json``), its kind and
    its values (``messages.message`` makes one; docs/design/messages.md)."""

    kind: Literal["refused", "unavailable", "internal", "warning"]
    code: str
    params: dict[str, str | int | float | None]


class Calculation(Answer):
    """A calculation in a grounded answer, computed by the server (``suveryn_harness.calc``).

    The model only chooses the figures; the result is never the model's own arithmetic. ``result`` is None (and
    ``error`` says why, for developers) if it couldn't be computed. What the reader should check about it, a figure in
    no passage the answer cites or why it couldn't be computed, is in the answer's ``warnings`` (``calc.*``).
    """

    expression: str
    result: str | None
    error: str | None = None   # English, for developers; the answer's ``warnings`` say why, as a ``calc.*`` code
    # The harness's own findings, never sent: figures that don't appear (as whole numbers) in the passages the answer
    # cites, and why it couldn't be computed (a ``calc.*`` code); ``support.answer_warnings`` says them.
    figures_not_in_sources: SkipJsonSchema[list[str]] = Field(default_factory=list, exclude=True)
    code: SkipJsonSchema[str | None] = Field(default=None, exclude=True)
    # Whether the model's own words gave the result, and whether it is only a step to a later calculation. A result that
    # is neither is added by the server, and the question is asked once more.
    stated: SkipJsonSchema[bool] = Field(default=True, exclude=True)
    step: SkipJsonSchema[bool] = Field(default=False, exclude=True)
    # A part of another calculation whose result is given: added too when it isn't given, but not asked for again.
    part: SkipJsonSchema[bool] = Field(default=False, exclude=True)
    # The result before it was rounded: an answer may give it with more or fewer decimals (``calc.gives``).
    exact: SkipJsonSchema[Decimal | None] = Field(default=None, exclude=True)
    # What its figures stand for in the documents: 1,000,000 when they write "2.348 million" and it calculated with 2.348.
    scales: SkipJsonSchema[list[int]] = Field(default_factory=list, exclude=True)
    # Figures that read either way ("31.256"), read as the documents that write them write decimals: the reader is
    # told, so the reading is seen and not trusted blindly (decision of 10 November 2026).
    read_as: list[str] = Field(default_factory=list)
    read_with: Literal[",", "."] | None = None   # the decimal separator they were read with


class CitationIssue(Answer):
    """A fact in a cited claim that the cited passage doesn't contain (suveryn-tracker#11).

    ``marker`` is the 0-based occurrence of the marker in ``answer``, counting only markers that refer
    to an existing citation, in text order; ``n`` is its number. ``found_in`` lists other passages that
    do contain ``item``; ``written_as`` is how a passage spells a name the answer spells differently.
    """

    marker: int = Field(ge=0)
    n: int = Field(ge=1)
    item: str
    found_in: list[int] = Field(default_factory=list)
    written_as: str | None = None


class SupportSpan(Answer):
    """What the source card marks for one citation marker (suveryn-tracker#25; ``marking.support_spans``).

    ``marker`` is the marker's 0-based occurrence among the answer's valid markers, as ``CitationIssue``
    counts them; ``n`` its number. ``ranges`` are the sentences of ``citations[n - 1].text`` the claim
    rests on, and ``facts`` what to mark strongly: the claim's facts and names, however the passage writes
    them. Both are [start, end) offsets in UTF-16 code units, as the browser counts a string.
    """

    marker: int = Field(ge=0)
    n: int = Field(ge=1)
    ranges: list[tuple[int, int]] = Field(default_factory=list)
    facts: list[tuple[int, int]] = Field(default_factory=list)
    # "words": the sentences share the claim's words and facts; "meaning": the embedding model found the sentence
    # closest in meaning (a paraphrase, another language), which the reader should check (suveryn-tracker#25, step 3).
    how: Literal["words", "meaning"] = "words"


class ChatResponse(Answer):
    """A complete answer. Returned as JSON, or as the final ``done`` event of a stream.

    ``model`` is the model file llama-server reports (one of the manifest's files), so a
    reviewer can always tell which model produced an answer.

    Citation contract: in a grounded answer, the marker ``[n]`` in ``answer`` refers to
    ``citations[n - 1]``. ``citations`` holds every passage the model was given, in that order;
    a passage the answer never cites is still listed, so clients show only the cited ones.
    """

    id: str
    model: str
    answer: str
    citations: list[Citation] = Field(default_factory=list)
    calculations: list[Calculation] = Field(default_factory=list)  # in the order they appear in ``answer``
    # Grounded answers: what the checks found that a reader should check, as warnings of the registry
    # (suveryn-tracker#157; ``support.answer_warnings``): a figure in no passage and no calculation's result
    # (``answer.figure_unverified``), a fact a cited passage doesn't contain (``answer.citation_mismatch``, by marker),
    # a passage that addresses an AI (``answer.source_instruction_like``), and a calculation that couldn't be made or
    # has a figure in no cited passage (``calc.*``, by calculation). Clients must show them, and mark the figure or the
    # marker in the answer.
    warnings: list[Message] = Field(default_factory=list)
    # The checks' findings as the harness works with them (asking again, a playbook's reading), never sent: the
    # ``warnings`` above are made from them. Figures in no passage and no calculation's result, as the answer writes
    # them; facts in a cited claim its passage doesn't contain; passages (1-based) whose text addresses an AI.
    unverified_figures: SkipJsonSchema[list[str]] = Field(default_factory=list, exclude=True)
    citation_issues: SkipJsonSchema[list[CitationIssue]] = Field(default_factory=list, exclude=True)
    # Grounded answers: per citation marker, what in its passage the claim rests on, for the source card
    # to mark. Computed with the same sentences as ``citation_issues``.
    support_spans: list[SupportSpan] = Field(default_factory=list)
    instruction_like_sources: SkipJsonSchema[list[int]] = Field(default_factory=list, exclude=True)
    finish_reason: str | None = None  # "stop"; "length" means the answer was cut off at max_tokens
    usage: Usage = Field(default_factory=Usage)
    # *Thorough*: what the model thought before answering, apart from ``answer`` (never in it), and
    # how long it took. Empty and None for a *Fast* answer.
    reasoning: str = ""
    thought_seconds: float | None = None
    # *Thorough* thought past its allowance without a word of answer, so the answer was asked again without
    # thinking (VM regression 03c8f74, finding 1: wide questions came back empty after three minutes).
    thinking_cut: bool = False
    # The question named one of the documents ("de Franstalige volmacht"): only that one was read, by this name.
    narrowed_to: str | None = None
    # Grounded answers: whether the passages were the documents' whole text (True) or a selection of the best-matching
    # passages because the documents are longer than one reading takes (False). None without documents.
    complete: bool | None = None
    # Grounded answers read in part (``complete`` False) with less room than one person alone gets, because others
    # were at work (suveryn-tracker#187): asked when it is quiet, the same question may read more.
    busy: bool = False
    # Grounded answers: the model was asked once more, because the first answer wrote figures in no passage that the
    # server didn't compute, or else cited a name to a passage that doesn't hold it while another passage it was given
    # does (suveryn-tracker#109); this is the second answer if it was better by the same check, else the first.
    asked_again: bool = False


class StreamDelta(Answer):
    """One streamed chunk of answer text (SSE event ``delta``)."""

    text: str


class StreamThinking(Answer):
    """One streamed chunk of the model's reasoning before the answer (SSE event ``thinking``), in
    *Thorough* only. Not part of the answer: it is never in a ``delta``."""

    text: str


class StreamStatus(Answer):
    """What the server is doing before the answer's first word (SSE event ``status``).

    Each step is a real stage of the pipeline, so the UI can say so truthfully:
    ``searching`` the documents, ``loading_model`` (a switched-to model is being loaded into the
    GPU), ``reading`` the passages (the model processes them; ``passages``, and ``complete`` when
    they are the documents' whole text), ``writing`` (a plain answer is being prepared), ``thinking``
    (*Thorough*: the model reasons before it answers; its reasoning follows as ``thinking`` events),
    ``waiting`` (the model is busy with others' questions; this one starts when there is room, suveryn-tracker#187).
    """

    step: Literal["searching", "loading_model", "reading", "writing", "thinking", "waiting"]
    passages: int | None = None
    complete: bool | None = None
    model: str | None = None


class StreamSources(Answer):
    """The passages a grounded answer is written from, sent before its first word (SSE event ``sources``):
    the same list as ``ChatResponse.citations``, so an answer the person stops still shows what its
    markers point to. Not sent for a plain answer."""

    citations: list[Citation]


class StreamError(Answer):
    """Sent as SSE event ``error`` when the answer can't be completed: the model backend failed,
    document search is unavailable, or an unexpected server error occurred (reported generically)."""

    # What failed, as every message is said (docs/design/messages.md): a code of the registry with its kind and
    # parameters, which the page words in the reader's language. An unplanned failure is ``system.internal`` with a
    # reference. ``detail`` is English, for developers.
    kind: Literal["refused", "unavailable", "internal", "warning"]
    code: str
    params: dict[str, str | int | float | None] = {}
    detail: str = ""
