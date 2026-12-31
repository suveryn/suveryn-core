"""A model that finishes without a word of answer (suveryn-tracker#234): the chat says so (``EmptyAnswer``), and never
ends as an answer with nothing in it. A playbook's reading, which asks for the answer whole, is as it was."""

import asyncio
import json

import httpx
import pytest
from suveryn_harness import (
    ChatMessage,
    ChatRequest,
    ChatService,
    Citation,
    Done,
    EmptyAnswer,
    LlamaServerClient,
    LLMSettings,
    SourceRef,
    Thinking,
)

QUESTION = ChatRequest(messages=[ChatMessage(role="user", content="What is the price?")])


def finished(*deltas: dict, reason: str = "stop") -> str:
    """One answer as llama-server streams it: the pieces, then the finish reason and ``[DONE]``."""
    events = [{"choices": [{"delta": d, "finish_reason": None}]} for d in deltas]
    events.append({"choices": [{"delta": {}, "finish_reason": reason}]})
    return "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"


ABOUT_A_DOCUMENT = ChatRequest(messages=[ChatMessage(role="user", content="What is the price?")], document_ids=["d1"])


async def one_passage(question, ids, k, owner, case_id):
    return [(Citation(text="Price: EUR 1.", source=SourceRef(document_id="d1", page=1)), "deed.pdf")], True


def service(*answers: str, retriever=None) -> tuple[ChatService, list[dict]]:
    """A chat service whose model gives ``answers`` in turn; and what it was asked each time."""
    asked: list[dict] = []
    left = list(answers)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/models":
            return httpx.Response(404)
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "Thinker-12B-Q4_K_M-00001-of-00002.gguf"}]})
        asked.append(json.loads(request.content))
        return httpx.Response(200, content=left.pop(0).encode(), headers={"content-type": "text/event-stream"})

    llm = LlamaServerClient(LLMSettings(base_url="http://llm", default_model="thinker-12b"), transport=httpx.MockTransport(handler))
    return ChatService(llm, retriever) if retriever else ChatService(llm), asked


async def streamed(chat: ChatService, req: ChatRequest) -> tuple[list, Exception | None]:
    seen: list = []
    try:
        async for event in chat.answer_stream(req, "alice"):
            seen.append(event)
    except EmptyAnswer as e:
        return seen, e
    return seen, None


@pytest.mark.parametrize("answer", [finished(), finished({"content": "  \n"}), finished({"content": " "}, {"content": "\n\n"})],
                         ids=["nothing", "spaces", "spaces in pieces"])
def test_an_answer_finished_without_a_word_is_said_as_empty_never_as_an_answer(answer):
    chat, _ = service(answer)
    seen, failed = asyncio.run(streamed(chat, QUESTION))
    assert isinstance(failed, EmptyAnswer) and not any(isinstance(e, Done) for e in seen)


@pytest.mark.parametrize("answer", [finished(), finished({"content": "[*]"}), finished({"content": " [*] \n"})],
                         ids=["nothing", "only a marker that is taken out", "the marker among spaces"])
def test_an_answer_about_documents_with_nothing_left_to_show_is_said_as_empty(answer):
    """``[*]`` marks a passage of an earlier answer; one the model copies is taken out, and nothing may be left."""
    chat, _ = service(answer, retriever=one_passage)
    seen, failed = asyncio.run(streamed(chat, ABOUT_A_DOCUMENT))
    assert isinstance(failed, EmptyAnswer) and not any(isinstance(e, Done) for e in seen)


def test_an_answer_about_documents_that_is_only_a_calculation_is_an_answer():
    call = {"index": 0, "id": "abcdefghi", "type": "function", "function": {"name": "calculate", "arguments": '{"expression": "1 + 2"}'}}
    chat, _ = service(*[finished({"tool_calls": [call]}, reason="tool_calls"), finished()] * 2, retriever=one_passage)
    seen, failed = asyncio.run(streamed(chat, ABOUT_A_DOCUMENT))
    assert failed is None and seen[-1].response.answer.startswith("1 + 2 = 3")


@pytest.mark.parametrize("reason", ["length", "stop"], ids=["thought to the end of its length", "thought, then stopped of its own accord"])
def test_thorough_tries_once_more_without_thinking_and_only_then_says_empty(reason):
    thought_only = finished({"reasoning_content": "Let me think about the price."}, reason=reason)
    chat, asked = service(thought_only, finished())
    seen, failed = asyncio.run(streamed(chat, QUESTION.model_copy(update={"thinking": True})))
    assert isinstance(failed, EmptyAnswer) and any(isinstance(e, Thinking) for e in seen)
    assert [a["chat_template_kwargs"]["enable_thinking"] for a in asked] == [True, False]  # the second try, as before


@pytest.mark.parametrize("reason", ["length", "stop"])
def test_thorough_whose_second_try_answers_is_an_answer(reason):
    thought_only = finished({"reasoning_content": "Let me think about the price."}, reason=reason)
    chat, _ = service(thought_only, finished({"content": "EUR 1."}))
    seen, failed = asyncio.run(streamed(chat, QUESTION.model_copy(update={"thinking": True})))
    assert failed is None and isinstance(seen[-1], Done) and seen[-1].response.answer == "EUR 1."


def test_a_whole_answer_as_a_playbooks_reading_asks_it_is_as_it_was():
    """A reading with nothing in it is the playbook's to judge (it can't be read as its facts): no ``EmptyAnswer``."""
    chat, _ = service(finished())
    assert asyncio.run(chat.answer(QUESTION, "alice")).answer == ""
