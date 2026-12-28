"""The model server's shared cache, shared out by the load (suveryn-tracker#187): one person alone gets the most one
request may hold (N), the next ones less, room is kept for a question beside a long read, what doesn't fit waits, and a
share is held until the model server's stream has ended. Fictional models and documents only."""

import asyncio
import json
from pathlib import Path

import httpx
import pytest
from suveryn_harness import ChatMessage, ChatRequest, ChatService, Citation, Done, LlamaServerClient, LLMSettings, SourceRef, Status, models
from suveryn_harness.pool import KEEP, TokenPool

FICTIONAL = Path(__file__).parent / "fixtures" / "models.json"
POOL, N = 131_072, 65_536
PATIENCE = 60  # seconds: these tests are about order, not speed; a slow machine takes seconds over a very long question
pytestmark = pytest.mark.anyio


@pytest.fixture
def shared(monkeypatch, tmp_path):
    data = json.loads(FICTIONAL.read_text(encoding="utf-8"))
    data["models"][0]["llama_server_args"] += f" -c {POOL} -np 4 -kvu --kv-unified-per-slot {N}"
    (tmp_path / "models.json").write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setenv("SUVERYN_MODELS_MANIFEST", str(tmp_path / "models.json"))
    return models.find("thinker-12b")


def test_the_pool_its_slots_and_n_come_from_the_manifest(shared):
    assert (shared.pool_tokens, shared.slots, shared.slot_tokens) == (POOL, 4, N)
    assert TokenPool.shared(shared) and not TokenPool.shared(models.find("plain-8b"))


def test_one_alone_gets_n_the_next_ones_less_and_room_is_kept_for_a_question(shared):
    pool = TokenPool()
    first = pool.offer(shared)
    assert first.tokens == N and not first.busy
    second = pool.offer(shared)
    assert second.tokens == POOL - N - 2 * KEEP and second.busy  # two slots still free beside it keep their room
    third, fourth = pool.offer(shared), pool.offer(shared)
    assert third.tokens == fourth.tokens == KEEP
    assert pool.offer(shared) is None  # every slot taken: the fifth waits
    assert pool.in_use(shared.id) <= POOL


def test_what_a_request_doesnt_use_and_what_ends_is_given_back(shared):
    pool = TokenPool()
    first = pool.offer(shared)
    first.shrink(5_000)  # counted: it uses 5,000
    second = pool.offer(shared)
    assert second.tokens == N  # room enough again for N
    changed = pool.changed()
    second.release()
    assert changed.is_set() and pool.in_use(shared.id) == 5_000
    second.release()  # twice is once
    assert pool.in_use(shared.id) == 5_000


def test_the_full_room_is_given_only_when_it_is_free(shared):
    pool = TokenPool()
    pool.offer(shared)
    second = pool.offer(shared)  # N and a smaller share held: less than N free
    assert pool.full(shared) is None
    second.release()
    assert pool.full(shared).tokens == N


def stream_of(text: str, reasoning: str = "") -> str:
    events = [{"choices": [{"delta": {"content": text}, "finish_reason": None}]}, {"choices": [{"delta": {}, "finish_reason": "stop"}]}]
    if reasoning:
        events.insert(0, {"choices": [{"delta": {"reasoning_content": reasoning}, "finish_reason": None}]})
    return "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"


def server(per_char: float = 0.25, reasoning: str = ""):
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        if request.url.path == "/models":
            return httpx.Response(404)
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "Thinker-12B-Q4_K_M-00001-of-00002.gguf"}]})
        if request.url.path == "/v1/chat/completions/input_tokens":
            return httpx.Response(200, json={"input_tokens": int(sum(len(m["content"]) for m in body["messages"]) * per_char)})
        if request.url.path == "/v1/chat/completions":
            return httpx.Response(200, content=stream_of("De prijs staat in [1].", reasoning).encode(), headers={"content-type": "text/event-stream"})
        return httpx.Response(404)
    return LlamaServerClient(LLMSettings(base_url="http://llm", default_model="thinker-12b"), transport=httpx.MockTransport(handler))


def deed(chars: int):
    async def retrieve(question, ids, k, owner, case_id, max_chars=None):
        n = min(chars, max_chars or chars)
        text = ("De koper betaalt de verkoper in termijnen. " * (n // 43 + 1))[:n]
        return [(Citation(text=text, source=SourceRef(document_id="d1", page=1)), "akte.pdf")], n == chars  # whole when it fits
    return retrieve


def ask() -> ChatRequest:
    return ChatRequest(messages=[ChatMessage(role="user", content="Wat staat er in de akte?")], document_ids=["d1"])


async def answered(chat: ChatService) -> tuple[list[str], Done | None]:
    steps, done = [], None
    async for event in chat.answer_stream(ask(), "alice"):
        if isinstance(event, Status):
            steps.append(event.step)
        elif isinstance(event, Done):
            done = event
    return steps, done


async def test_alone_a_deed_is_read_whole(shared):
    chat = ChatService(server(), deed(40_000))  # about 10,000 tokens: within N
    steps, done = await answered(chat)
    assert done.response.complete and not done.response.busy and "waiting" not in steps
    assert chat.pool.in_use(shared.id) == 0  # given back when the answer ended


async def test_with_others_at_work_it_reads_less_and_says_why(shared):
    chat = ChatService(server(), deed(120_000))  # about 30,000 tokens: more than a share beside two long reads
    others = [chat.pool.offer(shared) for _ in range(2)]  # two long reads at work: KEEP left for this one
    steps, done = await answered(chat)
    assert not done.response.complete and done.response.busy
    for o in others:
        o.release()


@pytest.mark.parametrize("others_at_work", [0, 2])
async def test_a_whole_answer_with_reasoning_still_says_whether_others_were_at_work(shared, others_at_work):
    """suveryn-tracker#420: the time spent thinking was kept under the name of the request's share of the pool, so
    asking that share whether others were at work failed."""
    chat = ChatService(server(reasoning="Clause 2 states the price."), deed(120_000))
    others = [chat.pool.offer(shared) for _ in range(others_at_work)]
    response = await chat.answer(ask(), "alice")
    assert response.reasoning and response.thought_seconds is not None
    assert response.busy is bool(others_at_work) and response.complete is not bool(others_at_work)
    for o in others:
        o.release()
    assert chat.pool.in_use(shared.id) == 0  # the share is still given back


async def test_with_every_slot_taken_it_waits_and_says_so(shared):
    chat = ChatService(server(), deed(4_000))
    others = [chat.pool.offer(shared) for _ in range(4)]
    task = asyncio.create_task(answered(chat))
    await asyncio.sleep(0.05)
    assert not task.done()
    others[0].release()  # one ends
    steps, done = await asyncio.wait_for(task, PATIENCE)
    assert steps[0] == "waiting" and done is not None


async def test_a_stopped_answers_share_is_held_a_moment_longer(shared, monkeypatch):
    """The model server still works on a stopped request until it notices: its share isn't given away at once."""
    from suveryn_harness import service
    monkeypatch.setattr(service, "STOP_HOLD_SECONDS", 0.05)
    chat = ChatService(server(), deed(4_000))
    events = chat.answer_stream(ask(), "alice")
    await events.__anext__()  # it has its share now
    await events.aclose()  # the person stops
    assert chat.pool.in_use(shared.id) > 0
    await asyncio.sleep(0.1)
    assert chat.pool.in_use(shared.id) == 0


async def test_too_long_for_a_busy_share_waits_for_the_room_one_alone_gets(shared):
    """A question that can't be made to fit a small share (a long conversation, say) waits for N, not refused."""
    chat = ChatService(server(), deed(4_000))
    req = ChatRequest(messages=[ChatMessage(role="user", content="Wat staat er in de akte? " + "x" * 95_000)], document_ids=["d1"])
    other = chat.pool.offer(shared)
    task = asyncio.create_task(chat.answer(req, "alice"))
    await asyncio.sleep(0.05)
    assert not task.done()  # waiting for the room one person alone gets
    other.release()
    response = await asyncio.wait_for(task, PATIENCE)
    assert response.answer and chat.pool.in_use(shared.id) == 0


async def test_alone_a_long_deed_is_read_whole_past_the_usual_budget(shared):
    """What the share is for (the founder, 22 December 2026): with nobody else at work, a deed far longer than the
    whole-document budget (48,000 characters) is asked for whole, and its markers may pass [99]."""
    asked = []

    async def long_deed(question, ids, k, owner, case_id, max_chars=None):
        asked.append(max_chars)
        hits = [(Citation(text="De koper betaalt. " * 40, source=SourceRef(document_id="d1", page=i + 1)), "akte.pdf")
                for i in range(120)]  # 120 passages, about 86,000 characters
        return hits, True
    chat = ChatService(server(), long_deed)
    prepared, citations, complete, _ = await chat._retrieve(ask(), "alice", chat.pool.offer(shared))
    assert asked[0] > 60_000 and complete and len(citations) == 120
    assert "[120]" in prepared.messages[-1].content


def test_a_marker_past_99_is_a_citation():
    from suveryn_harness import cited_numbers
    assert cited_numbers("De prijs staat vast [120]. In 2024 [1000] niet.", 150) == [120]


def test_on_a_small_pool_one_alone_isnt_told_others_were_asking(monkeypatch, tmp_path):
    data = json.loads(FICTIONAL.read_text(encoding="utf-8"))
    data["models"][0]["llama_server_args"] += " -c 98304 -np 4 -kvu --kv-unified-per-slot 65536"
    (tmp_path / "models.json").write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setenv("SUVERYN_MODELS_MANIFEST", str(tmp_path / "models.json"))
    small = models.find("thinker-12b")
    pool = TokenPool()
    first = pool.offer(small)
    assert first.tokens == 98_304 - 3 * KEEP and not first.busy  # all one alone gets here: not "busy"
    assert pool.offer(small).busy


async def test_a_request_waiting_for_the_full_room_isnt_overtaken(shared):
    chat = ChatService(server(), deed(4_000))
    long = ChatRequest(messages=[ChatMessage(role="user", content="Wat staat er in de akte? " + "x" * 95_000)], document_ids=["d1"])
    others = [chat.pool.offer(shared), chat.pool.offer(shared)]
    waiting = asyncio.create_task(chat.answer(long, "alice"))
    await asyncio.sleep(0.05)
    assert chat.pool.offer(shared) is None  # a newcomer waits behind it, though a small share is free
    for o in others:
        o.release()
    assert (await asyncio.wait_for(waiting, PATIENCE)).answer
    assert chat.pool.offer(shared) is not None


async def test_a_playbooks_read_waits_only_so_long(shared, monkeypatch):
    from suveryn_harness import Busy, service
    monkeypatch.setattr(service, "WAIT_SECONDS", 0.05)
    chat = ChatService(server(), deed(4_000))
    others = [chat.pool.offer(shared) for _ in range(4)]
    with pytest.raises(Busy):
        await chat.answer(ask(), "alice")
    assert chat.pool.in_use(shared.id) == sum(o.tokens for o in others) and chat.answering == 0


async def test_a_read_longer_than_a_persons_message_may_be_is_given_to_the_model(shared):
    """The passages' message is sūveryn's own: not held to the 100,000 characters a person's message may have."""
    async def long_deed(question, ids, k, owner, case_id, max_chars=None):
        hits = [(Citation(text="De koper betaalt de verkoper. " * 40, source=SourceRef(document_id="d1", page=i + 1)), "akte.pdf")
                for i in range(100)]  # about 120,000 characters
        return hits, True
    chat = ChatService(server(per_char=0.2), long_deed)
    prepared, citations, complete, _ = await chat._retrieve(ask(), "alice", chat.pool.offer(shared))
    assert len(prepared.messages[-1].content) > 100_000 and complete
    assert (await chat.answer(ask(), "alice")).answer


async def test_a_stopped_playbook_reads_share_is_held_a_moment_longer_too(shared, monkeypatch):
    from suveryn_harness import service
    monkeypatch.setattr(service, "STOP_HOLD_SECONDS", 0.05)
    chat = ChatService(server(), deed(4_000))
    gate = asyncio.Event()

    async def slow(req, owner, share=None):
        await gate.wait()
    monkeypatch.setattr(chat, "_answer", slow)
    task = asyncio.create_task(chat.answer(ask(), "alice"))
    await asyncio.sleep(0.01)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert chat.pool.in_use(shared.id) > 0
    await asyncio.sleep(0.1)
    assert chat.pool.in_use(shared.id) == 0
