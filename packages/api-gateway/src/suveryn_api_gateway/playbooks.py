"""Playbook runs (suveryn-tracker#51): the record of a playbook at work in a case. Design:
docs/design/playbooks.md; the playbooks' content and identity: ``suveryn_playbooks``; the routine
that walks a run's steps: ``playbook_runtime``.

A run is the playbook's state, keyed by its case (cases.md, decision 9: the case stays open or
closed; the playbook's progress is in its run). The runtime moves it from step to step: a
``request`` waits for documents, a ``read`` asks the model once over the case's uploaded documents
(``suveryn_harness.facts``, as before), an ``ask`` waits for a person's answers about what the
documents didn't contain, a ``checkpoint`` waits for a person to confirm every fact, a ``produce``
writes the summary into the case as a document with origin ``playbook`` (never a source for
answers: cases.md, decision 7). This module stores runs, their facts and their thread; it decides
nothing about rights (the gateway checks ``cases.may`` first) and nothing about order (the runtime).

**Facts have a record of their own** (``case_facts``): one row per version, never rewritten. The
model's reading is ``proposed`` (or ``not_established`` when the documents don't contain it); a
person's answer to an ``ask`` is ``proposed`` from a person; the checkpoint writes ``confirmed``
(or ``not_established`` when the person clears it). A version that replaces another points at it
(``replaces``) and the older one becomes ``superseded``. The model never writes ``confirmed``.
``Run.facts`` is assembled from the current versions (``RunFact``: as read, confirmed, citations).

**The thread** is a conversation (``conversations``, ``run_id`` set, decision, 30 October 2026): made with
the run, titled with the playbook, shared with the case, listed beside the case's other
conversations. Its turns are rows in ``turns`` (``conversations.TurnStore``): the playbook's questions
and the people's answers, appended, stamped with who and when.

**Stop and cancel** (Pod check of d0f680e, question Q): a stopped run keeps its confirmed facts as the
case's and supersedes the proposed ones; a cancelled run supersedes every current version it has,
confirmed ones included, so nothing from it is the case's any more. Superseded rows stay: the record
is whole, nothing is rewritten.

Identity and provenance: every run records ``playbook_id`` and ``playbook_version``; so does the
result document's name. ``suveryn_playbooks.covered`` is reported with the playbooks; an uncovered
playbook runs with a warning, never a block (the licensing model, development context §8).

Review notes:
- The model's answer, the passages, the people's answers: document text, never logged. Errors are
  stored by kind.
- Only ``uploaded`` documents in the run's case are read (the retriever checks the scope again).
- Everything a run holds (its facts, its turns) goes with the case (``delete_case``).
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, ValidationError, model_serializer
from suveryn_harness.facts import MAX_VALUE, FactAlternative, FactCitation, RunFact, computed_or_none, marked
from suveryn_harness.language import load
from suveryn_harness.messages import message, stored
from suveryn_harness.support import answer_warnings
from suveryn_playbooks import LANGUAGES, Playbook, StepKind, covered, from_record, to_record

from .conversations import SCHEMA as CONVERSATIONS_SCHEMA
from .conversations import Turn, TurnStore
from .description import Answer
from .problems import Message

log = logging.getLogger("suveryn.gateway")

SCHEMA = CONVERSATIONS_SCHEMA + """
CREATE TABLE IF NOT EXISTS playbook_runs (
    id uuid PRIMARY KEY,
    case_id uuid NOT NULL,
    playbook_id text NOT NULL,
    playbook_version text NOT NULL,
    status text NOT NULL,
    documents uuid[] NOT NULL DEFAULT '{}',
    started_by text NOT NULL,
    started_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    confirmed_by text,
    confirmed_at timestamptz,
    model text,
    error text,
    result_document_id uuid,
    out_of_date boolean NOT NULL DEFAULT false,
    -- What its reading found to check, as warnings of the registry: a passage that addresses an AI (#157).
    warnings jsonb NOT NULL DEFAULT '[]',
    -- The routine (docs/design/playbooks.md, "The routine"): where the run is, each step's state, and
    -- the pauses and endings. The facts are in case_facts, one row per version.
    step text,
    steps jsonb NOT NULL DEFAULT '{}'::jsonb,
    language text NOT NULL DEFAULT 'en',
    document_language text,   -- the language its document is written in, when chosen (the case's, or at the start)
    written_language text,    -- the language its current summary was written in
    paused_by text,
    paused_at timestamptz,
    ended_by text,
    ended_reason text,
    starter text,             -- the starter's id: who may stop or cancel (started_by is the shown name)
    conversation_id uuid NOT NULL,  -- the run's conversation: its thread (conversations.run_id points back)
    -- The manifest the run started under, as a record (suveryn_playbooks.record): its facts, steps,
    -- instructions and words. A run reads its own, whatever is installed later.
    manifest jsonb NOT NULL,
    -- Which documents answered which named request (request step id -> document ids): what a read
    -- aimed at that request reads (docs/design/playbooks.md, "Documents by name").
    requested jsonb NOT NULL DEFAULT '{}'::jsonb,
    -- The check steps' results (step id -> status, both sides, what is missing), as last computed by
    -- the server on the run's values (docs/design/playbooks.md, "Checks"). Never a block.
    checks jsonb NOT NULL DEFAULT '{}'::jsonb
);
CREATE INDEX IF NOT EXISTS playbook_runs_case ON playbook_runs (case_id, started_at DESC);
CREATE TABLE IF NOT EXISTS playbook_settings (
    playbook_id text PRIMARY KEY,
    active boolean NOT NULL DEFAULT true,
    updated_at timestamptz NOT NULL DEFAULT now(),
    updated_by text NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS case_facts (
    id uuid PRIMARY KEY,
    case_id uuid NOT NULL,
    run_id uuid NOT NULL,
    step_id text NOT NULL,
    fact_id text NOT NULL,
    kind text NOT NULL,
    value text NOT NULL DEFAULT '',
    status text NOT NULL CHECK (status IN ('proposed', 'confirmed', 'not_established', 'superseded')),
    source jsonb NOT NULL,
    issues jsonb NOT NULL DEFAULT '[]'::jsonb,
    "by" text NOT NULL,
    at timestamptz NOT NULL DEFAULT now(),
    replaces uuid,
    seq bigserial                    -- insertion order: ``at`` is one instant for every row of a transaction
);
CREATE INDEX IF NOT EXISTS case_facts_case_fact ON case_facts (case_id, fact_id, seq DESC);
CREATE INDEX IF NOT EXISTS case_facts_run ON case_facts (run_id, seq);
"""

# reading: a model call in flight. waiting: for a person (a request, an ask, the checkpoint).
# paused, done, stopped, cancelled, failed as docs/design/playbooks.md defines them.
Status = Literal["reading", "waiting", "paused", "done", "stopped", "cancelled", "failed"]
ACTIVE: tuple[str, ...] = ("reading", "waiting", "paused")
StepStatus = Literal["pending", "active", "done", "skipped"]
FactStatus = Literal["proposed", "confirmed", "not_established", "superseded"]
MAX_RUNS_LISTED = 100
MAX_ANSWER = 4000


class StepState(Answer):
    status: StepStatus = "pending"
    by: str | None = None
    at: datetime | None = None
    because: str | None = None   # skipped by its ``when``: the condition as written, and the choice's value ("contribution_kind == cash; in_kind")
    # a read whose documents were longer than one reading takes: their names. The model saw the passages that best
    # match the facts, not every page, so a fact not found may still be in them (said in the thread and the summary).
    in_part: list[str] = Field(default_factory=list)


class RunSummary(Answer):
    id: str
    case_id: str
    playbook_id: str
    playbook_version: str
    status: Status
    documents: list[str]
    started_by: str                      # the username, as the UI shows it (the access log holds the id)
    started_at: datetime
    finished_at: datetime | None = None
    confirmed_by: str | None = None
    confirmed_at: datetime | None = None
    model: str | None = None
    failure: Message | None = None  # why it failed: a code of the registry (docs/design/messages.md), read back by ``stored``
    result_document_id: str | None = None
    out_of_date: bool = False
    step: str | None = None              # the step the run is on (None: not started, or ended)
    language: str = "en"                 # the thread's language: the starter's interface language at the start
    # The language its document is written in when chosen (suveryn-tracker#131): the case's, or one chosen at the start.
    # None: decided each time its document is written, from the documents it read by then, else the thread's
    # (``Runtime.document_language``).
    document_language: str | None = None
    written_language: str | None = None  # the language its current summary was written in (its Word file says the same)
    paused_by: str | None = None
    paused_at: datetime | None = None
    ended_by: str | None = None          # who stopped or cancelled it
    ended_reason: str | None = None      # the reason given for a cancel
    starter: str | None = None           # the starter's Keycloak id (rights)
    title: dict[str, str] = Field(default_factory=dict)  # the playbook's title per language, for a chip anywhere (filled by the routes)
    step_kind: StepKind | None = None    # the kind of the step the run is on (request, read, ask, checkpoint), for the chip's words
    conversation_id: str = ""            # the run's conversation: its thread, in the case's list of conversations


class CheckOut(Answer):
    """One check step's result as last computed (``suveryn_harness.checks``): the rule holds, fails (both
    sides as computed, for the notary) or is open (values it needs are missing or can't be read)."""

    status: Literal["holds", "fails", "open"]
    rule: str
    left: str = ""
    right: str = ""
    missing: list[str] = Field(default_factory=list)


# The kinds of a playbook's own turn (turn_kinds.json; the server writes no other, ``RunStore.say``).
TurnKind = Literal[tuple(json.loads((Path(__file__).parent / "turn_kinds.json").read_text(encoding="utf-8"))["kinds"])]


class Attached(Answer):
    """A document that came with a person's turn: its id in the case, and its name."""

    documentId: str  # noqa: N815 - the chat UI's own name for it, as a saved conversation's attachments have it
    filename: str


class TurnMeta(BaseModel):
    """What a turn of a run's thread means. A playbook's turn is its meaning only (``kind`` and its facts, never a
    sentence: the screen words it in each reader's language; the decision of 12 November 2026). A person's turn says
    what came with their words. Only what the turn says is kept and sent, so no member is always there (the
    description's test names them, ``SOMETIMES``).

    A playbook's: ``request``, ``ask`` (``facts`` asked, ``found`` of ``total``), ``checkpoint`` (``found``, ``total``,
    ``issues``, ``failing``, ``differ``), ``skipped_step`` (``step``, ``fact``, ``value``, ``when``), ``read_in_part``
    (``step``, ``documents``), ``late_documents`` (``step``, ``documents``, ``reads``, ``reopened``), ``unplaced`` and
    ``already_unknown`` (``facts``), ``changed`` (``fact``, ``value``), ``confirmed``, ``paused``, ``resumed``,
    ``stopped``, ``cancelled`` (``reason``). A person's: ``answers`` (a value per fact), ``attachments``, ``none``,
    ``unknown``, ``case_documents``, ``late``."""

    kind: TurnKind | None = None
    facts: list[str] | None = None
    found: int | None = None
    total: int | None = None
    issues: int | None = None
    failing: int | None = None
    differ: int | None = None
    step: str | None = None
    fact: str | None = None
    value: str | None = None
    when: str | None = None
    documents: list[str] | None = None
    reads: list[str] | None = None
    reopened: bool | None = None
    reason: str | None = None
    answers: dict[str, str] | None = None
    attachments: list[Attached] | None = None
    none: bool | None = None
    unknown: bool | None = None
    case_documents: bool | None = None
    late: bool | None = None

    @model_serializer(mode="wrap")
    def _what_was_said(self, handler):
        return {k: v for k, v in handler(self).items() if k in self.model_fields_set}

    @classmethod
    def kept(cls, meta: object) -> "TurnMeta":
        """A turn's meaning as it was kept: each member that is what this says it is, and nothing else (a member kept in
        another shape, as a thread from before the decision of 12 November 2026 may have, is left out, never the turn)."""
        kept = meta if isinstance(meta, dict) else {}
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


class RunTurn(Answer):
    """One line of a run's thread: a person's words, or the playbook's turn, which is its meaning only."""

    seq: int
    role: Literal["user", "assistant", "playbook"]
    step_id: str | None
    by: str                       # the username, the playbook id for its own turns
    at: datetime
    text: str
    meta: TurnMeta

    @classmethod
    def of(cls, turn: Turn) -> "RunTurn":
        return cls(seq=turn.seq, role=turn.role, step_id=turn.step_id, by=turn.by, at=turn.at, text=turn.text, meta=TurnMeta.kept(turn.meta))


class StaleFacts(Exception):
    """A confirmation made on values that have changed since the person saw them (suveryn-tracker#135)."""


class Run(RunSummary):
    facts: list[RunFact] = Field(default_factory=list)
    # Which state of the facts this is: it moves with every version written. A confirmation sends it back
    # (``ConfirmIn.seen``), so the server knows the person confirmed what stands (suveryn-tracker#135).
    facts_seq: int = 0
    # Per named request (step id), the documents that answered it (ids in the case): what a read aimed at it reads.
    requested: dict[str, list[str]] = Field(default_factory=dict)
    # Per check step (step id), its result on the run's values as they stand; recomputed when a value changes.
    checks: dict[str, CheckOut] = Field(default_factory=dict)
    # The playbook the run started under, as the UI needs it (labels, steps, lists), from the run's own record.
    playbook: PlaybookOut
    # What to check about its reading: a passage it was given addresses an AI (``answer.source_instruction_like``;
    # suveryn-tracker#157), stored as it is sent, as codes and parameters.
    warnings: list[Message] = Field(default_factory=list)
    steps: dict[str, StepState] = Field(default_factory=dict)
    turns: list[RunTurn] = Field(default_factory=list)


# A document's language as a person chooses it (suveryn-tracker#131): one of the product's languages.
DocumentLanguage = Literal[LANGUAGES]  # type: ignore[valid-type]


class StartIn(BaseModel):
    """Body of ``POST /v1/cases/{id}/playbooks/{playbook}/runs``: which documents to read (none: all
    the case's uploaded documents, at the time the read step runs) and the thread's language."""

    document_ids: list[str] = Field(default_factory=list, max_length=50)
    language: str | None = Field(default=None, pattern=r"^[a-z]{2}$")  # None: the caller's Accept-Language, else English
    # The language its document is written in, chosen at the start; None: the case's (suveryn-tracker#131); "auto":
    # the language of the documents it reads, whatever the case's (suveryn-tracker#288, the founder's choice)
    document_language: DocumentLanguage | Literal["auto"] | None = None


class AnswerIn(BaseModel):
    """Body of ``POST …/runs/{run}/answer``: a person's answer to the step the run is waiting on.
    For an ``ask``: ``facts`` (a value per fact asked; empty: not known yet). For a ``request``:
    nothing (the documents are in the case; the runtime counts them) or ``none: true`` (there is no
    such document, when the step allows it). ``text`` is what the person wrote, if anything: the thread keeps the
    values given (``answers``) and the screen words them in each reader's language."""

    step_id: str = Field(min_length=1, max_length=50)
    text: str = Field(default="", max_length=MAX_ANSWER)
    facts: dict[str, str] | None = None
    none: bool = False
    documents: list[str] = Field(default_factory=list, max_length=50)   # request: the documents that answer it (ids in the case)


class ConfirmedFact(BaseModel):
    id: str = Field(min_length=1, max_length=120)   # a fact id, or a path into a list (``founders[2].name``)
    confirmed: str = Field(max_length=MAX_VALUE)


class ConfirmIn(BaseModel):
    """Body of ``PUT …/runs/{run}/facts``: every fact's confirmed value (a correction, the value as
    read, or empty). The summary is written in the run's document language."""

    facts: list[ConfirmedFact] = Field(min_length=1, max_length=1000)
    # ``Run.facts_seq`` of the run as the person saw it. When a colleague changed a fact since, the confirmation is
    # refused (409) and nothing is written: an old screen can't put a value back (suveryn-tracker#135). The chat
    # UI always sends it; without it nothing is compared.
    seen: int | None = Field(default=None, ge=0)


class CancelIn(BaseModel):
    reason: str = Field(default="", max_length=500)


class FactIn(BaseModel):
    """Body of ``PUT …/runs/{run}/facts/{fact}``: a value from a playbook's card, *Adjust* or *Fill in*
    (the value unchanged: the person checked it)."""

    value: str = Field(min_length=1, max_length=MAX_VALUE)


class SayIn(BaseModel):
    """Body of ``POST …/runs/{run}/say``: what a person writes in the run's conversation (the founder, 30
    October 2026: a playbook is a conversation). At a ``request``: the documents just added
    (``documents``, ids in the case). At an ``ask``: an answer in words, mapped to the facts asked, or
    ``unknown`` (the quick reply "Not known yet"). At the checkpoint: a correction in words."""

    text: str = Field(default="", max_length=MAX_ANSWER)
    documents: list[str] = Field(default_factory=list, max_length=50)
    unknown: bool = False
    case_documents: bool = False  # at a ``request``: the quick reply "Use the documents in the case", no words needed


class PlaybookWords(Answer):
    """A playbook's words in one language (``suveryn_playbooks.Wording``)."""

    title: str
    summary: str
    labels: dict[str, str]
    questions: dict[str, str] = Field(default_factory=dict)
    checks: dict[str, str] = Field(default_factory=dict)   # a sentence per check step: what holds when it holds
    steps: dict[str, str] = Field(default_factory=dict)    # a name per step, for the line that says it was skipped
    facts_title: str = ""   # the facts panel's heading ("Facts for the deed"); empty: the UI's generic one


class StepOut(Answer):
    id: str
    kind: StepKind
    needs: list[str]
    facts: list[str] = Field(default_factory=list)
    by: Literal["anyone_in_case", "manager"] = "anyone_in_case"   # checkpoint: who may pass it, so the UI can say who confirms
    allow_none: bool = False     # request: a person may answer that there is no such document (the UI offers it)


class PlaybookOut(Answer):
    """One playbook that fits a case (``GET /v1/cases/{id}/playbooks``), or one of all of them for the
    administrator (``GET /v1/admin/playbooks``, with ``active``)."""

    id: str
    slug: str
    pack: str
    version: str
    name: str
    covered: bool   # certified and in the appliance's manifest; false: runs with a warning, never blocked (§8)
    facts: list[str]
    # format 3: per list fact, its entries' field ids ([] for a list of plain values), so the UI can offer an entry to add
    lists: dict[str, list[str]] = Field(default_factory=dict)
    kinds: dict[str, str] = Field(default_factory=dict)   # per fact and field (``founders.shares``): text, amount, date, number, choice
    choices: dict[str, list[str]] = Field(default_factory=dict)   # per choice fact, its options, so the UI can offer them
    case_types: list[str] = Field(default_factory=list)
    text: dict[str, PlaybookWords] = Field(default_factory=dict)  # per language: what the UI shows (docs/translations.md)
    active: bool = True   # an administrator switched it off: it leaves the composer's menu (docs/design/admin.md)
    steps: list[StepOut] = Field(default_factory=list)  # the routine, so the UI can name the step a run is on


class LateIn(BaseModel):
    """Body of ``POST …/runs/{run}/documents``: documents that came after their request was answered (decision of
    10 November 2026). ``step_id`` names the request they belong to (a named one: the bank certificate);
    ``documents`` are ids in the case; ``text`` is what the person wrote with them, if anything."""

    step_id: str = Field(min_length=1, max_length=64)
    documents: list[str] = Field(min_length=1, max_length=50)
    text: str = Field(default="", max_length=MAX_ANSWER)


class ActiveIn(BaseModel):
    """Body of ``PUT /v1/admin/playbooks/{slug}``."""

    active: bool


def playbook_out(p: Playbook, inactive: frozenset[str] | set[str] = frozenset()) -> PlaybookOut:
    """A playbook as the UI needs it: identity, words per language, steps, its lists and the kind of every value."""
    return PlaybookOut(id=p.id, slug=p.slug, pack=p.pack, version=p.version, name=p.name, covered=covered(p.id),
                       facts=[f.id for f in p.facts], case_types=list(p.case_types), active=p.id not in inactive,
                       lists={f.id: [x.id for x in f.fields] for f in p.facts if f.kind == "list"},
                       choices={f.id: list(f.options) for f in p.facts if f.kind == "choice"},
                       kinds={**{f.id: f.leaf_kind for f in p.facts}, **{f"{f.id}.{x.id}": x.kind for f in p.facts for x in f.fields}},
                       text={lang: PlaybookWords(title=w.title, summary=w.summary, labels=w.labels, questions=w.questions, checks=w.checks,
                                                 steps=w.steps, facts_title=w.facts_title)
                             for lang, w in p.text.items()},
                       steps=[StepOut(id=s.id, kind=s.kind, needs=list(s.needs), facts=list(s.facts), by=s.by, allow_none=s.allow_none)
                              for s in p.steps])


def summary_text(playbook: Playbook, reference: str, run: Run, language: str) -> str:
    """The confirmed facts as the result document's text: a heading, one paragraph per fact, the
    sources. Stored in the case with origin ``playbook`` and offered as a Word download by the UI.

    Provenance: the id and version written are the **run's** (what read the documents), never the
    playbook as installed now: a run started under 1.0 and confirmed after an upgrade says 1.0
    (review 2026-10-17). ``playbook`` only supplies the labels."""
    from .playbook_runtime import shown_facts
    words = playbook.wording(language)
    said = WORDS.get(language, WORDS["en"])  # the gateway's own words for the summary (lang/<lang>.json)
    page = said["page"]
    lines = [f"{words.title} {reference}", f"{run.playbook_id} {run.playbook_version}"]
    for f in shown_facts(run.facts):
        value = f.confirmed if f.confirmed is not None else f.value
        sources = ", ".join(f"{c.filename}{f' {page} {c.page}' if c.page else ''}" for c in f.citations)
        lines.append(f"{words.label(f.id)}: {value or '—'}" + (f" ({sources})" if sources and value else ""))
    # the checks, as last computed on the confirmed values: what each says, and whether it holds
    for step in playbook.steps:
        c = run.checks.get(step.id)
        if step.kind != "check" or c is None:
            continue  # a check skipped by its when has no result and no line
        rule = words.checks.get(step.id, step.rule)
        detail = f" ({c.left} / {c.right})" if c.status == "fails" else ""
        lines.append(f"{rule}: {said['check_' + c.status]}{detail}")
    in_part = list(dict.fromkeys(name for state in run.steps.values() for name in state.in_part))
    if in_part:
        lines.append(f"{said['read_in_part']}: {', '.join(in_part)}")
    return "\n\n".join(lines)


# The kinds of a playbook's own turn, shared with the chat UI, which words each (turn_kinds.json).
TURN_KINDS = frozenset(json.loads((Path(__file__).parent / "turn_kinds.json").read_text(encoding="utf-8"))["kinds"])
# The words the gateway writes itself, per language (docs/translations.md): a check's result and the line for
# documents read in part in the summary; the chat UI has the check's three words in its own files.
WORDS = load(Path(__file__).parent / "lang")


# ------------------------------------------------------------------------- the store

class RunStore(TurnStore):
    """Playbook runs, their facts and their thread in PostgreSQL; creates its tables on connect. The
    store decides nothing about rights: the gateway checks ``cases.may`` before anything is read or
    changed. ``TurnStore`` gives it the thread on the same connection."""

    schema = SCHEMA

    def __init__(self, database_url: str):
        super().__init__(database_url)
        log.info("playbook store ready: playbook_runs, case_facts, turns")  # the schema is idempotent DDL, run silently

    COLUMNS = ("id, case_id, playbook_id, playbook_version, status, documents, started_by, started_at, finished_at,"
               " confirmed_by, confirmed_at, model, error, result_document_id, out_of_date,"
               " step, language, paused_by, paused_at, ended_by, ended_reason, starter, conversation_id, document_language,"
               " written_language")
    _N = 25  # columns above; ``warnings`` and ``steps`` follow in ``get``

    # -- runs

    def create(self, case_id: uuid.UUID, playbook: Playbook, documents: list[str], started_by: str, model: str | None,
               language: str = "en", starter: str | None = None, document_language: str | None = None) -> Run:
        """A new run at its first step (the runtime sets the step and status straight after), with its
        conversation in the case, titled with the playbook in every language. ``started_by`` is the
        name shown; ``starter`` the id rights are checked against, and the conversation's owner."""
        run_id, conversation_id = uuid.uuid4(), uuid.uuid4()
        steps = {s.id: StepState().model_dump(mode="json") for s in playbook.steps}
        with self.transaction():
            self.create_for_run(conversation_id, run_id, starter or started_by, playbook.wording(language).title, case_id,
                                {lang: playbook.wording(lang).title for lang in LANGUAGES})
            self._execute("INSERT INTO playbook_runs (id, case_id, playbook_id, playbook_version, status, documents, started_by, model,"
                          " steps, language, starter, conversation_id, manifest, document_language)"
                          " VALUES (%s, %s, %s, %s, 'waiting', %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                          (run_id, case_id, playbook.id, playbook.version, [uuid.UUID(d) for d in documents], started_by, model,
                           json.dumps(steps), language, starter, conversation_id, json.dumps(to_record(playbook)), document_language))
        return self.get(run_id, case_id)  # type: ignore[return-value]

    def say(self, run: RunSummary, role: str, by: str, text: str, step_id: str | None = None, meta: dict | None = None,
            once: bool = False) -> Turn:
        """A turn at the end of the run's conversation (``once``: not if the last turn says the same). A person's turn
        holds what they wrote; a playbook's holds its meaning only, a kind of ``TURN_KINDS`` and its facts, never a
        sentence: the screen words it in each reader's language (decision of 12 November 2026)."""
        if role == "playbook" and (text or (meta or {}).get("kind") not in TURN_KINDS):
            raise ValueError(f"a playbook turn is a kind of TURN_KINDS without text, not {(meta or {}).get('kind')!r}")
        return self.append(uuid.UUID(run.conversation_id), role, by, text, step_id, meta, once)

    def active(self, case_id: uuid.UUID, playbook_id: str) -> RunSummary | None:
        """The one run of this playbook in this case that is still going (reading, waiting or paused), if any."""
        r = self._execute(f"SELECT {self.COLUMNS} FROM playbook_runs WHERE case_id = %s AND playbook_id = %s"
                          " AND status IN ('reading', 'waiting', 'paused') ORDER BY started_at DESC LIMIT 1",
                          (case_id, playbook_id)).fetchone()
        return self._summary(r) if r else None

    def active_in_cases(self, case_ids: list[uuid.UUID]) -> dict[str, RunSummary]:
        """The live run per case (any playbook; the newest), for the case list's chip."""
        if not case_ids:
            return {}
        rows = self._execute(f"SELECT DISTINCT ON (case_id) {self.COLUMNS} FROM playbook_runs WHERE case_id = ANY(%s)"
                             " AND status IN ('reading', 'waiting', 'paused') ORDER BY case_id, started_at DESC",
                             (case_ids,)).fetchall()
        return {str(r[1]): self._summary(r) for r in rows}

    def get(self, run_id: uuid.UUID, case_id: uuid.UUID) -> Run | None:
        r = self._execute(f"SELECT {self.COLUMNS}, warnings, steps, manifest, requested, checks FROM playbook_runs"
                          " WHERE id = %s AND case_id = %s", (run_id, case_id)).fetchone()
        if r is None:
            return None
        summary = self._summary(r)
        warnings, steps, manifest, requested, checks = r[self._N], r[self._N + 1], r[self._N + 2], r[self._N + 3], r[self._N + 4]
        return Run(**summary.model_dump(), facts=self.facts_for_run(run_id), facts_seq=self.facts_seq(run_id),
                   warnings=[Message(**w) for w in warnings or []],
                   steps={k: StepState(**v) for k, v in steps.items()}, turns=[RunTurn.of(t) for t in self.turns_of(uuid.UUID(summary.conversation_id))],
                   playbook=playbook_out(from_record(manifest), self.inactive()), requested=requested or {},
                   checks={k: CheckOut(**v) for k, v in (checks or {}).items()})

    def set_checks(self, run_id: uuid.UUID, checks: dict[str, dict]) -> None:
        """The check steps' results, as last computed."""
        self._execute("UPDATE playbook_runs SET checks = %s WHERE id = %s", (json.dumps(checks), run_id))

    def playbook_of(self, run_id: uuid.UUID, case_id: uuid.UUID) -> Playbook | None:
        """The playbook the run started under, from its own record (docs/design/playbooks.md, "The data
        model"): what the runtime walks and the harness reads, whatever is installed now. None: no such run."""
        r = self._execute("SELECT manifest FROM playbook_runs WHERE id = %s AND case_id = %s", (run_id, case_id)).fetchone()
        return from_record(r[0]) if r else None

    def list(self, case_id: uuid.UUID) -> list[RunSummary]:
        rows = self._execute(f"SELECT {self.COLUMNS} FROM playbook_runs WHERE case_id = %s ORDER BY started_at DESC LIMIT %s",
                             (case_id, MAX_RUNS_LISTED)).fetchall()
        return [self._summary(r) for r in rows]

    @staticmethod
    def _summary(r) -> RunSummary:
        return RunSummary(id=str(r[0]), case_id=str(r[1]), playbook_id=r[2], playbook_version=r[3], status=r[4],
                          documents=[str(d) for d in r[5]], started_by=r[6], started_at=r[7], finished_at=r[8],
                          confirmed_by=r[9], confirmed_at=r[10], model=r[11], failure=stored(r[12]),
                          result_document_id=str(r[13]) if r[13] else None, out_of_date=r[14],
                          step=r[15], language=r[16], paused_by=r[17], paused_at=r[18], ended_by=r[19], ended_reason=r[20], starter=r[21],
                          conversation_id=str(r[22]), document_language=r[23], written_language=r[24])

    def set_step(self, run_id: uuid.UUID, step: str | None, status: Status, steps: dict[str, StepState],
                 model: str | None = None, suspicious: list[int] | None = None) -> bool:
        """Where the run is now and the state of every step; the model and the suspicious sources when
        a read ended, kept as the warnings the run says (``support.answer_warnings``). False when the run is no
        longer going (stopped or cancelled while a read was in flight): nothing is written then."""
        self._execute("UPDATE playbook_runs SET step = %s, status = %s, steps = %s, model = coalesce(%s, model),"
                      " warnings = coalesce(%s, warnings),"
                      " finished_at = CASE WHEN %s IN ('done', 'stopped', 'cancelled', 'failed') THEN now() ELSE finished_at END"
                      " WHERE id = %s AND status IN ('reading', 'waiting', 'paused')",  # never reopens a run that ended meanwhile
                      (step, status, json.dumps({k: v.model_dump(mode="json") for k, v in steps.items()}), model,
                       None if suspicious is None else json.dumps([w.model_dump(mode="json") for w in answer_warnings([], [], [], suspicious)]),
                       status, run_id))
        return self._execute("SELECT 1 FROM playbook_runs WHERE id = %s AND status = %s", (run_id, status)).fetchone() is not None

    def set_documents(self, run_id: uuid.UUID, documents: list[str]) -> None:
        """Which documents the run's reads read (chosen at the start, every upload when a read runs, or the
        documents of the requests a read is aimed at): the union over the reads, kept for the out-of-date mark."""
        self._execute("UPDATE playbook_runs SET documents = COALESCE((SELECT array_agg(DISTINCT d) FROM unnest(documents || %s::uuid[]) AS d), '{}')"
                      " WHERE id = %s", ([uuid.UUID(d) for d in documents], run_id))

    def assign_documents(self, run_id: uuid.UUID, step_id: str, documents: list[str]) -> None:
        """The documents that answered a named request, added to what it has."""
        self._execute("UPDATE playbook_runs SET requested = jsonb_set(requested, ARRAY[%s], "
                      "(SELECT to_jsonb(array_agg(DISTINCT d)) FROM jsonb_array_elements_text(COALESCE(requested -> %s, '[]'::jsonb) || %s::jsonb) AS d))"
                      " WHERE id = %s", (step_id, step_id, json.dumps(documents), run_id))

    def fail(self, run_id: uuid.UUID, failure: dict) -> None:
        """The run couldn't go on. ``failure`` is a message of the registry (``suveryn_harness.messages.message``):
        stored as its code and parameters, never as text, and worded by whoever reads it, in their language."""
        self._execute("UPDATE playbook_runs SET status = 'failed', error = %s, finished_at = now() WHERE id = %s AND status = 'reading'",
                      (json.dumps(failure), run_id))

    def interrupt(self, older_than_s: int = 0) -> int:
        """Runs still ``reading`` whose model call can no longer be running: ``failed``, error
        ``run.interrupted``; how many. The call lives in the gateway's process (one per appliance), so at
        start-up every reading run is dead (``older_than_s`` 0), and the hourly sweep gives up on one
        that has been reading for longer than any model call takes."""
        return self._execute("UPDATE playbook_runs SET status = 'failed', error = %s, finished_at = now()"
                             " WHERE status = 'reading' AND coalesce((steps -> step ->> 'at')::timestamptz, started_at)"
                             " <= now() - make_interval(secs => %s)", (json.dumps(message("run.interrupted")), older_than_s)).rowcount

    def pause(self, run_id: uuid.UUID, by: str) -> bool:
        return self._execute("UPDATE playbook_runs SET status = 'paused', paused_by = %s, paused_at = now()"
                             " WHERE id = %s AND status = 'waiting'", (by, run_id)).rowcount == 1

    def resume(self, run_id: uuid.UUID) -> bool:
        return self._execute("UPDATE playbook_runs SET status = 'waiting', paused_by = NULL, paused_at = NULL"
                             " WHERE id = %s AND status = 'paused'", (run_id,)).rowcount == 1

    def end(self, run_id: uuid.UUID, status: Literal["stopped", "cancelled"], by: str, reason: str = "") -> bool:
        """Stop or cancel: terminal. The facts' fate is the caller's (``discard_proposed``, ``discard_all``)."""
        return self._execute("UPDATE playbook_runs SET status = %s, ended_by = %s, ended_reason = %s, finished_at = now(),"
                             " paused_by = NULL, paused_at = NULL WHERE id = %s AND status IN ('waiting', 'paused', 'reading')",
                             (status, by, reason or None, run_id)).rowcount == 1

    def set_confirmed(self, run_id: uuid.UUID, by: str) -> None:
        self._execute("UPDATE playbook_runs SET confirmed_by = %s, confirmed_at = now() WHERE id = %s", (by, run_id))

    def set_result(self, run_id: uuid.UUID, document_id: str, language: str | None = None) -> None:
        """The run's summary: a new one is current, so the run is no longer out of date (the earlier ones stay), with the
        language it was written in (its Word file says the same). What was chosen stays as it was."""
        self._execute("UPDATE playbook_runs SET result_document_id = %s, out_of_date = false, written_language = %s WHERE id = %s",
                      (uuid.UUID(document_id), language, run_id))

    def mark_out_of_date(self, case_id: uuid.UUID, document_id: str) -> int:
        """A document a run read was deleted (cases.md): the run stays, marked; how many."""
        return self._execute("UPDATE playbook_runs SET out_of_date = true WHERE case_id = %s AND %s = ANY(documents) AND NOT out_of_date",
                             (case_id, uuid.UUID(document_id))).rowcount

    def delete_case(self, case_id: uuid.UUID) -> int:
        """Everything the case's runs hold goes with them: their conversations (and so their turns), facts, runs."""
        with self.transaction():
            self._execute("DELETE FROM conversations WHERE run_id IN (SELECT id FROM playbook_runs WHERE case_id = %s)", (case_id,))
            self._execute("DELETE FROM case_facts WHERE case_id = %s", (case_id,))
            return self._execute("DELETE FROM playbook_runs WHERE case_id = %s", (case_id,)).rowcount

    def inactive(self) -> set[str]:
        """The playbook ids an administrator switched off (``playbook_settings``); every other is active."""
        return {r[0] for r in self._execute("SELECT playbook_id FROM playbook_settings WHERE NOT active").fetchall()}

    def set_active(self, playbook_id: str, active: bool, by: str) -> None:
        self._execute("INSERT INTO playbook_settings (playbook_id, active, updated_at, updated_by) VALUES (%s, %s, now(), %s)"
                      " ON CONFLICT (playbook_id) DO UPDATE SET active = EXCLUDED.active, updated_at = now(), updated_by = EXCLUDED.updated_by",
                      (playbook_id, active, by))

    # -- facts (case_facts): one row per version

    def facts_seq(self, run_id: uuid.UUID) -> int:
        """Which state of the run's facts this is: the newest version's number (0: none yet)."""
        return self._execute("SELECT coalesce(max(seq), 0) FROM case_facts WHERE run_id = %s", (run_id,)).fetchone()[0]

    def write_facts(self, case_id: uuid.UUID, run_id: uuid.UUID, step_id: str, rows: list[dict], seen: int | None = None,
                    reading: bool = False) -> bool:
        """Append versions. Each row: fact_id, kind, value, status, source (dict), issues, by, replaces (id or None).
        A replaced version becomes ``superseded``. With ``seen`` (a confirmation), nothing is written when the
        facts have moved since that state: ``StaleFacts``. With ``reading`` (what a read found), nothing is written,
        and False is the answer, when the run is no longer reading: stopped or cancelled meanwhile, its facts
        already discarded. Compared and written as one, under the store's lock."""
        with self.transaction():
            if seen is not None and self.facts_seq(run_id) != seen:
                raise StaleFacts
            if reading and (self._execute("SELECT status FROM playbook_runs WHERE id = %s FOR UPDATE", (run_id,)).fetchone()
                            or (None,))[0] != "reading":
                return False
            for row in rows:
                if row.get("replaces"):
                    self._execute("UPDATE case_facts SET status = 'superseded' WHERE id = %s AND status <> 'superseded'", (row["replaces"],))
                self._execute("INSERT INTO case_facts (id, case_id, run_id, step_id, fact_id, kind, value, status, source, issues, \"by\", replaces)"
                              " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                              (uuid.uuid4(), case_id, run_id, step_id, row["fact_id"], row["kind"], row.get("value", "")[:MAX_VALUE],
                               row["status"], json.dumps(row["source"]), json.dumps(row.get("issues", [])), row["by"], row.get("replaces")))
        return True

    def supersede(self, ids: list) -> None:
        """Mark versions superseded without a replacement: a list's "none" once a person adds entries."""
        for i in ids:
            self._execute("UPDATE case_facts SET status = 'superseded' WHERE id = %s AND status <> 'superseded'", (i,))

    def fact_rows(self, run_id: uuid.UUID) -> list[dict]:
        """Every version a run wrote, oldest first."""
        rows = self._execute("SELECT id, step_id, fact_id, kind, value, status, source, issues, \"by\", at, replaces FROM case_facts"
                             " WHERE run_id = %s ORDER BY seq", (run_id,)).fetchall()
        return [dict(id=r[0], step_id=r[1], fact_id=r[2], kind=r[3], value=r[4], status=r[5], source=r[6], issues=r[7], by=r[8], at=r[9],
                     replaces=r[10]) for r in rows]

    def current_versions(self, run_id: uuid.UUID) -> dict[str, dict]:
        """Per fact, the newest version that isn't superseded. A later document's reading that competes with a
        confirmed or answered value (``source.competes``) is not current: it waits beside it (``alternatives``)."""
        out: dict[str, dict] = {}
        for row in self.fact_rows(run_id):
            if row["status"] != "superseded" and not row["source"].get("competes"):
                out[row["fact_id"]] = row
        return out

    def alternatives(self, run_id: uuid.UUID) -> dict[str, dict]:
        """Per fact, the newest competing reading still waiting for a person to choose."""
        out: dict[str, dict] = {}
        for row in self.fact_rows(run_id):
            if row["status"] != "superseded" and row["source"].get("competes"):
                out[row["fact_id"]] = row
        return out

    def reopen(self, run_id: uuid.UUID) -> bool:
        """A confirmed run with a document added later goes back to waiting; its summary is out of date until a new
        one is made. False when the run isn't done (or meanwhile isn't)."""
        return self._execute("UPDATE playbook_runs SET status = 'waiting', out_of_date = true, finished_at = NULL"
                             " WHERE id = %s AND status = 'done'", (run_id,)).rowcount == 1

    def facts_for_run(self, run_id: uuid.UUID) -> list[RunFact]:
        """``Run.facts`` as the UI knows them, from the versions: the value as read (the model's, or a
        person's answer to an ask), its citations and issues, whether the documents contained it, and
        what a checkpoint confirmed. Order: as first written (the playbook's)."""
        rows = self.fact_rows(run_id)
        by_fact: dict[str, dict[str, dict]] = {}
        order: list[str] = []
        for row in rows:
            slot = by_fact.setdefault(row["fact_id"], {})
            if row["fact_id"] not in order:
                order.append(row["fact_id"])
            kind, at_checkpoint = row["source"].get("kind"), bool(row["source"].get("checkpoint"))
            if row["source"].get("competes"):
                if row["status"] != "superseded":
                    slot["alternative"] = row            # a later document's differing reading, waiting for a choice
                else:
                    slot.pop("alternative", None)
            elif kind in ("document", "none") and not at_checkpoint and ("read" not in slot or row["status"] != "superseded"):
                slot["read"] = row                       # the model's reading: the first, or a later one that replaced it
            elif kind == "person" and not at_checkpoint:
                slot["answer"] = row                     # a person's answer to an ask, or a correction in words: the newest
            if at_checkpoint and row["status"] in ("confirmed", "not_established"):
                slot["confirmed"] = row                  # what the checkpoint settled; a cancel supersedes it (then not shown)
        out: list[RunFact] = []
        for fact_id in order:
            slot = by_fact[fact_id]
            read, answer, confirmed = slot.get("read"), slot.get("answer"), slot.get("confirmed")
            found = bool(read and read["status"] != "not_established" and read["source"].get("kind") == "document")
            value = answer["value"] if answer else (read["value"] if read else "")
            citations = [FactCitation(**c) for c in (read or {}).get("source", {}).get("citations", [])] if found else []
            out.append(marked(RunFact(id=fact_id, value=value, citations=citations, issues=list((read or {}).get("issues", [])) if found else [],
                               found=found, confirmed=confirmed["value"] if confirmed else None,
                               source="person" if answer else ("document" if found else "none"),
                               by=answer["by"] if answer else None, at=answer["at"] if answer else None,
                               needs=(read or {}).get("source", {}).get("needs") if found and not answer else None,
                               computed=computed_or_none((read or {}).get("source", {}).get("computed")) if found and not answer else None,
                               was=read["value"] if answer and found and read else None,
                               alternative=FactAlternative(value=slot["alternative"]["value"], citations=[
                                   FactCitation(**c) for c in slot["alternative"]["source"].get("citations", [])])
                               if slot.get("alternative") else None)))
        return out

    def discard_proposed(self, run_id: uuid.UUID) -> int:
        """A stopped run: what a person confirmed stays the case's; what was only proposed goes."""
        return self._execute("UPDATE case_facts SET status = 'superseded' WHERE run_id = %s AND status = 'proposed'", (run_id,)).rowcount

    def discard_all(self, run_id: uuid.UUID) -> int:
        """A cancelled run: nothing it established is the case's any more. Every current version,
        confirmed ones included, becomes superseded; the rows stay, so the record shows what was read,
        answered and confirmed before the cancel."""
        return self._execute("UPDATE case_facts SET status = 'superseded' WHERE run_id = %s AND status IN ('proposed', 'confirmed', 'not_established')",
                             (run_id,)).rowcount
