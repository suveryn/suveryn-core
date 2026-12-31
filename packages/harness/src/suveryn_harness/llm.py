"""Async client for an OpenAI-compatible llama.cpp server (llama-server).

The model server is a separate runtime (installed by suveryn-appliance); this client only
talks HTTP to it. Nothing here is specific to one model: what a model is and can do is read from the manifest
(``models``), and the served model from the server.

Control tokens (suveryn-tracker#21, #412): every message is sent ``guard.neutralise``d, so text from a
document, a question or an earlier answer can never become a control token of the model ("<|im_start|>system",
"[INST]", "<tool_response>"). sūveryn's own instructions contain no such sequences, so neutralising them changes
nothing. Every message is built by the server: the browser sends a question, never a system message.

Tools: only the fixed list a decision names (``tools.TOOLS``), and only when the caller offers it (``Tools``); a tool
call in the reply to any other request is never read. ``tests/test_tools.py`` holds both.

Data handling: prompts and answers pass through this client but are never logged or stored
here. Error messages may include up to 200 characters of the backend's error body (llama-server
error texts, e.g. "context size exceeded"), which the gateway passes on to the caller.
"""

import json
import logging
import uuid
from collections.abc import AsyncGenerator
from contextlib import aclosing
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Literal

import anyio
import httpx

from . import models
from .config import LLMSettings
from .guard import neutralise
from .schemas import ChatRequest, ChatResponse, ModelInfo, Usage
from .thinking import THINKING_SLACK, THINKING_TOKENS, ThinkSplitter
from .tools import CALCULATE, TOOLS, ToolCall
from .usage import Kind, UsageRecord, UsageRecorder
from suveryn_limits import limits

log = logging.getLogger("suveryn.harness")

# Tokens kept free beyond a request's counted prompt and answer (``fit``): a question asked once more is told what was
# wrong with its first answer (``service._asked_again``), a few hundred characters the count didn't see.
FIT_MARGIN = limits.fit.margin_tokens


class BackendError(RuntimeError):
    """The model backend is unreachable or returned an error."""


class UnreadableAnswer(RuntimeError):
    """The model backend answered, and what it sent back can't be read. Not ``BackendError``: the model isn't
    down, and nobody planned for it, so the gateway answers it as an unplanned failure with a reference
    (suveryn-tracker#164)."""


class EmptyAnswer(RuntimeError):
    """The model finished its answer and wrote no word of it. Not ``BackendError``: the model isn't down. Not
    ``UnreadableAnswer``: nothing went wrong that a log would explain. The gateway says it as its own message,
    ``answer.empty``: asking again can help (suveryn-tracker#234)."""


class TooLong(RuntimeError):
    """A request that doesn't fit the most one request may hold (the model's ``slot_tokens``), even with its documents
    read in part: the conversation is too long to ask in. The gateway says ``conversation.too_long``
    (suveryn-tracker#187)."""


class OverSlot(RuntimeError):
    """llama-server refused a request as longer than its slot (HTTP 400, ``exceed_context_size_error``). The harness
    counts a request before it is sent (``fit``), so this is a counting that went wrong (or an answer asked again,
    whose added words weren't counted: ``ChatService`` keeps the first answer then), not the model being down: not
    ``BackendError``, and the gateway answers it as an unplanned failure with a reference."""


@dataclass
class Fit:
    """A request against the most one request may hold: its prompt as the model gets it, and what is kept for the
    answer, in tokens (``LlamaServerClient.fit``)."""

    slot: int
    prompt: int
    answer: int

    @property
    def over(self) -> int:
        """Tokens too many; 0 or less when it fits."""
        return self.prompt + self.answer - self.slot


# The model server's states, as a health probe finds them. Listed once, here: the gateway's description of
# ``/health`` is made from this list.
BackendState = Literal["ok", "loading", "error", "unreachable"]


@dataclass
class BackendHealth:
    """Result of a health probe."""

    reachable: bool
    status: BackendState
    model: str | None = None
    detail: str | None = None  # exception class or HTTP status, never request content


@dataclass
class StreamChunk:
    """One parsed server-sent event from llama-server: a piece of text, the finish reason, or usage."""

    text: str = ""
    reasoning: str = ""   # *Thorough*: the model's thinking before the answer, never in ``text``
    finish_reason: str | None = None
    usage: Usage | None = None
    tool_calls: list[ToolCall] = field(default_factory=list)  # whole, with the finish; only when tools were offered


@dataclass
class Tools:
    """The listed tools (``tools.TOOLS``) offered with a request: the turns so far in which the model called them and
    was answered (``tools.turns_of``). ``must``: the model has to begin with a calculation."""

    turns: list[dict] = field(default_factory=list)
    must: bool = False

    @property
    def first(self) -> bool:
        """Whether this turn is the calculation it has to begin with: its text is then the call's arguments."""
        return self.must and not self.turns


def _inert(turn: dict) -> dict:
    """A tool's turn as it goes to the model: no text in it can act as a control token, as in every message."""
    out = {**turn, "content": neutralise(turn["content"])}
    if "reasoning_content" in out:
        out["reasoning_content"] = neutralise(out["reasoning_content"])
    if "tool_calls" in out:
        # inside the JSON: the server decodes it before the template writes it, so an escaped token would come out whole
        out["tool_calls"] = [{**c, "function": {**c["function"], "arguments": json.dumps(
            {k: neutralise(v) for k, v in json.loads(c["function"]["arguments"]).items()}, ensure_ascii=False)}} for c in out["tool_calls"]]
    return out


def _add_calls(calls: dict[int, ToolCall], pieces: list[dict]) -> None:
    """Streamed pieces of tool calls, added to what came before: the id and the name once, the arguments in parts."""
    for p in pieces:
        call = calls.setdefault(int(p.get("index") or 0), ToolCall())
        function = p.get("function") or {}
        call.id = p.get("id") or call.id
        call.name = function.get("name") or call.name
        call.arguments += function.get("arguments") or ""


def can_think(model_id: str) -> bool:
    """Whether the model can think before answering (*Thorough*), as the manifest says (``models``). The appliance's
    presets switch thinking off for speed; a request turns it on for itself (``thinking.py``)."""
    m = models.find(model_id)
    return bool(m and m.thinks)


class LlamaServerClient:
    """Talks to one llama-server instance.

    ``transport`` exists for tests: they inject an ``httpx.MockTransport`` instead of a real
    server. One instance is shared by the whole gateway (it holds a connection pool).

    ``on_usage`` receives the token counts of every call made for a user (``complete`` and
    ``stream`` with ``user=``); see ``usage.py``.
    """

    def __init__(self, settings: LLMSettings, transport: httpx.AsyncBaseTransport | None = None,
                 on_usage: UsageRecorder | None = None):
        self.settings = settings
        self.on_usage = on_usage
        self._http = httpx.AsyncClient(
            base_url=settings.base_url,
            timeout=httpx.Timeout(settings.timeout_s, connect=5.0),
            transport=transport,
        )
        self._model: str | None = None
        self._router: bool | None = None  # llama-server in router mode (several models, one at a time)

    async def aclose(self) -> None:
        """Close the connection pool (called when the gateway shuts down)."""
        await self._http.aclose()

    async def health(self) -> BackendHealth:
        """Probe ``/health``. Never raises: an unreachable server is a status, not an error.

        llama-server answers 503 while it is still loading the model, which can take tens of
        seconds after a start; that is reported as "loading" rather than as a failure.
        """
        try:
            r = await self._http.get("/health", timeout=limits.model.status_seconds)
        except httpx.HTTPError as e:
            return BackendHealth(reachable=False, status="unreachable", detail=type(e).__name__)
        if r.status_code == 503:
            return BackendHealth(reachable=True, status="loading")
        if r.status_code != 200:
            return BackendHealth(reachable=True, status="error", detail=f"HTTP {r.status_code}")
        return BackendHealth(reachable=True, status="ok", model=await self.model_name())

    async def list_models(self) -> list[ModelInfo]:
        """The installed models and whether each is loaded.

        llama-server in router mode lists its presets at ``/models`` with a status, and loads a
        model on the first request for it (one at a time, ``--models-max 1``). A single-model
        llama-server has no ``/models``; it serves exactly one model, always loaded.
        Raises ``BackendError`` if the server can't be asked, ``UnreadableAnswer`` if what it lists can't be read.
        """
        try:
            r = await self._http.get("/models", timeout=limits.model.status_seconds)
            if r.status_code == 200:
                self._router = True
                default = self.settings.default_model
                return [_info(m["id"], (m.get("status") or {}).get("value") == "loaded", m["id"] == default)
                        for m in r.json()["data"]]
            self._router = False
            return [_info(await self.model_name(), True, True)]
        except httpx.HTTPError as e:
            raise BackendError(f"model backend unreachable: {type(e).__name__}") from e
        except (KeyError, TypeError, ValueError) as e:  # it answered, and not with a list of models (#164)
            raise UnreadableAnswer(f"model backend returned an unexpected list of models: {type(e).__name__}") from e

    async def cache_ram(self) -> int | None:
        """The loaded model's prompt cache in MiB, as llama-server runs it: 0 when it is off (suveryn-tracker#397).

        In router mode ``/models`` gives each model's command line in ``status.args``, its ``-cram`` written as
        ``--cache-ram <MiB>`` (llama.cpp b13171, ``common_preset::to_args``). ``None`` when it doesn't say: no model
        loaded (or asleep), a single-model server (its ``/models`` lists no status), no ``--cache-ram``, or -1 (no
        limit, not a size). With several models loaded, the first one's. Never raises: Status shows nothing then,
        and its check doesn't fail because of it.
        """
        try:
            r = await self._http.get("/models", timeout=limits.model.status_seconds)
            if r.status_code != 200:
                return None
            for m in r.json()["data"]:
                status = m.get("status") or {}
                if status.get("value") == "loaded":
                    args = status.get("args") or []
                    mib = int(args[args.index("--cache-ram") + 1])
                    return mib if mib >= 0 else None
        except (httpx.HTTPError, AttributeError, IndexError, KeyError, TypeError, ValueError):
            return None
        return None

    async def model_name(self, requested: str | None = None) -> str:
        """Name of the model that answers: the requested one, else the served or default one.

        Router mode: the requested model, or ``settings.default_model``. Single-model mode: the
        model file llama-server reports (its file name, cached), falling back
        to ``settings.default_model``, so a response always names a model.
        """
        if requested:
            return requested
        if self._router is None:
            try:  # router mode answers /models; a single-model server doesn't
                self._router = (await self._http.get("/models", timeout=limits.model.status_seconds)).status_code == 200
            except httpx.HTTPError:
                return self.settings.default_model  # ask again next time
        if self._router:
            return self.settings.default_model
        if self._model is None:
            try:
                r = await self._http.get("/v1/models", timeout=limits.model.status_seconds)
                r.raise_for_status()
                # llama-server reports the model file path; expose only the file name.
                self._model = PurePosixPath(r.json()["data"][0]["id"]).name
            except (httpx.HTTPError, KeyError, IndexError, ValueError):
                return self.settings.default_model
        return self._model

    def thinks(self, req: ChatRequest) -> bool:
        """Whether this request's answer is thought first: asked for, and the model can."""
        return req.thinking and can_think(req.model or self.settings.default_model)

    def _payload(self, req: ChatRequest, tools: Tools | None = None) -> dict:
        thinking = self.thinks(req)
        payload = {
            "messages": [*({**m.model_dump(), "content": neutralise(m.content)} for m in req.messages),
                         *(map(_inert, tools.turns) if tools else [])],
            # the reasoning comes on top of the answer's own length (thinking.THINKING_TOKENS)
            "max_tokens": req.max_tokens + (THINKING_TOKENS + THINKING_SLACK if thinking else 0),
            "temperature": req.temperature,
            "stream": True,  # always: a call stopped or broken off still has its counts (``stream``)
            # Router mode needs a model per request; a single-model server ignores the field.
            "model": req.model or self.settings.default_model,
            # Reuse the cached prompt prefix across turns: a follow-up question on the same
            # document was ~6x faster in the benchmark (document text first, question last).
            # The cache lives in llama-server's GPU and RAM memory and contains personal data;
            # its retention/encryption is an open item (docs/architecture.md §6).
            "cache_prompt": True,
        }
        if (spec := models.find(req.model or self.settings.default_model)) and spec.thinking_switch:
            # Per request, over the preset's own setting: *Thorough* thinks, *Fast* doesn't (the switch is the manifest's)
            payload["chat_template_kwargs"] = {spec.thinking_switch: thinking}
        if thinking:
            # llama-server ends the reasoning at this budget and the model answers from it (suveryn-tracker#320);
            # a server that doesn't know the field ignores it, and ``service`` stops the reasoning itself.
            payload["reasoning_budget_tokens"] = THINKING_TOKENS
        if req.json_schema is not None:
            # Grammar-constrained decoding (llama-server: ``response_format`` as OpenAI spells it, the schema
            # compiled to a grammar per request): the answer has the schema's shape by construction. A
            # playbook's read step uses it; a chat answer never does.
            payload["response_format"] = {"type": "json_schema", "json_schema": {"name": "answer", "strict": True, "schema": req.json_schema}}
        if tools:
            # The fixed list (``tools.TOOLS``), in the OpenAI form; llama-server writes it with the model's own template
            # and reads the calls back.
            payload["tools"] = TOOLS
            payload["tool_choice"] = "auto"
            if tools.first:
                # ``tool_choice: "required"`` still lets the model write its answer before the call, in its head again
                # (llama.cpp b13171 with Qwen4, 31 December 2026), so the turn is held to the shape of the call's
                # arguments, as a playbook's read is to its schema: it can write a calculation and nothing else.
                payload["tool_choice"] = "none"
                payload["response_format"] = {"type": "json_schema", "json_schema": {
                    "name": "calculate", "strict": True, "schema": CALCULATE["function"]["parameters"]}}
        payload["stream_options"] = {"include_usage": True}
        # llama-server: token counts on every chunk, so an answer stopped halfway still counts
        # what it used (``stream``); other servers ignore the field.
        payload["timings_per_token"] = True
        return payload

    def counts(self, req: ChatRequest) -> bool:
        """Whether ``fit`` counts this request: its model's manifest sets the most one request may hold."""
        spec = models.find(req.model or self.settings.default_model)
        return spec is not None and spec.slot_tokens is not None

    async def fit(self, req: ChatRequest, limit: int | None = None, tools: Tools | None = None) -> Fit | None:
        """How the request stands against the most one request may hold (suveryn-tracker#187), counted by llama-server
        itself: the request as it will be sent, to its token-count route (``POST /v1/chat/completions/input_tokens``,
        llama.cpp's counterpart of Anthropic's ``/v1/messages/count_tokens``), with the model's own tokenizer and chat
        template, the same count ``usage`` records afterwards. What is kept for the answer: its ``max_tokens``, thinking
        included, and ``FIT_MARGIN``. Counted against ``limit`` when given (the request's share of the pool,
        ``pool.TokenPool``), else against the most one request may hold.

        None when the manifest sets no limit for the model (nothing is asked then), or when the server can't count it
        (an older server, or one that's down): the request goes as it would have, and llama-server is still the last
        check (``OverSlot``). In router mode, counting for a model that isn't loaded loads it, as the request itself
        would (``ChatService`` says so before it counts).
        """
        if not self.counts(req):
            return None
        payload = self._payload(req, tools)
        try:
            r = await self._http.post("/v1/chat/completions/input_tokens", json=payload)
            r.raise_for_status()
            tokens = int(r.json()["input_tokens"])
        except (httpx.HTTPError, KeyError, TypeError, ValueError) as e:
            log.warning("request not counted before it was sent (%s): sent as it is", type(e).__name__)
            return None
        spec = models.find(req.model or self.settings.default_model)
        return Fit(slot=limit or spec.slot_tokens, prompt=tokens, answer=payload["max_tokens"] + FIT_MARGIN)

    async def _record(self, user: str | None, kind: Kind, model: str | None, usage: Usage | None) -> None:
        """Hand one call's token counts to ``on_usage``. Never raises: usage is informational."""
        if self.on_usage is None or user is None or usage is None:
            return
        try:
            name = await self.model_name(model)
            await self.on_usage(UsageRecord(user=user, kind=kind, model=name,
                                            prompt_tokens=usage.prompt_tokens, completion_tokens=usage.completion_tokens))
        except Exception as e:  # noqa: BLE001 - recording must never break an answer
            log.error("token usage not recorded: %s", type(e).__name__)

    async def complete(self, req: ChatRequest, *, user: str | None = None, kind: Kind = "chat") -> ChatResponse:
        """Ask for a whole answer. Raises ``BackendError`` if the server fails, ``UnreadableAnswer``
        if what it sent back can't be read.

        With ``user`` (the Keycloak user id), the call's token counts go to ``on_usage`` as ``kind``.
        The answer is received as a stream (``stream``) and put together here, so a call that is cancelled,
        times out or breaks off after the model began to answer still records what it used (suveryn-tracker#270);
        llama-server sends no counts before its first piece.
        """
        return await self.gathered(self.stream(req, user=user, kind=kind), req)

    async def gathered(self, pieces: AsyncGenerator[StreamChunk], req: ChatRequest) -> ChatResponse:
        """The whole answer to ``req`` from its pieces."""
        answer, reasoning, finish_reason, usage = [], [], None, Usage()
        async with aclosing(pieces) as chunks:
            async for chunk in chunks:
                answer.append(chunk.text)
                reasoning.append(chunk.reasoning)
                finish_reason = chunk.finish_reason or finish_reason
                usage = chunk.usage or usage
        return ChatResponse(
            id=f"chat-{uuid.uuid4().hex}",
            model=await self.model_name(req.model),
            answer="".join(answer),
            reasoning="".join(reasoning).strip(),
            finish_reason=finish_reason,
            usage=usage,
        )

    async def stream(self, req: ChatRequest, *, user: str | None = None,
                     kind: Kind = "chat", tools: Tools | None = None) -> AsyncGenerator[StreamChunk]:
        """Yield the answer as it is generated.

        Text chunks come first; the finish reason and token usage arrive in the last events.
        Raises ``BackendError`` on connection failures, a non-200 response, or an answer that ends before the
        model said it had finished (no finish reason and no ``[DONE]``: the model's process gone behind a server
        that still closes the stream properly, suveryn-tracker#92), and ``UnreadableAnswer`` when
        what came back can't be read, possibly after some text has already been yielded; the caller must
        handle a partial answer. With
        ``user``, the token counts go to ``on_usage`` when llama-server reports them at the end.

        ``tools``: the listed tools are offered, and what the model calls comes with the finish (``tool_calls``).
        Without it nothing is offered and a call in the reply is never read.

        Stopping: closing this generator (or cancelling the task reading it, as the gateway does
        when the person stops the answer or goes away) closes the connection to llama-server, which
        then stops generating. What was used until then is still recorded: llama-server's running
        counts (``timings_per_token``), or else the chunks received, without the prompt.
        """
        recorded = finished = False
        prompt_n = predicted_n = chunks = 0
        split = ThinkSplitter()
        calls: dict[int, ToolCall] = {}
        try:
            async with self._http.stream("POST", "/v1/chat/completions", json=self._payload(req, tools)) as r:
                if r.status_code != 200:
                    body = (await r.aread()).decode(errors="replace")
                    if r.status_code == 400 and "exceed_context_size_error" in body:
                        raise OverSlot("model backend refused the request as longer than its slot")
                    raise BackendError(f"model backend returned HTTP {r.status_code}: {body[:limits.model.error_chars]}")
                if not r.headers.get("content-type", "").startswith("text/event-stream"):
                    # a server that answered in one go, or not with an answer at all: nothing to read as a stream
                    raise UnreadableAnswer(f"model backend did not stream its answer: {r.headers.get('content-type', '')[:limits.model.content_type_chars]}")
                async for line in r.aiter_lines():
                    if not line.startswith("data: "):
                        continue
                    data = line[6:].strip()
                    if data == "[DONE]":
                        finished = True
                        break
                    try:
                        d = json.loads(data)
                        if isinstance(e := d.get("error"), dict):
                            # llama-server failing after it began to answer: an event, the HTTP status already sent
                            raise BackendError(f"model backend failed while answering: {e.get('type')} {e.get('code')}"[:limits.model.error_chars])
                        if isinstance(t := d.get("timings"), dict):
                            prompt_n = int(t.get("prompt_n") or prompt_n)
                            predicted_n = int(t.get("predicted_n") or predicted_n)
                        chunk = StreamChunk()
                        if d.get("choices"):
                            c = d["choices"][0]
                            delta = c.get("delta") or {}
                            reasoning, chunk.text = split.feed(delta.get("content") or "")
                            chunk.reasoning = (delta.get("reasoning_content") or "") + reasoning
                            chunk.finish_reason = c.get("finish_reason")
                            if tools:
                                _add_calls(calls, delta.get("tool_calls") or [])
                            chunks += bool(chunk.text or chunk.reasoning)
                        if chunk.finish_reason:
                            reasoning, rest = split.flush()
                            chunk.reasoning, chunk.text = chunk.reasoning + reasoning, chunk.text + rest
                            chunk.tool_calls = [calls[i] for i in sorted(calls)]
                        if d.get("usage"):
                            u = d["usage"]
                            chunk.usage = Usage(prompt_tokens=u.get("prompt_tokens", 0),
                                                completion_tokens=u.get("completion_tokens", 0))
                    except (ValueError, KeyError, IndexError, TypeError, AttributeError) as e:
                        raise UnreadableAnswer(f"model backend returned an unexpected answer: {type(e).__name__}") from e
                    finished = finished or bool(chunk.finish_reason)
                    if chunk.usage:
                        recorded = True
                        await self._record(user, kind, req.model, chunk.usage)
                    if chunk.text or chunk.reasoning or chunk.finish_reason or chunk.usage:
                        yield chunk
                if not finished:
                    # Half an answer is not an answer: said as the model being down, never handed on as complete.
                    raise BackendError("model backend ended its answer before finishing it")
                reasoning, rest = split.flush()  # ``[DONE]`` without a finish reason before it
                if reasoning or rest:
                    yield StreamChunk(text=rest, reasoning=reasoning)
        except httpx.HTTPError as e:
            raise BackendError(f"model backend unreachable: {type(e).__name__}") from e
        finally:
            if not recorded and (prompt_n or predicted_n or chunks):
                # Stopped or broken off before llama-server's final counts: record what was used.
                # Shielded: when the gateway cancels the stream, this still runs to the end.
                with anyio.CancelScope(shield=True):
                    await self._record(user, kind, req.model, Usage(prompt_tokens=prompt_n,
                                                                   completion_tokens=predicted_n or chunks))


def _info(model_id: str, loaded: bool, default: bool) -> ModelInfo:
    """A model as ``GET /v1/models`` lists it, with what the manifest says of it (``models``); one the manifest doesn't
    know is listed by its id and can't think."""
    m = models.find(model_id)
    return ModelInfo(id=model_id, loaded=loaded, default=default, thinks=bool(m and m.thinks),
                     name=m.name if m else model_id, files=list(m.files) if m else [])
