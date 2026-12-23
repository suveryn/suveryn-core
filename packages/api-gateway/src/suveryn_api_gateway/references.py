"""The references of the last 30 days, for an administrator (suveryn-tracker#294).

A failure nobody planned for gives a person a short reference ("7F3K-92QD") to read to the administrator, and the
log a line with the detail (the decision of 12 November 2026, *Messages are codes*, rule 5: "The administrator finds
it on Status"). Every reference is handed over as one file (``suveryn_harness.messages.hand_over``): by this server,
and by the appliance's own tools (backups, a restore, the web setup, the clock, the console; #295). Here those files
are taken into the database (``failure_references``), kept for ``KEEP_DAYS`` through restarts, and listed.

An entry is the reference, when, the part (what was being done) and its code: nothing else, never an exception's
message, a document's text, a file name or a person. A file that isn't one is set aside, never read again, and
logged by its name only.
"""

import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from suveryn_harness.messages import CODES, PARTS, REFERENCE, handover_folder, log_line

from .db import PgStore
from .description import Answer
from suveryn_harness.limits import limits

log = logging.getLogger("suveryn.gateway")

KEEP_DAYS = limits.references.kept_days
MAX_LISTED = limits.references.listed_references

SCHEMA = """
CREATE TABLE IF NOT EXISTS failure_references (
    ref   text PRIMARY KEY,
    at    timestamptz NOT NULL,
    part  text NOT NULL,
    code  text NOT NULL
);
CREATE INDEX IF NOT EXISTS failure_references_at ON failure_references (at);
-- its log line, for Copy on Status (suveryn-tracker#300); a table made before has none, and gains them here
ALTER TABLE failure_references ADD COLUMN IF NOT EXISTS version text;
ALTER TABLE failure_references ADD COLUMN IF NOT EXISTS request text;
ALTER TABLE failure_references ADD COLUMN IF NOT EXISTS error   text;
ALTER TABLE failure_references ADD COLUMN IF NOT EXISTS "where" text;
"""

Part = Literal[PARTS]  # messages.PARTS


class FailureReference(Answer):
    """A reference handed out on this appliance: ``ref`` as the person read it, ``at`` when, ``part`` what was being
    done, ``code`` a code of the registry (``system.internal`` unless a tool says another). Then its log line, which
    Copy on Status takes along (suveryn-tracker#300; the decision's rule 5): ``version`` the appliance's then,
    ``request`` the request being answered as its method and route template, ``error`` the exception's type and
    ``where`` where it was raised. Never the exception's message. Each is null where it wasn't known (a reference
    handed over before these were, background work without a request)."""

    ref: str
    at: datetime
    part: Part
    code: str
    version: str | None = None
    request: str | None = None
    error: str | None = None
    where: str | None = None


class FailureReferences(Answer):
    """The references of the last ``days`` days, newest first, at most ``MAX_LISTED``; with ``find``, the one it
    names. ``time_zone``: the appliance's (an IANA name), which a reference's time is shown and copied in (#296)."""

    days: int
    references: list[FailureReference]
    time_zone: str = "UTC"


def normalised(text: str) -> str:
    """A reference as typed, the way it is compared: upper case, without the dash or spaces ("7f3k 92qd")."""
    return "".join(c for c in text.upper() if c.isalnum())


class ReferenceStore(PgStore):
    schema = SCHEMA

    def keep(self, entries: list[FailureReference]) -> None:
        for e in entries:
            self._execute('INSERT INTO failure_references (ref, at, part, code, version, request, error, "where")'
                          " VALUES (%s, %s, %s, %s, %s, %s, %s, %s) ON CONFLICT (ref) DO NOTHING",
                          (e.ref, e.at, e.part, e.code, e.version, e.request, e.error, e.where))

    def recent(self, find: str | None = None, days: int = KEEP_DAYS) -> list[FailureReference]:
        since = datetime.now(UTC) - timedelta(days=days)
        rows = self._execute('SELECT ref, at, part, code, version, request, error, "where" FROM failure_references WHERE at >= %s'
                             " AND (%s::text IS NULL OR replace(ref, '-', '') = %s) ORDER BY at DESC, ref LIMIT %s",
                             (since, find, find, MAX_LISTED)).fetchall()
        return [FailureReference(ref=r[0], at=r[1], part=r[2], code=r[3], version=r[4], request=r[5], error=r[6], where=r[7])
                for r in rows]

    def purge(self, days: int = KEEP_DAYS) -> None:
        """Forget the references older than ``days``."""
        self._execute("DELETE FROM failure_references WHERE at < %s", (datetime.now(UTC) - timedelta(days=days),))


def read(path: Path) -> FailureReference | None:
    """One handed-over file as an entry, or None when it isn't one: a reference of the registry's shape, a time with
    its zone, a known part, a listed code of kind ``internal``; its log line where the file has one (a file handed
    over before #300 has none), each part only if it has its shape (``messages.log_line``), as it was written."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        line = log_line(raw.get("version"), raw.get("request"), raw.get("error"), raw.get("where"))
        entry = FailureReference(ref=raw["ref"], at=datetime.fromisoformat(raw["at"]), part=raw["part"], code=raw["code"], **line)
    except (OSError, ValueError, KeyError, TypeError):
        return None
    known = CODES.get(entry.code)
    if not REFERENCE.fullmatch(entry.ref) or entry.at.tzinfo is None or known is None or known.kind != "internal":
        return None
    return entry


def take_in(store: ReferenceStore, folder: Path | None = None) -> int:
    """Take every handed-over reference into the database and remove its file; how many were taken. A file that isn't
    one is renamed ``.unreadable`` and logged by its name. A file that can't be removed is taken in again next time,
    which changes nothing. Older than ``KEEP_DAYS``: removed without being kept."""
    folder = folder or handover_folder()
    if not folder.is_dir():
        return 0
    taken, oldest = [], datetime.now(UTC) - timedelta(days=KEEP_DAYS)
    files = sorted(p for p in folder.glob("*.json") if not p.name.startswith("."))
    for path in files:
        entry = read(path)
        if entry is None and not path.exists():
            continue  # taken in meanwhile by the other taker (Status's minute, or a list being read)
        if entry is None:
            log.warning("references: %s isn't a handed-over reference; set aside", path.name)
            try:
                path.replace(path.with_suffix(".unreadable"))
            except OSError:
                pass
            continue
        if entry.at >= oldest:
            taken.append(entry)
    store.keep(taken)
    for path in files:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass
    return len(taken)


def tidy(folder: Path | None = None) -> None:
    """What the folder keeps that isn't waiting: a file set aside (``.unreadable``) goes after ``KEEP_DAYS``, like
    the references, and one a writer left half written (``.part``, a crash) after an hour."""
    folder = folder or handover_folder()
    if not folder.is_dir():
        return
    now = datetime.now(UTC).timestamp()
    for pattern, age in (("*.unreadable", KEEP_DAYS * 86400), (".*.part", 3600)):
        for path in folder.glob(pattern):
            try:
                if now - path.stat().st_mtime > age:
                    path.unlink()
            except OSError:
                pass
