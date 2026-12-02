"""``GET /v1/admin/status``: is everything working? (docs/design/admin.md, *Status*, artboards 30 and 39).

Six checks in plain words, for the administrator: answering questions (the model), reading documents,
signing in, keeping your data (the databases), disk space and the clock (``clock.py``: a time server keeps it, or
how far off it is by the browsers' measurements; two-step codes fail from about 30 seconds). Each says whether it works, since when it
doesn't, and a count or two (answers being written, documents in progress and waiting, free space). Counts
only: never what is asked or read.

A monitor runs the checks every minute while the gateway runs, so "not working since 09:12" is the time it
was first seen failing, not the time someone looked. Kept in memory: a restart starts afresh.
"""

import asyncio
import logging
import os
import shutil
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import psycopg
from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from suveryn_harness.messages import Problem, unplanned

from ..clock import WARN_MS
from ..description import Answer
from ..problems import refusals
from ..references import KEEP_DAYS, FailureReferences, normalised, take_in, tidy
from .common import Database, admin_or_403, signin_status

log = logging.getLogger("suveryn.gateway")
router = APIRouter(tags=["status"])  # the group its operations are in, in the description (description.py)

INTERVAL_S = 60
OS_RELEASE = Path(os.environ.get("SUVERYN_OS_RELEASE", "/usr/lib/os-release"))
CORE_BUILT = Path(os.environ.get("SUVERYN_CORE_BUILT", "/opt/suveryn/core/.suveryn-built"))


def appliance_version() -> str | None:
    """What Status shows as the version (decision, 29 October: it should): ``SUVERYN_VERSION`` when set, else the
    read-only system's release (``IMAGE_VERSION`` in os-release, sūveryn's image only) and the core commit the
    appliance was built with, e.g. "1.2.0 · core a34d3fb"; on a machine installed with the provisioning, the core
    commit alone. None when none of these is there (a development machine)."""
    if (given := os.environ.get("SUVERYN_VERSION", "").strip()):
        return given[:60]
    parts = []
    try:
        release = dict(line.split("=", 1) for line in OS_RELEASE.read_text().splitlines() if "=" in line)
        if release.get("IMAGE_ID", "").strip('"').startswith("suveryn") and (v := release.get("IMAGE_VERSION", "").strip('"')):
            parts.append(v[:30])
    except OSError:
        pass
    try:
        built = CORE_BUILT.read_text().strip()  # "suveryn-core@<full commit>"
        if built.startswith("suveryn-core@"):
            parts.append(f"core {built.split('@', 1)[1][:7]}")
    except OSError:
        pass
    return " · ".join(parts) or None
FRESH_S = 15  # a page asking within this long of the last check gets that one
# Disk space is short below either: a tenth of the disk, or room for a night's backup and a few uploads.
LOW_SHARE = 0.10
LOW_BYTES = 10 * 1024**3
# Where the office's data is: the data partition on an appliance (everything under /var/lib/suveryn).
DATA_PATH = Path(os.environ.get("SUVERYN_DATA_PATH", "/var/lib/suveryn"))

CheckId = Literal["answering", "reading", "signin", "data", "disk", "clock"]


class Check(Answer):
    id: CheckId
    ok: bool
    since: datetime | None = None  # when it was first seen failing, while it fails
    in_progress: int | None = None  # answering: answers being written; reading: documents being read
    waiting: int | None = None  # reading: documents waiting
    free: int | None = None  # disk: bytes free, and of
    total: int | None = None
    offset_ms: int | None = None  # clock: how far ahead (positive) or behind the appliance's clock is, by the browsers
    synced: bool | None = None  # clock: a time server keeps it


class AdminStatus(Answer):
    checked_at: datetime
    checks: list[Check]
    version: str | None = None  # the appliance's version (appliance_version)


def _disk() -> tuple[int, int] | None:
    path = DATA_PATH if DATA_PATH.exists() else Path("/")
    try:
        usage = shutil.disk_usage(path)
    except OSError:
        return None
    return usage.free, usage.total


def disk_low() -> bool:
    """The data partition below Status's own limit (a tenth of the disk, or 10 GB): uploads are refused then, as
    Status already says it is short (VM regression of 29 October, finding 5: at 7 % free an upload was still read)."""
    if not DATA_PATH.exists():  # not an appliance (a development machine, the tests): its own disk is its owner's
        return False
    disk = _disk()
    return disk is not None and (disk[0] < LOW_SHARE * disk[1] or disk[0] < LOW_BYTES)


class StatusMonitor:
    """The latest checks, and since when each has failed."""

    def __init__(self) -> None:
        self.latest: AdminStatus | None = None
        self.failing_since: dict[str, datetime] = {}
        self._lock = asyncio.Lock()

    async def check(self, state) -> AdminStatus:
        async with self._lock:
            now = datetime.now(UTC)
            h = await state.llm.health()
            docs = state.documents
            reading_ok = docs is not None and docs.state == "ready"
            in_progress, waiting = await run_in_threadpool(docs.job_counts) if docs is not None and hasattr(docs, "job_counts") else (None, None)
            signin_ok = (await signin_status(state))[0] in ("ready", "disabled")
            stores = [state.history, state.usage, state.cases]
            statuses = [await run_in_threadpool(s.status) for s in stores if s.configured]
            data_ok = all(s.status == "ready" for s in statuses)
            disk = await run_in_threadpool(_disk)
            disk_ok = disk is None or (disk[0] >= LOW_SHARE * disk[1] and disk[0] >= LOW_BYTES)
            checks = [
                Check(id="answering", ok=h.status == "ok", in_progress=getattr(state.chat, "answering", None)),
                Check(id="reading", ok=reading_ok, in_progress=in_progress, waiting=waiting),
                Check(id="signin", ok=signin_ok),
                Check(id="data", ok=data_ok),
                Check(id="disk", ok=disk_ok, free=disk[0] if disk else None, total=disk[1] if disk else None),
            ]
            if (clock := getattr(state, "clock", None)) is not None:
                synced, offset = await run_in_threadpool(clock.synced), clock.estimate_ms()
                checks.append(Check(id="clock", ok=bool(synced) or offset is None or abs(offset) < WARN_MS,
                                    offset_ms=None if synced else offset, synced=synced))
            for c in checks:
                if c.ok:
                    self.failing_since.pop(c.id, None)
                else:
                    c.since = self.failing_since.setdefault(c.id, now)
            self.latest = AdminStatus(checked_at=now, checks=checks, version=appliance_version())
            return self.latest

    async def run(self, state) -> None:
        """Every minute, for as long as the gateway runs; one failing check never stops it. The references handed
        over since (suveryn-tracker#294) are taken in then too, and the ones older than 30 days forgotten."""
        while True:
            try:
                status = await self.check(state)
                for c in status.checks:
                    if not c.ok and c.since == status.checked_at:
                        log.warning("status: %s stopped working", c.id)
                await run_in_threadpool(references_taken_in, state.references, True)
            except Exception as e:  # noqa: BLE001 - the monitor must outlive any one failure
                ref, where = unplanned(e, "background")
                log.error("status check: internal %s: %s at %s", ref, type(e).__name__, where)
            await asyncio.sleep(INTERVAL_S)


def references_taken_in(db: Database, purge: bool = False):
    """The references' store with every handed-over reference taken in (and, with ``purge``, the old ones and what
    the folder set aside forgotten), or None without a database: the files wait for it. A database that is down is
    known and planned for (Status says so on its own): no reference is made for it, and it isn't taken for the
    references' list while it is down."""
    store = db.get() if db.configured else None
    if store is None:
        return None
    try:
        take_in(store)
        if purge:
            store.purge()
            tidy()
    except (psycopg.OperationalError, psycopg.InterfaceError) as e:  # down, as app.py answers 503 for it; a bug isn't
        log.warning("references: the database can't be reached (%s); the handed-over files wait", type(e).__name__)
        return None
    return store


@router.get("/v1/admin/references", response_model=FailureReferences, responses=refusals())
async def list_references(request: Request, find: str | None = None):
    """The references of failures nobody planned for, handed out on this appliance in the last 30 days, newest first
    (suveryn-tracker#294): by this server and by the appliance's own tools. ``find``: the one it names, as typed
    (case, spaces and the dash don't matter). Each is the reference, when, what was being done and its code; the
    detail is in the log, never here. For administrators."""
    admin_or_403(request)
    store = await run_in_threadpool(references_taken_in, request.app.state.references)
    if store is None:
        raise Problem("system.unavailable", "The references are not available right now: the database can't be reached.")
    wanted = normalised(find) if find is not None else None
    return FailureReferences(days=KEEP_DAYS, references=await run_in_threadpool(store.recent, wanted))


@router.get("/v1/admin/status", response_model=AdminStatus, responses=refusals())
async def get_appliance_status(request: Request):
    """Is everything working? The six checks, the latest at most a quarter of a minute old."""
    admin_or_403(request)
    monitor: StatusMonitor = request.app.state.status
    latest = monitor.latest
    if latest is not None and time.time() - latest.checked_at.timestamp() < FRESH_S:
        return latest
    return await monitor.check(request.app.state)
