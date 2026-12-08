"""A model is named only in the manifest (suveryn-tracker#335): a model nobody wrote code for works from its entry
alone, by its id or by a file of it, with its own thinking switch, its name and its files."""
import asyncio
import json

import httpx
import pytest
from suveryn_harness import models
from suveryn_harness.config import LLMSettings
from suveryn_harness.llm import LlamaServerClient, can_think
from suveryn_harness.schemas import ChatMessage, ChatRequest

NEWCOMER = {"id": "newcomer-3b", "role": "llm", "default": True, "name": "Newcomer 3B",
            "files": [{"file": "Newcomer-3B-00001-of-00003.gguf"}, {"file": "Newcomer-3B-00002-of-00003.gguf"},
                      {"file": "Newcomer-3B-00003-of-00003.gguf"}],
            "thinking": {"switch": "think_mode"}}
QUIET = {"id": "quiet-1b", "role": "llm", "name": "Quiet 1B", "files": [{"file": "Quiet-1B.gguf"}]}


@pytest.fixture
def manifest(tmp_path, monkeypatch):
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps({"models": [NEWCOMER, QUIET, {"id": "an-embedder", "role": "embedding"}]}))
    monkeypatch.setenv("SUVERYN_MODELS_MANIFEST", str(path))
    return path


def test_a_new_model_is_known_by_its_entry_alone(manifest):
    assert [m.id for m in models.language_models()] == ["newcomer-3b", "quiet-1b"]
    assert models.default_id() == "newcomer-3b" and LLMSettings.from_env().default_model == "newcomer-3b"
    assert models.find("/var/lib/suveryn/models/newcomer-3b-00002-of-00003.GGUF").id == "newcomer-3b"  # a file, any case
    assert can_think("newcomer-3b") and not can_think("quiet-1b") and not can_think("an-embedder") and not can_think("gpt-9")


def test_a_new_model_is_asked_with_its_own_switch_and_listed_by_its_name(manifest):
    sent = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/models":
            return httpx.Response(200, json={"data": [{"id": "newcomer-3b", "status": {"value": "loaded"}},
                                                      {"id": "quiet-1b", "status": {"value": "unloaded"}}]})
        sent.append(json.loads(request.content))
        return httpx.Response(200, content=b'data: {"choices":[{"delta":{"content":"EUR 1."},"finish_reason":"stop"}]}\n\n'
                                           b"data: [DONE]\n\n", headers={"content-type": "text/event-stream"})

    async def run():
        llm = LlamaServerClient(LLMSettings.from_env(), transport=httpx.MockTransport(handler))
        listed = await llm.list_models()
        ask = lambda **kw: ChatRequest(messages=[ChatMessage(role="user", content="?")], max_tokens=10, **kw)
        await llm.complete(ask(thinking=True))
        await llm.complete(ask(thinking=True, model="quiet-1b"))
        await llm.aclose()
        return listed

    listed = asyncio.run(run())
    assert [(m.id, m.name, m.thinks, m.default, m.files) for m in listed] == [
        ("newcomer-3b", "Newcomer 3B", True, True, [f["file"] for f in NEWCOMER["files"]]),
        ("quiet-1b", "Quiet 1B", False, False, ["Quiet-1B.gguf"])]
    assert sent[0]["model"] == "newcomer-3b" and sent[0]["chat_template_kwargs"] == {"think_mode": True}
    assert sent[1]["model"] == "quiet-1b" and "chat_template_kwargs" not in sent[1] and "reasoning_budget_tokens" not in sent[1]


def test_without_a_manifest_nothing_thinks_and_the_settings_name_the_model(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("SUVERYN_MODELS_MANIFEST", str(tmp_path / "missing.json"))
    monkeypatch.setenv("SUVERYN_LLM_DEFAULT_MODEL", "served-elsewhere")
    assert models.language_models() == () and not can_think("served-elsewhere")
    assert LLMSettings.from_env().default_model == "served-elsewhere"
    assert "missing.json" in caplog.text and "can't be read" in caplog.text  # visible in the log, not silent
