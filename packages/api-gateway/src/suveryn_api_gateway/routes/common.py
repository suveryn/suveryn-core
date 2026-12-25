"""What the route modules share: the caller, the scope, the stores, and the stand-ins for
``suveryn_rag`` when it isn't installed (the gateway runs without documents then)."""

import asyncio
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from fastapi import FastAPI, Request
from suveryn_harness.messages import Problem
from fastapi.concurrency import run_in_threadpool

from ..auth import Authenticator
from ..cases import Case, CaseSettings, CaseStore, Principal, may
from ..conversations import ConversationStore
from ..description import Answer
from ..directory import DirectoryUnavailable, Person
from ..usage import UsageStore
from suveryn_limits import limits
from ..settings import GatewaySettings

try:  # document handling is optional (suveryn-rag is installed on the GPU machine only)
    from suveryn_rag.service import (
        MAX_UPLOAD_BYTES,
        DocumentNotFound,
        SearchUnavailable,
        UploadRejected,
        holds_documents,
    )
    from suveryn_rag.journal import flush_journal
    from suveryn_rag.store import Scope
except ImportError:
    flush_journal = None
    MAX_UPLOAD_BYTES = limits.upload.file_bytes

    def holds_documents(filename: str | None) -> bool:  # stand-in; without suveryn-rag nothing is uploaded
        return False

    @dataclass(frozen=True)
    class Scope:  # stand-in with the same shape; without suveryn-rag it only names where conversations are
        owner: str | None = None
        case_id: uuid.UUID | None = None

        @classmethod
        def personal(cls, owner):
            return cls(owner=owner)

        @classmethod
        def case(cls, case_id):
            return cls(case_id=case_id)

    class DocumentNotFound(LookupError):  # stand-in; never raised without suveryn-rag
        pass

    class SearchUnavailable(RuntimeError):  # stand-in; never raised without suveryn-rag
        pass

    class UploadRejected(ValueError):  # stand-in; never raised without suveryn-rag
        pass
        status = 415

__all__ = ["MAX_UPLOAD_BYTES", "DocumentNotFound", "Scope", "SearchUnavailable", "UploadRejected"]

log = logging.getLogger("suveryn.gateway")

ADMIN_ROLE = "suveryn-admin"  # Keycloak realm role for the administration page (usage per user, rates)
LOCAL_OWNER = "local-dev"  # owner of documents when sign-in is off (SUVERYN_AUTH=off, loopback only)


class StoreStatus(Answer):
    """State of a database-backed feature (saved conversations, token usage): "ready", "failed"
    (database unreachable) or "unavailable" (no database configured)."""

    status: Literal["ready", "failed", "unavailable"]
    detail: str | None = None


class Database:
    """A database-backed store (conversations, token usage), connected on first use and again after a failure.

    ``store`` is an injected store (tests); otherwise ``connect`` makes one, and is None when no
    database is configured.
    """

    def __init__(self, name: str, store=None, connect: Callable[[], object] | None = None):
        self.name, self.store, self.connect, self.error = name, store, connect, None

    @property
    def configured(self) -> bool:
        return self.store is not None or self.connect is not None

    def get(self):
        """The store, or None if there is no database or it can't be reached (``error`` says why)."""
        if self.store is None and self.connect is not None:
            try:
                self.store = self.connect()
                self.error = None
            except Exception as e:  # noqa: BLE001 - reported in /health and as 503
                self.error = f"the database can't be reached ({type(e).__name__})"
                log.error("%s store unavailable: %s", self.name, type(e).__name__)
        return self.store

    def status(self) -> StoreStatus:
        """Ready only if the database answers now: a store whose connection PostgreSQL dropped isn't
        (Pod check of f0ff96c: /health said ready while every request failed)."""
        if not self.configured:
            return StoreStatus(status="unavailable")
        store = self.get()
        if store is None:
            return StoreStatus(status="failed", detail=self.error)
        alive = getattr(store, "alive", None)  # an injected test store may have no database
        if alive is not None and not alive():
            return StoreStatus(status="failed", detail="the database can't be reached")
        return StoreStatus(status="ready")


# ------------------------------------------------------------------ the caller
def owner_of(request: Request) -> str:
    """Whose documents this request may touch: the signed-in user's Keycloak id (``sub``)."""
    user = getattr(request.state, "user", None)
    return user.sub if user is not None else LOCAL_OWNER


def is_admin(request: Request, authenticator: Authenticator) -> bool:
    """Administrators have the Keycloak realm role ``suveryn-admin``; with sign-in off (loopback
    development only) the local user is one."""
    if not authenticator.enabled:
        return True
    user = getattr(request.state, "user", None)
    return user is not None and ADMIN_ROLE in user.roles


def principal(request: Request) -> Principal:
    return Principal(sub=owner_of(request), admin=is_admin(request, request.app.state.auth))


def who(request: Request) -> tuple[str, str]:
    """The caller's username and display name, for the member list."""
    user = getattr(request.state, "user", None)
    return (user.username, user.name) if user is not None else ("dev", "Development (sign-in off)")


def admin_or_403(request: Request) -> None:
    if not is_admin(request, request.app.state.auth):
        raise Problem("request.forbidden", "Only administrators can see this.")


async def remember_user(request: Request) -> None:
    """Keep the asker's username for the administrator's usage table (once per name change)."""
    user = getattr(request.state, "user", None)
    known: set[tuple[str, str, str]] = request.app.state.known_users
    if user is None or (key := (user.sub, user.username, user.name)) in known:
        return
    store = request.app.state.usage.get()
    if store is not None:
        try:
            await run_in_threadpool(store.remember_user, *key)
            known.add(key)
        except Exception as e:  # noqa: BLE001 - informational; never blocks a question
            log.error("usage user not remembered: %s", type(e).__name__)


# ------------------------------------------------------------------ the stores
def docs_or_503(request: Request):
    docs = request.app.state.documents
    if docs is None:
        raise Problem("document.unavailable", "Document handling is not available on this server.")
    if docs.state != "ready":
        raise Problem("document.unavailable", f"Document handling is {docs.state}." + (f" {docs.error}" if docs.error else ""))
    return docs


def cases_or_503(request: Request) -> CaseStore:
    db: Database = request.app.state.cases
    if not db.configured:
        raise Problem("case.unavailable", "Cases are not available on this server.")
    store = db.get()
    if store is None:
        raise Problem("case.unavailable", f"Cases are not available right now: {db.error}.")
    return store


def history_or_none(request: Request) -> ConversationStore | None:
    history: Database = request.app.state.history
    return with_keep(history.get(), request) if history.configured else None


def history_or_503(request: Request) -> ConversationStore:
    history: Database = request.app.state.history
    if not history.configured:
        raise Problem("conversation.unavailable", "Saved conversations are not available on this server.")
    store = history.get()
    if store is None:
        raise Problem("conversation.unavailable", f"Saved conversations are not available right now: {history.error}.")
    return with_keep(store, request)


def with_keep(store: ConversationStore | None, request: Request) -> ConversationStore | None:
    """The conversation store told the keep period that applies now (the office's setting, as
    provisioned or as an administrator changed it since), so listing and purging use it."""
    if store is not None:
        store.keep = case_settings(request).conversations_keep
    return store


def usage_or_503(request: Request) -> UsageStore:
    db: Database = request.app.state.usage
    if not db.configured:
        raise Problem("system.unavailable", "Token usage is not available on this server.")
    store = db.get()
    if store is None:
        raise Problem("system.unavailable", f"Token usage is not available right now: {db.error}.")
    return store


# ------------------------------------------------------------------ cases and the scope
def case_settings(request: Request) -> CaseSettings:
    """The office's case settings as they apply now: what the appliance was provisioned with
    (``app.state.case_settings``, from the environment) with what an administrator chose since in
    the dashboard on top (``CaseStore.overrides``, stage 4). Without a case store, as provisioned."""
    base: CaseSettings = request.app.state.case_settings
    db: Database = request.app.state.cases
    store = db.get() if db.configured else None
    overrides = getattr(store, "overrides", None)
    return base.with_overrides(overrides()) if overrides is not None else base


def case_id_or_422(case_id: str) -> uuid.UUID:
    try:
        return uuid.UUID(case_id)
    except ValueError:
        raise Problem("request.invalid", "Not a case id.") from None


async def visible_case(request: Request, case_id: str) -> tuple[CaseStore, uuid.UUID, Principal, Case]:
    """The case, if the caller may see it at all (read it, or list it as an administrator); else
    404, like a missing one. The caller decides the right for the action itself."""
    store, cid, caller = cases_or_503(request), case_id_or_422(case_id), principal(request)
    case = await run_in_threadpool(store.get, cid, caller.sub)
    office_wide = case_settings(request).office_wide
    if case is None or not (may(caller, case, case.my_role, "read", office_wide)
                            or may(caller, case, case.my_role, "list", office_wide)):
        raise Problem("case.not_found", "Unknown case.")
    if case.my_role is None and office_wide and case.access == "default":
        case = case.model_copy(update={"my_role": "reader"})  # rule 3, as the list reports it
    return store, cid, caller, case


async def case_for(request: Request, case_id: str, action: str) -> Case:
    """The case, if the caller may do ``action`` in it; else 404 (a case they may not see is
    answered like a missing one) or 403 (they may see it, not do this)."""
    _, _, caller, case = await visible_case(request, case_id)
    if not may(caller, case, case.my_role, action, case_settings(request).office_wide):
        raise Problem("case.not_allowed", "You may not do this in this case.") if case.state == "open" else Problem("case.closed", "This case is closed.")
    return case


async def log_access(request: Request, case_id: uuid.UUID | None, action: str, detail: dict | None = None) -> None:
    """A line in the case's access log (decision 15). Never fails a request: the log is
    informational, the server log says when it couldn't be written."""
    if case_id is None:
        return
    store = request.app.state.cases.get()
    if store is None:
        return
    try:
        await run_in_threadpool(store.log, case_id, owner_of(request), action, detail)
    except Exception as e:  # noqa: BLE001 - informational; never blocks the request
        log.error("case access log not written: %s", type(e).__name__)


async def pictures(request: Request, subs: list[str]) -> dict[str, str]:
    """The ETags of the pictures of those of ``subs`` that have one (docs/design/avatars.md); none without the store."""
    db: Database = request.app.state.avatars
    store = db.get() if db.configured else None
    if store is None or not subs:
        return {}
    try:
        return await run_in_threadpool(store.etags, subs)
    except Exception as e:  # noqa: BLE001 - a picture is cosmetic: initials, and the list still answers
        log.warning("pictures not read: %s", type(e).__name__)
        return {}


async def with_faces(request: Request, people: list, key: str = "sub") -> list:
    """People (``Person`` or ``Member``) with what their avatar needs: ``admin`` from the directory
    (never an error: a missing badge is cosmetic) and ``avatar``, the ETag of their picture."""
    subs = [getattr(p, key) for p in people]
    try:
        admins = await request.app.state.directory.admins()
    except Exception:  # noqa: BLE001 - the directory may be down; the list still answers
        admins = set()
    etags = await pictures(request, subs)
    return [p.model_copy(update={"admin": getattr(p, key) in admins, "avatar": etags.get(getattr(p, key))}) for p in people]


async def person_or_404(request: Request, sub: str) -> Person:
    """A colleague by their id, from the office's directory (404 if not an enabled account)."""
    try:
        found = await request.app.state.directory.get(sub)
    except DirectoryUnavailable as e:
        raise Problem("auth.unavailable", f"The office's directory is not available right now: {e}.") from e
    if found is None:
        raise Problem("request.not_found", "Unknown user.")
    return found


async def scope_of(request: Request, case: str | None, action: str) -> Scope:
    """Where a request works: the caller's personal space, or the case ``case`` if they may do
    ``action`` in it (``read`` to list and ask, ``contribute`` to upload, ``manage`` to delete)."""
    if not case:
        return Scope.personal(owner_of(request))
    found = await case_for(request, case, action)
    return Scope.case(uuid.UUID(found.id))


async def readable_case_ids(request: Request) -> list[uuid.UUID]:
    """The cases the caller may read (open and closed): what the sidebar's lists span."""
    db: Database = request.app.state.cases
    store = db.get() if db.configured else None
    if store is None:
        return []
    caller, office_wide = principal(request), case_settings(request).office_wide
    cases = await run_in_threadpool(store.list, caller.sub, office_wide=office_wide, admin=caller.admin, closed=True)
    return [uuid.UUID(c.id) for c in cases if may(caller, c, c.my_role, "read", office_wide)]


async def touch_case(request: Request, scope: Scope) -> None:
    """Note activity in the scope's case, if it is one: the case list is ordered by it."""
    if scope.case_id is not None and (store := request.app.state.cases.get()) is not None:
        await run_in_threadpool(store.touch, scope.case_id)


FLUSH_DELAY_S = limits.cases.deletion_flush_seconds


class JournalFlush:
    """Flushes PostgreSQL's journal a few seconds after a deletion (``suveryn_rag.journal``; VM regression
    03c8f74, finding 3), so the deleted text doesn't stay in the WAL for hours. Deletions close together
    share one flush; one asked for while a flush runs gets another after it. Nothing waits for it."""

    def __init__(self, database_url: str | None = None, delay: float = FLUSH_DELAY_S):
        self.database_url = GatewaySettings.from_env().database_url if database_url is None else database_url
        self.delay, self._again, self._task = delay, False, None
        self.flushes = 0

    def soon(self) -> None:
        if not self.database_url or flush_journal is None:
            return
        self._again = True
        if self._task is None or self._task.done():
            self._task = asyncio.get_running_loop().create_task(self._run())

    async def _run(self) -> None:
        while self._again:
            await asyncio.sleep(self.delay)
            self._again = False  # after the wait: a deletion during it shares this flush (VM regression 9c97d76, finding 4)
            done = await run_in_threadpool(flush_journal, self.database_url)
            self.flushes += 1
            if done:
                log.info("journal flushed after a deletion")


def flush_soon(app: FastAPI) -> None:
    """After a deletion: flush the journal shortly (when the app has a database)."""
    journal = getattr(app.state, "journal", None)
    if journal is not None:
        journal.soon()


class CleanupUnavailable(RuntimeError):
    """A store that holds part of what is being deleted can't be reached now: nothing was deleted, so
    no part of it is left behind (audit of 21 October 2026, finding 3). Try again later."""


async def delete_case_everywhere(app: FastAPI, case_id: uuid.UUID) -> bool:
    """Delete a case with its documents (and their index), conversations, playbook runs, members and
    log. False if the case doesn't exist. See ``Store.delete_document`` for what deletion does and
    doesn't guarantee.

    Every store that holds part of the case is reached first: if one can't be, ``CleanupUnavailable``
    and nothing is deleted (before, its conversations or runs stayed behind while the case went). The
    case row goes last, so a deletion that fails halfway is tried again, by the person or the sweep."""
    docs = app.state.documents
    if docs is not None and docs.state != "ready":
        raise CleanupUnavailable(f"document handling is {docs.state}")
    history: Database = app.state.history
    runs: Database = app.state.runs
    cases: Database = app.state.cases
    conversations = history.get() if history.configured else None
    run_store = runs.get() if runs.configured else None
    case_store = cases.get()
    if (history.configured and conversations is None) or (runs.configured and run_store is None) or case_store is None:
        raise CleanupUnavailable("a store the case is in can't be reached")
    if docs is not None:
        await run_in_threadpool(docs.delete_all, Scope.case(case_id))
    if conversations is not None:
        await run_in_threadpool(conversations.delete_case, case_id)
    if run_store is not None:
        await run_in_threadpool(run_store.delete_case, case_id)
    deleted = await run_in_threadpool(case_store.delete, case_id)
    flush_soon(app)
    return deleted


async def signin_status(state) -> tuple[str, str | None]:
    """Whether people can sign in, for /health and Status: Keycloak answers (``Authenticator.status``),
    and it can sign someone in, which needs its database (``Directory.working``). Keycloak keeps
    answering while its database is down, and then every sign-in fails (round 2)."""
    status, detail = await state.auth.status()
    directory = getattr(state, "directory", None)
    if status == "ready" and directory is not None and getattr(directory, "configured", False) and hasattr(directory, "working"):
        try:
            await directory.working()
        except DirectoryUnavailable as e:
            return "unavailable", str(e)
    return status, detail
