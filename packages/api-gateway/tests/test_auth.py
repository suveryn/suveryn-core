"""Sign-in: the OIDC login flow, token validation and the API gate, against a fake Keycloak.

The fake signs real RS256 tokens with a generated key and checks PKCE like Keycloak does, so the
gateway's validation runs exactly as in production. A live test against a real Keycloak is
described in ``keycloak/README.md``.
"""

import asyncio
import base64
import hashlib
import json
import time
import uuid
from dataclasses import replace
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from model_server import streamed
from suveryn_api_gateway.app import create_app
from suveryn_api_gateway.auth import (
    LOGIN_COOKIE,
    Authenticator,
    AuthError,
    AuthSettings,
    OIDCProvider,
    safe_return_path,
)
from suveryn_api_gateway.main import check_auth_settings, check_one_process
from suveryn_api_gateway.ratelimit import RateLimits
from suveryn_harness import LlamaServerClient, LLMSettings

from conftest import ask

ISSUER = "http://keycloak.test/realms/suveryn"
PUBLIC = "http://testserver"
# Bearer tokens on, as in the end-to-end stack: most tests call the API with one. Off is tested below.
SETTINGS = AuthSettings(issuer=ISSUER, client_id="suveryn-chat", client_secret="s3cret", public_url=PUBLIC, bearer=True)
REALM = Path(__file__).parents[1] / "keycloak" / "suveryn-realm.json"


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


class FakeKeycloak:
    """Discovery, JWKS, and a token endpoint that checks client secret and PKCE."""

    def __init__(self):
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.codes: dict[str, dict] = {}   # code -> {nonce, challenge}
        self.expires_in = 300
        self.refresh_allowed = True
        self.token_calls: list[dict] = []
        # Keycloak's account API (suveryn-tracker#128): the person's account as it answers it, what was sent back
        self.account = {"id": "user-1", "username": "notaris.test", "firstName": "Test", "lastName": "Notaris",
                        "email": "notaris@example.test", "emailVerified": True, "attributes": {"department": ["deeds"]},
                        "userProfileMetadata": {"attributes": []}}
        self.account_sent: list[dict] = []
        self.account_status = 204  # 401 or 403: a realm without manage-account in the chat client's scope

    def sign(self, claims: dict, key=None, alg="RS256", kid="k1") -> str:
        return jwt.encode(claims, key or self.key, algorithm=alg, headers={"kid": kid})

    def tokens(self, nonce: str | None = None, over: dict | None = None, access_over: dict | None = None) -> dict:
        over = over or {}
        now = int(time.time())
        base = {"iss": ISSUER, "sub": "user-1", "iat": now, "exp": now + self.expires_in,
                "preferred_username": "notaris.test", "name": "Test Notaris"}
        id_token = self.sign({**base, "aud": "suveryn-chat", "azp": "suveryn-chat", "typ": "ID", "nonce": nonce, **over})
        access = self.sign({**base, "aud": "account", "azp": "suveryn-chat", "typ": "Bearer", **over, **(access_over or {})})
        return {"id_token": id_token, "access_token": access, "refresh_token": f"r-{uuid.uuid4().hex}",
                "expires_in": self.expires_in, "refresh_expires_in": 1800, "token_type": "Bearer"}

    def handler(self, request: httpx.Request) -> httpx.Response:
        if getattr(self, "stopped", False):  # keycloak.service not running
            raise httpx.ConnectError("connection refused", request=request)
        path = request.url.path
        if path.endswith("/.well-known/openid-configuration"):
            base = f"{ISSUER}/protocol/openid-connect"
            return httpx.Response(200, json={"issuer": ISSUER, "authorization_endpoint": f"{base}/auth",
                                             "token_endpoint": f"{base}/token", "jwks_uri": f"{base}/certs",
                                             "end_session_endpoint": f"{base}/logout"})
        if path == "/realms/suveryn/account":
            if not request.headers.get("authorization", "").startswith("Bearer ") or self.account_status in (401, 403):
                return httpx.Response(self.account_status if self.account_status in (401, 403) else 401)
            if request.method == "GET":
                return httpx.Response(200, json=self.account)
            sent = json.loads(request.content)
            self.account_sent.append(sent)
            if self.account_status == 204:
                self.account = {**sent, "userProfileMetadata": self.account["userProfileMetadata"]}
            return httpx.Response(self.account_status, json={"errors": []} if self.account_status == 400 else None)
        if path.endswith("/certs"):
            jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key()))
            keys = getattr(self, "keys_override", None) or [{**jwk, "kid": "k1", "alg": "RS256", "use": "sig"}]
            return httpx.Response(200, json={"keys": keys})
        if path.endswith("/token"):
            expected = "Basic " + base64.b64encode(b"suveryn-chat:s3cret").decode()
            if request.headers.get("authorization") != expected:
                return httpx.Response(401, json={"error": "unauthorized_client"})
            form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
            self.token_calls.append(form)
            if form["grant_type"] == "authorization_code":
                issued = self.codes.pop(form.get("code"), None)
                if issued is None or b64(hashlib.sha256(form["code_verifier"].encode()).digest()) != issued["challenge"]:
                    return httpx.Response(400, json={"error": "invalid_grant"})
                return httpx.Response(200, json=self.tokens(issued["nonce"], issued.get("over"), issued.get("access_over")))
            if form["grant_type"] == "refresh_token":
                if getattr(self, "down", False):  # Keycloak's database stopped
                    return httpx.Response(500, text="Internal Server Error")
                if not self.refresh_allowed:
                    return httpx.Response(400, json={"error": "invalid_grant"})
                return httpx.Response(200, json=self.tokens(over=getattr(self, "refresh_over", None)))
        return httpx.Response(404)


class FakeDocuments:
    state, error = "ready", None

    def documents(self, scope):
        return []

    def pending_jobs(self, owner, scope=None):
        return []

    def stop(self):
        pass


def llm_transport(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/v1/models":
        return httpx.Response(200, json={"data": [{"id": "Thinker-12B-Q4_K_M-00001-of-00002.gguf"}]})
    if request.url.path == "/health":
        return httpx.Response(200, json={"status": "ok"})
    return streamed("Een akte.")


@pytest.fixture
def kc():
    return FakeKeycloak()


@pytest.fixture
def client(kc):
    auth = Authenticator(SETTINGS, OIDCProvider(SETTINGS, transport=httpx.MockTransport(kc.handler)))
    llm = LlamaServerClient(LLMSettings(base_url="http://llm"), transport=httpx.MockTransport(llm_transport))
    with TestClient(create_app(llm, documents=FakeDocuments(), load_documents=False, auth=auth)) as c:
        yield c


def sign_in(c: TestClient, kc: FakeKeycloak, return_to: str = "/", **token_overrides) -> httpx.Response:
    """Run the browser's side of the login; return the callback response."""
    r = c.get("/auth/login", params={"return_to": return_to}, follow_redirects=False)
    assert r.status_code == 303
    q = {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}
    code = uuid.uuid4().hex
    kc.codes[code] = {"nonce": q["nonce"], "challenge": q["code_challenge"], "over": token_overrides}
    return c.get("/auth/callback", params={"code": code, "state": q["state"]}, follow_redirects=False)


def refused(r: httpx.Response) -> bool:
    """A sign-in that failed on the way back: sent on to the sign-in screen, which says so, with no session and no
    problem for the browser to show (suveryn-tracker#94)."""
    return (r.status_code, r.headers.get("location")) == (303, "/?sign_in=failed") and "suveryn_session" not in r.headers.get("set-cookie", "")


CHAT = {"text": "Vraag"}


def test_api_needs_sign_in_and_health_stays_public(client):
    assert client.get("/v1/documents").status_code == 401
    assert ask(client, CHAT).status_code == 401
    health = client.get("/health").json()
    assert health["auth"] == {"status": "ready", "detail": None}
    assert client.get("/auth/me").status_code == 401


def test_the_language_kept_on_the_account_reaches_the_page(client, kc):
    """suveryn-tracker#128: the account's language (Keycloak's ``locale``, set on its sign-in page or by the chat's
    menu) is what /auth/me says, on any computer. Before it, the pod round of aebf5bc (finding 10): Nederlands chosen on
    the sign-in page, and the app stayed English."""
    sign_in(client, kc, locale="nl")
    assert client.get("/auth/me").json()["language"] == "nl"
    other = TestClient(client.app)
    sign_in(other, kc, locale="de")  # not one of the interface's
    assert other.get("/auth/me").json()["language"] is None
    none = TestClient(client.app)
    sign_in(none, kc)  # none chosen
    assert none.get("/auth/me").json()["language"] is None


def test_a_language_chosen_on_another_computer_arrives_with_the_next_renewal(client, kc):
    kc.expires_in = 10  # within the refresh margin: every request renews
    sign_in(client, kc, locale="nl")
    kc.refresh_over = {"locale": "fr"}  # kept on the account elsewhere meanwhile
    client.get("/v1/documents")
    assert client.get("/auth/me").json()["language"] == "fr"


def keep(c: TestClient, language: str) -> httpx.Response:
    return c.put("/v1/me/language", json={"language": language}, headers={"Origin": PUBLIC})


def test_the_language_menu_keeps_the_choice_on_the_account(client, kc):
    """suveryn-tracker#128: through Keycloak's account API with the person's own token; the account is sent back whole,
    with only its ``locale`` changed (Keycloak refuses a body without the name and e-mail)."""
    sign_in(client, kc, locale="nl")
    before = {k: v for k, v in kc.account.items() if k != "userProfileMetadata"}
    assert keep(client, "fr").status_code == 204
    [sent] = kc.account_sent
    assert sent == {**before, "attributes": {"department": ["deeds"], "locale": ["fr"]}}
    assert client.get("/auth/me").json()["language"] == "fr"  # the next page opened here, without a renewal


def test_a_language_the_account_wont_keep_is_said_and_nothing_else_changes(client, kc, caplog):
    sign_in(client, kc, locale="nl")
    kc.refresh_over = {"locale": "nl"}  # as Keycloak renews it: the account still has nl
    for status in (403, 401, 400):  # a realm imported before #128; a token refused; the account's own rules
        kc.account_status = status
        r = keep(client, "fr")
        assert (r.status_code, r.json()["code"]) == (503, "account.language_refused")
        assert client.get("/auth/me").json()["language"] == "nl"
    assert "wasn't kept on the account" in caplog.text
    kc.account_status = 204
    kc.stopped = True  # Keycloak not running
    r = keep(client, "fr")
    assert (r.status_code, r.json()["code"]) == (503, "auth.unavailable")


def test_only_an_interface_language_is_kept_and_only_for_someone_signed_in(client, kc):
    assert keep(client, "fr").status_code == 401
    sign_in(client, kc)
    r = keep(client, "de")
    assert r.status_code == 422 and not kc.account_sent
    assert client.put("/v1/me/language", json={"language": "fr"}).status_code == 403  # not from the chat's own page


def test_login_redirects_to_keycloak_with_pkce_state_and_nonce(client):
    r = client.get("/auth/login", follow_redirects=False)
    url = urlsplit(r.headers["location"])
    q = parse_qs(url.query)
    assert f"{url.scheme}://{url.netloc}{url.path}" == f"{ISSUER}/protocol/openid-connect/auth"
    assert q["response_type"] == ["code"] and q["client_id"] == ["suveryn-chat"]
    assert q["code_challenge_method"] == ["S256"] and len(q["code_challenge"][0]) == 43
    assert q["redirect_uri"] == [f"{PUBLIC}/auth/callback"] and q["scope"] == ["openid profile"]
    assert q["state"][0] and q["nonce"][0] and q["state"] != q["nonce"]
    cookie = r.headers["set-cookie"]
    assert cookie.startswith(f"{LOGIN_COOKIE}=") and "HttpOnly" in cookie and "SameSite=lax" in cookie


def test_dev_realm_client_has_a_base_url_for_back_to_application():
    """Keycloak's error pages ("cookie not found", expired links) only show "Back to application"
    when the client has a base URL; without it the user is stuck on the error page."""
    [chat, _directory] = json.loads(REALM.read_text())["clients"]
    assert chat["baseUrl"] == "http://localhost:5173/" == chat["attributes"]["post.logout.redirect.uris"]


def test_login_page_language_follows_the_ui(client):
    """suveryn-tracker#8: the chat UI's language is passed to Keycloak as ui_locales; nothing else is."""
    def ui_locales(query):
        r = client.get(f"/auth/login{query}", follow_redirects=False)
        return parse_qs(urlsplit(r.headers["location"]).query).get("ui_locales")
    assert ui_locales("?lang=nl") == ["nl"] and ui_locales("?lang=fr") == ["fr"]
    assert ui_locales("") is None and ui_locales("?lang=de") is None
    assert ui_locales("?lang=nl%26prompt%3Dnone") is None  # no parameter injection


def test_full_sign_in_gives_an_httponly_session_and_opens_the_api(client, kc):
    r = sign_in(client, kc, return_to="/?x=1")
    assert r.status_code == 303 and r.headers["location"] == "/?x=1"
    session_cookie = [c for c in r.headers.get_list("set-cookie") if c.startswith("suveryn_session=")][0]
    assert "HttpOnly" in session_cookie and "SameSite=lax" in session_cookie
    assert kc.token_calls[0]["code_verifier"]  # PKCE verifier sent, and checked by the fake
    assert client.get("/v1/documents").status_code == 200
    assert client.get("/auth/me").json() == {"username": "notaris.test", "name": "Test Notaris", "sub": "user-1", "admin": False, "office_wide": False, "cases_keep": "manual", "avatar": None,
                                              "account_url": f"{SETTINGS.issuer}/account",  # the settings dialog's password link (chat-ui.md)
                                              "office_name": None, "admin_console_url": None,  # not set; not an administrator
                                              "language": None}  # none kept on the account
    assert "token" not in client.get("/auth/me").text  # no token ever reaches the browser


def test_open_redirect_after_login_is_refused(client, kc):
    assert sign_in(client, kc, return_to="//evil.example/").headers["location"] == "/"
    assert safe_return_path("https://evil.example") == "/" and safe_return_path("/\\evil") == "/"


def test_callback_without_the_login_cookie_is_refused(client, kc):
    r = client.get("/auth/login", follow_redirects=False)
    state = parse_qs(urlsplit(r.headers["location"]).query)["state"][0]
    client.cookies.clear()  # e.g. a link to a callback crafted by someone else (login CSRF)
    assert refused(client.get("/auth/callback", params={"code": "x", "state": state}, follow_redirects=False))
    assert client.get("/v1/documents").status_code == 401


def start(client, minutes_ago: int = 0) -> dict:
    """Go to sign in, now or ``minutes_ago``; what the sign-in service was asked (state, nonce, code_challenge)."""
    now = time.time
    with pytest.MonkeyPatch.context() as then:
        then.setattr(time, "time", lambda: now() - minutes_ago * 60)
        r = client.get("/auth/login", params={"return_to": "/cases/42"}, follow_redirects=False)
    return {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}


def come_back(client, kc, asked: dict) -> httpx.Response:
    code = uuid.uuid4().hex
    kc.codes[code] = {"nonce": asked["nonce"], "challenge": asked["code_challenge"]}
    return client.get("/auth/callback", params={"code": code, "state": asked["state"]}, follow_redirects=False)


def test_the_login_cookie_outlives_the_ten_minutes_a_sign_in_has(client):
    """suveryn-tracker#94: it lived exactly as long, so a browser had dropped it when a person came back late, and
    the gateway took that for a sign-in started in another browser."""
    r = client.get("/auth/login", follow_redirects=False)
    [cookie] = [c for c in r.headers.get_list("set-cookie") if c.startswith(f"{LOGIN_COOKIE}=")]
    assert "Max-Age=43200" in cookie and "HttpOnly" in cookie


def test_a_person_who_comes_back_late_is_signed_in_without_a_word(client, kc, caplog):
    """suveryn-tracker#94: the two-step code typed after ten minutes. The sign-in is started again by itself, to
    where the person was going; the sign-in service, which has just seen them, sends them straight back."""
    asked = start(client, minutes_ago=11)
    with caplog.at_level("INFO", logger="suveryn.gateway"):
        r = come_back(client, kc, asked)
    assert (r.status_code, r.headers["location"]) == (303, "/auth/login?return_to=%2Fcases%2F42")
    assert kc.token_calls == []  # the late code was never exchanged: the ten minutes still hold
    assert "started again" in caplog.text and asked["state"] not in caplog.text
    again = client.get(r.headers["location"], follow_redirects=False)  # the browser follows
    asked_again = {k: v[0] for k, v in parse_qs(urlsplit(again.headers["location"]).query).items()}
    assert again.status_code == 303 and asked_again["state"] != asked["state"]
    r = come_back(client, kc, asked_again)
    assert (r.status_code, r.headers["location"]) == (303, "/cases/42")
    assert client.get("/v1/documents").status_code == 200


def test_a_sign_in_that_comes_back_late_twice_in_a_row_stops_at_the_sign_in_screen(client, kc, monkeypatch, caplog):
    """Started again once, never in a loop: here every sign-in is too late the moment it comes back, as with a
    clock that jumps. (A person who is late again ten minutes on is started again: the mark lasts two minutes.)"""
    from suveryn_api_gateway import auth

    asked = start(client, minutes_ago=11)
    again = client.get(come_back(client, kc, asked).headers["location"], follow_redirects=False)
    asked_again = {k: v[0] for k, v in parse_qs(urlsplit(again.headers["location"]).query).items()}
    with monkeypatch.context() as jumping, caplog.at_level("WARNING", logger="suveryn.gateway"):
        jumping.setattr(auth, "LOGIN_TTL_S", -1)
        assert refused(come_back(client, kc, asked_again))
    assert "twice in a row" in caplog.text and kc.token_calls == []
    # and from the sign-in screen an ordinary sign-in works: the mark of the second try is gone
    assert come_back(client, kc, start(client)).headers["location"] == "/cases/42"


@pytest.mark.parametrize("sent, logged", [
    ({"error": "access_denied", "state": "s"}, "with an error (access_denied)"),
    ({"error": "<script>alert(1)</script> SECRET"}, "with an error"),
    ({"code": "SECRET-CODE"}, "without a code or a state"),
    ({"state": "SECRET-STATE"}, "without a code or a state"),
    ({}, "without a code or a state"),
], ids=["cancelled at the sign-in service", "an error that isn't one of OAuth's names", "no state", "no code", "nothing"])
def test_a_way_back_without_what_it_needs_lands_on_the_sign_in_screen(client, caplog, sent, logged):
    start(client)
    with caplog.at_level("WARNING", logger="suveryn.gateway"):
        assert refused(client.get("/auth/callback", params=sent, follow_redirects=False))
    assert logged in caplog.text and "SECRET" not in caplog.text and "script" not in caplog.text


def test_a_late_login_cookie_with_a_state_that_isnt_its_own_starts_nothing_again(client, kc):
    """Only this browser's own login is started again: a crafted way back, sent to a browser that holds an old
    login cookie, lands on the sign-in screen like any other and asks the sign-in service nothing."""
    start(client, minutes_ago=11)
    assert refused(client.get("/auth/callback", params={"code": "x", "state": "not-this-logins-state"}, follow_redirects=False))
    assert kc.token_calls == []


def gone(r: httpx.Response, name: str) -> bool:
    """Whether the answer tells the browser to drop the cookie ``name``."""
    return any(c.startswith(f'{name}="";') or c.startswith(f"{name}=;") for c in r.headers.get_list("set-cookie")) and any(
        c.startswith(name) and "Max-Age=0" in c for c in r.headers.get_list("set-cookie"))


def test_the_cookies_of_a_sign_in_are_dropped_when_it_ends(client, kc):
    asked = start(client, minutes_ago=11)
    again = come_back(client, kc, asked)  # late: started again, with the once-only mark
    assert any(c.startswith("suveryn_sign_in_again=1") and "Max-Age=120" in c and "HttpOnly" in c for c in again.headers.get_list("set-cookie"))
    following = client.get(again.headers["location"], follow_redirects=False)
    asked_again = {k: v[0] for k, v in parse_qs(urlsplit(following.headers["location"]).query).items()}
    signed_in = come_back(client, kc, asked_again)
    assert signed_in.headers["location"] == "/cases/42" and gone(signed_in, LOGIN_COOKIE) and gone(signed_in, "suveryn_sign_in_again")
    # a way back that fails drops the mark, and leaves a sign-in under way in this browser alone
    under_way = start(client)
    failed = client.get("/auth/callback", params={"error": "access_denied"}, follow_redirects=False)
    assert refused(failed) and gone(failed, "suveryn_sign_in_again") and not gone(failed, LOGIN_COOKIE)
    assert come_back(client, kc, under_way).headers["location"] == "/cases/42"


def test_the_log_says_why_a_sign_in_failed_without_the_code_or_the_state(client, kc, caplog):
    asked = start(client)
    client.cookies.clear()
    with caplog.at_level("WARNING", logger="suveryn.gateway"):
        assert refused(client.get("/auth/callback", params={"code": "SECRET-CODE", "state": asked["state"]}, follow_redirects=False))
    assert "sign-in failed on the way back: this sign-in was started in another browser or tab" in caplog.text
    assert "SECRET-CODE" not in caplog.text and asked["state"] not in caplog.text


def test_state_can_be_used_only_once(client, kc):
    r = client.get("/auth/login", follow_redirects=False)
    q = {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}
    kc.codes["c1"] = {"nonce": q["nonce"], "challenge": q["code_challenge"]}
    assert client.get("/auth/callback", params={"code": "c1", "state": q["state"]}, follow_redirects=False).status_code == 303
    assert refused(client.get("/auth/callback", params={"code": "c1", "state": q["state"]}, follow_redirects=False))


@pytest.mark.parametrize("override", [{"nonce": "other"}, {"aud": "another-client"}, {"iss": "http://evil/realms/x"},
                                      {"exp": int(time.time()) - 3600}])
def test_bad_id_token_is_refused(client, kc, override):
    assert refused(sign_in(client, kc, **override))
    assert client.get("/v1/documents").status_code == 401


def bearer(c: TestClient, token: str) -> int:
    return c.get("/v1/documents", headers={"Authorization": f"Bearer {token}"}).status_code


def test_bearer_access_token_works_for_api_clients(client, kc):
    assert bearer(client, kc.tokens()["access_token"]) == 200


def test_forged_and_wrong_tokens_are_refused(client, kc):
    now = int(time.time())
    claims = {"iss": ISSUER, "sub": "u", "iat": now, "exp": now + 300, "azp": "suveryn-chat", "typ": "Bearer"}
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    assert bearer(client, kc.sign(claims, key=other_key)) == 401                     # wrong signature
    assert bearer(client, jwt.encode(claims, "s3cret", algorithm="HS256", headers={"kid": "k1"})) == 401  # HMAC
    unsigned = b64(json.dumps({"alg": "none", "kid": "k1"}).encode()) + "." + b64(json.dumps(claims).encode()) + "."
    assert bearer(client, unsigned) == 401                                            # alg none
    assert bearer(client, kc.sign({**claims, "azp": "other-client"})) == 401          # another client's token
    # another client's token that names the gateway as an audience (a Keycloak audience mapper): still that client's
    assert bearer(client, kc.sign({**claims, "azp": "other-client", "aud": ["suveryn-chat", "account"]})) == 401
    assert bearer(client, kc.sign({**claims, "iss": "http://evil/realms/suveryn"})) == 401
    assert bearer(client, kc.sign({**claims, "exp": now - 3600})) == 401              # expired
    assert bearer(client, kc.sign(claims, kid="unknown")) == 401
    assert bearer(client, "not-a-token") == 401


def test_bearer_tokens_are_refused_unless_switched_on(kc, monkeypatch, caplog):
    """An appliance accepts no bearer token: only the end-to-end stack turns them on (suveryn-tracker#142)."""
    from suveryn_api_gateway.app import ADMIN_ROLE
    off = replace(SETTINGS, bearer=False)
    auth = Authenticator(off, OIDCProvider(off, transport=httpx.MockTransport(kc.handler)))
    llm = LlamaServerClient(LLMSettings(base_url="http://llm"), transport=httpx.MockTransport(llm_transport))
    with TestClient(create_app(llm, documents=FakeDocuments(), load_documents=False, auth=auth)) as c:
        token = kc.tokens()["access_token"]
        with caplog.at_level("INFO", logger="suveryn.gateway"):
            assert bearer(c, token) == 401
        assert "bearer token refused: bearer tokens are not accepted" in caplog.text and token not in caplog.text
        admin = kc.tokens(over={"realm_access": {"roles": [ADMIN_ROLE]}})["access_token"]
        assert c.get("/v1/admin/users", headers={"Authorization": f"Bearer {admin}"}).status_code == 401
        sign_in(c, kc)
        assert c.get("/v1/documents").status_code == 200                              # the session still works
    monkeypatch.delenv("SUVERYN_AUTH_BEARER", raising=False)
    assert AuthSettings.from_env().bearer is False
    monkeypatch.setenv("SUVERYN_AUTH_BEARER", "on")
    assert AuthSettings.from_env().bearer is True


def test_changes_need_the_uis_own_origin(client, kc):
    sign_in(client, kc)
    assert ask(client, CHAT, {"Origin": "http://evil.example"}).status_code == 403
    assert ask(client, CHAT).status_code == 403  # no Origin header with a cookie
    assert ask(client, CHAT, {"Origin": PUBLIC}).status_code == 200
    assert client.get("/v1/documents", headers={"Origin": "http://evil.example"}).status_code == 200  # reads: SameSite


def test_tokens_are_refreshed_and_revocation_signs_out(client, kc):
    kc.expires_in = 10  # within the refresh margin: every request refreshes
    sign_in(client, kc)
    assert client.get("/v1/documents").status_code == 200
    assert kc.token_calls[-1]["grant_type"] == "refresh_token"
    kc.refresh_allowed = False  # an admin disabled the user or ended the session in Keycloak
    assert client.get("/v1/documents").status_code == 401
    kc.refresh_allowed = True
    assert client.get("/v1/documents").status_code == 401  # the session is gone for good


def test_a_sign_in_service_in_trouble_keeps_the_session_and_says_why(client, kc):
    """Pod check of cbccd38: with PostgreSQL stopped, Keycloak answers 500, which signed people out."""
    kc.expires_in = 10
    sign_in(client, kc)
    kc.down = True
    r = client.get("/v1/documents")
    assert r.status_code == 503 and r.json()["code"] == "auth.unavailable"
    me = client.get("/auth/me")
    assert me.status_code == 503 and me.json()["code"] == "auth.unavailable"
    kc.down = False
    assert client.get("/v1/documents").status_code == 200  # still signed in once it is back


def test_logout_ends_the_session_and_returns_keycloaks_logout_url(client, kc):
    sign_in(client, kc)
    r = client.post("/auth/logout", headers={"Origin": PUBLIC})
    url = urlsplit(r.json()["logout_url"])
    q = parse_qs(url.query)
    assert url.path.endswith("/protocol/openid-connect/logout")
    assert q["post_logout_redirect_uri"] == [f"{PUBLIC}/"] and q["id_token_hint"][0]
    assert client.get("/v1/documents").status_code == 401


def test_without_configuration_the_api_is_closed():
    llm = LlamaServerClient(LLMSettings(base_url="http://llm"), transport=httpx.MockTransport(llm_transport))
    app = create_app(llm, documents=FakeDocuments(), load_documents=False, auth=Authenticator(AuthSettings()))
    with TestClient(app) as c:
        assert c.get("/v1/documents").status_code == 401
        assert c.get("/auth/login").status_code == 503
        assert c.get("/health").json()["auth"]["status"] == "not_configured"


def test_sign_in_can_be_off_only_on_loopback(monkeypatch):
    monkeypatch.setenv("SUVERYN_AUTH", "off")
    check_auth_settings("127.0.0.1")
    with pytest.raises(SystemExit):
        check_auth_settings("0.0.0.0")


def test_the_gateway_warns_at_start_when_bearer_tokens_are_on(monkeypatch, capsys):
    """Bearer tokens on is for the end-to-end stack; on anything else it must be seen, not silent (#142 review)."""
    monkeypatch.delenv("SUVERYN_AUTH", raising=False)
    monkeypatch.delenv("SUVERYN_AUTH_BEARER", raising=False)
    check_auth_settings("127.0.0.1")
    assert "SUVERYN_AUTH_BEARER" not in capsys.readouterr().out
    monkeypatch.setenv("SUVERYN_AUTH_BEARER", "on")
    check_auth_settings("127.0.0.1")
    assert "warning: SUVERYN_AUTH_BEARER=on" in capsys.readouterr().out


def test_the_gateway_refuses_to_start_as_several_workers(monkeypatch):
    """Rate limits and jobs are in memory: two workers would each know half (review finding). Sessions aren't (#95)."""
    monkeypatch.delenv("WEB_CONCURRENCY", raising=False)
    check_one_process()
    monkeypatch.setenv("WEB_CONCURRENCY", "1")
    check_one_process()
    monkeypatch.setenv("WEB_CONCURRENCY", "2")
    with pytest.raises(SystemExit):
        check_one_process()


def test_both_clients_tokens_are_issued_for_the_admin_api():
    """suveryn-tracker#337: since Keycloak 26.8.2 (CVE-2026-19688) the Admin API refuses a token not issued for it
    (HTTP 401). The gateway asks it with the directory client's token (can Keycloak sign someone in: without it,
    sign-in counts as unavailable) and with an administrator's own, issued to the chat client (Administration ›
    Users, ``accounts.py``). Keycloak's own client scope ``kc-admin-api`` says the token is for the Admin API; both
    clients have it by default, beside the scopes a client gets when the file names none. What a person may do there
    is still their roles': the scope gives none."""
    for client in json.loads(REALM.read_text())["clients"]:
        assert client["defaultClientScopes"] == ["acr", "basic", "email", "profile", "roles", "web-origins", "kc-admin-api"], client["clientId"]


def test_dev_realm_allows_only_local_accounts_and_the_safe_flow():
    realm = json.loads(REALM.read_text())
    assert realm["displayName"] == "sūveryn"  # used mid-sentence ("Sign in to sūveryn"): lower case
    assert realm["identityProviders"] == [] and realm["identityProviderMappers"] == []  # no social/online IdPs
    assert realm["registrationAllowed"] is False and realm["bruteForceProtected"] is True
    assert realm["otpPolicyType"] == "totp" and "requiredActions" not in realm  # TOTP available, not forced
    assert "components" not in realm  # no LDAP hard-coded
    [chat, directory] = realm["clients"]
    assert chat["publicClient"] is False and "secret" not in chat
    assert chat["standardFlowEnabled"] and not chat["implicitFlowEnabled"] and not chat["directAccessGrantsEnabled"]
    assert not chat["serviceAccountsEnabled"] and chat["attributes"]["pkce.code.challenge.method"] == "S256"
    # suveryn-tracker#10: the directory client reads the office's accounts and nothing else: a service
    # account with view-users and view-realm only (read-only), no sign-in flow of its own, and no secret in the file. The only
    # account in the realm file is that service account: no human accounts hard-coded.
    assert directory["clientId"] == "suveryn-directory" and "secret" not in directory
    assert directory["serviceAccountsEnabled"] and not directory["standardFlowEnabled"]
    assert not directory["implicitFlowEnabled"] and not directory["directAccessGrantsEnabled"] and not directory["publicClient"]
    assert directory["redirectUris"] == []
    [service_account] = realm["users"]
    assert service_account["serviceAccountClientId"] == "suveryn-directory"
    assert service_account["clientRoles"] == {"realm-management": ["view-users", "view-realm"]}  # both read-only (avatars.md)
    # The client has fullScopeAllowed false, so its token carries only roles mapped to its scope: without
    # this mapping the token has no roles and Keycloak's admin API refuses the user list (403; the Pod
    # check of 5e9a539 found it on a fresh install).
    assert directory["fullScopeAllowed"] is False
    # and the chat client may use the person's own manage-account, to keep their language on their account (#128)
    assert realm["clientScopeMappings"] == {"realm-management": [{"client": "suveryn-directory", "roles": ["view-users", "view-realm"]}],
                                            "account": [{"client": "suveryn-chat", "roles": ["manage-account"]}]}
    # suveryn-tracker#7: the administrator role exists, nobody has it by default, and it reaches the
    # chat client's access token (the client has fullScopeAllowed false, so it must be mapped).
    from suveryn_api_gateway.app import ADMIN_ROLE
    assert [r["name"] for r in realm["roles"]["realm"]] == [ADMIN_ROLE]
    # Administration › Users (admin.md): an administrator manages the office's accounts with their own sign-in,
    # so the role carries the user rights and the sign-in events, and manage-realm for the office's two-step
    # setting, which changes the realm's browser flow (decision, 30 October). Nothing on the clients.
    # Mapped to the chat client's scope with the role itself, so they reach its token (checked with Keycloak 26.8).
    [admin_role] = realm["roles"]["realm"]
    assert admin_role["composite"] and admin_role["composites"] == {
        "client": {"realm-management": ["manage-users", "view-users", "view-realm", "view-events", "manage-realm"]}}
    assert chat["fullScopeAllowed"] is False
    assert realm["scopeMappings"] == [{"client": "suveryn-chat", "roles": [ADMIN_ROLE]}]
    # Users' last sign-in and Sign-ins and changes read Keycloak's events: on in development as in the appliance's
    # production realm (build_realm.py), kept 180 days, admin events without the changed representation.
    assert realm["eventsEnabled"] is True and realm["eventsExpiration"] == 180 * 24 * 3600
    assert realm["adminEventsEnabled"] is True and realm["adminEventsDetailsEnabled"] is False
    assert realm["attributes"] == {"adminEventsExpiration": str(180 * 24 * 3600)}


def test_the_dev_realm_asks_the_web_setups_password_minimum():
    """suveryn-tracker#222: the development realm asked 12 characters while the web setup and the appliance's realm ask
    setup-limits.json's password_min (15), so the end-to-end stack accepted passwords an appliance refuses."""
    import re
    from importlib.resources import files

    limits = json.loads((files("suveryn_harness") / "setup-limits.json").read_text(encoding="utf-8"))
    policy = json.loads(REALM.read_text())["passwordPolicy"]
    assert re.findall(r"\blength\((\d+)\)", policy) == [str(limits["password_min"])]
    assert "notUsername" in policy and "notEmail" in policy


def test_a_flood_of_unfinished_sign_ins_never_blocks_a_real_one(kc):
    """suveryn-tracker#14: unfinished sign-ins were kept in the gateway's memory (at most 1000), so a
    flood of /auth/login could refuse, and later evict, a real user's. Now the server keeps nothing:
    the sign-in travels in its own browser's encrypted cookie."""
    auth = Authenticator(SETTINGS, OIDCProvider(SETTINGS, transport=httpx.MockTransport(kc.handler)))
    llm = LlamaServerClient(LLMSettings(base_url="http://llm"), transport=httpx.MockTransport(llm_transport))
    app = create_app(llm, documents=FakeDocuments(), load_documents=False, auth=auth, rate_limits=RateLimits(sign_in=0))
    with TestClient(app) as user, TestClient(app) as flood:
        r = user.get("/auth/login", follow_redirects=False)  # a real user is on the Keycloak page...
        q = {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}
        for _ in range(2000):  # ...while someone else floods the sign-in
            assert flood.get("/auth/login", follow_redirects=False).status_code == 303
        kc.codes["real"] = {"nonce": q["nonce"], "challenge": q["code_challenge"]}
        assert user.get("/auth/callback", params={"code": "real", "state": q["state"]}, follow_redirects=False).status_code == 303
        assert user.get("/v1/documents").status_code == 200
    assert not hasattr(auth, "_pending")


def test_the_login_cookie_is_encrypted_and_cant_be_altered(client, kc):
    r = client.get("/auth/login", params={"return_to": "/private-path"}, follow_redirects=False)
    q = {k: v[0] for k, v in parse_qs(urlsplit(r.headers["location"]).query).items()}
    cookie = client.cookies[LOGIN_COOKIE]
    assert q["nonce"] not in cookie and "private-path" not in cookie  # not readable, not even base64
    raw = bytearray(base64.urlsafe_b64decode(cookie + "=" * (-len(cookie) % 4)))
    raw[20] ^= 1  # one bit changed
    # Replaced, not set beside the original: with two, which one the server reads depends on the HTTP client's order.
    client.cookies.delete(LOGIN_COOKIE)
    client.cookies.set(LOGIN_COOKIE, base64.urlsafe_b64encode(bytes(raw)).rstrip(b"=").decode())
    kc.codes["c"] = {"nonce": q["nonce"], "challenge": q["code_challenge"]}
    assert refused(client.get("/auth/callback", params={"code": "c", "state": q["state"]}, follow_redirects=False))
    assert kc.token_calls == []  # refused before the code was even exchanged


def test_a_login_cookie_from_another_server_or_too_old_is_refused(monkeypatch):
    from suveryn_api_gateway.auth import LoginSealer, PendingLogin

    login = PendingLogin("st", "verifier", "nonce", "/", time.time())
    assert LoginSealer("s3cret").open(LoginSealer("s3cret").seal(login)) == login
    assert LoginSealer("another-secret").open(LoginSealer("s3cret").seal(login)) is None  # key rotated
    for junk in (None, "", "x", "!!!", "a" * 5000):
        assert LoginSealer("s3cret").open(junk) is None


    auth = Authenticator(SETTINGS, OIDCProvider(SETTINGS, transport=httpx.MockTransport(FakeKeycloak().handler)))
    _, cookie = asyncio.run(auth.start_login("/"))
    state = LoginSealer("s3cret").open(cookie).state
    monkeypatch.setattr(time, "time", lambda real=time.time: real() + 11 * 60)
    with pytest.raises(AuthError, match="expired"):
        asyncio.run(auth.finish_login("code", state, cookie))


def test_sign_in_is_rate_limited_per_client_address(kc):
    auth = Authenticator(SETTINGS, OIDCProvider(SETTINGS, transport=httpx.MockTransport(kc.handler)))
    llm = LlamaServerClient(LLMSettings(base_url="http://llm"), transport=httpx.MockTransport(llm_transport))
    app = create_app(llm, documents=FakeDocuments(), load_documents=False, auth=auth, rate_limits=RateLimits(sign_in=3))
    with TestClient(app, client=("10.0.0.9", 1)) as flood, TestClient(app, client=("10.0.0.7", 1)) as other:
        assert [flood.get("/auth/login", follow_redirects=False).status_code for _ in range(4)] == [303, 303, 303, 429]
        r = flood.get("/auth/callback", params={"code": "x", "state": "y"})
        assert r.status_code == 429 and 1 <= int(r.headers["retry-after"]) <= 60
        assert other.get("/auth/login", follow_redirects=False).status_code == 303  # someone else isn't affected
        assert flood.get("/health").status_code in (200, 503)  # only sign-in is limited


def test_questions_and_uploads_are_rate_limited_per_user(kc):
    auth = Authenticator(SETTINGS, OIDCProvider(SETTINGS, transport=httpx.MockTransport(kc.handler)))
    llm = LlamaServerClient(LLMSettings(base_url="http://llm"), transport=httpx.MockTransport(llm_transport))
    class Uploads(FakeDocuments):
        def accept_upload(self, src, filename, owner, case_id=None):
            from suveryn_rag.service import Job
            return Job(id="job", filename=filename, owner=owner)  # the rag's own, so it is answered as on an appliance

    app = create_app(llm, documents=Uploads(), load_documents=False, auth=auth,
                     rate_limits=RateLimits(chat=2, uploads=1))
    alice = {"Authorization": f"Bearer {kc.tokens(over={'sub': 'alice'})['access_token']}"}
    bob = {"Authorization": f"Bearer {kc.tokens(over={'sub': 'bob'})['access_token']}"}
    with TestClient(app) as c:
        assert [ask(c, CHAT, alice).status_code for _ in range(3)] == [200, 200, 429]
        assert ask(c, CHAT, bob).status_code == 200  # per user
        assert c.get("/v1/documents", headers=alice).status_code == 200  # reading isn't limited
        assert ask(c, CHAT).status_code == 401  # not signed in: 401, not counted
        pdf = {"file": ("a.pdf", b"%PDF-1.4", "application/pdf")}
        assert [c.post("/v1/documents", files=pdf, headers=alice).status_code for _ in range(2)] == [202, 429]


def test_rate_limiter_window_and_memory_bound():
    from suveryn_api_gateway.ratelimit import RateLimiter

    lim = RateLimiter(2, window_s=60, max_keys=3)
    assert [lim.hit("a", now=t) for t in (0, 1, 2)] == [None, None, 58]
    assert lim.hit("a", now=60.5) is None  # the first one left the window
    for i in range(10):
        lim.hit(f"k{i}", now=100)
    assert len(lim._events) <= 3
    assert RateLimiter(0).hit("x") is None  # 0 = no limit


def test_sessions_do_not_keep_the_access_token():
    """Only its expiry is needed after verification; holding it would just be one more secret in memory."""
    from suveryn_api_gateway.auth import Session

    assert "access_token" not in Session.__dataclass_fields__


@pytest.mark.parametrize("host, status", [("127.0.0.1", 200), ("::1", 200), ("10.0.0.5", 403), ("192.168.1.20", 403)])
def test_sign_in_off_serves_only_this_machine(host, status):
    """SUVERYN_AUTH=off is refused on a network address by main.py, but bare uvicorn skips that check:
    the app itself now refuses clients that aren't on this machine."""
    llm = LlamaServerClient(LLMSettings(base_url="http://llm"), transport=httpx.MockTransport(llm_transport))
    with TestClient(create_app(llm, documents=FakeDocuments(), load_documents=False, auth=Authenticator.disabled()),
                    client=(host, 50000)) as c:
        assert c.get("/v1/documents").status_code == status
        assert c.get("/health").status_code in (200, 503)  # public endpoints stay public


def test_access_log_never_contains_the_sign_in_code():
    """Code review 2026-10: uvicorn logged /auth/callback?code=...&state=... in full."""
    import logging

    from suveryn_api_gateway.app import StripQueryString

    record = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, '%s - "%s %s HTTP/%s" %d', (
        "127.0.0.1:5000", "GET", "/auth/callback?state=abc&code=SECRET-CODE", "1.1", 303), None)
    assert StripQueryString().filter(record)
    assert "SECRET-CODE" not in record.getMessage() and "/auth/callback" in record.getMessage()
    assert any(isinstance(f, StripQueryString) for f in logging.getLogger("uvicorn.access").filters)


def test_a_jwks_key_without_a_kid_is_ignored(client, kc):
    """A key with no kid can't be matched by one, and must not sit under None, where a token
    without a kid header would find it."""
    now = int(time.time())
    claims = {"iss": ISSUER, "sub": "u", "iat": now, "exp": now + 300, "azp": "suveryn-chat", "typ": "Bearer"}
    jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(kc.key.public_key()))
    kc.keys_override = [{**jwk, "alg": "RS256", "use": "sig"}]  # no kid at all
    no_kid = jwt.encode(claims, kc.key, algorithm="RS256")        # no kid header either
    assert bearer(client, no_kid) == 401


def test_sign_in_status_notices_keycloak_stopping_and_coming_back(monkeypatch):
    """Round 2, finding 3: the discovery document is read once, so /health and Status said sign-in
    worked while Keycloak was stopped. They ask Keycloak again, at most every REACHABLE_TTL_S."""

    import suveryn_api_gateway.auth as auth_module

    kc = FakeKeycloak()
    auth = Authenticator(SETTINGS, OIDCProvider(SETTINGS, transport=httpx.MockTransport(kc.handler)))
    clock = [1000.0]
    monkeypatch.setattr(auth_module.time, "monotonic", lambda: clock[0])
    assert asyncio.run(auth.status())[0] == "ready"
    kc.stopped = True
    assert asyncio.run(auth.status())[0] == "ready"  # within the TTL: the last answer stands
    clock[0] += auth_module.REACHABLE_TTL_S
    state, detail = asyncio.run(auth.status())
    assert state == "unavailable" and "ConnectError" in detail
    kc.stopped = False
    clock[0] += auth_module.REACHABLE_TTL_S
    assert asyncio.run(auth.status())[0] == "ready"


def test_an_administrator_sees_the_office_name_and_the_sign_in_console(client, kc):
    from suveryn_api_gateway.app import ADMIN_ROLE
    from suveryn_api_gateway.cases import CaseSettings

    client.app.state.case_settings = CaseSettings().with_overrides({"office_name": "Notariaat Test"})
    sign_in(client, kc, realm_access={"roles": [ADMIN_ROLE]})
    me = client.get("/auth/me").json()
    assert me["admin"] and me["office_name"] == "Notariaat Test"
    assert me["admin_console_url"] == SETTINGS.issuer.replace("/realms/", "/admin/") + "/console/"


def test_the_admin_console_is_derived_from_the_issuer():
    """Administration › Users links to the sign-in service's own console (board B03)."""
    from suveryn_api_gateway.routes.signin import admin_console

    assert admin_console("https://notaris.local/idp/realms/suveryn") == "https://notaris.local/idp/admin/suveryn/console/"
    assert admin_console("http://localhost:8180/realms/suveryn") == "http://localhost:8180/admin/suveryn/console/"
    assert admin_console("https://notaris.local/idp") is None



def test_every_answer_of_auth_is_what_the_description_says(client, kc):
    """The chat UI's code for who is signed in and for signing out is generated from the description
    (suveryn-tracker#249): each answer, the refusals too, is checked against it and kept for the chat UI's tests."""
    from described import Checked, same_every_run

    check, tidy = Checked(client, "auth"), same_every_run()
    assert check("GET", "/auth/me", 401, keep="nobody").json()["code"] == "auth.signed_out"
    kc.expires_in = 10  # a session the sign-in service is asked about again soon
    sign_in(client, kc)
    me = check("GET", "/auth/me", 200, keep="me").json()
    assert (me["username"], me["admin"], me["cases_keep"], me["avatar"], me["admin_console_url"]) == ("notaris.test", False, "manual", None, None)
    kc.down = True  # the sign-in service can't be asked: that is said, and nobody is signed out for it
    assert check("GET", "/auth/me", 503, keep="sign_in_away").json()["code"] == "auth.unavailable"
    kc.down = False
    # the language menu (suveryn-tracker#128): kept on the account, only from the gateway's own pages, only a language
    # of the interface's; a sign-in service that won't keep it is said
    language = "/v1/me/language"
    assert check("PUT", language, 403, json={"language": "fr"}, headers={"Origin": "http://elsewhere.test"}).json()["code"] == "request.forbidden"
    assert check("PUT", language, 422, json={"language": "de"}, headers={"Origin": PUBLIC}).json()["code"] == "request.invalid"
    assert check("PUT", language, 204, keep="language_kept", json={"language": "fr"}, headers={"Origin": PUBLIC}).content == b""
    kc.account_status = 403
    assert check("PUT", language, 503, keep="language_refused", json={"language": "nl"}, headers={"Origin": PUBLIC}).json()["code"] == "account.language_refused"
    kc.account_status = 204
    # signing out: only from the gateway's own pages; it answers where the sign-in service ends its session too
    assert check("POST", "/auth/logout", 403, headers={"Origin": "http://elsewhere.test"}).json()["code"] == "request.forbidden"

    def same(body):  # the sign-in service's own token for this session
        tidy(body)
        body["logout_url"] = body["logout_url"].split("id_token_hint=")[0] + "id_token_hint=…"
    out = check("POST", "/auth/logout", 200, keep="signed_out", tidy=same, headers={"Origin": PUBLIC}).json()
    assert "/protocol/openid-connect/logout" in out["logout_url"]
    assert check("POST", "/auth/logout", 200, headers={"Origin": PUBLIC}).json()["logout_url"]  # again: nothing to end here
    assert check("GET", "/auth/me", 401).json()["code"] == "auth.signed_out"
    assert check("PUT", language, 401, json={"language": "fr"}, headers={"Origin": PUBLIC}).json()["code"] == "auth.signed_out"
    check.kept.check()
    assert {status for _, _, status in check.not_seen()} == {500}  # what nobody planned for
