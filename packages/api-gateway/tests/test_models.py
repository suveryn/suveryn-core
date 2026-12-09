"""suveryn-tracker#4: choosing which installed model answers.

Against a fake llama-server in router mode (several models, one loaded) and in single-model mode.
"""

import json

import httpx
from fastapi.testclient import TestClient
from model_server import streamed
from suveryn_api_gateway.app import create_app
from suveryn_api_gateway.auth import Authenticator
from suveryn_harness import LlamaServerClient, LLMSettings

from conftest import ask

THINKER, PLAIN = "thinker-12b", "plain-8b"  # the tests' fictional models (harness tests/fixtures/models.json)
THINKER_FILES = ["Thinker-12B-Q4_K_M-00001-of-00002.gguf", "Thinker-12B-Q4_K_M-00002-of-00002.gguf"]
CHAT = {"messages": [{"role": "user", "content": "Vraag"}]}


def backend(router: bool, sent: list):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/models":
            if not router:
                return httpx.Response(404)
            return httpx.Response(200, json={"data": [{"id": PLAIN, "status": {"value": "unloaded"}},
                                                      {"id": THINKER, "status": {"value": "loaded"}}]})
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "/models/Thinker-12B-Q4_K_M-00001-of-00002.gguf"}]})
        if request.url.path == "/health":
            return httpx.Response(200, json={"status": "ok"})
        body = json.loads(request.content)
        sent.append(body)
        return streamed("Antwoord.")
    return httpx.MockTransport(handler)


def client(router: bool, sent: list) -> TestClient:
    llm = LlamaServerClient(LLMSettings(base_url="http://llm", default_model=THINKER), transport=backend(router, sent))
    return TestClient(create_app(llm, load_documents=False, auth=Authenticator.disabled()))


def test_router_lists_installed_models_with_load_state_and_default():
    with client(True, []) as c:
        assert c.get("/v1/models").json() == [
            {"id": PLAIN, "loaded": False, "default": False, "thinks": False, "name": "Plain 8B", "files": ["Plain-8B-IQ4_XS.gguf"]},
            # a model the manifest says can think (chat-ui.md), its name and files from the manifest (suveryn-tracker#335)
            {"id": THINKER, "loaded": True, "default": True, "thinks": True, "name": "Thinker 12B", "files": THINKER_FILES},
        ]


def test_chosen_model_is_sent_and_reported():
    sent = []
    with client(True, sent) as c:
        r = ask(c, {**CHAT, "model": PLAIN})
        assert r.status_code == 200 and r.json()["model"] == PLAIN and sent[-1]["model"] == PLAIN
        r = ask(c, CHAT)  # no choice: the appliance default
        assert r.json()["model"] == THINKER and sent[-1]["model"] == THINKER


def test_unknown_model_is_refused():
    sent = []
    with client(True, sent) as c:
        assert ask(c, {**CHAT, "model": "gpt-9"}).status_code == 422
        assert ask(c, {**CHAT, "model": "../etc/passwd"}).status_code == 422  # pattern
    assert sent == []


def test_single_model_server_lists_its_one_model():
    sent = []
    with client(False, sent) as c:
        assert c.get("/v1/models").json() == [{"id": "Thinker-12B-Q4_K_M-00001-of-00002.gguf", "loaded": True, "default": True,
                                               "thinks": True, "name": "Thinker 12B", "files": THINKER_FILES}]
        assert ask(c, CHAT).json()["model"] == "Thinker-12B-Q4_K_M-00001-of-00002.gguf"


def test_health_names_the_default_model_in_router_mode():
    """Not the first entry of the router's list (which may be an unloaded model)."""
    with client(True, []) as c:
        assert c.get("/health").json()["backend"]["model"] == THINKER


def stream_events(c: TestClient, body: dict) -> list[tuple[str, dict]]:
    """The answer's events, without the numbers the conversation gives its turns."""
    return [e for e in ask(c, body).events if e[0] != "stored"]


def test_stream_says_when_the_chosen_model_has_to_load_first():
    """suveryn-tracker#6: the status names the real step; loading only when the model isn't loaded."""
    with client(True, []) as c:
        first = stream_events(c, {**CHAT, "model": PLAIN})[0]
        assert first == ("status", {"step": "loading_model", "passages": None, "complete": None, "model": PLAIN})
        assert stream_events(c, {**CHAT, "model": THINKER})[0][1]["step"] == "writing"  # already loaded


def test_every_answer_of_models_is_what_the_description_says():
    """The chat UI's code for the models is generated from the description (suveryn-tracker#237)."""
    import httpx
    from described import Checked
    from suveryn_api_gateway.auth import OIDCProvider
    from test_auth import SETTINGS, FakeKeycloak
    from test_usage import BOB, as_user

    kc = FakeKeycloak()
    auth = Authenticator(SETTINGS, OIDCProvider(SETTINGS, transport=httpx.MockTransport(kc.handler)))

    def app(transport):
        return create_app(LlamaServerClient(LLMSettings(base_url="http://llm", default_model=THINKER), transport=transport),
                          load_documents=False, auth=auth)

    with TestClient(app(backend(True, []))) as c:
        check = Checked(c, "models")
        assert check("GET", "/v1/models", 401, keep="signed_out").json()["code"] == "auth.signed_out"
        assert [m["id"] for m in check("GET", "/v1/models", 200, keep="installed", headers=as_user(kc, BOB)).json()] == [PLAIN, THINKER]

        def away(request):
            raise httpx.ConnectError("refused")
        with TestClient(app(httpx.MockTransport(away))) as down:
            check.client = down
            assert check("GET", "/v1/models", 503, keep="unavailable", headers=as_user(kc, BOB)).json()["code"] == "model.unavailable"
        check.kept.check()
        # not seen: what nobody planned for, and sign-in turned off for another machine
        assert check.not_seen() == {("GET", "/v1/models", 500), ("GET", "/v1/models", 403)}
