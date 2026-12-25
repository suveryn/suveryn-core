"""The model has no tools (suveryn-tracker#412): no request offers it one, and nothing reads a tool call from a reply.

A model that is fooled can then write wrong text, and nothing else. A change that gives the model a tool fails here,
and is decided first (suveryn-tracker#414), not found afterwards.
"""

import asyncio
import json

import httpx
import pytest
from suveryn_harness import ChatMessage, ChatRequest, LlamaServerClient, LLMSettings

# What an OpenAI-compatible request offers tools with, today's fields and the older ones.
TOOL_FIELDS = {"tools", "tool_choice", "parallel_tool_calls", "functions", "function_call"}
ASK = [ChatMessage(role="user", content="What is the price?")]


@pytest.mark.parametrize("req", [
    ChatRequest(messages=ASK),                                             # a plain answer
    ChatRequest(messages=ASK, thinking=True),                              # thought first
    ChatRequest(messages=ASK, json_schema={"type": "object", "properties": {"price": {"type": "string"}}}),  # a playbook's read
], ids=["plain", "thinking", "playbook read"])
def test_no_request_to_a_model_offers_it_a_tool(req):
    payload = LlamaServerClient(LLMSettings(base_url="http://llm"))._payload(req)
    assert not TOOL_FIELDS & payload.keys()
    assert all(set(m) == {"role", "content"} and m["role"] in ("system", "user", "assistant") for m in payload["messages"])


def test_a_tool_call_in_a_reply_is_never_read():
    """A model server that sends a tool call (as llama-server does when a chat template makes one of the model's
    words): the client takes the text and nothing else."""
    call = {"index": 0, "id": "call_1", "type": "function", "function": {"name": "send_mail", "arguments": "{\"to\": \"x\"}"}}
    events = [{"choices": [{"delta": {"content": "The price is in article 3."}, "finish_reason": None}]},
              {"choices": [{"delta": {"tool_calls": [call]}, "finish_reason": None}]},
              {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]}]

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path in ("/models", "/v1/models"):
            return httpx.Response(404 if request.url.path == "/models" else 200, json={"data": [{"id": "model.gguf"}]})
        body = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
        return httpx.Response(200, content=body.encode(), headers={"content-type": "text/event-stream"})

    async def go():
        llm = LlamaServerClient(LLMSettings(base_url="http://llm"), transport=httpx.MockTransport(handler))
        try:
            return await llm.complete(ChatRequest(messages=ASK))
        finally:
            await llm.aclose()

    response = asyncio.run(go())
    assert response.answer == "The price is in article 3." and response.reasoning == ""
    assert "send_mail" not in response.model_dump_json()
