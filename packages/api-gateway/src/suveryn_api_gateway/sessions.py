"""Where a signed-in browser's session is kept (suveryn-tracker#95).

The browser holds only an opaque session id in an HttpOnly cookie (``auth.py``); the session behind it, with the
tokens the gateway renews the sign-in with, is kept here. Two stores answer the same calls:

- ``PgSessions``, in the gateway's own PostgreSQL database (``gateway_sessions``), whenever the gateway has one:
  a restart, and so every update, leaves everyone signed in. (The gateway still runs as one process: its copy of
  recent sessions for an outage, and its renewal locks, are its own; ``main.py``.)
- ``MemorySessions``, in this process's memory, without a database (development only): a restart signs everyone
  out there, as before.

What the database holds, and what it doesn't (OWASP's Session Management Cheat Sheet):

- The session id only as its SHA-256 hash: a copy of the table, or a backup of it, gives no cookie that works.
- The person's name, username and roles, the ID token and the refresh token sealed together with AES-256-GCM, under
  a key derived from the gateway's client secret (HKDF-SHA256 with its own label, as the login cookie's), never
  stored. Each sealed value is bound to what its row says in the clear (the row's hash, the person's id and the
  expiry times are its associated data): moved to another row, or with its id or times changed, it opens nowhere. Rotating the client secret ends every session: they can't be opened any more, and each one goes the
  first time it is asked for, as the sign-ins in progress already end.
- In the clear, and bound as above: Keycloak's id of the person (``sub``), so an administrator's "sign out
  everywhere" or switching an account off ends its sessions at once, and the times a session expires. Also when it
  was last seen, which only orders the sessions for the cap.

Never logged: a session id, its hash, a token. A database that can't be reached raises ``SessionsUnavailable``,
which the gateway answers as the database being down, never as the person having been signed out.
"""

import hashlib
import json
import logging
import secrets
import threading
import time
from dataclasses import dataclass, field

import psycopg
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from .db import PgStore

log = logging.getLogger("suveryn.gateway")

class SessionsUnavailable(Exception):
    """The database that keeps the sessions can't be reached (stopped, restarting). Not a sign-out: the session may
    well be there, and the next request asks again."""


@dataclass(frozen=True)
class User:
    """Who is signed in. ``sub`` is Keycloak's stable user id."""

    sub: str
    username: str
    name: str
    roles: tuple[str, ...] = ()
    # The interface language kept on the account (Keycloak's ``locale``, from the tokens; suveryn-tracker#128), one of
    # the product's languages, or None while the person has chosen none.
    language: str | None = None


@dataclass
class Session:
    """A signed-in browser. Tokens never leave the gateway.

    The access token itself is not kept: it is verified when issued (and at each refresh) and only
    its expiry matters afterwards, so holding it would only add a secret.
    """

    id: str
    user: User
    id_token: str  # sent as id_token_hint when signing out of Keycloak
    access_expires: float
    refresh_token: str | None
    refresh_expires: float | None
    last_seen: float = field(default_factory=time.time)  # for the cap: the least recently seen go first

    @property
    def expires(self) -> float:
        """When the session can't be renewed any more: its refresh token's end, else its access token's."""
        return self.refresh_expires or self.access_expires


def id_hash(session_id: str) -> bytes:
    """What the database keeps instead of the session id. A random 256-bit id needs no salt or slow hash: there is
    nothing to guess."""
    return hashlib.sha256(session_id.encode()).digest()


class MemorySessions:
    """The sessions in this process's memory: without a database (development). A restart signs everyone out."""

    def __init__(self) -> None:
        self._by_id: dict[str, Session] = {}

    def __len__(self) -> int:
        return len(self._by_id)

    def __contains__(self, session_id: object) -> bool:
        return session_id in self._by_id

    def get(self, session_id: str) -> Session | None:
        return self._by_id.get(session_id)

    def add(self, session: Session, cap: int) -> None:
        """Keep ``session``, making room under ``cap`` first: the expired sessions go, then (still full) the least
        recently seen, so the store can't grow without bound while every session is still valid."""
        self.purge()
        if len(self._by_id) >= cap:
            for sid in sorted(self._by_id, key=lambda i: self._by_id[i].last_seen)[:len(self._by_id) - cap + 1]:
                del self._by_id[sid]
        self._by_id[session.id] = session

    def save(self, session: Session) -> None:
        if session.id in self._by_id:  # one that ended meanwhile stays ended
            self._by_id[session.id] = session

    def touch(self, session: Session) -> None:
        self.save(session)

    def delete(self, session_id: str) -> Session | None:
        return self._by_id.pop(session_id, None)

    def delete_user(self, sub: str) -> int:
        ended = [sid for sid, s in self._by_id.items() if s.user.sub == sub]
        for sid in ended:
            del self._by_id[sid]
        return len(ended)

    def purge(self) -> int:
        now = time.time()
        expired = [sid for sid, s in self._by_id.items() if s.expires < now]
        for sid in expired:
            del self._by_id[sid]
        return len(expired)


class SessionSealer:
    """Seals what a session row must not hold in the clear: the person's name, username and roles, the ID token and
    the refresh token (AES-256-GCM). The key is derived from the client secret (HKDF-SHA256 with its own label, never
    the login cookie's key) and never stored."""

    LABEL = b"suveryn session v1"

    def __init__(self, client_secret: str):
        if not client_secret:
            raise ValueError("a client secret is needed to protect the sessions")
        key = HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=self.LABEL).derive(client_secret.encode())
        self._aead = AESGCM(key)

    def _bound(self, row: bytes, sub: str, access_expires: float, refresh_expires: float | None) -> bytes:
        """The associated data: what the row says in the clear, which the sealed value is bound to."""
        return self.LABEL + row + json.dumps([sub, repr(float(access_expires)),
                                              None if refresh_expires is None else repr(float(refresh_expires))]).encode()

    def seal(self, row: bytes, s: Session) -> bytes:
        nonce = secrets.token_bytes(12)
        data = json.dumps({"u": s.user.username, "n": s.user.name, "r": list(s.user.roles), "l": s.user.language,
                           "i": s.id_token, "t": s.refresh_token}).encode()
        return nonce + self._aead.encrypt(nonce, data, self._bound(row, s.user.sub, s.access_expires, s.refresh_expires))

    def open(self, row: bytes, sealed: bytes, sub: str, access_expires: float, refresh_expires: float | None) -> dict | None:
        """The sealed values of ``row``, or None if they were made with another key (the client secret rotated),
        belong to another row, were altered, or the row's person or times were changed."""
        try:
            d = json.loads(self._aead.decrypt(sealed[:12], sealed[12:], self._bound(row, sub, access_expires, refresh_expires)))
            return {"username": str(d["u"]), "name": str(d["n"]), "roles": tuple(str(r) for r in d["r"]),
                    # a session sealed before suveryn-tracker#128 has no language: none until its next renewal
                    "language": d["l"] if isinstance(d.get("l"), str) else None,
                    "id_token": str(d["i"]), "refresh_token": d["t"] if isinstance(d["t"], str) else None}
        except (InvalidTag, ValueError, KeyError, TypeError):
            return None


SCHEMA = """
CREATE TABLE IF NOT EXISTS gateway_sessions (
    id_hash          bytea PRIMARY KEY,
    sub              text NOT NULL,
    sealed           bytea NOT NULL,
    access_expires   double precision NOT NULL,
    refresh_expires  double precision,
    last_seen        double precision NOT NULL
);
CREATE INDEX IF NOT EXISTS gateway_sessions_sub ON gateway_sessions (sub);
CREATE INDEX IF NOT EXISTS gateway_sessions_last_seen ON gateway_sessions (last_seen);
"""

_COLUMNS = "sub, sealed, access_expires, refresh_expires, last_seen"


class PgSessions(PgStore):
    """The sessions in the gateway's PostgreSQL database (``gateway_sessions``): they outlive a restart."""

    schema = SCHEMA

    def __init__(self, database_url: str, client_secret: str):
        self._sealer = SessionSealer(client_secret)
        super().__init__(database_url)

    def _session(self, session_id: str, row: bytes, r: tuple) -> Session | None:
        sub, sealed, access_expires, refresh_expires, last_seen = r
        opened = self._sealer.open(row, bytes(sealed), sub, access_expires, refresh_expires)
        if opened is None:
            return None
        return Session(id=session_id, user=User(sub=sub, username=opened["username"], name=opened["name"],
                                                roles=opened["roles"], language=opened["language"]),
                       id_token=opened["id_token"], access_expires=access_expires, refresh_token=opened["refresh_token"],
                       refresh_expires=refresh_expires, last_seen=last_seen)

    def __len__(self) -> int:
        return self._execute("SELECT count(*) FROM gateway_sessions").fetchone()[0]

    def __contains__(self, session_id: object) -> bool:
        return isinstance(session_id, str) and self._execute(
            "SELECT 1 FROM gateway_sessions WHERE id_hash = %s", (id_hash(session_id),)).fetchone() is not None

    def get(self, session_id: str) -> Session | None:
        row = id_hash(session_id)
        r = self._execute(f"SELECT {_COLUMNS} FROM gateway_sessions WHERE id_hash = %s", (row,)).fetchone()
        if r is None:
            return None
        session = self._session(session_id, row, r)
        if session is None:  # another key (the client secret rotated), or the row was changed: it has ended
            self._execute("DELETE FROM gateway_sessions WHERE id_hash = %s", (row,))
        return session

    def add(self, session: Session, cap: int) -> None:
        """Keep ``session``, making room under ``cap`` first, as ``MemorySessions.add`` does."""
        row, now = id_hash(session.id), time.time()
        with self.transaction():
            self._execute("DELETE FROM gateway_sessions WHERE coalesce(refresh_expires, access_expires) < %s", (now,))
            n = self._execute("SELECT count(*) FROM gateway_sessions").fetchone()[0]
            if n >= cap:
                self._execute("DELETE FROM gateway_sessions WHERE id_hash IN (SELECT id_hash FROM gateway_sessions "
                              "ORDER BY last_seen LIMIT %s)", (n - cap + 1,))
            self._execute(f"INSERT INTO gateway_sessions (id_hash, {_COLUMNS}) VALUES (%s, %s, %s, %s, %s, %s)",
                          (row, session.user.sub, self._sealer.seal(row, session), session.access_expires,
                           session.refresh_expires, session.last_seen))

    def save(self, session: Session) -> None:
        """The session's new tokens and times; one that ended meanwhile stays ended."""
        row = id_hash(session.id)
        self._execute("UPDATE gateway_sessions SET sealed = %s, access_expires = %s, refresh_expires = %s, "
                      "last_seen = %s WHERE id_hash = %s",
                      (self._sealer.seal(row, session), session.access_expires, session.refresh_expires,
                       session.last_seen, row))

    def touch(self, session: Session) -> None:
        self._execute("UPDATE gateway_sessions SET last_seen = %s WHERE id_hash = %s",
                      (session.last_seen, id_hash(session.id)))

    def delete(self, session_id: str) -> Session | None:
        row = id_hash(session_id)
        r = self._execute(f"DELETE FROM gateway_sessions WHERE id_hash = %s RETURNING {_COLUMNS}", (row,)).fetchone()
        return None if r is None else self._session(session_id, row, r)

    def delete_user(self, sub: str) -> int:
        return self._execute("DELETE FROM gateway_sessions WHERE sub = %s", (sub,)).rowcount

    def purge(self) -> int:
        return self._execute("DELETE FROM gateway_sessions WHERE coalesce(refresh_expires, access_expires) < %s",
                             (time.time(),)).rowcount


class DatabaseSessions:
    """``PgSessions``, connected on first use and again after a failure. Every call raises ``SessionsUnavailable``
    while the database can't be reached; the next call tries again (``db.PgStore`` reconnects)."""

    def __init__(self, connect):
        self._connect = connect
        self._store: PgSessions | None = None
        self._lock = threading.Lock()

    def _get(self) -> PgSessions:
        if self._store is None:
            with self._lock:
                if self._store is None:
                    try:
                        self._store = self._connect()
                    except psycopg.Error as e:
                        log.error("session store unavailable: %s", type(e).__name__)
                        raise SessionsUnavailable("the database that keeps the sessions can't be reached") from e
        return self._store

    def _call(self, name: str, *args):
        """Once more if the first try finds the connection dead: a transaction can't tell PostgreSQL closed it (a
        restart) until it uses it, and the next try reconnects (``db.PgStore``). The first sign-in after a database
        restart failed without this (review of #95)."""
        for attempt in (1, 2):
            try:
                return getattr(self._get(), name)(*args)
            except psycopg.OperationalError as e:
                if attempt == 2:
                    log.error("session store unavailable: %s", type(e).__name__)
                    raise SessionsUnavailable("the database that keeps the sessions can't be reached") from e

    def __len__(self) -> int:
        return self._call("__len__")

    def __contains__(self, session_id: object) -> bool:
        return self._call("__contains__", session_id)

    def get(self, session_id: str) -> Session | None:
        return self._call("get", session_id)

    def add(self, session: Session, cap: int) -> None:
        self._call("add", session, cap)

    def save(self, session: Session) -> None:
        self._call("save", session)

    def touch(self, session: Session) -> None:
        self._call("touch", session)

    def delete(self, session_id: str) -> Session | None:
        return self._call("delete", session_id)

    def delete_user(self, sub: str) -> int:
        return self._call("delete_user", sub)

    def purge(self) -> int:
        return self._call("purge")
