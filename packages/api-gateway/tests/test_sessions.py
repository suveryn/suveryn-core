"""suveryn-tracker#95: sessions are kept in the gateway's database, so a restart signs nobody out (sessions.py).

The sign-in runs against the fake Keycloak of test_auth.py, with real RS256 tokens; the sessions are kept in the test
database (``SUVERYN_TEST_DATABASE_URL``). A "restart" is a new gateway (a new app, a new Authenticator, a new store)
on the same database, sent the cookie the first one gave.
"""

import asyncio
import hashlib
import json
import os
import time

import httpx
import psycopg
import pytest
from fastapi.testclient import TestClient
from suveryn_api_gateway.app import create_app
from suveryn_api_gateway.auth import Authenticator, OIDCProvider, Session, User
from suveryn_api_gateway.sessions import DatabaseSessions, MemorySessions, PgSessions, SessionSealer, SessionsUnavailable, id_hash
from suveryn_harness import LlamaServerClient, LLMSettings
from test_auth import PUBLIC, SETTINGS, FakeDocuments, FakeKeycloak, llm_transport, sign_in

URL = os.environ.get("SUVERYN_TEST_DATABASE_URL")
needs_db = pytest.mark.skipif(not URL, reason="SUVERYN_TEST_DATABASE_URL not set")
SECRET = SETTINGS.client_secret
COOKIE = "suveryn_session"


@pytest.fixture
def kc():
    return FakeKeycloak()


@pytest.fixture
def empty():
    """No session left over from another test."""
    with psycopg.connect(URL, autocommit=True) as conn:
        PgSessions(URL, SECRET).close()  # the table, if it's new
        conn.execute("DELETE FROM gateway_sessions")


def gateway(kc: FakeKeycloak, store=None, secret: str = SECRET) -> TestClient:
    """A gateway whose sessions are kept in ``store`` (a new one on the test database unless given)."""
    settings = SETTINGS if secret == SECRET else type(SETTINGS)(**{**SETTINGS.__dict__, "client_secret": secret})
    auth = Authenticator(settings, OIDCProvider(settings, transport=httpx.MockTransport(kc.handler)),
                         sessions=store if store is not None else PgSessions(URL, secret))
    llm = LlamaServerClient(LLMSettings(base_url="http://llm"), transport=httpx.MockTransport(llm_transport))
    return TestClient(create_app(llm, documents=FakeDocuments(), load_documents=False, auth=auth))


def rows() -> list[tuple]:
    with psycopg.connect(URL, autocommit=True) as conn:
        return conn.execute("SELECT id_hash, sub, sealed FROM gateway_sessions").fetchall()


@needs_db
def test_a_session_survives_a_restart(kc, empty):
    """The outcome: signed in, the gateway restarted, and the same cookie still opens the API and /auth/me."""
    with gateway(kc) as first:
        sign_in(first, kc)
        cookie = first.cookies.get(COOKIE)
        assert first.get("/v1/documents").status_code == 200
    with gateway(kc) as second:  # a new process: nothing of the first one's memory
        second.cookies.set(COOKIE, cookie)
        assert second.get("/v1/documents").status_code == 200
        me = second.get("/auth/me")
        assert me.status_code == 200 and me.json()["username"] and me.json()["name"]


@needs_db
def test_a_session_renewed_after_a_restart_keeps_working(kc, empty):
    """Its refresh token came through the restart sealed, and is still the one Keycloak takes."""
    kc.expires_in = 10  # within the refresh margin: every request refreshes
    with gateway(kc) as first:
        sign_in(first, kc)
        cookie = first.cookies.get(COOKIE)
    with gateway(kc) as second:
        second.cookies.set(COOKIE, cookie)
        assert second.get("/v1/documents").status_code == 200
        assert kc.token_calls[-1]["grant_type"] == "refresh_token"
        assert second.get("/v1/documents").status_code == 200  # and the renewed one too


@needs_db
def test_signing_out_ends_the_session_for_every_gateway(kc, empty):
    with gateway(kc) as first:
        sign_in(first, kc)
        cookie = first.cookies.get(COOKIE)
        assert first.post("/auth/logout", headers={"Origin": PUBLIC}).json()["logout_url"]
    assert rows() == []
    with gateway(kc) as second:
        second.cookies.set(COOKIE, cookie)
        assert second.get("/v1/documents").status_code == 401


@needs_db
def test_signing_an_account_out_everywhere_ends_all_its_sessions_at_once(kc, empty):
    """What an administrator's "sign out everywhere", switching an account off and deleting it do
    (``Authenticator.drop_user``, routes/users.py): every session of that account, whichever gateway gave it."""
    with gateway(kc) as first, gateway(kc) as second:
        sign_in(first, kc)
        sign_in(second, kc)
        assert len(rows()) == 2
        sub = rows()[0][1]
        assert asyncio.run(first.app.state.auth.drop_user(sub)) == 2
        assert rows() == []
        assert first.get("/v1/documents").status_code == 401 and second.get("/v1/documents").status_code == 401


@needs_db
def test_keycloak_refusing_a_refresh_ends_the_session_in_the_database(kc, empty):
    kc.expires_in = 10
    with gateway(kc) as c:
        sign_in(c, kc)
        kc.refresh_allowed = False  # an administrator ended it in Keycloak
        assert c.get("/v1/documents").status_code == 401
        assert rows() == []
        kc.refresh_allowed = True
        assert c.get("/v1/documents").status_code == 401  # gone for good


@needs_db
def test_the_database_holds_no_usable_cookie_and_no_readable_token(kc, empty):
    """The session id only as its hash; the tokens and the person's names sealed, bound to their row."""
    with gateway(kc) as c:
        sign_in(c, kc)
        cookie = c.cookies.get(COOKIE)
    [(row, sub, sealed)] = rows()
    assert bytes(row) == hashlib.sha256(cookie.encode()).digest() and cookie.encode() not in bytes(row)
    raw = bytes(sealed)
    store = PgSessions(URL, SECRET)
    session = store.get(cookie)
    assert session is not None and session.refresh_token and session.id_token
    for secret in (session.refresh_token, session.id_token, session.user.username, session.user.name):
        assert secret.encode() not in raw
    assert sub == session.user.sub  # Keycloak's id is in the clear: "sign out everywhere" needs it


@needs_db
def test_the_accounts_language_is_kept_with_the_session_and_an_older_one_opens_without(kc, empty):
    """suveryn-tracker#128: the language kept on the account outlives a restart with its session, sealed like the
    name; a session sealed before #128 holds none, and opens with none until its next renewal."""
    with gateway(kc) as first:
        sign_in(first, kc, locale="fr")
        cookie = first.cookies.get(COOKIE)
    with gateway(kc) as second:
        second.cookies.set(COOKIE, cookie)
        assert second.get("/auth/me").json()["language"] == "fr"
    sealer = SessionSealer(SECRET)
    older = a_session("user-older")
    row = id_hash(older.id)
    data = json.dumps({"u": "older", "n": "Older", "r": [], "i": "i", "t": "r"}).encode()  # as sealed before #128
    nonce = b"\x00" * 12
    sealed = nonce + sealer._aead.encrypt(nonce, data, sealer._bound(row, older.user.sub, older.access_expires, older.refresh_expires))
    assert sealer.open(row, sealed, older.user.sub, older.access_expires, older.refresh_expires)["language"] is None


@needs_db
def test_a_sealed_session_moved_to_another_row_or_altered_opens_nowhere(kc, empty):
    with gateway(kc) as c:
        sign_in(c, kc)
        mine = c.cookies.get(COOKIE)
        sign_in(c, kc)
        theirs = c.cookies.get(COOKIE)
    with psycopg.connect(URL, autocommit=True) as conn:
        conn.execute("UPDATE gateway_sessions SET sealed = (SELECT sealed FROM gateway_sessions WHERE id_hash = %s) "
                     "WHERE id_hash = %s", (id_hash(theirs), id_hash(mine)))
    assert PgSessions(URL, SECRET).get(mine) is None  # someone else's sealed tokens don't open under my row
    with psycopg.connect(URL, autocommit=True) as conn:
        conn.execute("UPDATE gateway_sessions SET sealed = set_byte(sealed, 20, (get_byte(sealed, 20) + 1) %% 256) "
                     "WHERE id_hash = %s", (id_hash(theirs),))
    assert PgSessions(URL, SECRET).get(theirs) is None


@needs_db
def test_rotating_the_client_secret_ends_every_session(kc, empty):
    with gateway(kc) as c:
        sign_in(c, kc)
        cookie = c.cookies.get(COOKIE)
    with gateway(kc, secret="a-new-s3cret") as c:
        c.cookies.set(COOKIE, cookie)
        assert c.get("/v1/documents").status_code == 401
    assert rows() == []  # it went the first time it was asked for


def a_session(sub: str, expires_in: float = 1800, seen: float | None = None) -> Session:
    import secrets

    now = time.time()
    return Session(id=secrets.token_urlsafe(32), user=User(sub=sub, username=sub, name=sub.upper()), id_token="i",
                   access_expires=now + min(expires_in, 300), refresh_token="r", refresh_expires=now + expires_in,
                   last_seen=seen if seen is not None else now)


def stores():
    yield MemorySessions()
    if URL:
        yield PgSessions(URL, SECRET)


@pytest.mark.parametrize("store", list(stores()), ids=lambda s: type(s).__name__)
def test_the_cap_holds_even_while_every_session_is_valid(store):
    """Review finding (kept from the memory-only sessions): pruning only the expired let the sessions grow past the cap
    while every one was still valid. The expired go first, then the least recently seen."""
    if isinstance(store, PgSessions):
        store._execute("DELETE FROM gateway_sessions")
    now = time.time()
    first = a_session("u1", seen=now - 30)
    store.add(first, 3)
    later = [a_session("u2", seen=now - 20), a_session("u3", seen=now - 10)]
    for s in later:
        store.add(s, 3)
    assert len(store) == 3
    first.last_seen = now  # seen again: it isn't the one to go
    store.touch(first)
    fourth = a_session("u4")
    store.add(fourth, 3)
    assert len(store) == 3 and first.id in store and fourth.id in store
    assert later[0].id not in store  # the least recently seen went


@pytest.mark.parametrize("store", list(stores()), ids=lambda s: type(s).__name__)
def test_expired_sessions_are_removed(store):
    if isinstance(store, PgSessions):
        store._execute("DELETE FROM gateway_sessions")
    kept, gone = a_session("u2"), a_session("u1", expires_in=-1)
    store.add(kept, 10)
    store.add(gone, 10)  # expired the moment it is kept: the sweep takes it out
    assert store.purge() == 1
    assert gone.id not in store and kept.id in store
    store.add(a_session("u3", expires_in=-1), 10)
    store.add(a_session("u4"), 10)  # making room also takes the expired out
    assert len(store) == 2


def test_without_a_database_the_sessions_stay_in_memory(kc):
    """Development: no database, so a restart signs everyone out there, as before."""
    with gateway(kc, store=MemorySessions()) as c:
        assert c.app.state.auth.in_memory
        sign_in(c, kc)
        assert c.get("/v1/documents").status_code == 200
    auth = Authenticator(SETTINGS)
    assert auth.in_memory


@needs_db
def test_the_gateway_keeps_its_sessions_in_its_database_when_it_has_one(kc, empty, monkeypatch):
    """The app's own choice at start (app.py): a database configured, so the database's store."""
    monkeypatch.setenv("SUVERYN_DATABASE_URL", URL)
    for name in ("SUVERYN_CONVERSATIONS_DATABASE_URL", "SUVERYN_USAGE_DATABASE_URL", "SUVERYN_CASES_DATABASE_URL"):
        monkeypatch.delenv(name, raising=False)
    auth = Authenticator(SETTINGS, OIDCProvider(SETTINGS, transport=httpx.MockTransport(kc.handler)))
    llm = LlamaServerClient(LLMSettings(base_url="http://llm"), transport=httpx.MockTransport(llm_transport))
    with TestClient(create_app(llm, documents=FakeDocuments(), auth=auth)) as c:
        assert not auth.in_memory and isinstance(auth.sessions, DatabaseSessions)
        sign_in(c, kc)
        assert c.get("/v1/documents").status_code == 200
        assert len(rows()) == 1


def test_a_database_that_cant_be_reached_isnt_a_sign_out(kc):
    """The person may well be signed in: they are told the database is down, never that their session ended."""
    def down():
        raise psycopg.OperationalError("connection refused")

    with gateway(kc, store=DatabaseSessions(down)) as c:
        c.cookies.set(COOKIE, "a-session-id")
        r = c.get("/v1/documents")
        assert r.status_code == 503 and r.json()["code"] == "system.database_unavailable"
        me = c.get("/auth/me")
        assert me.status_code == 503 and me.json()["code"] == "system.database_unavailable"
        # a sign-in that comes back meanwhile lands on the sign-in screen, which then asks /auth/me
        r = sign_in(c, kc)
        assert (r.status_code, r.headers["location"]) == (303, "/?sign_in=failed")
    with pytest.raises(SessionsUnavailable):
        DatabaseSessions(down).get("x")


@needs_db
def test_a_database_that_stops_after_the_start_isnt_a_sign_out_either(kc, empty):
    """PostgreSQL restarting while the gateway runs. A session this gateway read lately keeps working until its access
    token runs out, as it did when sessions lived in memory: an administrator can still open Status, which says the
    database is down. After that, the answer is that the database is down, never that the session ended."""
    with gateway(kc, store=DatabaseSessions(lambda: PgSessions(URL, SECRET))) as c:
        sign_in(c, kc)
        assert c.get("/v1/documents").status_code == 200
        store = c.app.state.auth.sessions._get()
        working = store._execute

        def fails(*args):
            raise psycopg.OperationalError("the server closed the connection")

        store._execute = fails
        assert c.get("/v1/documents").status_code == 200  # still signed in, nothing renewed or written
        assert c.get("/auth/me").status_code == 200
        for s in c.app.state.auth._recent.values():
            s.access_expires = time.time()  # the access token has run out meanwhile
        r = c.get("/v1/documents")
        assert r.status_code == 503 and r.json()["code"] == "system.database_unavailable"
        store._execute = working  # the database is back: the same session, renewed
        assert c.get("/v1/documents").status_code == 200


@needs_db
def test_a_session_ended_while_the_database_was_up_isnt_kept_alive_by_the_copy(kc, empty):
    """The copy kept for an outage is forgotten the moment a session ends, so an outage right after "sign out
    everywhere" doesn't bring it back."""
    with gateway(kc, store=DatabaseSessions(lambda: PgSessions(URL, SECRET))) as c:
        sign_in(c, kc)
        assert c.get("/v1/documents").status_code == 200
        auth = c.app.state.auth
        asyncio.run(auth.drop_user(rows()[0][1]))
        assert not auth._recent
        store = auth.sessions._get()

        def fails(*args):
            raise psycopg.OperationalError("the server closed the connection")

        store._execute = fails
        r = c.get("/v1/documents")
        assert r.status_code == 503 and r.json()["code"] == "system.database_unavailable"


@needs_db
def test_the_first_sign_in_after_postgresql_restarts_works(kc, empty):
    """Review of #95: a transaction can't tell PostgreSQL closed its connection until it uses it, so the first sign-in
    after a database restart failed. The store tries once more, on a new connection. The connection is ended here the
    way a restart ends it."""
    with gateway(kc, store=DatabaseSessions(lambda: PgSessions(URL, SECRET))) as c:
        sign_in(c, kc)
        store = c.app.state.auth.sessions._get()
        with psycopg.connect(URL, autocommit=True) as conn:
            conn.execute("SELECT pg_terminate_backend(%s)", (store._conn.info.backend_pid,))
        other = TestClient(c.app)  # a fresh browser: its sign-in is the first thing to use the store again
        r = sign_in(other, kc)
        assert r.status_code == 303 and r.headers["location"] == "/"
        assert other.get("/v1/documents").status_code == 200


@needs_db
def test_signing_out_while_the_database_is_down_signs_out(kc, empty):
    """Review of #95: the sign-out failed with the database down, the cookie stayed, and the session came back with
    the database. Now it ends here at once, the browser's cookie goes, and the database's row goes once it is back."""
    with gateway(kc, store=DatabaseSessions(lambda: PgSessions(URL, SECRET))) as c:
        sign_in(c, kc)
        cookie = c.cookies.get(COOKIE)
        assert c.get("/v1/documents").status_code == 200
        store = c.app.state.auth.sessions._get()
        working = store._execute

        def fails(*args):
            raise psycopg.OperationalError("the server closed the connection")

        store._execute = fails
        r = c.post("/auth/logout", headers={"Origin": PUBLIC})
        assert r.status_code == 200 and r.json()["logout_url"]  # Keycloak's sign-out too, from the copy's ID token
        assert COOKIE in r.headers.get("set-cookie", "") and "Max-Age=0" in r.headers["set-cookie"]
        c.cookies.set(COOKIE, cookie)  # the same cookie, kept by someone
        assert c.get("/v1/documents").status_code == 401
        store._execute = working  # the database is back
        assert c.get("/v1/documents").status_code == 401
        assert rows() == []


@needs_db
def test_an_account_signed_out_everywhere_during_an_outage_stays_signed_out(kc, empty):
    with gateway(kc, store=DatabaseSessions(lambda: PgSessions(URL, SECRET))) as c:
        sign_in(c, kc)
        sub = rows()[0][1]
        store = c.app.state.auth.sessions._get()
        working = store._execute

        def fails(*args):
            raise psycopg.OperationalError("the server closed the connection")

        store._execute = fails
        assert asyncio.run(c.app.state.auth.drop_user(sub)) == 0  # not yet in the database
        r = c.get("/v1/documents")
        assert r.status_code == 503 and r.json()["code"] == "system.database_unavailable"  # never the ended session
        store._execute = working
        assert c.get("/v1/documents").status_code == 401  # ended in the database first thing
        assert rows() == []


@needs_db
@pytest.mark.parametrize("change", ["sub = 'someone-else'", "access_expires = access_expires + 86400",
                                    "refresh_expires = refresh_expires + 86400"])
def test_a_row_whose_person_or_times_were_changed_opens_nowhere(kc, empty, change):
    """Review of #95: the person's id and the times are in the clear, so the sealed value is bound to them too; someone
    who can write to the database can't make a session someone else's, or make it outlive its renewal."""
    with gateway(kc) as c:
        sign_in(c, kc)
        cookie = c.cookies.get(COOKIE)
    with psycopg.connect(URL, autocommit=True) as conn:
        conn.execute(f"UPDATE gateway_sessions SET {change}")
    assert PgSessions(URL, SECRET).get(cookie) is None
    assert rows() == []


def test_a_read_that_began_before_an_ending_isnt_kept_for_an_outage(kc):
    """Review of #95: a request that read a session while it was being ended put it back in the copy kept for an outage."""
    auth = Authenticator(SETTINGS, sessions=DatabaseSessions(lambda: None))
    s = a_session("u1")
    read_at = time.time()
    auth._forget(sub="u1")  # ended meanwhile
    auth._remember(s, read_at)
    assert s.id not in auth._recent
    auth._remember(s, time.time() + 1)  # read after the ending: a new sign-in of the same person is kept
    assert s.id in auth._recent


def test_cookies_that_match_no_session_leave_nothing_behind(kc):
    """Review of #95: every made-up cookie was noted as an ending, and every request scanned the notes; someone sending
    junk cookies made the gateway slower and slower. Only an ending is noted now, and a sign-out during an outage
    queues only a session this gateway knows."""
    def down():
        raise psycopg.OperationalError("connection refused")

    with gateway(kc, store=MemorySessions()) as c:
        for i in range(200):
            c.cookies.set(COOKIE, f"made-up-{i}")
            assert c.get("/v1/documents").status_code == 401
        assert not c.app.state.auth._ended
    with gateway(kc, store=DatabaseSessions(down)) as c:
        for i in range(50):
            c.cookies.set(COOKIE, f"made-up-{i}")
            assert c.post("/auth/logout", headers={"Origin": PUBLIC}).status_code == 200
        assert not c.app.state.auth._ending


@needs_db
def test_a_new_sign_in_after_an_outage_ending_is_kept(kc, empty):
    """An account signed out everywhere during an outage: its old sessions go once the database is back, before a new
    sign-in is kept, so the new one isn't taken with them."""
    with gateway(kc, store=DatabaseSessions(lambda: PgSessions(URL, SECRET))) as c:
        sign_in(c, kc)
        sub = rows()[0][1]
        store = c.app.state.auth.sessions._get()
        working = store._execute

        def fails(*args):
            raise psycopg.OperationalError("the server closed the connection")

        store._execute = fails
        asyncio.run(c.app.state.auth.drop_user(sub))
        store._execute = working
        again = TestClient(c.app)  # the same person signs in again, first thing after the outage
        sign_in(again, kc)
        assert again.get("/v1/documents").status_code == 200
        assert again.get("/v1/documents").status_code == 200
        assert len(rows()) == 1
