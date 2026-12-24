"""Cases, suveryn-tracker#10: the file a confidential profession works on, with its
documents and conversations. Design: docs/design/cases.md.

Stages 1 and 2 of that design are here: the case with its creator as manager, the personal
space (``case_id`` null) for everything outside a case, "ask about this case", the authorisation
function ``may`` with its rules; then members with roles (reader, contributor, manager; exactly
one manager, handed over by the manager or an administrator), the appliance's office-wide
default, restriction by the manager, and the access log (``case_events``: who did what in a
case, kept ``EVENT_RETENTION_DAYS`` and then deleted, as the sign-in events); then stage 3:
closing. A closed case is read-only (no uploads, no questions, no changes) and can be reopened by
its manager while it is kept. The office chooses how long closed cases are kept
(``SUVERYN_CASES_KEEP``: 6 months, 1 year, 5 years, or ``manual``, until deleted by hand; nothing
is chosen for them, so the default is ``manual``). Closing sets ``keep_until``; in the month
before it the case is listed as due (``due``) and its manager or an administrator can extend
it by one period, reopen it, or mark it ``keep`` (never deleted by the period). Then the
gateway's sweep (hourly) deletes the case with its documents, index, conversations and log. What
deletion guarantees is the same as for a document (``Store.delete_document``: unreachable, not
unrecoverable; see the data lifecycle, suveryn-tracker#31). Stage 4: a conversation in a
case can be shared with the case (``conversations.py``), and the office's two settings, the
default access and the keep period, are changed by an administrator in the dashboard
(``case_settings`` table): the environment gives the values the appliance was provisioned with,
the table what an administrator chose since (``CaseStore.overrides``), and the gateway merges
them on every request (``CaseSettings.with_overrides``). An administrator also lists every case
(``list_all``, with who manages it) and hands cases over from there.

What is stored: the office's own file number (``reference``), a name, the case type, who manages
it and when it was opened. Never a client's name as a label (decision 2):
the parties are information inside the case's documents. The gateway never reads a case's
documents here; they live in the rag store, keyed by ``case_id``.

Authorisation (``may``): every request about a case goes through this one function, on the
server. The rules, from the design:

1. An administrator (Keycloak role ``suveryn-admin``) may list cases, hand one over, read its
   access log and set its keep period; nothing else without membership. The access log is the
   manager's to read too.
2. A member's role gives the rights of the roles table: a reader reads and exports, a
   contributor also uploads, asks and runs playbooks, a manager also manages the case.
3. In an office-wide appliance (``SUVERYN_CASES_DEFAULT_ACCESS=office``) everyone signed in is a
   reader of an unrestricted case. Membership adds rights, never takes them away.
4. A closed case allows reading and exporting only, for everyone; and ``reopen`` and ``set_keep``
   for its manager (``close`` is the manager's on an open case).
5. The personal space is its owner's only.

Fail closed: the default access, when the appliance hasn't chosen one, is members only.
"""

from __future__ import annotations

import json
import logging
import os
import uuid
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Literal, get_args

import psycopg
from pydantic import BaseModel, Field, ValidationError, model_serializer
from suveryn_playbooks import LANGUAGES

from .db import PgStore
from .description import Answer
from suveryn_harness.limits import limits

log = logging.getLogger("suveryn.gateway")

Access = Literal["default", "restricted"]
State = Literal["open", "closed"]
Role = Literal["reader", "contributor", "manager"]
Action = Literal["read", "contribute", "manage", "close", "reopen", "list", "handover", "read_log", "set_keep"]

READ: frozenset[str] = frozenset({"read"})
CONTRIBUTE: frozenset[str] = READ | {"contribute"}
MANAGE: frozenset[str] = CONTRIBUTE | {"manage", "close", "reopen", "read_log", "set_keep"}
ADMIN: frozenset[str] = frozenset({"list", "handover", "read_log", "set_keep"})
RIGHTS: dict[str, frozenset[str]] = {"reader": READ, "contributor": CONTRIBUTE, "manager": MANAGE}
EVENT_RETENTION_DAYS = limits.events.kept_days
MAX_EVENTS = limits.cases.listed_events
KEEP_PERIODS: dict[str, timedelta | None] = {"6m": timedelta(days=183), "1y": timedelta(days=366),
                                             "5y": timedelta(days=5 * 366), "manual": None}
# The same periods as a type, for what is asked and answered (a test holds the two together).
KeepPeriod = Literal["6m", "1y", "5y", "manual"]

# A case's document language as its manager sets it: one of the product's languages, or "auto" (from the documents a run reads).
DocumentLanguageChoice = Literal[(*LANGUAGES, "auto")]  # type: ignore[valid-type]

SCHEMA = """
CREATE TABLE IF NOT EXISTS cases (
    id          uuid PRIMARY KEY,
    reference   text NOT NULL,
    name        text NOT NULL,
    type        text NOT NULL,
    access      text NOT NULL DEFAULT 'default' CHECK (access IN ('default', 'restricted')),
    state       text NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'closed')),
    opened_at   timestamptz NOT NULL DEFAULT now(),
    closed_at   timestamptz,
    keep_until  timestamptz,
    keep        boolean NOT NULL DEFAULT false,
    confidential boolean NOT NULL DEFAULT false,
    document_language text,  -- what its documents are written in (suveryn-tracker#131); NULL: from the documents a run reads
    manager     text NOT NULL,
    created_by  text NOT NULL,
    created_at  timestamptz NOT NULL DEFAULT now(),
    updated_at  timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS cases_reference_lower ON cases (lower(reference));
CREATE INDEX IF NOT EXISTS cases_state_updated ON cases (state, updated_at DESC);
CREATE TABLE IF NOT EXISTS case_members (
    case_id   uuid NOT NULL REFERENCES cases (id) ON DELETE CASCADE,
    "user"    text NOT NULL,
    role      text NOT NULL CHECK (role IN ('reader', 'contributor', 'manager')),
    added_by  text NOT NULL,
    added_at  timestamptz NOT NULL DEFAULT now(),
    username  text NOT NULL DEFAULT '',
    name      text NOT NULL DEFAULT '',
    PRIMARY KEY (case_id, "user")
);
CREATE INDEX IF NOT EXISTS case_members_user ON case_members ("user");
CREATE TABLE IF NOT EXISTS case_events (
    id       bigserial PRIMARY KEY,
    case_id  uuid NOT NULL REFERENCES cases (id) ON DELETE CASCADE,
    "user"   text NOT NULL,
    at       timestamptz NOT NULL DEFAULT now(),
    action   text NOT NULL,
    detail   jsonb NOT NULL DEFAULT '{}'::jsonb
);
-- A case's log newest first, and its latest line (``last_activity``), straight from the index.
CREATE INDEX IF NOT EXISTS case_events_case_latest ON case_events (case_id, at DESC, id DESC);
CREATE TABLE IF NOT EXISTS case_pins (
    case_id   uuid NOT NULL REFERENCES cases (id) ON DELETE CASCADE,
    "user"    text NOT NULL,
    pinned_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (case_id, "user")
);
CREATE INDEX IF NOT EXISTS case_events_at ON case_events (at);
-- People whose account an administrator deleted (Administration › Users): their name stays with what they did
-- in the cases (the access log, shared conversations, documents they added). Nothing else about them.
CREATE TABLE IF NOT EXISTS departed_accounts (
    sub         text PRIMARY KEY,
    username    text NOT NULL,
    name        text NOT NULL,
    deleted_at  timestamptz NOT NULL DEFAULT now(),
    deleted_by  text NOT NULL
);
CREATE TABLE IF NOT EXISTS case_settings (
    key        text PRIMARY KEY,
    value      text NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now(),
    updated_by text NOT NULL DEFAULT ''
);
"""

SETTING_KEYS = ("default_access", "keep", "conversations_keep", "two_step", "office_name")  # what an administrator may change at runtime
OFFICE_NAME_MAX = limits.office.name_chars


class StrictlyConfidential(ValueError):
    """The change isn't allowed while the case is strictly confidential (docs/design/chat-ui.md §11)."""


class DuplicateReference(ValueError):
    """Another case already has this reference (the office's file numbers are unique)."""


@dataclass(frozen=True)
class CaseSettings:
    """Where cases are stored and the appliance's default access; build with ``from_env()``."""

    database_url: str = ""
    default_access: Literal["office", "members"] = "members"  # fail closed
    keep: KeepPeriod = "manual"      # how long closed cases are kept; manual: until deleted by hand
    conversations_keep: KeepPeriod = "manual"  # saved conversations, from their last change
    # Two-step sign-in for every account: off unless an administrator turns it on (decision, 29 October 2026)
    two_step: bool = False
    # The office's name, shown after a person's name in the column and in the account menu (board G01, G04);
    # empty until an administrator sets it in Administration › Settings.
    office_name: str = ""

    @property
    def office_wide(self) -> bool:
        return self.default_access == "office"

    @property
    def keep_period(self) -> timedelta | None:
        return KEEP_PERIODS[self.keep]

    def with_overrides(self, overrides: dict[str, str]) -> CaseSettings:
        """These settings with what an administrator chose since provisioning (``CaseStore.overrides``)
        on top; an unknown or invalid value is ignored, so a bad row can never lock the office out."""
        changes = {}
        if overrides.get("default_access") in ("office", "members"):
            changes["default_access"] = overrides["default_access"]
        if overrides.get("keep") in KEEP_PERIODS:
            changes["keep"] = overrides["keep"]
        if overrides.get("conversations_keep") in KEEP_PERIODS:
            changes["conversations_keep"] = overrides["conversations_keep"]
        if overrides.get("two_step") in ("on", "off"):
            changes["two_step"] = overrides["two_step"] == "on"
        if isinstance(overrides.get("office_name"), str) and len(overrides["office_name"]) <= OFFICE_NAME_MAX:
            changes["office_name"] = overrides["office_name"].strip()
        return replace(self, **changes) if changes else self

    @classmethod
    def from_env(cls) -> CaseSettings:
        access = os.environ.get("SUVERYN_CASES_DEFAULT_ACCESS", "members").strip().lower() or "members"
        if access not in ("office", "members"):
            raise ValueError("SUVERYN_CASES_DEFAULT_ACCESS must be 'office' or 'members'")
        keep = os.environ.get("SUVERYN_CASES_KEEP", "manual").strip().lower() or "manual"
        if keep not in KEEP_PERIODS:
            raise ValueError("SUVERYN_CASES_KEEP must be '6m', '1y', '5y' or 'manual'")
        conversations = os.environ.get("SUVERYN_CONVERSATIONS_KEEP", "manual").strip().lower() or "manual"
        if conversations not in KEEP_PERIODS:
            raise ValueError("SUVERYN_CONVERSATIONS_KEEP must be '6m', '1y', '5y' or 'manual'")
        return cls(database_url=os.environ.get("SUVERYN_DATABASE_URL", ""), default_access=access, keep=keep,
                   conversations_keep=conversations)


class CaseIn(BaseModel):
    """Body of ``POST /v1/cases``: the office's file number, a name and the type."""

    reference: str = Field(min_length=1, max_length=limits.cases.reference_chars, pattern=r"^\S(.*\S)?$")
    name: str = Field(min_length=1, max_length=limits.cases.name_chars, pattern=r"^\S(.*\S)?$")
    type: str = Field(min_length=1, max_length=limits.cases.type_chars, pattern=r"^\S(.*\S)?$")
    access: Access = "default"
    # Strictly confidential from the start (VM check of 28 October, finding 14: it was silently ignored here and
    # only a PATCH set it). Members only, so the access is restricted too.
    confidential: bool = False


class CaseUpdate(BaseModel):
    """Body of ``PATCH /v1/cases/{id}``: what a manager may change. Fields left out stay as they are."""

    reference: str | None = Field(default=None, min_length=1, max_length=limits.cases.reference_chars, pattern=r"^\S(.*\S)?$")
    name: str | None = Field(default=None, min_length=1, max_length=limits.cases.name_chars, pattern=r"^\S(.*\S)?$")
    type: str | None = Field(default=None, min_length=1, max_length=limits.cases.type_chars, pattern=r"^\S(.*\S)?$")
    access: Access | None = None
    # Strictly confidential (docs/design/chat-ui.md §11): members only, no shared conversations,
    # watermarked exports, shielded titles in the lists. Turning it on restricts the access too.
    confidential: bool | None = None
    # The language the case's documents are written in (suveryn-tracker#131); "auto": from the documents a run reads.
    document_language: DocumentLanguageChoice | None = None


class CaseTypeOut(Answer):
    """A case type an appliance offers (``GET /v1/case-types``, suveryn-tracker#229): its id, the pack that
    brings it (core's reference content or an installed pack) and its word per language, which the screen shows."""

    id: str
    pack: str
    text: dict[str, str]


class Case(Answer):
    """A case as the API returns it. ``my_role`` is the caller's: a member's role, ``reader`` for a
    non-member in an office-wide appliance, None for an administrator who only sees it exists."""

    id: str
    reference: str
    name: str
    type: str
    access: Access
    state: State
    opened_at: datetime
    closed_at: datetime | None
    keep_until: datetime | None
    keep: bool
    manager: str
    created_by: str
    created_at: datetime
    updated_at: datetime
    confidential: bool = False  # strictly confidential (docs/design/chat-ui.md §11)
    # The language its documents (a playbook's summary, later a deed) are written in; None: the language of the
    # documents a run reads, else its starter's (suveryn-tracker#131; the decision of 12 November 2026)
    document_language: str | None = None
    my_role: Role | None = None
    pinned: bool = False  # by the caller, for the sidebar's "pinned" section (docs/design/chat-ui.md)


def shielded(case: "Case", role: "Role | None" = ...) -> "Case":
    """A strictly confidential case as someone outside it sees it: its reference only, no name
    (decision, 29 October 2026, after the external review's pass 7). An administrator who isn't a member sees it
    exists, by its number, to hand it over, close or delete it; its manager and members stay, for that. Every
    other case, or for a member, as it is. ``role``: the viewer's, when ``case.my_role`` isn't theirs."""
    role = case.my_role if role is ... else role
    if not case.confidential or role is not None:
        return case
    return case.model_copy(update={"name": ""})


class CaseOverview(Case):
    """A case as the Cases overview shows it (docs/design/chat-ui.md §4): with its members (the
    manager first) and its last activity, who and when, from the access log. For an administrator who
    isn't a member, no members: only that the case exists."""

    members: list[Member] = []
    last_activity_at: datetime | None = None
    last_activity_by: str = ""  # their name as the case knows it, or empty


class AdminCase(Case):
    """A case as the administrator's list shows it (stage 4): with its manager's name and how many
    members it has. Nothing from inside the case."""

    manager_username: str = ""
    manager_name: str = ""
    members: int = 0


class SettingsOut(Answer):
    """The office's case settings as they apply now (``GET /v1/admin/cases/settings``)."""

    default_access: Literal["office", "members"]
    keep: KeepPeriod
    conversations_keep: KeepPeriod
    two_step: bool = False  # every account must set up two-step sign-in
    office_name: str = ""   # the office's name; empty: not set
    updated_at: datetime | None = None  # None: as provisioned, never changed in the dashboard
    updated_by: str = ""


class SettingsIn(BaseModel):
    """Body of ``PUT /v1/admin/cases/settings``: what to change; a field left out stays."""

    default_access: Literal["office", "members"] | None = None
    keep: KeepPeriod | None = None
    conversations_keep: KeepPeriod | None = None
    two_step: bool | None = None
    office_name: str | None = Field(default=None, max_length=OFFICE_NAME_MAX)  # "" clears it
    # When the default access opens up to the office: "new" (the default) leaves the existing cases with
    # their members, "all" opens every case (strictly confidential ones never). Closing it to the members
    # applies to every case that follows the default; there is nothing to choose then.
    apply_to: Literal["new", "all"] = "new"


class SettingsPreview(Answer):
    """What a change in Settings would do now, for its confirmation (``GET /v1/admin/cases/settings/preview``)."""

    cases_opened: int = 0  # cases that become visible to everyone in the office
    cases_closed: int = 0  # cases that become visible to their members only
    conversations_deleted: int = 0  # saved conversations a shorter keep period deletes


class Member(Answer):
    """One member of a case, as the API lists it (the name as it was when they were added)."""

    user: str
    username: str
    name: str
    role: Role
    added_by: str
    added_at: datetime
    admin: bool = False        # an administrator (the avatar's badge), from the directory
    avatar: str | None = None  # the ETag of their picture, None without one


class MemberIn(BaseModel):
    """Body of ``PUT /v1/cases/{id}/members/{user}``."""

    role: Role


class HandoverIn(BaseModel):
    """Body of ``POST /v1/cases/{id}/handover``: the member (or colleague) who takes the case over."""

    user: str = Field(min_length=1, max_length=limits.cases.member_chars)


class CasePinIn(BaseModel):
    """Body of ``PUT /v1/cases/{id}/pin``: whether the caller pins the case in their sidebar."""

    pinned: bool


class KeepIn(BaseModel):
    """Body of ``POST /v1/cases/{id}/keep``: mark the case kept (never deleted by the period) or
    not, or extend its deletion by one period."""

    keep: bool | None = None
    extend: bool = False


# What a line of the access log says was done: every action the gateway writes, and has ever written (git's history of
# routes/ and cases.py, read on 23 November 2026). A test holds the list to the code, and the chat UI words each one.
CaseAction = Literal[
    "created", "opened", "changed", "access_changed", "confidential_on", "confidential_off", "closed", "reopened", "keep_changed",
    "member_added", "role_changed", "member_removed", "handed_over",
    "uploaded", "upload_cancelled", "document_opened", "document_deleted", "source_confirmed", "answer_saved", "asked",
    "conversation_shared", "conversation_unshared", "conversation_moved_in",
    "playbook_started", "playbook_answered", "playbook_paused", "playbook_resumed", "playbook_confirmed", "playbook_stopped",
    "playbook_cancelled"]


CASE_ACTIONS = frozenset(get_args(CaseAction))


class EventDetail(BaseModel):
    """What a line of the access log names besides who did it and when: ids, roles, counts and dates, never text. Each
    action says its own few (the case's access, a member and their role, a document, a run…): only those are kept and
    sent, so no member is always there (the description's test names them, ``SOMETIMES``)."""

    access: Literal["default", "restricted"] | None = None   # access_changed: the case's access now
    unshared: int | None = None                               # confidential_on: how many shared conversations stopped being
    fields: list[str] | None = None                           # changed: which of the case's fields
    keep: bool | None = None                                  # keep_changed: kept for good
    keep_until: str | None = None                             # closed, keep_changed: when it is deleted (ISO; None: kept)
    user: str | None = None                                   # member_added, role_changed, member_removed: whom
    role: Literal["reader", "contributor", "manager"] | None = None
    account_deleted: bool | None = None                       # member_removed: because their account was deleted
    manager: str | None = None                                # handed_over: to whom
    job: str | None = None                                    # uploaded, upload_cancelled: the upload
    document: str | None = None                               # document_opened, document_deleted, source_confirmed, answer_saved
    ref: str | None = None                                    # source_confirmed: the mark that was noticed
    documents: list[str] | None = None                        # asked, playbook_started: the documents asked about or to read
    conversation: str | None = None                           # conversation_shared, conversation_unshared, conversation_moved_in
    playbook: str | None = None                               # playbook_*: the playbook, its version, the run, the step answered
    version: str | None = None
    run: str | None = None
    step: str | None = None

    @model_serializer(mode="wrap")
    def _what_was_said(self, handler):
        return {k: v for k, v in handler(self).items() if k in self.model_fields_set}

    @classmethod
    def kept(cls, detail: object) -> "EventDetail":
        """A line's detail as it was kept: each member that is what this says it is, and nothing else (a member kept in
        another shape, or that this doesn't know, is left out, never the line)."""
        kept = detail if isinstance(detail, dict) else {}
        try:
            return cls.model_validate(kept)
        except ValidationError:
            good = {}
            for k, v in kept.items():
                try:
                    cls.model_validate({k: v})
                except ValidationError:
                    continue
                good[k] = v
            return cls.model_validate(good)


class CaseEvent(Answer):
    """One line of a case's access log: who, when, what (never document text)."""

    id: int
    user: str
    at: datetime
    action: CaseAction
    detail: EventDetail
    name: str = ""  # who, as the case knows them or, for a deleted account, as it was called


@dataclass(frozen=True)
class Principal:
    """Who asks: their Keycloak id and whether they are an administrator."""

    sub: str
    admin: bool = False


def may(who: Principal, case: Case, role: Role | None, action: Action, office_wide: bool) -> bool:
    """Whether ``who``, with ``role`` in ``case`` (None: not a member), may do ``action``.

    The one place the rules in this module's docstring are decided. ``office_wide`` is the
    appliance's default access (rule 3).
    """
    if action == "read_log" and (who.admin or role == "manager"):
        return True  # decision 15: the manager and the administrators, open or closed
    if action == "set_keep":
        return case.state == "closed" and (who.admin or role == "manager")  # the keep period of a closed case
    if action in ADMIN:
        return who.admin  # rule 1: administrators, on every case; nobody else
    effective = role
    if effective is None and office_wide and case.access == "default":
        effective = "reader"  # rule 3
    if effective is None:
        return False
    if case.state == "closed":  # rule 4
        if action in ("reopen", "set_keep"):
            return effective == "manager"
        return action in READ
    return action in RIGHTS[effective] - {"reopen", "read_log", "set_keep"}


class CaseStore(PgStore):
    """Cases and their members in PostgreSQL. Creates its tables on connect.

    The store decides nothing: it stores and lists, and ``role_of`` says what a user is in a case;
    the gateway calls ``may`` before anything is read or changed.
    """

    schema = SCHEMA

    def __init__(self, settings: CaseSettings):
        super().__init__(settings.database_url)
        self.settings = settings
        self._overrides: dict[str, str] | None = None
        self._overrides_meta: tuple[datetime, str] | None = None

    COLUMNS = ("id", "reference", "name", "type", "access", "state", "opened_at", "closed_at",
               "keep_until", "keep", "manager", "created_by", "created_at", "updated_at", "confidential", "document_language")
    _COLS = ", ".join(COLUMNS)
    _SELECT = "SELECT " + ", ".join(f"c.{c}" for c in COLUMNS)

    @classmethod
    def _case(cls, row, role: str | None = None, pinned: bool = False) -> Case:
        values = dict(zip(cls.COLUMNS, row))
        values["id"] = str(values["id"])
        return Case(**values, my_role=role, pinned=pinned)

    def create(self, body: CaseIn, user: str, username: str = "", name: str = "") -> Case:
        """A new open case, managed by its creator, who is its first member."""
        case_id = uuid.uuid4()
        try:
            with self.transaction():  # the case, its manager and the first log line: all or nothing
                row = self._execute(
                    "INSERT INTO cases (id, reference, name, type, access, confidential, manager, created_by)"
                    f" VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING {self._COLS}",
                    (case_id, body.reference, body.name, body.type,
                     "restricted" if body.confidential else body.access, body.confidential, user, user)).fetchone()
                self._execute('INSERT INTO case_members (case_id, "user", role, added_by, username, name)'
                              " VALUES (%s, %s, %s, %s, %s, %s)", (case_id, user, "manager", user, username, name))
                self.log(case_id, user, "created", {})
        except psycopg.errors.UniqueViolation as e:
            raise DuplicateReference(body.reference) from e
        return self._case(row, "manager")

    def get(self, case_id: uuid.UUID, user: str) -> Case | None:
        """The case with the user's role in it (None if not a member), or None if it doesn't exist."""
        row = self._execute(
            f'{self._SELECT}, m.role, (p."user" IS NOT NULL) FROM cases c'
            ' LEFT JOIN case_members m ON m.case_id = c.id AND m."user" = %s'
            ' LEFT JOIN case_pins p ON p.case_id = c.id AND p."user" = %s'
            " WHERE c.id = %s", (user, user, case_id)).fetchone()
        return self._case(row[:-2], row[-2], row[-1]) if row else None

    def role_of(self, case_id: uuid.UUID, user: str) -> Role | None:
        row = self._execute('SELECT role FROM case_members WHERE case_id = %s AND "user" = %s', (case_id, user)).fetchone()
        return row[0] if row else None

    def list(self, user: str, *, office_wide: bool, admin: bool = False, closed: bool = False) -> list[Case]:
        """The cases the user may see, open ones first, most recently changed first: their own
        (as a member), every unrestricted case in an office-wide appliance, and every case for an
        administrator (who sees it exists and who manages it; ``my_role`` says whether they may
        read it). Closed cases only with ``closed``."""
        visible = ["m.role IS NOT NULL"]
        if office_wide:
            visible.append("c.access = 'default'")
        if admin:
            visible.append("true")
        rows = self._execute(
            f'{self._SELECT}, m.role, (p."user" IS NOT NULL) FROM cases c'
            ' LEFT JOIN case_members m ON m.case_id = c.id AND m."user" = %s'
            ' LEFT JOIN case_pins p ON p.case_id = c.id AND p."user" = %s'
            f" WHERE ({' OR '.join(visible)}) AND (%s OR c.state = 'open')"
            " ORDER BY (c.state = 'open') DESC, c.updated_at DESC", (user, user, closed)).fetchall()
        cases = []
        for row in rows:
            role, pinned = row[-2], row[-1]
            if role is None and office_wide and row[self.COLUMNS.index("access")] == "default":
                role = "reader"
            cases.append(shielded(self._case(row[:-2], role, pinned)))
        return cases

    def confidential_ids(self, case_ids: list[uuid.UUID]) -> set[str]:
        """Which of these cases are strictly confidential (their conversations' titles are shielded)."""
        if not case_ids:
            return set()
        rows = self._execute("SELECT id FROM cases WHERE confidential AND id = ANY(%s)", (case_ids,)).fetchall()
        return {str(r[0]) for r in rows}

    def set_pinned(self, case_id: uuid.UUID, user: str, pinned: bool) -> None:
        """Pin or unpin a case for one user (the sidebar's "pinned" section, docs/design/chat-ui.md)."""
        if pinned:
            self._execute('INSERT INTO case_pins (case_id, "user") VALUES (%s, %s) ON CONFLICT DO NOTHING', (case_id, user))
        else:
            self._execute('DELETE FROM case_pins WHERE case_id = %s AND "user" = %s', (case_id, user))

    def update(self, case_id: uuid.UUID, body: CaseUpdate) -> Case | None:
        """Change what ``body`` sets; None if the case doesn't exist. Strictly confidential means
        members only: turning it on restricts the access, and the access can't be opened while it is
        on (``StrictlyConfidential``)."""
        fields = body.model_dump(exclude_none=True)
        if fields.get("document_language") == "auto":
            fields["document_language"] = None  # from the documents a run reads again
        # Opening the access is refused by the UPDATE itself while the label is on, not by a read before
        # it: two managers changing the case at once can't leave it confidential and open to the office
        # (external review, pass 6). Under READ COMMITTED a concurrent change to the row is waited for,
        # and the condition is checked again on what it wrote.
        opens = fields.get("access") == "default" and fields.get("confidential") is not False
        if fields.get("confidential"):
            fields["access"] = "restricted"
        if not fields:
            row = self._execute(f"{self._SELECT} FROM cases c WHERE c.id = %s", (case_id,)).fetchone()
            return self._case(row) if row else None
        sets = ", ".join(f"{k} = %s" for k in fields)
        guard = " AND NOT confidential" if opens else ""
        try:
            row = self._execute(
                f"UPDATE cases SET {sets}, updated_at = now() WHERE id = %s{guard} RETURNING {self._COLS}",
                (*fields.values(), case_id)).fetchone()
        except psycopg.errors.UniqueViolation as e:
            raise DuplicateReference(body.reference or "") from e
        if row is None and opens and self._execute("SELECT 1 FROM cases WHERE id = %s", (case_id,)).fetchone():
            raise StrictlyConfidential("a strictly confidential case is for its members only")
        return self._case(row) if row else None

    # ------------------------------------------------------------------ closing (stage 3)
    def close_case(self, case_id: uuid.UUID, period: timedelta | None) -> Case | None:
        """Close an open case: read-only from now, to be deleted after ``period`` (None: kept until
        deleted by hand). None if the case doesn't exist or isn't open."""
        now = datetime.now(UTC)
        row = self._execute(
            f"UPDATE cases SET state = 'closed', closed_at = %s, keep_until = %s, keep = false, updated_at = now()"
            f" WHERE id = %s AND state = 'open' RETURNING {self._COLS}",
            (now, now + period if period else None, case_id)).fetchone()
        return self._case(row) if row else None

    def reopen_case(self, case_id: uuid.UUID) -> Case | None:
        """Reopen a closed case: open again, no deletion planned. None if it doesn't exist or is open."""
        row = self._execute(
            f"UPDATE cases SET state = 'open', closed_at = NULL, keep_until = NULL, keep = false, updated_at = now()"
            f" WHERE id = %s AND state = 'closed' RETURNING {self._COLS}", (case_id,)).fetchone()
        return self._case(row) if row else None

    def set_keep(self, case_id: uuid.UUID, keep: bool | None, extend: bool, period: timedelta | None) -> Case | None:
        """Mark a closed case kept (``keep`` True: never deleted by the period) or not (False: deleted
        one period from now), and/or ``extend`` its deletion by one period from its current date (or
        from now, if that date has passed). None if the case doesn't exist or isn't closed."""
        with self.transaction():  # read, decide, write: with the row locked, two changes at once can't lose one
            row = self._execute("SELECT keep_until, keep FROM cases WHERE id = %s AND state = 'closed' FOR UPDATE",
                                (case_id,)).fetchone()
            if row is None:
                return None
            keep_until, kept = row
            now = datetime.now(UTC)
            if keep is not None:
                kept = keep
                if not keep:
                    keep_until = now + period if period else None
            if extend and period:
                keep_until = max(keep_until or now, now) + period
            row = self._execute(f"UPDATE cases SET keep_until = %s, keep = %s, updated_at = now() WHERE id = %s RETURNING {self._COLS}",
                                (keep_until, kept, case_id)).fetchone()
        return self._case(row) if row else None

    def due_for_deletion(self) -> list[uuid.UUID]:
        """The closed cases whose keep period has passed and that aren't marked kept."""
        rows = self._execute("SELECT id FROM cases WHERE state = 'closed' AND NOT keep AND keep_until IS NOT NULL"
                             " AND keep_until <= now()").fetchall()
        return [r[0] for r in rows]

    def touch(self, case_id: uuid.UUID) -> None:
        """Note activity in the case (an upload, a question): the list is ordered by it."""
        self._execute("UPDATE cases SET updated_at = now() WHERE id = %s", (case_id,))

    def delete(self, case_id: uuid.UUID) -> bool:
        """Delete the case and its members. Its documents and conversations are the other stores'
        to delete (the gateway does, by ``case_id``), before this."""
        return self._execute("DELETE FROM cases WHERE id = %s", (case_id,)).rowcount > 0

    def list_all(self, viewer: str) -> list[AdminCase]:
        """Every case, open ones first, most recently changed first, with its manager's name and
        its member count: the administrator's list (stage 4). Nothing from inside a case; a strictly
        confidential one the ``viewer`` isn't a member of by its reference only (``shielded``)."""
        rows = self._execute(
            f"{self._SELECT}, m.username, m.name, (SELECT count(*) FROM case_members x WHERE x.case_id = c.id), v.role"
            ' FROM cases c LEFT JOIN case_members m ON m.case_id = c.id AND m."user" = c.manager'
            ' LEFT JOIN case_members v ON v.case_id = c.id AND v."user" = %s'
            " ORDER BY c.state = 'closed', c.updated_at DESC", (viewer,)).fetchall()
        return [AdminCase(**shielded(self._case(r[:-4]), r[-1]).model_dump(), manager_username=r[-4] or "",
                          manager_name=r[-3] or "", members=r[-2]) for r in rows]

    # ------------------------------------------------------------------ the office's settings (stage 4)
    def overrides(self) -> dict[str, str]:
        """What an administrator chose in the dashboard, by key (``SETTING_KEYS``); empty until
        they change something. Read once and kept in memory (one gateway per appliance), refreshed
        by ``set_overrides``."""
        if self._overrides is None:
            rows = self._execute("SELECT key, value, updated_at, updated_by FROM case_settings").fetchall()
            self._overrides = {r[0]: r[1] for r in rows if r[0] in SETTING_KEYS}
            self._overrides_meta = max(((r[2], r[3]) for r in rows), default=None)
        return dict(self._overrides)

    def overrides_meta(self) -> tuple[datetime, str] | None:
        """When and by whom the settings were last changed in the dashboard; None if never."""
        self.overrides()
        return self._overrides_meta

    def set_overrides(self, changes: dict[str, str], by: str, *, keep_existing: bool = False, open_all: bool = False,
                      by_user: str = "") -> dict[str, str]:
        """Store what an administrator chose; returns the overrides as they are now.

        With a new default access (Administration › Settings, docs/design/admin.md): ``keep_existing``
        leaves every existing case as it is, by restricting those that follow the default (when the office
        opens up, its cases stay with their members; a manager can open one); ``open_all`` opens every case,
        those restricted included, each with a line in its access log by ``by_user``. Strictly confidential
        cases change with neither: their members decide. In the same transaction as the setting."""
        with self.transaction():
            if keep_existing:
                self._execute("UPDATE cases SET access = 'restricted' WHERE access = 'default' AND NOT confidential")
            if open_all:
                for (case_id,) in self._execute("UPDATE cases SET access = 'default' WHERE access = 'restricted'"
                                                " AND NOT confidential RETURNING id").fetchall():
                    self.log(case_id, by_user, "access_changed", {"access": "default"})
            for key, value in changes.items():
                if key not in SETTING_KEYS:
                    raise ValueError(f"not a setting: {key}")
                self._execute("INSERT INTO case_settings (key, value, updated_at, updated_by) VALUES (%s, %s, now(), %s)"
                              " ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now(), updated_by = EXCLUDED.updated_by",
                              (key, value, by))
        self._overrides = None
        return self.overrides()

    def access_counts(self) -> dict[str, int]:
        """How many cases follow the office's default access and how many are restricted to their members,
        strictly confidential ones left out (no setting changes them): for the confirmation in Settings."""
        rows = self._execute("SELECT access, count(*) FROM cases WHERE NOT confidential GROUP BY access").fetchall()
        return {"default": 0, "restricted": 0, **{r[0]: r[1] for r in rows}}

    def manages(self, user: str) -> int:
        """How many cases this user manages (an account can't go while it manages one, decision 6)."""
        return self._execute("SELECT count(*) FROM cases WHERE manager = %s", (user,)).fetchone()[0]

    # ------------------------------------------------------------------ members (stage 2)
    def members(self, case_id: uuid.UUID) -> list[Member]:
        """The case's members, its manager first, then by name."""
        rows = self._execute('SELECT "user", username, name, role, added_by, added_at FROM case_members WHERE case_id = %s'
                             " ORDER BY (role = 'manager') DESC, lower(name), username", (case_id,)).fetchall()
        return [Member(user=r[0], username=r[1], name=r[2], role=r[3], added_by=r[4], added_at=r[5]) for r in rows]

    def set_member(self, case_id: uuid.UUID, user: str, role: Role, by: str, username: str = "", name: str = "") -> Member:
        """Add a member, or change their role. Not for the manager role: use ``set_manager``
        (there is exactly one manager, decision 6)."""
        if role == "manager":
            raise ValueError("use set_manager")
        row = self._execute(
            'INSERT INTO case_members (case_id, "user", role, added_by, username, name) VALUES (%s, %s, %s, %s, %s, %s)'
            ' ON CONFLICT (case_id, "user") DO UPDATE SET role = EXCLUDED.role,'
            "   username = CASE WHEN EXCLUDED.username = '' THEN case_members.username ELSE EXCLUDED.username END,"
            "   name = CASE WHEN EXCLUDED.name = '' THEN case_members.name ELSE EXCLUDED.name END"
            " WHERE case_members.role <> 'manager'"
            ' RETURNING "user", username, name, role, added_by, added_at', (case_id, user, role, by, username, name)).fetchone()
        if row is None:
            raise ValueError("the manager's role is changed by handing the case over")
        return Member(user=row[0], username=row[1], name=row[2], role=row[3], added_by=row[4], added_at=row[5])

    def remove_member(self, case_id: uuid.UUID, user: str) -> bool:
        """Remove a member; never the manager (hand the case over first). False if not a member."""
        return self._execute('DELETE FROM case_members WHERE case_id = %s AND "user" = %s AND role <> \'manager\'',
                             (case_id, user)).rowcount > 0

    def set_manager(self, case_id: uuid.UUID, user: str, by: str, username: str = "", name: str = "") -> Case | None:
        """Hand the case over: ``user`` becomes its manager (added as a member if needed), the
        previous manager stays on as a contributor. One transaction. None if the case doesn't exist."""
        with self.transaction():
            row = self._execute("SELECT manager FROM cases WHERE id = %s FOR UPDATE", (case_id,)).fetchone()
            if row is None:
                return None
            previous = row[0]
            if previous != user:
                self._execute('UPDATE case_members SET role = %s WHERE case_id = %s AND "user" = %s',
                              ("contributor", case_id, previous))
                self._execute(
                    'INSERT INTO case_members (case_id, "user", role, added_by, username, name) VALUES (%s, %s, %s, %s, %s, %s)'
                    ' ON CONFLICT (case_id, "user") DO UPDATE SET role = EXCLUDED.role,'
                    "   username = CASE WHEN EXCLUDED.username = '' THEN case_members.username ELSE EXCLUDED.username END,"
                    "   name = CASE WHEN EXCLUDED.name = '' THEN case_members.name ELSE EXCLUDED.name END",
                    (case_id, user, "manager", by, username, name))
            row = self._execute(f"UPDATE cases SET manager = %s, updated_at = now() WHERE id = %s RETURNING {self._COLS}",
                                (user, case_id)).fetchone()
        return self._case(row, self.role_of(case_id, by))

    def depart(self, sub: str, username: str, name: str, by: str) -> int:
        """An account deleted by an administrator: out of every case it was in (it manages none: ``manages``
        first), its pins gone, its name kept for what it did there (``departed_names``). One transaction; how
        many cases it left. A line in each case's access log, by the administrator."""
        with self.transaction():
            self._execute("INSERT INTO departed_accounts (sub, username, name, deleted_by) VALUES (%s, %s, %s, %s)"
                          " ON CONFLICT (sub) DO UPDATE SET username = EXCLUDED.username, name = EXCLUDED.name,"
                          " deleted_at = now(), deleted_by = EXCLUDED.deleted_by", (sub, username, name, by))
            left = [r[0] for r in self._execute('DELETE FROM case_members WHERE "user" = %s AND role <> \'manager\''
                                                ' RETURNING case_id', (sub,)).fetchall()]
            self._execute('DELETE FROM case_pins WHERE "user" = %s', (sub,))
            for case_id in left:
                self.log(case_id, by, "member_removed", {"user": sub, "account_deleted": True})
        return len(left)

    def departed_names(self, subs: list[str] | None = None) -> dict[str, str]:
        """The names of deleted accounts (all, or these), for what they did in the cases."""
        rows = self._execute("SELECT sub, name, username FROM departed_accounts"
                             + (" WHERE sub = ANY(%s)" if subs is not None else ""), ((list(subs),) if subs is not None else ())).fetchall()
        return {r[0]: r[1] or r[2] for r in rows}

    def members_of(self, case_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[Member]]:
        """The members of several cases at once, the manager first, then by name (the overviews)."""
        rows = self._execute('SELECT case_id, "user", username, name, role, added_by, added_at FROM case_members'
                             " WHERE case_id = ANY(%s) ORDER BY case_id, (role = 'manager') DESC, lower(name), username",
                             (list(case_ids),)).fetchall()
        out: dict[uuid.UUID, list[Member]] = {c: [] for c in case_ids}
        for r in rows:
            out.setdefault(r[0], []).append(Member(user=r[1], username=r[2], name=r[3], role=r[4], added_by=r[5], added_at=r[6]))
        return out

    def last_activity(self, case_ids: list[uuid.UUID]) -> dict[uuid.UUID, tuple[datetime, str]]:
        """Per case, the latest line of its access log: when, and who (their Keycloak id). One look in the
        index per case: ``DISTINCT ON`` over the log read every line of every case (1 s for 300 cases with
        3,000 lines each), and the log keeps 180 days."""
        rows = self._execute('SELECT c.id, e.at, e."user" FROM unnest(%s::uuid[]) AS c (id)'
                             ' CROSS JOIN LATERAL (SELECT at, "user" FROM case_events WHERE case_id = c.id'
                             "                     ORDER BY at DESC, id DESC LIMIT 1) AS e", (list(case_ids),)).fetchall()
        return {r[0]: (r[1], r[2]) for r in rows}

    # ------------------------------------------------------------------ the access log (stage 2)
    def log(self, case_id: uuid.UUID, user: str, action: str, detail: dict | None = None) -> None:
        """One line: who did what in the case. ``detail`` names ids and roles, never text."""
        self._execute('INSERT INTO case_events (case_id, "user", action, detail) VALUES (%s, %s, %s, %s)',
                      (case_id, user, action, json.dumps(detail or {})))

    def events(self, case_id: uuid.UUID, limit: int = MAX_EVENTS) -> list[CaseEvent]:
        """The case's access log, newest first, within the retention."""
        self.purge_events()
        rows = self._execute('SELECT e.id, e."user", e.at, e.action, e.detail, coalesce(m.name, d.name, \'\') FROM case_events e'
                             ' LEFT JOIN case_members m ON m.case_id = e.case_id AND m."user" = e."user"'
                             ' LEFT JOIN departed_accounts d ON d.sub = e."user"'
                             " WHERE e.case_id = %s ORDER BY e.at DESC, e.id DESC LIMIT %s", (case_id, limit)).fetchall()
        known = [r for r in rows if r[3] in CASE_ACTIONS]
        if len(known) < len(rows):  # written by a newer version, after going back to this one: said here, not a failed log
            log.warning("access log: %d line(s) of an action this version doesn't know left out", len(rows) - len(known))
        return [CaseEvent(id=r[0], user=r[1], at=r[2], action=r[3], detail=EventDetail.kept(r[4]), name=r[5]) for r in known]

    def purge_events(self) -> int:
        """Delete access-log lines older than the retention; how many."""
        return self._execute("DELETE FROM case_events WHERE at < now() - make_interval(days => %s)",
                             (EVENT_RETENTION_DAYS,)).rowcount
