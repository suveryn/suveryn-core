"""The loaded model's prompt cache, as llama-server runs it (suveryn-tracker#397): Status shows its size, or that it
is off, and shows nothing when the server doesn't say."""
import asyncio

import httpx
from suveryn_harness.config import LLMSettings
from suveryn_harness.llm import LlamaServerClient

# llama.cpp b13171's router (GET /models): a model's command line in status.args, its preset's -cram written as
# --cache-ram (common_preset::to_args takes an option's last, long name)
BIN = "/opt/suveryn/llama.cpp/build/bin/llama-server"


def _model(mid: str, value: str, cache: str | None) -> dict:
    args = [BIN, "--model", f"/var/lib/suveryn/models/{mid}.gguf", "--ctx-size", "65536"]
    if cache is not None:
        args += ["--cache-ram", cache]
    return {"id": mid, "object": "model", "status": {"value": value, "args": args + ["--jinja"]}}


def _cache(answer) -> int | None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/models"
        return answer() if callable(answer) else answer

    async def run():
        llm = LlamaServerClient(LLMSettings(base_url="http://llm"), transport=httpx.MockTransport(handler))
        try:
            return await llm.cache_ram()
        finally:
            await llm.aclose()

    return asyncio.run(run())


def listing(*models: dict) -> httpx.Response:
    return httpx.Response(200, json={"data": list(models)})


def test_the_loaded_models_size_and_off():
    assert _cache(listing(_model("spare", "unloaded", "4096"), _model("main", "loaded", "18432"))) == 18432
    assert _cache(listing(_model("main", "loaded", "0"))) == 0  # off: the machine had too little memory (#140)


def test_nothing_when_the_server_doesnt_say():
    assert _cache(listing(_model("main", "unloaded", "18432"))) is None   # no model loaded yet, or between two
    assert _cache(listing(_model("main", "loading", "18432"))) is None
    assert _cache(listing(_model("main", "loaded", None))) is None        # no --cache-ram: llama.cpp's own default
    assert _cache(listing(_model("main", "loaded", "-1"))) is None        # no limit: not a size
    assert _cache(listing({"id": "main", "status": {"value": "loaded"}})) is None  # no args reported
    assert _cache(listing(_model("main", "loaded", "lots"))) is None
    args_cut = _model("main", "loaded", None)
    args_cut["status"]["args"].append("--cache-ram")                      # the value missing
    assert _cache(listing(args_cut)) is None
    single = listing({"id": "main.gguf", "object": "model", "owned_by": "llamacpp"})  # a single-model server: no status
    assert _cache(single) is None
    assert _cache(httpx.Response(404)) is None
    assert _cache(httpx.Response(200, json={"models": []})) is None       # not a list of models
    assert _cache(httpx.Response(200, content=b"<html>")) is None


def test_nothing_and_no_failure_when_the_server_doesnt_answer():
    def down():
        raise httpx.ConnectError("refused")
    assert _cache(down) is None
