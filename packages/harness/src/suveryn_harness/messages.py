"""Messages are codes (the handbook's decision of 12 November 2026; docs/design/messages.md).

Everything the server says about what went wrong, or what to check, is a code of ``messages.json`` with parameters,
never a sentence: sent, stored and logged as ``{kind, code, params}`` and worded where it is read, in the reader's
language. Four kinds, by what the person can do: ``refused`` (nothing was done: fix it, wait, or ask), ``unavailable``
(a known part is down), ``internal`` (nobody planned for it: report the reference) and ``warning`` (done, check
something). This module is the one way to use a code on the server: ``message`` for one that travels inside an
answer or is stored, ``Problem`` for one that takes the answer's place (answered as RFC 9457 Problem Details by the
gateway). English here (``title``, ``detail``) is for developers and never shown to a person.

Standard library only, and nothing imported from the rest of the package: the appliance's web setup loads this
file by its path, before any of sūveryn's services exist (suveryn-tracker#141). A test keeps it so.
"""
from __future__ import annotations

import json
import logging
from collections.abc import Callable
from contextvars import ContextVar
import os
import re
import secrets
import traceback
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

KINDS = ("refused", "unavailable", "internal", "warning")
PARAM_TYPES = {"number": (int, float), "string": (str,), "id": (str,)}
NAME = re.compile(r"[a-z]+\.[a-z][a-z0-9_]*")
URN = "urn:suveryn:problem:"  # a Problem's ``type``: a name, not an address (an appliance is offline)


@dataclass(frozen=True)
class Code:
    """One line of the registry."""

    name: str
    kind: str
    title: str                     # English, for developers
    status: int | None = None      # the HTTP status when it takes the answer's place; none for one that never does
    retry: bool = False            # whether trying again can help
    params: dict[str, dict] = field(default_factory=dict)  # name -> {"type", "private"?}
    since: str = ""

    @property
    def area(self) -> str:
        return self.name.split(".", 1)[0]


def load(path: Path = Path(__file__).parent / "messages.json") -> tuple[tuple[str, ...], dict[str, Code]]:
    """The registry: its areas and its codes. A line that breaks a rule stops the load."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    areas = tuple(raw["areas"])
    codes = {}
    for name, e in raw["codes"].items():
        code = Code(name=name, kind=e["kind"], title=e["title"], status=e.get("status"), retry=e.get("retry", False),
                    params=e.get("params", {}), since=e.get("since", ""))
        ok = (NAME.fullmatch(name) and code.area in areas and code.kind in KINDS and code.title and code.since
              and all(p.get("type") in PARAM_TYPES for p in code.params.values())
              # A kind fixes the status range: refused 4xx, unavailable 5xx, internal 500. A refusal or a part that
              # is down can also be an upload's or a run's stored error, never an HTTP answer: then it has no status,
              # as a warning never has (it travels inside an answer). The kind says what the person can do, the
              # status only how it travels.
              and {"refused": code.status is None or 400 <= code.status < 500,
                   "unavailable": code.status is None or 500 <= code.status < 600,
                   "internal": code.status == 500, "warning": code.status is None}[code.kind])
        if not ok:
            raise ValueError(f"messages.json: {name!r} breaks the registry's rules")
        codes[name] = code
    return areas, codes


AREAS, CODES = load()


def load_general(path: Path = Path(__file__).parent / "messages.json") -> tuple[dict[int, str], str, str]:
    """The code each status stands for when an answer carries none of its own (the registry's ``general``): the
    listed statuses, else ``client`` for 4xx and ``server`` for 5xx. A code that isn't in the registry stops the load."""
    g = json.loads(path.read_text(encoding="utf-8"))["general"]
    statuses = {int(s): c for s, c in g["statuses"].items()}
    if not set(statuses.values()) | {g["client"], g["server"]} <= set(CODES):
        raise ValueError("messages.json: a general code isn't in the registry")
    return statuses, g["client"], g["server"]


GENERAL, _CLIENT, _SERVER = load_general()


def general(status: int) -> str:
    """The code a status stands for, for an answer that carries no code of its own."""
    return GENERAL.get(status, _SERVER if status >= 500 else _CLIENT)


def message(code: str, **params) -> dict:
    """``{kind, code, params}`` for a listed code: what travels inside an answer, is stored, or is logged. A code
    that isn't listed, or a parameter it doesn't have or of another type, is a programming error."""
    known = CODES.get(code)
    if known is None:
        raise ValueError(f"{code!r} is not a code of messages.json")
    for name, value in params.items():
        spec = known.params.get(name)
        if spec is None or (value is not None and (isinstance(value, bool) or not isinstance(value, PARAM_TYPES[spec["type"]]))):
            raise ValueError(f"{code}: parameter {name!r} is not one of its parameters, or not a {spec and spec['type']}")
    return {"kind": known.kind, "code": code, "params": params}


def stored(raw) -> dict | None:
    """A message read back from where it was kept, or from the answer of one of the appliance's helpers (the backup
    service, the clock): ``{kind, code, params}`` as the registry has it today, the kind from the registry and only
    the parameters the code has. None where there is none. What isn't a message of the registry (a row from before
    failures were codes, a helper's answer that went wrong) says that it failed and no more: ``system.internal``
    without a reference, which a screen words by its kind. The one place this is decided."""
    if raw in (None, "", {}):
        return None
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = None
    known = CODES.get(raw.get("code")) if isinstance(raw, dict) and isinstance(raw.get("code"), str) else None
    if known is None:
        return {"kind": "internal", "code": "system.internal", "params": {}}
    given = raw.get("params") if isinstance(raw.get("params"), dict) else {}
    params = {k: v for k, v in given.items() if k in known.params and not isinstance(v, bool) and isinstance(v, PARAM_TYPES[known.params[k]["type"]])}
    return {"kind": known.kind, "code": known.name, "params": params}


def why(raw) -> dict:
    """Why something failed, read back (``stored``): its message, or, when none was kept, that it failed."""
    return stored(raw) or {"kind": "internal", "code": "system.internal", "params": {}}


def loggable(msg: dict) -> dict:
    """A message for the log: without the parameters that are client data (a file name, a case reference)."""
    spec = CODES[msg["code"]].params
    return {**msg, "params": {k: v for k, v in msg["params"].items() if not spec[k].get("private")}}


def reference() -> str:
    """A short id for an unplanned failure ("7F3K-92QD"): shown to the person, found in the log."""
    alphabet = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"  # no 0/O, 1/I: it is read aloud to support
    raw = "".join(secrets.choice(alphabet) for _ in range(8))
    return f"{raw[:4]}-{raw[4:]}"


# What was being done when a reference was given (suveryn-tracker#294): the part an administrator reads on Status.
# The chat server's: a request (any other), an answer, reading a document, a playbook, administration, background
# work (the sweep, Status's own checks). The appliance's tools' (#295): backups, a restore, the web setup, the clock,
# the console after installation.
PARTS = ("request", "answer", "document", "playbook", "administration", "background",
         "backup", "restore", "setup", "clock", "console")
REFERENCE = re.compile(r"[2-9A-HJ-NP-Z]{4}-[2-9A-HJ-NP-Z]{4}")


def handover_folder() -> Path:
    """Where a reference is handed over for Status (suveryn-tracker#294): one file per reference, which the gateway
    keeps for 30 days and lists for administrators. ``SUVERYN_REFERENCES_DIR``, which the appliance sets for every
    service and tool and makes (#295); else, on a developer's machine, under the user's home."""
    given = os.environ.get("SUVERYN_REFERENCES_DIR")
    return Path(given) if given else Path.home() / ".local" / "state" / "suveryn" / "references"


# Where the version is read without SUVERYN_VERSION: the system's release and core's build stamp (``version``).
OS_RELEASE = Path(os.environ.get("SUVERYN_OS_RELEASE", "/usr/lib/os-release"))
CORE_BUILT = Path(os.environ.get("SUVERYN_CORE_BUILT", "/opt/suveryn/core/.suveryn-built"))


def version() -> str | None:
    """The appliance's version, as Status shows it (decision, 29 October) and as a handed-over reference records it:
    ``SUVERYN_VERSION`` when set, else the read-only system's release (``IMAGE_VERSION`` in os-release, sūveryn's
    image only) and the core commit the appliance was built with, e.g. "1.2.0 · core a34d3fb"; on a machine installed
    with the provisioning, the core commit alone. None when none of these is there (a development machine)."""
    if (given := os.environ.get("SUVERYN_VERSION", "").strip()):
        return given[:60]
    parts = []
    try:
        release = dict(line.split("=", 1) for line in OS_RELEASE.read_text().splitlines() if "=" in line)
        if release.get("IMAGE_ID", "").strip('"').startswith("suveryn") and (v := release.get("IMAGE_VERSION", "").strip('"')):
            parts.append(v[:30])
    except (OSError, ValueError):  # missing, or not text (a reference's file must never fail on it)
        pass
    try:
        built = CORE_BUILT.read_text().strip()  # "suveryn-core@<full commit>"
        if built.startswith("suveryn-core@"):
            parts.append(f"core {built.split('@', 1)[1][:7]}")
    except (OSError, ValueError):
        pass
    return " · ".join(parts) or None


# The request being answered, as its method and route template ("PUT /v1/cases/{case_id}/members/{user}", as
# OpenTelemetry's http.route): set by the gateway for each request, so a reference given while answering it records
# it (suveryn-tracker#300). A function, read only when something fails. Work a request started (a playbook run)
# carries it on; a tool or background work has none.
REQUEST: ContextVar[Callable[[], str | None] | None] = ContextVar("suveryn_request", default=None)

# The shapes of a log line's parts (suveryn-tracker#300), checked where it is written and again where it is read:
# whatever doesn't have its shape is left out: a message can't pass as a type or a place, nor a query string as a
# request. A request's shape is its characters only (a path with a value in it would pass): that it is the route
# template is what core's writer guarantees (``REQUEST``), not this check. Their lengths bound
# what a broken or hostile writer can put in a row: a version as Status shows it, a request line, a Python name, and
# where (up to the six frames ``unplanned`` writes, each a file, a line and a function).
ERROR_TYPE = re.compile(r"[A-Za-z_][A-Za-z0-9_.]{0,99}")  # an exception's type: a name, never its message
PLACE = re.compile(r"[\w.<>-]{1,100}:\d{1,7} [\w.<>]{1,100}")  # one frame: "pdf.py:12 parse"
ROUTE = re.compile(r"[A-Z]{3,10}( /[\w./{}-]{0,190})?")  # "PUT /v1/cases/{case_id}", or the method alone
VERSION = re.compile(r"[\w .·+-]{1,60}")  # "1.2.0 · core a34d3fb"


def log_line(version: object = None, request: object = None, error: object = None, where: object = None) -> dict:
    """A reference's log line, each part kept only if it has its shape (above), else None."""
    places = where.split(" < ") if isinstance(where, str) and len(where) <= 1000 else []
    return {"version": version if isinstance(version, str) and VERSION.fullmatch(version) else None,
            "request": request if isinstance(request, str) and ROUTE.fullmatch(request) else None,
            "error": error if isinstance(error, str) and ERROR_TYPE.fullmatch(error) else None,
            "where": where if places and all(PLACE.fullmatch(p) for p in places) else None}

_handover_failed = False  # said once per process: a folder that can't be written to stays so


def _current_request() -> str | None:
    said = REQUEST.get()
    try:
        return said() if said is not None else None
    except Exception:  # noqa: BLE001 - what the request was never fails the failure it reports
        return None


def hand_over(ref: str, part: str, code: str = "system.internal", at: datetime | None = None, *,
              error: str | None = None, where: str | None = None) -> bool:
    """Hand a reference over for Status: ``<ref>.json`` holding the reference, when (``at``), the part, the code and,
    for Copy on Status, its log line (suveryn-tracker#300; the decision's rule 5): the version at that moment
    (``version``), the request being answered (``REQUEST``), the exception's type (``error``) and where it was
    raised (``where``, as ``unplanned`` gives it); never the exception's message, which may quote a document. A
    part without its shape is left out (``log_line``). Nothing else. Written whole (a temporary file renamed into place) so the gateway never reads half of one. The
    one way a reference reaches Status, for the gateway and for the appliance's tools alike (core's
    docs/design/messages.md says the contract). The file is ``0640`` from the moment it exists, whatever the writer's umask (suveryn-tracker#299):
    its group reads it, others don't; it holds no client data. Its group is the folder's when the folder is setgid,
    which the appliance makes it, in a group the gateway is in (#295). Never fails the failure it reports:
    if the file can't be written, False, and the log line under the reference still has it."""
    global _handover_failed
    if part not in PARTS or not REFERENCE.fullmatch(ref) or CODES[code].kind != "internal":
        raise ValueError(f"not a reference, a part and an internal code: {ref!r} {part!r} {code!r}")  # a programming error
    try:
        entry = {"ref": ref, "at": (at or datetime.now(UTC)).isoformat(), "part": part, "code": code,
                 **log_line(version(), _current_request(), error, where)}
        folder = handover_folder()
        folder.mkdir(parents=True, exist_ok=True)
        part_file = folder / f".{ref}.json.part"
        # 0640 from the start and again after the umask (the web setup's is 0077): the gateway must read it
        # a new file, never one planted before it (O_EXCL, O_NOFOLLOW); written whole, also on a nearly full disk
        fd = os.open(part_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o640)
        os.fchmod(fd, 0o640)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(entry))
        part_file.replace(folder / f"{ref}.json")
        return True
    except Exception as e:  # noqa: BLE001 - never fails the failure it reports (a folder, a home that isn't there)
        if not _handover_failed:
            _handover_failed = True
            logging.getLogger("suveryn").warning("references can't be handed over for Status (%s): only the log has them",
                                                 type(e).__name__)
        return False


def unplanned(exc: BaseException, part: str | None = None, *, error: str | None = None,
              where: str | None = None) -> tuple[str, str]:
    """For a failure nobody planned for: a new reference, and where it was raised, for the log line that carries the
    reference ("documents.py:137 delete_document < routing.py:360 run"). The exception's type is the caller's to
    add; never its message, which may quote a document or name a file. The one place this is worked out: an HTTP
    answer, a stream, a playbook run and a reading all log an unplanned failure alike. With ``part``, what was being
    done, the reference is handed over for Status too (``hand_over``; suveryn-tracker#294), with the exception's type
    and where it was raised; ``error`` and ``where`` say them instead where the failure happened elsewhere (the
    reader's own type and place, sent back to the gateway)."""
    frames = traceback.extract_tb(exc.__traceback__)[-6:]
    ref = reference()
    raised = " < ".join(f"{f.filename.rsplit('/', 1)[-1]}:{f.lineno} {f.name}" for f in reversed(frames)) or "?"
    if part is not None:
        hand_over(ref, part, error=error or type(exc).__name__, where=where or raised)
    return ref, raised


class Problem(Exception):
    """A code that takes the answer's place. ``detail`` is English, for developers; ``headers`` go on the HTTP
    answer (``Retry-After``). The gateway answers it as Problem Details (``body``)."""

    def __init__(self, code: str, detail: str = "", headers: dict[str, str] | None = None, **params):
        self.message = message(code, **params)
        if CODES[code].status is None:
            raise ValueError(f"{code} has no status: it travels inside an answer or is stored, never instead of an answer")
        super().__init__(detail or CODES[code].title)
        self.code, self.kind, self.params = code, CODES[code].kind, params
        self.status, self.detail, self.headers = CODES[code].status, detail or CODES[code].title, headers

    def body(self) -> dict:
        return problem(self.code, self.detail, **self.params)


def problem(code: str, detail: str = "", status: int | None = None, **params) -> dict:
    """An RFC 9457 Problem Details object for a code: the standard members, and ``code``, ``kind``, ``params``
    (an internal one's reference is its ``params.ref``). ``status`` only for a general code that stands for several statuses."""
    msg, known = message(code, **params), CODES[code]
    return {"type": URN + code, "title": known.title, "status": status or known.status, "detail": detail or known.title, **msg}
