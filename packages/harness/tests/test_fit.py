"""A request fits the most one request may hold (suveryn-tracker#187).

llama-server, run with ``--kv-unified-per-slot N``, holds at most N tokens per request: prompt and answer together.
The harness counts a request before it sends it, as the server will (``/apply-template``, then ``/tokenize``), and
leaves out the oldest turns, then reads less of the documents, when it doesn't fit; a request still too long is
``TooLong``. A model whose manifest sets
no limit is counted not at all. Fictional models and documents only (fixtures/models.json)."""

import json
from pathlib import Path

import httpx
import pytest
from suveryn_harness import (
    ChatMessage,
    ChatRequest,
    ChatService,
    Citation,
    LlamaServerClient,
    LLMSettings,
    OverSlot,
    SourceRef,
    TooLong,
    models,
)
from suveryn_harness.llm import FIT_MARGIN
from suveryn_harness.service import FIT_MIN_CHARS

FICTIONAL = Path(__file__).parent / "fixtures" / "models.json"
SLOT = 4096
pytestmark = pytest.mark.anyio


@pytest.fixture
def limited(monkeypatch, tmp_path):
    """The fictional models, the default one with a limit per request of ``SLOT`` tokens."""
    data = json.loads(FICTIONAL.read_text(encoding="utf-8"))
    data["models"][0]["llama_server_args"] += f" -np 4 --kv-unified-per-slot {SLOT}"
    path = tmp_path / "models.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setenv("SUVERYN_MODELS_MANIFEST", str(path))
    return path


def answered() -> str:
    events = [{"choices": [{"delta": {"content": "Een akte."}, "finish_reason": None}]},
              {"choices": [{"delta": {}, "finish_reason": "stop"}]}]
    return "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"


def server(per_char: float = 0.25, counts: bool = True, refuses: bool = False):
    """A fictional llama-server: a prompt is a token for every ``1 / per_char`` characters. What it was asked, by path."""
    asked: dict[str, list[dict]] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        asked.setdefault(request.url.path, []).append(body)
        if request.url.path == "/models":
            return httpx.Response(404)
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "Thinker-12B-Q4_K_M-00001-of-00002.gguf"}]})
        if request.url.path == "/v1/chat/completions/input_tokens":
            if not counts:
                return httpx.Response(404)
            return httpx.Response(200, json={"input_tokens": int(sum(len(m["content"]) for m in body["messages"]) * per_char)})
        if request.url.path == "/v1/chat/completions":
            if refuses:
                return httpx.Response(400, json={"error": {"code": 400, "type": "exceed_context_size_error",
                                                           "message": "request (9000 tokens) exceeds the available context size"}})
            return httpx.Response(200, content=answered().encode(), headers={"content-type": "text/event-stream"})
        return httpx.Response(404)

    llm = LlamaServerClient(LLMSettings(base_url="http://llm", default_model="thinker-12b"), transport=httpx.MockTransport(handler))
    return llm, asked


def retriever(chars: int):
    """Passages of a fictional deed: ``chars`` characters, or as many as a smaller budget allows. The budgets asked."""
    budgets: list[int | None] = []

    async def retrieve(question, ids, k, owner, case_id, max_chars=None):
        budgets.append(max_chars)
        n = min(chars, max_chars or chars)
        text = ("De koper betaalt de verkoper in termijnen. " * (n // 43 + 1))[:n]
        return [(Citation(text=text, source=SourceRef(document_id="d1", page=1)), "akte.pdf")], max_chars is None

    return retrieve, budgets


def ask(content: str = "Wat is de prijs?", documents=("d1",), **kw) -> ChatRequest:
    return ChatRequest(messages=[ChatMessage(role="user", content=content)], document_ids=list(documents), **kw)


def test_the_limit_per_request_is_read_from_the_manifest(limited):
    assert models.find("thinker-12b").slot_tokens == SLOT
    assert models.find("plain-8b").slot_tokens is None  # no limit set: nothing is counted


@pytest.mark.parametrize("args, slot", [("--kv-unified-per-slot 8192", 8192), ("--kv-unified-per-slot=8192", 8192),
                                        ("-c 65536 -np 4 -kvu", None), ("--kv-unified-per-slot", None),
                                        ("--kv-unified-per-slot zero", None), ("'unclosed", None)])
def test_only_kv_unified_per_slot_sets_the_limit(args, slot):
    assert models._slot_tokens(args) == slot


async def test_a_request_is_counted_by_the_server_as_it_will_be_sent(limited):
    llm, asked = server()
    req = ask(thinking=True, documents=())
    fit = await llm.fit(req)
    counted = asked["/v1/chat/completions/input_tokens"][0]
    # the request itself: its model and thinking switch, so the chat template is the request's own
    assert counted == llm._payload(req) and counted["chat_template_kwargs"] == {"enable_thinking": True}
    assert fit.slot == SLOT and fit.prompt == int(len("Wat is de prijs?") * 0.25)
    assert fit.answer > 1024 + FIT_MARGIN  # the answer's own length, its thinking on top, and the margin


async def test_without_a_limit_or_a_count_nothing_is_asked_and_the_request_goes_as_it_would(limited):
    llm, asked = server()
    assert await llm.fit(ask(model="plain-8b")) is None and not asked  # no limit for this model: no call
    llm, asked = server(counts=False)
    assert await llm.fit(ask()) is None  # a server that can't count: sent as it is


async def test_a_question_that_fits_reads_as_before(limited):
    llm, _ = server()
    retrieve, budgets = retriever(4_000)
    prepared, citations, complete, _ = await ChatService(llm, retrieve)._retrieve(ask(), "alice")
    assert budgets == [None] and complete and len(citations[0].text) == 4_000


async def test_passages_that_make_it_too_long_are_read_again_within_a_smaller_budget(limited):
    llm, asked = server()
    retrieve, budgets = retriever(48_000)  # about 12,000 tokens: three times the slot
    prepared, citations, complete, _ = await ChatService(llm, retrieve)._retrieve(ask(), "alice")
    assert budgets[0] is None and len(budgets) >= 2 and all(a > b for a, b in zip(budgets[1:], budgets[2:]))
    assert not complete  # read in part now, as the answer says
    fit = await llm.fit(prepared)
    assert fit.over <= 0 and len(budgets) <= 4


async def test_a_question_too_long_even_with_few_passages_is_too_long(limited):
    llm, _ = server(per_char=2.0)  # a prompt of two tokens a character: nothing fits
    retrieve, budgets = retriever(48_000)
    with pytest.raises(TooLong):
        await ChatService(llm, retrieve)._retrieve(ask(), "alice")
    assert all(b is None or b >= FIT_MIN_CHARS for b in budgets)


async def test_a_conversation_without_documents_that_is_too_long_is_too_long(limited):
    llm, asked = server()
    with pytest.raises(TooLong):
        await ChatService(llm)._retrieve(ask("Wat is een akte? " * 2_000, documents=()), "alice")
    assert "/v1/chat/completions" not in asked  # never sent


async def test_a_request_the_server_refuses_as_too_long_is_no_model_down(limited):
    """The harness counted it as fitting and the server didn't: a counting gone wrong, answered as an unplanned failure
    (not ``BackendError``, which says the model can't be reached)."""
    llm, _ = server(refuses=True)
    with pytest.raises(OverSlot):
        await llm.complete(ask(documents=()))


def conversation(turns: int, chars: int = 4_000) -> list[ChatMessage]:
    out = []
    for i in range(turns):
        out += [ChatMessage(role="user", content=f"Vraag {i}. " + "x" * chars),
                ChatMessage(role="assistant", content=f"Antwoord {i}. " + "y" * chars)]
    return out + [ChatMessage(role="user", content="Wat is de prijs?")]


async def test_the_oldest_turns_go_before_any_passage(limited):
    """The founder's choice (22 December 2026): when it doesn't fit, a question and its answer at a time, oldest first;
    the documents are read in full as long as that is enough."""
    llm, _ = server()
    retrieve, budgets = retriever(4_000)
    req = ChatRequest(messages=conversation(3), document_ids=["d1"])  # ~6,000 tokens of history, the slot 4,096
    prepared, citations, complete, _ = await ChatService(llm, retrieve)._retrieve(req, "alice")
    assert all(b is None for b in budgets) and complete  # the passages untouched
    said = [m.content[:9] for m in prepared.messages if m.role != "system"]
    assert "Vraag 0. " not in said and prepared.messages[-1].content.endswith("Wat is de prijs?")
    assert (await llm.fit(prepared)).over <= 0


async def test_a_conversation_without_documents_loses_its_oldest_turns_before_it_is_too_long(limited):
    llm, _ = server()
    prepared, *_ = await ChatService(llm)._retrieve(ChatRequest(messages=conversation(4)), "alice")
    assert prepared.messages[-1].content == "Wat is de prijs?" and len(prepared.messages) < 9
    assert (await llm.fit(prepared)).over <= 0


async def test_a_search_that_gives_no_fewer_passages_ends_as_too_long_at_once(limited):
    """Passages already at the fewest a search gives: a smaller budget can't help, so no search is repeated in vain."""
    llm, _ = server(per_char=0.5)

    async def stubborn(question, ids, k, owner, case_id, max_chars=None):
        stubborn.calls += 1
        return [(Citation(text="x" * 9_000, source=SourceRef(document_id="d1", page=1)), "akte.pdf")], False
    stubborn.calls = 0
    with pytest.raises(TooLong):
        await ChatService(llm, stubborn)._retrieve(ask(), "alice")
    assert stubborn.calls <= 3


async def test_an_answer_asked_again_that_the_server_refuses_as_too_long_keeps_the_first(limited):
    """The words added to ask again are counted first: should the server still refuse the second request, the first
    answer stands, with its warning, as when the model can't be reached."""
    from suveryn_harness import ChatResponse
    from suveryn_harness.calc import Calculator

    llm, _ = server(refuses=True)
    chat = ChatService(llm, retriever(4_000)[0])
    first = ChatResponse(id="c1", model="thinker-12b", answer="De prijs is EUR 2.", unverified_figures=["2"])
    req = ask()
    again = await chat._asked_again(req, first, Calculator(""), [], req, "alice")
    assert again.answer == first.answer and again.asked_again and again.unverified_figures == ["2"]


async def test_an_answer_whose_second_question_doesnt_fit_its_room_isnt_asked_again(limited):
    from suveryn_harness import ChatResponse
    from suveryn_harness.calc import Calculator
    from suveryn_harness.pool import Share

    llm, _ = server(refuses=True)
    first = ChatResponse(id="c1", model="thinker-12b", answer="De prijs is EUR 2.", unverified_figures=["2"])
    chat, req = ChatService(llm, retriever(4_000)[0]), ask()
    share = Share(pool=chat.pool, model="thinker-12b", tokens=10, limit=10)
    again = await chat._asked_again(req, first, Calculator(""), [], req, "alice", share)
    assert again == first and not again.asked_again


async def test_a_model_to_load_is_said_before_the_count_loads_it(limited, monkeypatch):
    """Counting for a model that isn't loaded loads it (router mode): "loading the model" shows while it loads, and
    not "searching", for a question with documents too."""
    from suveryn_harness import Status

    llm, asked = server()
    calls = []
    real = llm._http.post

    async def post(url, **kw):
        if url.endswith("/input_tokens"):
            calls.append(("count", steps[-1] if steps else None))
        return await real(url, **kw)
    monkeypatch.setattr(llm._http, "post", post)
    retrieve, budgets = retriever(4_000)
    chat = ChatService(llm, retrieve)

    async def not_loaded(req):
        return "thinker-12b"
    monkeypatch.setattr(chat, "_model_to_load", not_loaded)
    steps: list[str] = []
    async for event in chat.answer_stream(ask(), "alice"):
        if isinstance(event, Status):
            steps.append(event.step)
    assert calls[0] == ("count", "loading_model")  # the first count, which loads it, while the screen says so
    assert steps[:3] == ["loading_model", "searching", "reading"]


async def test_turns_left_out_need_no_new_search(limited):
    llm, _ = server()
    retrieve, budgets = retriever(4_000)
    await ChatService(llm, retrieve)._retrieve(ChatRequest(messages=conversation(5, chars=1_000), document_ids=["d1"]), "alice")
    assert budgets == [None]  # one search, however many turns went
