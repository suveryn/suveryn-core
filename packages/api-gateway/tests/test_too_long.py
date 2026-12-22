"""A question too long for the most one request may hold (suveryn-tracker#187) says the conversation is too long, the
message a person already knows from the server's history limit; one the model server refuses after the harness counted
it as fitting is an unplanned failure with a reference, never "the model can't be reached". Fictional models."""

import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from suveryn_api_gateway.app import create_app
from suveryn_api_gateway.auth import Authenticator
from suveryn_harness import LlamaServerClient, LLMSettings

from conftest import ask

FICTIONAL = Path(__file__).parents[2] / "harness" / "tests" / "fixtures" / "models.json"


@pytest.fixture
def limited(monkeypatch, tmp_path):
    data = json.loads(FICTIONAL.read_text(encoding="utf-8"))
    data["models"][0]["llama_server_args"] += " -np 4 --kv-unified-per-slot 4096"
    (tmp_path / "models.json").write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setenv("SUVERYN_MODELS_MANIFEST", str(tmp_path / "models.json"))


def backend(per_char: float, refuses: bool = False):
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else {}
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "/models/Thinker-12B-Q4_K_M-00001-of-00002.gguf"}]})
        if request.url.path == "/v1/chat/completions/input_tokens":
            return httpx.Response(200, json={"input_tokens": int(sum(len(m["content"]) for m in body["messages"]) * per_char)})
        if request.url.path == "/v1/chat/completions":
            if refuses:
                return httpx.Response(400, json={"error": {"code": 400, "type": "exceed_context_size_error",
                                                           "message": "request exceeds the available context size"}})
            sse = "".join(f"data: {json.dumps(e)}\n\n" for e in (
                {"choices": [{"delta": {"content": "Een akte."}, "finish_reason": None}]},
                {"choices": [{"delta": {}, "finish_reason": "stop"}]})) + "data: [DONE]\n\n"
            return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
        return httpx.Response(404)
    return httpx.MockTransport(handler)


def client(transport) -> TestClient:
    return TestClient(create_app(LlamaServerClient(LLMSettings(base_url="http://llm"), transport=transport),
                                 load_documents=False, auth=Authenticator.disabled()))


def test_a_question_that_fits_is_answered(limited):
    with client(backend(per_char=0.25)) as c:
        r = ask(c, {"messages": [{"role": "user", "content": "Wat is een akte?"}]})
    assert r.events[-1][0] == "done"


def test_a_question_too_long_for_the_model_says_the_conversation_is_too_long(limited):
    with client(backend(per_char=0.25)) as c:
        r = ask(c, {"messages": [{"role": "user", "content": "Wat is een akte? " * 2_000}]})
    name, said = r.events[-1]
    assert (name, said["kind"], said["code"]) == ("error", "refused", "conversation.too_long")


def test_a_question_the_model_server_refuses_as_too_long_is_an_unplanned_failure(limited):
    with client(backend(per_char=0.25, refuses=True)) as c:
        r = ask(c, {"messages": [{"role": "user", "content": "Wat is een akte?"}]})
    name, said = r.events[-1]
    assert (name, said["code"]) == ("error", "system.internal") and said["params"]["ref"]
