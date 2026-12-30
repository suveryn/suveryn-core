"""Playbook runs in a case (suveryn-tracker#51, docs/design/playbooks.md): which playbooks fit,
start one, follow its thread, answer what it asks, confirm its checkpoint, pause, stop or cancel it.

Rights (cases.md): starting a run, answering and confirming are a contributor's; seeing runs is a
reader's; pausing and resuming anyone in the case may do who may contribute; stopping and
cancelling are the starter's or the case manager's; a closed case starts nothing. Every step is
in the case's access log. Only the case's uploaded documents are read.

One live run per playbook per case: a second start while one is reading, waiting or paused is
refused with 409 and the live run's id.

How many runs read at once is bounded (the audit of 25 October 2026, finding 3): each is a long model
call, and nothing limited how many anyone could start. At most ``MAX_RUNS_PER_USER`` of one person's
and ``MAX_RUNS`` in all read at the same time; one more is refused with 429 and a sentence, and can be
started again once one has finished. Counted in this process (one gateway per appliance).

The walk itself is the runtime's (``playbook_runtime``); these routes check rights, write the
people's turns, start the model call for a ``read`` and log.
"""

import asyncio
import logging
import uuid
from collections import Counter

import psycopg

from fastapi import APIRouter, Request
from anyio import from_thread
from fastapi.concurrency import run_in_threadpool
from suveryn_harness import BackendError, Busy, DocumentsUnavailable
from suveryn_harness.messages import Problem, message, unplanned
from suveryn_harness.facts import Unreadable, map_answer, read_playbook, said_unknown
from suveryn_playbooks import PLAYBOOKS, Playbook, Step, by_slug, find, for_case_type, root

from ..cases import Case
from ..directory import DirectoryUnavailable
from ..playbook_runtime import Runtime
from ..problems import refusals
from ..settings import RunSettings
from ..playbooks import (
    ActiveIn,
    AnswerIn,
    CancelIn,
    ConfirmIn,
    FactIn,
    LateIn,
    PlaybookOut,
    Run,
    RunStore,
    RunSummary,
    SayIn,
    StaleFacts,
    StartIn,
    playbook_out,
)
from .common import (
    DocumentNotFound,
    Scope,
    SearchUnavailable,
    admin_or_403,
    case_for,
    docs_or_503,
    log_access,
    owner_of,
    readable_case_ids,
    touch_case,
    who,
)

log = logging.getLogger("suveryn.gateway")
router = APIRouter(tags=["playbooks"])  # the group its operations are in, in the description (description.py)

# Runs reading at once: per person, and in all (llama-server answers four requests side by side).
_RUNS = RunSettings.from_env()
MAX_RUNS_PER_USER, MAX_RUNS = _RUNS.per_person, _RUNS.at_once


class RunSlots:
    """Places for runs that read, per owner. Taken before the read starts, in one step with the check
    (no await in between), and given back when its reading ends, however it ends."""

    def __init__(self):
        self.taken: Counter[str] = Counter()

    def take(self, owner: str) -> bool:
        if self.taken[owner] >= MAX_RUNS_PER_USER or sum(self.taken.values()) >= MAX_RUNS:
            return False
        self.taken[owner] += 1
        return True

    def give_back(self, owner: str) -> None:
        self.taken[owner] -= 1
        if self.taken[owner] <= 0:
            del self.taken[owner]


def slots_of(app) -> RunSlots:
    if not hasattr(app.state, "playbook_slots"):
        app.state.playbook_slots = RunSlots()
    return app.state.playbook_slots


def runs_or_503(request: Request) -> RunStore:
    db = request.app.state.runs
    if not db.configured:
        raise Problem("run.unavailable", "Playbooks are not available on this server.")
    store = db.get()
    if store is None:
        raise Problem("run.unavailable", f"Playbooks are not available right now: {db.error}.")
    return store


def _run_id(run_id: str) -> uuid.UUID:
    try:
        return uuid.UUID(run_id)
    except ValueError:
        raise Problem("request.invalid", f"Not a run id: {run_id!r}") from None


_out = playbook_out  # a playbook as the UI needs it (``suveryn_api_gateway.playbooks``)


async def _inactive(request: Request) -> set[str]:
    """The playbooks an administrator switched off (docs/design/admin.md); none when the
    runs store isn't there, so the list of playbooks still answers."""
    db = request.app.state.runs
    store = db.get() if db.configured else None
    return set() if store is None else await run_in_threadpool(store.inactive)


def _uploaded_in(request: Request):
    """A function the runtime calls to see a case's uploaded documents now (id -> file name): only
    sources (cases.md decision 7), never sūveryn's own output (docs/design/chat-ui.md §6)."""
    docs = docs_or_503(request)

    def uploaded(case_id: uuid.UUID) -> dict[str, str]:
        stored = docs.documents(Scope.case(case_id))
        return {str(d["id"]): d["filename"] for d in stored if d.get("source", d.get("origin", "uploaded") == "uploaded")}

    return uploaded


def _manager_language(request: Request, case: Case):
    """A function the runtime calls, from the thread pool, for the case manager's interface language kept on their
    account (suveryn-tracker#128): asked of the office's accounts only when a document's language needs it. None when
    the manager has none, or the accounts can't be asked: the run's starter's is used then, as before #128."""
    directory = request.app.state.directory

    def language() -> str | None:
        try:
            return from_thread.run(directory.language, case.manager)
        except DirectoryUnavailable as e:
            log.warning("the case manager's language couldn't be read, the run's starter's is used: %s", e)
            return None

    return language


def _runtime(request: Request, case: Case) -> Runtime:
    return Runtime(runs_or_503(request), docs_or_503(request), _uploaded_in(request), _manager_language(request, case))


def _named(run):
    """A run with its playbook's title per language and the kind of its step, so a chip anywhere can
    say "Akte-intake · wacht op documenten" without knowing the playbooks (Pod check of d0f680e, finding 1)."""
    pb = find(run.playbook_id)  # the installed one: titles and step kinds for a chip; a run's own is on ``Run.playbook``
    if pb is None:
        return run
    step = pb.step(run.step) if run.step else None
    return run.model_copy(update={"title": {lang: w.title for lang, w in pb.text.items()},
                                  "step_kind": step.kind if step else ("checkpoint" if run.step == "confirm" else None)})


# ------------------------------------------------------------------------------ which playbooks

@router.get("/v1/cases/{case_id}/playbooks", response_model=list[PlaybookOut], responses=refusals(404, 422))
async def list_case_playbooks(case_id: str, request: Request):
    """The playbooks that fit this case's type and are switched on, each with whether it is covered
    by the appliance's support agreement (``covered`` false: it runs, with a warning; never a block)."""
    case = await case_for(request, case_id, "read")
    inactive = await _inactive(request)
    return [_out(p, inactive) for p in for_case_type(case.type) if p.id not in inactive]


@router.get("/v1/admin/playbooks", response_model=list[PlaybookOut], responses=refusals())
async def list_office_playbooks(request: Request):
    """Every installed playbook with its case types and whether it is switched on (an administrator's
    list; docs/design/admin.md)."""
    admin_or_403(request)
    inactive = await _inactive(request)
    return [_out(p, inactive) for p in PLAYBOOKS]


@router.put("/v1/admin/playbooks/{playbook}", response_model=PlaybookOut, responses=refusals(404, 422))
async def set_playbook_active(playbook: str, body: ActiveIn, request: Request):
    """Switch a playbook on or off for the whole office: off, it leaves every case's menu and can't
    be started; runs already made stay."""
    admin_or_403(request)
    pb = by_slug(playbook)
    if pb is None:
        raise Problem("request.not_found", "No such playbook.")
    store = runs_or_503(request)
    await run_in_threadpool(store.set_active, pb.id, body.active, who(request)[0])
    return _out(pb, await _inactive(request))


# ------------------------------------------------------------------------------ runs

@router.get("/v1/playbooks/runs/active", response_model=dict[str, RunSummary], responses=refusals())
async def list_all_active_runs(request: Request):
    """The live run per case the caller may read, keyed by case id: the chip on the case lists."""
    case_ids = await readable_case_ids(request)
    if not case_ids:
        return {}
    live = await run_in_threadpool(runs_or_503(request).active_in_cases, case_ids)
    return {k: _named(v) for k, v in live.items()}


@router.get("/v1/cases/{case_id}/playbooks/runs", response_model=list[RunSummary], responses=refusals(404, 422))
async def list_case_runs(case_id: str, request: Request):
    """The case's runs, newest first (a reader's right)."""
    case = await case_for(request, case_id, "read")
    return [_named(r) for r in await run_in_threadpool(runs_or_503(request).list, uuid.UUID(case.id))]


@router.get("/v1/cases/{case_id}/playbooks/runs/{run_id}", response_model=Run, responses=refusals(404, 422))
async def get_run(case_id: str, run_id: str, request: Request):
    """One run: where it is, its thread, its facts as read and as confirmed with the passages they came from."""
    case = await case_for(request, case_id, "read")
    run = await run_in_threadpool(runs_or_503(request).get, _run_id(run_id), uuid.UUID(case.id))
    if run is None:
        raise Problem("request.not_found", "Unknown run.")
    return _named(run)


@router.post("/v1/cases/{case_id}/playbooks/{playbook}/runs", response_model=Run, status_code=202, responses=refusals(404, 409, 422, 429))
async def start_run(case_id: str, playbook: str, body: StartIn, request: Request):
    """Start a run (a contributor's right, in an open case) and walk it to its first wait: a
    request for documents, or straight into reading when the case has them and the routine starts
    there. ``document_ids`` narrows what the read step reads (none: every uploaded document, at the
    time it reads). Answers with the run; poll it, or answer what it asks."""
    pb = by_slug(playbook)
    case = await case_for(request, case_id, "contribute")
    if pb is None or case.type not in pb.case_types or pb.id in await _inactive(request):
        raise Problem("request.not_found", "No such playbook for this case.")
    # Not covered by the support agreement? It runs anyway: the licensing model warns, never blocks
    # (development context §8); the UI shows the warning from GET …/playbooks.
    store, cid = runs_or_503(request), uuid.UUID(case.id)
    live = await run_in_threadpool(store.active, cid, pb.id)
    if live is not None:
        raise Problem("run.already_going", "This playbook is already going in this case.", run=live.id)
    uploaded = await run_in_threadpool(_uploaded_in(request), cid)
    if any(d not in uploaded for d in body.document_ids):
        raise Problem("request.not_found", "Unknown document.")
    language = body.language or _accepted_language(request)
    # its document's language: chosen at the start, else the case's; None: from the documents it reads (#131), as
    # "auto" at the start asks for whatever the case's (#288)
    chosen = None if body.document_language == "auto" else body.document_language or case.document_language
    run = await run_in_threadpool(store.create, cid, pb, body.document_ids, who(request)[0], None, language, owner_of(request), chosen)
    await log_access(request, cid, "playbook_started", {"playbook": pb.id, "version": pb.version, "run": run.id,
                                                        "documents": body.document_ids})
    await touch_case(request, Scope.case(cid))
    return await _walk(request, run, pb, case)


def _accepted_language(request: Request) -> str:
    """The thread's language when the caller names none (the interface always does): the first of the
    product's languages in Accept-Language, else English (VM regression e0f2e26, finding 11)."""
    from suveryn_playbooks import LANGUAGES
    for part in request.headers.get("accept-language", "").split(","):
        lang = part.split(";")[0].strip().lower()[:2]
        if lang in LANGUAGES:
            return lang
    return "en"


async def _walk(request: Request, run: Run, pb: Playbook, case: Case) -> Run:
    """Advance the run as far as it goes without a person; start the model call if it reaches a read."""
    runtime, store, cid = _runtime(request, case), runs_or_503(request), uuid.UUID(case.id)
    step = await run_in_threadpool(runtime.advance, run, pb, case.reference)
    if step is not None:
        await _start_read(request, runtime, store, run, pb, step, case)
    fresh = await run_in_threadpool(store.get, uuid.UUID(run.id), cid)
    return fresh or run


async def _start_read(request: Request, runtime: Runtime, store: RunStore, run: Run, pb: Playbook, step: Step, case: Case) -> None:
    rid, owner = uuid.UUID(run.id), owner_of(request)
    slots = slots_of(request.app)
    try:  # the run is marked reading: whatever stops its reading here fails it now, not at the sweep (suveryn-tracker#275)
        filenames = await run_in_threadpool(runtime.documents_to_read, run, step)
        if not filenames:
            await run_in_threadpool(store.fail, rid, message("run.no_document"))
            return
        await run_in_threadpool(store.set_documents, rid, list(filenames))
        if not slots.take(owner):
            await run_in_threadpool(store.fail, rid, message("run.too_many"))
            raise Problem("run.too_many", "too many playbook runs are reading; start this one when one has finished")
    except Problem:
        raise
    except Exception as e:  # noqa: BLE001 - the run must end in a state; the message may hold document text
        await _run_failed(store, rid, e)
        return
    task = asyncio.create_task(_read(request.app, runtime, store, run, pb, step, filenames, owner, case.reference))
    request.app.state.running.add(task)
    request.app.state.reading[run.id] = task
    task.add_done_callback(request.app.state.running.discard)
    task.add_done_callback(lambda t: request.app.state.reading.pop(run.id, None) if request.app.state.reading.get(run.id) is t else None)
    task.add_done_callback(lambda _t: slots.give_back(owner))


def _stop_reading(app, run_id: str) -> None:
    """A run stopped or cancelled while it reads: its reading ends at once. The model call is abandoned (llama-server's
    source stops a request whose connection closed; not yet seen on an appliance), the person's place among the runs
    reading is given back, and nothing it read is written: the run has ended (``finish_read`` writes only to a run still
    reading)."""
    task = app.state.reading.get(run_id)
    if task is not None and not task.done():
        task.cancel()


async def _read(app, runtime: Runtime, store: RunStore, run: Run, pb: Playbook, step: Step, filenames: dict[str, str],
                owner: str, reference: str) -> None:
    """The model call for a read step, after the request has answered (``suveryn_harness.facts``:
    asked twice before the answer counts as unreadable). Errors are stored by kind only. When the
    answer is in, the run walks on (to the ask, or the checkpoint), and through any read that follows
    straight after, one after the other in this task (the care mandate's branches: the incapacity, the
    person, the gifts; the pod round's playbook runs found a second read failing the run). Whatever fails in
    this task that nobody planned for ends the run at once, with a reference: never a run left reading until the
    sweep says it was interrupted by a restart (the code review of 25 November)."""
    try:
        await _reading(app, runtime, store, run, pb, step, filenames, owner, reference)
    except Exception as e:  # noqa: BLE001 - the run must end in a state; the message may hold document text
        await _run_failed(store, uuid.UUID(run.id), e)


async def _run_failed(store: RunStore, run_id: uuid.UUID, e: Exception) -> None:
    """A run that can't read on, by what the person can do: a part that is down (the documents, the database: wait,
    try again) fails it with that part's code; anything else nobody planned for, with `system.internal`, a
    reference, and the log line under it (type and place, never the message). Only a run still reading is failed:
    one stopped, cancelled or walked on stays as it is."""
    if isinstance(e, SearchUnavailable | psycopg.OperationalError):  # the documents' part says which; the database
        code = getattr(e, "code", None) or "system.database_unavailable"
        log.warning("playbook run %s failed: %s (%s)", run_id, code, type(e).__name__)
        failure = message(code)
    else:
        ref, where = unplanned(e, "playbook")
        log.error("playbook run failed: internal %s: %s at %s", ref, type(e).__name__, where)
        failure = message("system.internal", ref=ref)
    try:
        await run_in_threadpool(store.fail, run_id, failure)
    except Exception as again:  # noqa: BLE001 - the store is down too; the sweep ends the run later
        log.error("playbook run %s: its failure couldn't be stored (%s); the sweep ends it", run_id, type(again).__name__)


async def _reading(app, runtime: Runtime, store: RunStore, run: Run, pb: Playbook, step: Step, filenames: dict[str, str],
                   owner: str, reference: str) -> None:
    run_id = uuid.UUID(run.id)
    while True:
        step = await _read_one(app, runtime, store, run, pb, step, filenames, owner, reference)
        if step is None:
            return
        fresh = await run_in_threadpool(store.get, run_id, uuid.UUID(run.case_id))
        if fresh is None:
            return
        filenames = await run_in_threadpool(runtime.documents_to_read, fresh, step)
        if not filenames:
            await run_in_threadpool(store.fail, run_id, message("run.no_document"))
            return
        await run_in_threadpool(store.set_documents, run_id, list(filenames))
        run = fresh


async def _read_one(app, runtime: Runtime, store: RunStore, run: Run, pb: Playbook, step: Step, filenames: dict[str, str],
                    owner: str, reference: str) -> Step | None:
    """One read step: the model call, its facts recorded, and the run walked on. The next read step when the
    routine reaches one straight away, else None (waiting for a person, done, or ended)."""
    run_id = uuid.UUID(run.id)
    try:
        facts, response = await read_playbook(lambda req: app.state.chat.answer(req, owner), pb, filenames, run.case_id,
                                              on_retry=lambda n, shape: log.info("playbook run %s: answer %d not readable as the facts: %s",
                                                                                 run.id, n, " ".join(f"{k}={v}" for k, v in shape.items())),
                                              fact_ids=set(step.facts))
    except (BackendError, Busy, DocumentsUnavailable, DocumentNotFound, Unreadable) as e:
        # by what the person can do: a part is down (wait, try again), or nothing could be read (another model, the document)
        await run_in_threadpool(store.fail, run_id, message({BackendError: "model.unavailable", Busy: "run.too_many", DocumentsUnavailable: "document.unavailable",
                                                             DocumentNotFound: "run.no_document", Unreadable: "run.answer_unreadable"}[type(e)]))
        return None
    fresh = await run_in_threadpool(runtime.finish_read, run, pb, step, facts, response.model, response.instruction_like_sources,
                                    response.complete, list(filenames.values()))
    if fresh is None:
        return None  # stopped or cancelled while reading
    return await run_in_threadpool(runtime.advance, fresh, pb, reference)


async def _live_run(request: Request, case_id: str, run_id: str, action: str) -> tuple[Case, RunStore, Run, Playbook]:
    case = await case_for(request, case_id, action)
    store = runs_or_503(request)
    run = await run_in_threadpool(store.get, _run_id(run_id), uuid.UUID(case.id))
    if run is None:
        raise Problem("request.not_found", "Unknown run.")
    pb = await run_in_threadpool(store.playbook_of, _run_id(run_id), uuid.UUID(case.id))
    if pb is None:
        raise Problem("request.not_found", "Unknown run.")
    return case, store, run, pb


def _not_now(run: Run, detail: str, paused: bool = True) -> Problem:
    """Why a run takes nothing of this kind now, as a person can act on it: it is paused (resume it), it has ended,
    or it has moved on since the caller's screen was drawn (look again). ``paused=False`` where being paused isn't
    the reason (resuming a run that isn't)."""
    if run.status == "paused" and paused:
        return Problem("run.paused", "The run is paused.")
    if run.status in ("done", "stopped", "cancelled", "failed"):
        return Problem("run.ended", "This run has already ended.")
    return Problem("run.moved_on", detail)


def _waiting_on(run: Run, pb: Playbook, step_id: str, kinds: tuple[str, ...]) -> Step:
    if run.status != "waiting" or run.step != step_id:
        raise _not_now(run, "The run isn't waiting on this step.")
    step = pb.step(step_id)
    if step is None or step.kind not in kinds:
        raise Problem("run.moved_on", "This step doesn't take an answer.")
    return step


@router.post("/v1/cases/{case_id}/playbooks/runs/{run_id}/answer", response_model=Run, responses=refusals(404, 409, 422, 429))
async def answer_run(case_id: str, run_id: str, body: AnswerIn, request: Request):
    """A contributor answers the step the run waits on. An ``ask``: ``facts`` with a value per fact
    (empty: still unknown; the checkpoint can fill it), except a choice that decides which steps run: left open,
    the playbook asks for it again (an ``ask`` turn with ``needed``) and the run stays at this step. A ``request``: the documents are in the case
    now, or ``none`` when the step allows that. The answer is written in the thread and the run walks on."""
    case, store, run, pb = await _live_run(request, case_id, run_id, "contribute")
    step = _waiting_on(run, pb, body.step_id, ("ask", "request"))
    username = who(request)[0]
    runtime, cid = _runtime(request, case), uuid.UUID(case.id)
    if step.kind == "ask":
        asked = set(await run_in_threadpool(runtime.unanswered, run, step))  # only what the playbook asked about
        given = {k: v for k, v in (body.facts or {}).items() if k in asked or (root(k) in asked and pb.leaf(k) is not None)}
        if (body.facts or {}).keys() - given.keys():
            raise Problem("request.invalid", "A fact that isn't asked here.")
        # what the person wrote, or else only what they gave: the screen words the values in each reader's language
        await run_in_threadpool(store.say, run, "user", username, body.text.strip(), step.id, {"answers": given})
        run = await run_in_threadpool(runtime.answer_ask, run, pb, step, given, username)
    else:
        if body.none and not step.allow_none:
            raise Problem("request.invalid", "This step needs the document.")
        await run_in_threadpool(store.say, run, "user", username, body.text.strip(), step.id,
                                {"none": True} if body.none else {"case_documents": True})
        run = await run_in_threadpool(runtime.answer_request, run, step, username, body.none, body.documents)
    await log_access(request, cid, "playbook_answered", {"playbook": pb.id, "run": run.id, "step": step.id})
    await touch_case(request, Scope.case(cid))
    return await _walk(request, run, pb, case)


@router.post("/v1/cases/{case_id}/playbooks/runs/{run_id}/say", response_model=Run, responses=refusals(404, 409, 422, 429))
async def say_in_run(case_id: str, run_id: str, body: SayIn, request: Request):
    """A contributor writes in the run's conversation (a playbook is a conversation, decision, 30 October
    2026); the turn is written first, then what it means for the step the run waits on:

    - a ``request``: the documents just added to the case come with it (``documents``), and the run
      walks on once the case has what the step needs;
    - an ``ask``: the answer in words is mapped to the facts asked by one model call
      (``suveryn_harness.facts.map_answer``), each value that is all in their words a proposed fact from this
      person; the playbook says which wasn't (``unplaced`` with ``refused``, suveryn-tracker#439) and still waits;
      ``unknown`` (the quick reply) leaves them unknown. When nothing can be placed, the playbook says so
      and asks again in words (decision, 31 October 2026);
    - the ``checkpoint``: a correction in words, mapped the same way over every fact, each a new
      version from this person; the playbook says what changed. Confirming stays a separate act."""
    case, store, run, pb = await _live_run(request, case_id, run_id, "contribute")
    if run.status != "waiting" or not run.step:
        raise _not_now(run, "The run isn't waiting.")
    step = pb.step(run.step)
    if step is None or step.kind not in ("request", "ask", "checkpoint"):
        raise Problem("run.moved_on", "This step doesn't take an answer.")
    username, cid, runtime = who(request)[0], uuid.UUID(case.id), _runtime(request, case)
    meta: dict = {}
    if body.documents:
        uploaded = await run_in_threadpool(_uploaded_in(request), cid)
        if any(d not in uploaded for d in body.documents):
            raise Problem("request.not_found", "Unknown document.")
        meta["attachments"] = [{"documentId": d, "filename": uploaded[d]} for d in body.documents]
    if body.unknown:
        meta["unknown"] = True
    if body.case_documents:
        meta["case_documents"] = True  # the quick reply "Use the documents in the case"
    text = body.text.strip()
    if not text and not meta:
        raise Problem("request.invalid", "Nothing was said.")
    await run_in_threadpool(store.say, run, "user", username, text, step.id, meta)
    if step.kind == "request":
        if body.documents:  # the documents that came with the turn are what the read reads, with any named before
            await run_in_threadpool(store.set_documents, uuid.UUID(run.id), list(dict.fromkeys([*run.documents, *body.documents])))
            run = await run_in_threadpool(store.get, uuid.UUID(run.id), cid)
        run = await run_in_threadpool(runtime.answer_request, run, step, username, False, body.documents)
    elif step.kind == "ask":
        asked = await run_in_threadpool(runtime.unanswered, run, step)
        labels = runtime.askable(pb, asked, run.language)  # a list the documents named none of: its first entry's values
        labels |= {fid: pb.wording(run.language).label(fid) for fid in runtime.refused_open(run, step) if fid not in labels}
        values, refused = ({}, []) if body.unknown or not text else await _mapped(request, pb, labels, {}, text, run.language)
        # A choice placed in words that are none of its options is no value: dropped here it would leave the fact empty
        # without a word (the GPU round's playbook runs, 5 November: the care mandate's pay), so it counts as refused.
        mapped = {k: v for k, v in values.items() if runtime.normalise(pb, k, v, run.language)}
        unknown = [] if body.unknown else said_unknown(text, labels)
        refused = [k for k in (*refused, *(k for k in values if k not in mapped)) if k not in unknown]
        if not body.unknown and not mapped and not refused and unknown:
            pass  # "nog niet bekend" in words: as the quick reply, they stay unknown (VM regression 03c8f74, finding 8)
        elif not body.unknown and not mapped:
            await run_in_threadpool(store.say, run, "playbook", pb.id, "", step.id,
                                    {"kind": "unplaced", "facts": asked, **({"refused": refused} if refused else {})})
            return await run_in_threadpool(store.get, uuid.UUID(run.id), cid)
        run = await run_in_threadpool(runtime.answer_ask, run, pb, step, mapped, username, True, refused)
    else:
        current = {f.id: f.value for f in run.facts}
        labels = _checkpoint_labels(pb, run)
        values, refused = await _mapped(request, pb, labels, current, text, run.language) if text else ({}, [])
        changed = {k: v for k, v in values.items() if v.strip() and v.strip() != current.get(k, "")}
        named = said_unknown(text, labels)
        refused = [k for k in refused if k not in named]
        unknown = [] if changed or refused else named
        if unknown and not any(current.get(f) for f in unknown):
            # "Bodemattest: nog niet bekend." of a fact that is unknown already: said so, rather than "that couldn't be
            # placed" (VM regression 03c8f74, finding 8). A value isn't emptied in words, as it isn't on a card.
            await run_in_threadpool(store.say, run, "playbook", pb.id, "", step.id, {"kind": "already_unknown", "facts": unknown})
            return await run_in_threadpool(store.get, uuid.UUID(run.id), cid)
        unplaced = {"kind": "unplaced", **({"refused": refused} if refused else {})}
        if not changed:
            await run_in_threadpool(store.say, run, "playbook", pb.id, "", step.id, unplaced)
            return await run_in_threadpool(store.get, uuid.UUID(run.id), cid)
        run = await run_in_threadpool(runtime.correct, run, pb, step, changed, username)
        for fid, value in changed.items():
            await run_in_threadpool(store.say, run, "playbook", pb.id, "", step.id, {"kind": "changed", "fact": fid, "value": value})
        if refused:
            await run_in_threadpool(store.say, run, "playbook", pb.id, "", step.id, unplaced)
        await log_access(request, cid, "playbook_answered", {"playbook": pb.id, "run": run.id, "step": step.id})
        return await run_in_threadpool(store.get, uuid.UUID(run.id), cid)
    await log_access(request, cid, "playbook_answered", {"playbook": pb.id, "run": run.id, "step": step.id})
    await touch_case(request, Scope.case(cid))
    return await _walk(request, run, pb, case)


@router.post("/v1/cases/{case_id}/playbooks/runs/{run_id}/documents", response_model=Run, responses=refusals(404, 409, 422, 429))
async def add_run_documents(case_id: str, run_id: str, body: LateIn, request: Request):
    """Documents that came after their request was answered: the bank certificate a week after the plan (decision of
    10 November 2026). They are recorded as that request's, the reads aimed at it are read again, and the checkpoint
    follows again; a confirmed run is reopened, its summary out of date until confirmed again. A reading that differs
    from a confirmed value waits beside it for a person to choose. While the request itself is the step the run waits
    on, it is answered as usual (``/say``, ``/answer``)."""
    case, store, run, pb = await _live_run(request, case_id, run_id, "contribute")
    step = pb.step(body.step_id)
    if step is None or step.kind != "request" or not step.expects:
        raise Problem("request.not_found", "No such request in this playbook.")
    if run.status not in ("waiting", "done"):
        raise _not_now(run, "The run can't take a document now.")
    state = run.steps.get(step.id)
    if run.status == "waiting" and run.step == step.id:
        raise Problem("run.moved_on", "The run is waiting on this request: answer it.")
    if state is None or state.status not in ("done", "skipped") or (state.status == "skipped" and state.because):
        raise (Problem("run.document_not_asked", "This request doesn't apply to this run.") if state is not None and state.because
               else Problem("run.moved_on", "The run hasn't come to this request yet."))
    cid = uuid.UUID(case.id)
    if run.status == "done":
        live = await run_in_threadpool(store.active, cid, pb.id)
        if live is not None and live.id != run.id:
            raise Problem("run.already_going", "This playbook is already going in this case.", run=live.id)
    uploaded = await run_in_threadpool(_uploaded_in(request), cid)
    if any(d not in uploaded for d in body.documents):
        raise Problem("request.not_found", "Unknown document.")
    username, runtime = who(request)[0], _runtime(request, case)
    await run_in_threadpool(store.say, run, "user", username, body.text.strip(), step.id,
                            {"attachments": [{"documentId": d, "filename": uploaded[d]} for d in body.documents], "late": True})
    try:
        run = await run_in_threadpool(runtime.add_documents, run, pb, step, body.documents, username)
    except ValueError:
        raise Problem("run.moved_on", "The run can't take a document now.") from None
    await log_access(request, cid, "playbook_answered", {"playbook": pb.id, "run": run.id, "step": step.id})
    await touch_case(request, Scope.case(cid))
    return await _walk(request, run, pb, case)


@router.put("/v1/cases/{case_id}/playbooks/runs/{run_id}/facts/{fact_id}", response_model=Run, responses=refusals(404, 409, 422))
async def set_run_fact(case_id: str, run_id: str, fact_id: str, body: FactIn, request: Request):
    """A value from a playbook's card at the checkpoint (handover of 31 October 2026): *Adjust* or *Fill
    in*. A new version from this person, as a correction in words is; changed, the playbook says so in
    the thread. The same value as before says the person checked it: a version from them, no turn. The
    run stays at the checkpoint; confirming is a separate act."""
    case, store, run, pb = await _live_run(request, case_id, run_id, "contribute")
    step = _waiting_on(run, pb, run.step or "", ("checkpoint",))
    current = {f.id: f.value for f in run.facts}
    if fact_id not in current and not (pb.leaf(fact_id) is not None and fact_id != root(fact_id)):
        raise Problem("request.not_found", "A fact that isn't in this run.")  # a path into a list is new ground: an entry a person adds
    runtime = _runtime(request, case)
    value, username = runtime.normalise(pb, fact_id, body.value, run.language), who(request)[0]
    if not value:  # a choice takes an option id or its words; nothing at all is no value
        raise Problem("run.value_invalid", "Not one of the options.") if body.value.strip() else Problem("request.invalid", "No value.")
    run = await run_in_threadpool(runtime.correct, run, pb, step, {fact_id: value}, username)
    if value != current.get(fact_id, ""):
        await run_in_threadpool(store.say, run, "playbook", pb.id, "", step.id, {"kind": "changed", "fact": fact_id, "value": value})
    await log_access(request, uuid.UUID(case.id), "playbook_answered", {"playbook": pb.id, "run": run.id, "step": step.id})
    return await run_in_threadpool(store.get, uuid.UUID(run.id), uuid.UUID(case.id))


def _checkpoint_labels(pb: Playbook, run: Run) -> dict[str, str]:
    """What a correction in words at the checkpoint may land on: every fact the run has (a list's entries by
    path), and, for a list, the values its entries lack ("Anna brings in EUR 5,000") and one entry beyond the last, so
    "a third founder, Anna Peeters" adds one."""
    from ..playbook_runtime import entry_paths, shown_facts
    words = pb.wording(run.language)
    out = {f.id: words.label(f.id) for f in shown_facts(run.facts)}
    for f in pb.facts:
        if f.kind == "list":
            last = max((int(fid[len(f.id) + 1:].split("]")[0]) for fid in out if fid.startswith(f"{f.id}[")), default=0)
            for path in (p for n in range(1, last + 2) for p in entry_paths(pb, f.id, n)):
                out.setdefault(path, words.label(path))
    return out


def _choices(pb: Playbook, labels: dict[str, str], language: str) -> dict[str, dict[str, str]]:
    """The options of the choice facts among ``labels``, each with its words in the run's language, for the mapping."""
    words = pb.wording(language)
    out: dict[str, dict[str, str]] = {}
    for fid in labels:
        f = pb.fact(fid)
        if f is not None and f.kind == "choice" and f.options:
            out[fid] = {o: words.label(f"{fid}.{o}") for o in f.options}
    return out


async def _mapped(request: Request, pb: Playbook, labels: dict[str, str], current: dict[str, str], text: str,
                  language: str) -> tuple[dict[str, str], list[str]]:
    """An answer in words as values per fact (one plain model call), and the facts given a value that isn't all in the
    person's words, but for one the fact says already, which changes nothing; 503 if the model can't be asked."""
    owner = owner_of(request)
    try:
        mapped, response = await map_answer(lambda req: request.app.state.chat.answer(req, owner), labels, current, text,
                                            _choices(pb, labels, language), {fid: pb.leaf_kind(fid) for fid in labels})
        # Counts only (an answer may hold a client's details): how many values the model gave that are the person's.
        log.info("answer in words: %d of %d fact(s) placed, %d refused, %d character(s) from the model", len(mapped.values),
                 len(labels), len(mapped.refused), len(response.answer))
    except (BackendError, Busy):  # Busy: no share of the model's pool in time (suveryn-tracker#187); the same advice
        raise Problem("model.unavailable", "The model isn't available to read this answer; try again in a moment.") from None
    return mapped.values, [fid for fid, value in mapped.refused.items() if value != current.get(fid)]


@router.put("/v1/cases/{case_id}/playbooks/runs/{run_id}/facts", response_model=Run, responses=refusals(404, 409, 422, 429))
async def confirm_run_facts(case_id: str, run_id: str, body: ConfirmIn, request: Request):
    """The checkpoint (a contributor's right; the case manager's when the step says ``by: manager``): every
    fact's confirmed value, a correction or empty, and entries added to a list. The run then walks on: the
    summary is stored in the case as a document with origin ``playbook``."""
    case, store, run, pb = await _live_run(request, case_id, run_id, "contribute")
    step = _waiting_on(run, pb, run.step or "", ("checkpoint",))
    if step.by == "manager" and owner_of(request) != case.manager:
        raise Problem("run.manager_only", "The case manager confirms this playbook's facts.")  # the case's roles, no other (decided 3 November 2026)
    known = {f.id for f in run.facts}
    if any(f.id not in known and not (pb.leaf(f.id) is not None and f.id != root(f.id)) for f in body.facts):
        raise Problem("request.invalid", "A fact that isn't in this run.")
    username = who(request)[0]
    try:
        run = await run_in_threadpool(_runtime(request, case).confirm, run, pb, step, {f.id: f.confirmed for f in body.facts}, username,
                                      body.seen)
    except StaleFacts:
        # A colleague changed a fact after this person's screen was drawn: nothing is confirmed, the screen reads the
        # run again and the person confirms what stands (suveryn-tracker#135). A code, worded by the page.
        raise Problem("run.facts_changed", "the run's facts changed since the state this confirmation saw; nothing was confirmed") from None
    await run_in_threadpool(store.say, run, "playbook", username, "", None, {"kind": "confirmed"})
    await log_access(request, uuid.UUID(case.id), "playbook_confirmed", {"playbook": pb.id, "run": run.id})
    await touch_case(request, Scope.case(uuid.UUID(case.id)))
    return await _walk(request, run, pb, case)


# ------------------------------------------------------------------------------ pause, stop, cancel

def _may_end(request: Request, case: Case, run: Run) -> None:
    """Stopping and cancelling: the starter's (by id, never by the shown name), or the case manager's."""
    me = owner_of(request)
    if run.starter != me and case.manager != me:
        raise Problem("run.starter_or_manager_only", "Only the person who started this run or the case manager can end it.")


@router.post("/v1/cases/{case_id}/playbooks/runs/{run_id}/pause", response_model=Run, responses=refusals(404, 409, 422))
async def pause_run(case_id: str, run_id: str, request: Request):
    """Keep everything and wait (anyone who contributes to the case). A run that is reading can't be
    paused mid-call; pause it when it waits."""
    case, store, run, pb = await _live_run(request, case_id, run_id, "contribute")
    if not await run_in_threadpool(store.pause, uuid.UUID(run.id), who(request)[0]):
        raise _not_now(run, "Only a run that is waiting can be paused.")
    await run_in_threadpool(store.say, run, "playbook", who(request)[0], "", None, {"kind": "paused"})
    await log_access(request, uuid.UUID(case.id), "playbook_paused", {"playbook": pb.id, "run": run.id})
    return await run_in_threadpool(store.get, uuid.UUID(run.id), uuid.UUID(case.id))


@router.post("/v1/cases/{case_id}/playbooks/runs/{run_id}/resume", response_model=Run, responses=refusals(404, 409, 422, 429))
async def resume_run(case_id: str, run_id: str, request: Request):
    case, store, run, pb = await _live_run(request, case_id, run_id, "contribute")
    if not await run_in_threadpool(store.resume, uuid.UUID(run.id)):
        raise _not_now(run, "This run isn't paused.", paused=False)
    await run_in_threadpool(store.say, run, "playbook", who(request)[0], "", None, {"kind": "resumed"})
    await log_access(request, uuid.UUID(case.id), "playbook_resumed", {"playbook": pb.id, "run": run.id})
    fresh = await run_in_threadpool(store.get, uuid.UUID(run.id), uuid.UUID(case.id))
    return await _walk(request, fresh, pb, case)


@router.post("/v1/cases/{case_id}/playbooks/runs/{run_id}/stop", response_model=Run, responses=refusals(404, 409, 422))
async def stop_run(case_id: str, run_id: str, request: Request):
    """End early, keeping what was achieved: confirmed facts stay the case's; proposed ones go;
    a product made so far stays as a document. A new run asks again: the confirmed facts aren't offered to it yet."""
    case, store, run, pb = await _live_run(request, case_id, run_id, "contribute")
    _may_end(request, case, run)
    rid = uuid.UUID(run.id)
    if not await run_in_threadpool(store.end, rid, "stopped", who(request)[0]):
        raise Problem("run.ended", "This run has already ended.")
    _stop_reading(request.app, run.id)
    await run_in_threadpool(store.discard_proposed, rid)
    await run_in_threadpool(store.say, run, "playbook", who(request)[0], "", None,
                            {"kind": "stopped"})
    await log_access(request, uuid.UUID(case.id), "playbook_stopped", {"playbook": pb.id, "run": run.id})
    return await run_in_threadpool(store.get, rid, uuid.UUID(case.id))


@router.post("/v1/cases/{case_id}/playbooks/runs/{run_id}/cancel", response_model=Run, responses=refusals(404, 409, 422))
async def cancel_run(case_id: str, run_id: str, body: CancelIn, request: Request):
    """The run should not have happened: every fact it established, confirmed or not, is superseded
    (kept in the record, no longer the case's), its product is marked withdrawn (never deleted), and
    the case shows no result from it."""
    case, store, run, pb = await _live_run(request, case_id, run_id, "contribute")
    _may_end(request, case, run)
    rid, username = uuid.UUID(run.id), who(request)[0]
    if not await run_in_threadpool(store.end, rid, "cancelled", username, body.reason):
        raise Problem("run.ended", "This run has already ended.")
    _stop_reading(request.app, run.id)
    await run_in_threadpool(store.discard_all, rid)
    await run_in_threadpool(store.say, run, "playbook", username, "", None,
                            {"kind": "cancelled", "reason": body.reason})
    if run.result_document_id:
        try:
            await run_in_threadpool(docs_or_503(request).withdraw, run.result_document_id, Scope.case(uuid.UUID(case.id)), username, body.reason)
        except Exception as e:  # noqa: BLE001 - the cancel stands; the mark can be set again
            ref, where = unplanned(e, "playbook")
            log.error("playbook result not marked withdrawn: internal %s: %s at %s", ref, type(e).__name__, where)
    await log_access(request, uuid.UUID(case.id), "playbook_cancelled", {"playbook": pb.id, "run": run.id})
    return await run_in_threadpool(store.get, rid, uuid.UUID(case.id))
