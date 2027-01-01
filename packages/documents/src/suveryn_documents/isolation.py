"""Reading uploaded files in a separate process, away from the gateway's secrets (suveryn-tracker#15).

Why: an uploaded file is untrusted input. Reading a PDF runs large native parsers: pypdfium2,
qpdf (pikepdf), Ghostscript and Tesseract (through OCRmyPDF) and Docling. Ghostscript in
particular has a history of memory-safety flaws. Until the 2026-10 code review they ran inside the
gateway's own process, so a malicious PDF could crash the gateway for everyone or, with a working
exploit, read the database URL, the Keycloak client secret and other users' documents in memory.
Word, Excel, Markdown and CSV files (``formats``: zip archives of XML, and text) are read here too, and photos and
scans (Pillow and img2pdf make them a PDF first: ``images``), and Word and old PowerPoint files (LibreOffice opens
them first, never with a network: ``word``, ``old_office``).

How (``IsolatedExtractor``):

- **A separate process** (``python -I -m suveryn_documents.isolation``) loads Docling once and reads one
  PDF at a time. It gets the path of the private copy of the upload and nothing else: no database
  connection, and an environment without secrets (``child_env`` removes the database URL, the
  sign-in settings and anything named like a secret, password, token or key).
- **Only JSON comes back**: the Docling document (``DoclingDocument``, validated by pydantic), the
  page texts and counts; for the other formats the passages, each checked for its types. Never pickle: unpickling what a compromised process sends would hand it
  code execution in the gateway, which is exactly what the separation prevents.
- **A fresh reader for every owner**: when the next document belongs to someone else, the reader
  is replaced first. A reader taken over by one user's malicious PDF never sees, or answers for,
  another user's document (security review 2026-10-11). Consecutive documents of one owner share
  a reader, so the models aren't reloaded for each.
- **The next fresh reader is started ahead** (suveryn-tracker#385): starting one takes seconds (Python,
  Docling's models), which every other owner's document used to wait for. So while a reader works, a
  spare one starts beside it. It has read nothing; it takes over when a fresh reader is needed (another
  owner, a crash, a time-out, a cancel), after the old one is killed, and only then clears the leftovers
  in the work folder (``own_workspace``, ``clear_leftovers``). ``SUVERYN_EXTRACT_SPARE=off`` starts readers
  only when needed, as before. Every reader makes itself not dumpable (``not_dumpable``) and says so
  (``{"locked": true}``) before anything else it sends; the working reader gets its document only once the
  spare has said it. So a reader a document took over can't open the spare's pipes through /proc and slip it
  an answer, not even while the spare is starting. A spare that was stopped (SIGSTOP) is continued when it
  takes over.
- **A crash or a hang** (``SUVERYN_EXTRACT_TIMEOUT_S``, default 30 minutes per document) fails that
  document only: its process group is killed (OCRmyPDF's Ghostscript and Tesseract with it) and a
  fresh reader is started for the next one. No core dumps (they would contain document text).
- **Sandboxing hook**: ``SUVERYN_EXTRACT_WRAPPER`` is a command prefix for the reader, e.g.
  ``systemd-run --user --scope -p MemoryMax=8G`` or a ``bwrap`` line without network. The appliance
  sets it (suveryn-appliance). Without it the reader is refused unless ``SUVERYN_EXTRACT_UNSANDBOXED=on``
  (development only), so a production setup can't run unsandboxed by omission.

What this does not do on its own: the reader still runs as the same operating-system user and can
read what that user can (e.g. the 0600 secrets file, if it knows where it is), and it has network
access. A separate user, no network and seccomp come from ``SUVERYN_EXTRACT_WRAPPER``, set by the
appliance (suveryn-appliance's ``reader-sandbox``). A reader running as another user can't enter
the gateway's 0700 work folder, so then uploads wait in ``SUVERYN_EXTRACT_INBOX`` (provisioned:
owner the gateway, group the reader, 2750; files 0640) and the reader keeps its intermediate files
in ``SUVERYN_EXTRACT_WORK_DIR`` (``own_workspace``). ``SUVERYN_EXTRACT_ISOLATION=off`` reads PDFs
in-process again (debugging only).
"""

import json
import logging
import os
import re
import selectors
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import IO

from suveryn_harness.messages import ERROR_TYPE, PLACE, unplanned

from .config import ReaderSettings
from .extract import Extraction
from . import formats, word
from .formats import Passage
from .reading import Cancelled, Progress, ReaderCrashed, Unreadable, Watch
from suveryn_limits import limits

log = logging.getLogger("suveryn.documents")

STARTUP_TIMEOUT_S = limits.reader.startup_seconds
CANCEL_CHECK_S = limits.reader.cancel_check_seconds
MAX_MESSAGE_BYTES = limits.reader.message_bytes
SPARE_FLAG = "--spare"            # the reader's last argument when it starts beside another
LOCK_TIMEOUT_S = limits.reader.spare_ready_seconds
# Environment variables the reader never gets. Matched anywhere in the name, case-insensitive.
SECRET_ENV = re.compile(r"SECRET|PASSW|TOKEN|CREDENTIAL|API_?KEY|PRIVATE|_KEY$|DATABASE_URL|^PG|^SUVERYN_OIDC"
                        r"|^AWS_|^AZURE_|^GOOGLE_APPLICATION|^RUNPOD|^SSH_", re.IGNORECASE)


class ExtractionFailed(Unreadable):
    """The reader couldn't read this document (it failed, crashed or took too long). Safe to show. Its
    ``code`` comes from the reader when it knows why (``reading.Unreadable``), else from what happened."""


def child_env(environ: dict[str, str] | None = None) -> dict[str, str]:
    """The reader's environment: this process's, minus anything secret, and minus anything that points
    into this process's private temporary folder.

    The reader makes its own temporary folder (``own_workspace``). Libraries set variables into the
    gateway's: torch, imported here for the embedding model, sets TORCHINDUCTOR_CACHE_DIR to
    ``$TMPDIR/torchinductor_<user>``. A reader running as another user can't write there and failed to
    start; and the gateway's private folder isn't the reader's business anyway.
    """
    env = os.environ if environ is None else environ
    private_tmp = env.get("TMPDIR")
    return {k: v for k, v in env.items()
            if not SECRET_ENV.search(k) and not (private_tmp and k != "PATH" and private_tmp in v) and k != "TMPDIR"}


def _settings_for_child(settings: ReaderSettings) -> dict:
    """What the reader needs to know: OCR and device settings, never the database URL."""
    return {"device": settings.device, "ocr_languages": settings.ocr_languages, "ocr_jobs": settings.ocr_jobs,
            "work_dir": str(settings.extract_work_dir or settings.work_dir), "max_pages": settings.max_pages,
            "chunk_max_tokens": settings.chunk_max_tokens, "layout_batch_size": settings.layout_batch_size,
            "table_batch_size": settings.table_batch_size}


def _document_from_json(data: dict | None):
    if data is None:  # any other kind of file (formats): passages instead
        return None
    from docling_core.types.doc import DoclingDocument

    return DoclingDocument.model_validate(data)


def _boxes(value) -> list[list[tuple[float, float, float, float] | None]]:
    """The reader's line positions, as ``line_boxes`` makes them: per page a list of four numbers or null per line.
    Anything else is a reader not to be trusted with the reading-order check: no boxes, so it leaves the pages alone."""
    if not isinstance(value, list) or not all(isinstance(page, list) for page in value):
        return []
    try:
        return [[None if b is None else tuple(float(x) for x in b) if isinstance(b, list) and len(b) == 4 else _bad()
                 for b in page] for page in value]
    except (TypeError, ValueError):
        return []


def _bad():
    raise ValueError("not a line's box")


def noticed(answer: dict) -> list[str]:
    """What the reader noticed in a Word or Excel file: the codes it may say, and no others."""
    return [code for code in _strings(answer.get("warnings", [])) if code in (*word.WARNINGS, formats.FORMULAS)]


def _strings(value) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise TypeError("expected a list of strings")
    return list(value)


def _passages_from_json(data) -> list[Passage] | None:
    """The passages of a non-PDF file, every field checked: the reader is not trusted to send the right types."""
    if data is None:
        return None
    if not isinstance(data, list):
        raise TypeError("expected a list of passages")
    out = []
    for p in data:
        page = p.get("page") if isinstance(p, dict) else None
        if not isinstance(p, dict) or not isinstance(p.get("text"), str) or not isinstance(p.get("place"), (str, type(None))) \
                or not (page is None or (type(page) is int and page > 0)):
            raise TypeError("malformed passage")
        out.append(Passage(p["text"], _strings(p.get("headings", [])), p["place"], page))
    return out


class IsolatedExtractor:
    """``Extractor``'s interface (``extract(pdf) -> Extraction``), with the reading done in a separate process.

    The reader is started (and its models loaded) on construction, so a broken setup fails at
    start-up as before. One document at a time. ``command`` replaces the reader for tests.
    """

    def __init__(self, settings: ReaderSettings, command: list[str] | None = None, timeout_s: float | None = None):
        self.settings = settings
        self.timeout_s = timeout_s if timeout_s is not None else settings.extract_timeout_s
        wrapper = shlex.split(settings.extract_wrapper) if settings.extract_wrapper else []
        self._command = command or [*wrapper, sys.executable, "-I", "-m", "suveryn_documents.isolation",
                                    json.dumps(_settings_for_child(settings))]
        if command is None and not settings.extract_wrapper and not settings.extract_unsandboxed:
            raise RuntimeError("the document reader needs a sandbox (SUVERYN_EXTRACT_WRAPPER); "
                               "set SUVERYN_EXTRACT_UNSANDBOXED=on to run without one, in development only")
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._owner: str | None = None  # whose document the reader last read
        self._served = False
        self._spare: tuple[threading.Thread, dict] | None = None  # the next fresh reader, starting or ready
        self._used = False  # whether the working reader has been given a document
        self._start()

    # ------------------------------------------------------------------ the reader process
    def _start(self) -> None:
        """A reader started when no other is alive: it clears the work folder's leftovers at once."""
        self._proc, self._pending = self._launch()

    def _launch(self, started: dict | None = None) -> tuple[subprocess.Popen, bytearray]:
        """A new reader process, once it says it is ready (its models loaded); what it sent after that.
        ``started`` (a spare) gets the process as soon as it exists, so ``close`` can kill a spare still loading;
        a spare is told so (``--spare``) and clears the work folder only on its first document."""
        command = [*self._command, SPARE_FLAG] if started is not None else self._command
        proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                env=child_env(), start_new_session=True, bufsize=0)
        if started is not None:
            started["proc"] = proc
        pending = bytearray()
        deadline = time.monotonic() + STARTUP_TIMEOUT_S
        with selectors.DefaultSelector() as sel:
            sel.register(proc.stdout, selectors.EVENT_READ)
            while True:
                while b"\n" not in pending and len(pending) <= MAX_MESSAGE_BYTES:
                    left = deadline - time.monotonic()
                    if left <= 0:
                        _kill(proc)
                        raise ExtractionFailed("the document reader didn't start: loading took too long")
                    if not sel.select(min(left, CANCEL_CHECK_S)):
                        if started is not None and started.get("dropped"):  # the gateway stopped this spare
                            _kill(proc)
                            raise ExtractionFailed("the document reader didn't start: it was stopped")
                        continue
                    block = os.read(proc.stdout.fileno(), 1 << 20)
                    if not block:
                        _kill(proc)
                        raise ExtractionFailed("the document reader didn't start: it stopped")
                    pending += block
                line, _, rest = bytes(pending).partition(b"\n")
                pending = bytearray(rest)
                try:
                    hello = json.loads(line)
                except ValueError:
                    hello = None
                if isinstance(hello, dict) and hello.get("locked") is True and started is not None and "locked" not in started:
                    started["locked"] = True  # not dumpable now: the working reader may get its document
                    if (event := started.get("event")) is not None:
                        event.set()
                    continue
                if isinstance(hello, dict) and hello.get("locked") is True and started is None:
                    continue
                break
        if not isinstance(hello, dict) or not hello.get("ready"):
            _kill(proc)
            error = hello.get("error") if isinstance(hello, dict) else "an unreadable answer"
            raise ExtractionFailed(f"the document reader didn't start: {str(error)[:limits.reader.failure_chars]}")
        return proc, pending

    def _stop(self) -> None:
        """Kill the reader and everything it started (OCRmyPDF runs Ghostscript and Tesseract)."""
        proc, self._proc = self._proc, None
        if proc is not None:
            _kill(proc)

    # ------------------------------------------------------------------ the next fresh reader, started ahead
    def _prepare_spare(self) -> None:
        """Start the next fresh reader beside the working one, unless one is already there or starting. Returns
        once the spare has made itself not dumpable (``{"locked": true}``), before the working reader gets a
        document: until then another process of the reader's user could open the spare's pipes through /proc.
        A spare that doesn't say so in time (or fails) is dropped: the next reader then starts when needed."""
        if self._spare is not None or not self.settings.extract_spare:
            return
        box: dict = {"event": threading.Event()}

        def start() -> None:
            try:
                box["reader"] = self._launch(box)
            except Exception as e:  # noqa: BLE001 - the next fresh reader is then started when needed, as before
                box["error"] = e
                if not box.get("dropped"):  # not when the gateway itself stopped it (closing)
                    log.warning("spare document reader not started (%s): readers start when needed",
                                type(e).__name__)
            box["event"].set()

        thread = threading.Thread(target=start, name="reader-spare", daemon=True)
        thread.start()
        self._spare = (thread, box)
        box["event"].wait(LOCK_TIMEOUT_S)
        if not box.get("locked"):
            if "error" not in box:
                log.warning("spare document reader didn't say it was locked within %d s: dropped", LOCK_TIMEOUT_S)
            self._drop_spare()

    def _take_spare(self) -> bool:
        """Make the spare the reader (the old one is already killed); False if there is none that works."""
        if self._spare is None:
            return False
        thread, box = self._spare
        self._spare = None
        if (proc := box.get("proc")) is not None:
            _continue(proc)  # stopped while loading or waiting (by the reader before it): it goes on
        thread.join()  # still loading: what's left of its start-up, never more than a start from scratch
        if "reader" not in box:
            return False
        proc, pending = box["reader"]
        if proc.poll() is not None:  # it died while waiting
            _kill(proc)
            return False
        _continue(proc)  # stopped after its start-up
        self._proc, self._pending = proc, pending
        return True

    def _drop_spare(self) -> None:
        if self._spare is None:
            return
        thread, box = self._spare
        self._spare = None
        box["dropped"] = True
        if (proc := box.get("proc")) is not None:
            _signal_kill(proc)  # its start fails; its own thread closes the pipes it waits on, never this one
        thread.join()
        if (proc := box.get("proc")) is not None:
            _kill(proc)  # reaped and its pipes closed (again, harmlessly, if its thread did)

    def _receive(self, deadline: float, too_slow: str, watch: Watch | None = None) -> dict:
        """The reader's next JSON line before ``deadline``; kills the reader on any problem, and when
        ``watch`` says the person cancelled (``Cancelled``). The reader may send several lines at once
        (progress, then the answer): what follows a line waits in ``_pending`` for the next call."""
        with selectors.DefaultSelector() as sel:
            sel.register(self._proc.stdout, selectors.EVENT_READ)
            while b"\n" not in self._pending:
                if watch is not None and watch.cancelled():
                    self._stop()
                    raise Cancelled
                left = deadline - time.monotonic()
                if left <= 0:
                    self._stop()
                    raise ExtractionFailed(too_slow, "document.reading_too_slow", minutes=max(1, round(self.timeout_s / 60)))
                if not sel.select(min(left, CANCEL_CHECK_S)):
                    continue
                block = os.read(self._proc.stdout.fileno(), 1 << 20)
                if not block:
                    self._stop()
                    raise ExtractionFailed("the document reader stopped (the file may be damaged or malformed)", "document.damaged")
                self._pending += block
                if len(self._pending) > MAX_MESSAGE_BYTES:
                    self._stop()
                    raise ExtractionFailed("the document reader sent too much data")
        line, _, rest = bytes(self._pending).partition(b"\n")
        self._pending = bytearray(rest)
        try:
            message = json.loads(line)
        except ValueError:
            self._stop()
            raise ExtractionFailed("the document reader sent an unreadable answer") from None
        if not isinstance(message, dict):
            self._stop()
            raise ExtractionFailed("the document reader sent an unreadable answer")
        return message

    # ------------------------------------------------------------------ Extractor's interface
    def extract(self, pdf: Path, owner: str | None = None, watch: Watch | None = None) -> Extraction:
        """Read one file of ``owner`` in the reader process. Raises ``ExtractionFailed``, or ``Cancelled``
        when ``watch`` says so: the reader is stopped at once (OCR and all) and a fresh one reads the next."""
        with self._lock:
            # Someone else's document: a reader that read another owner's PDF is not trusted with it.
            took = False
            if self._proc is None or self._proc.poll() is not None or (self._served and owner != self._owner):
                self._stop()  # first: the spare clears the work folder's leftovers on its first document
                took = self._take_spare()
                if not took:
                    self._start()
                self._used = False
            self._owner, self._served = owner, True
            if not self._used:  # a spare starts only beside a reader that has read nothing yet, so it can't be
                self._prepare_spare()  # reached by a document; and it's not dumpable before this one gets one
            request = json.dumps({"file": str(pdf)}).encode() + b"\n"
            try:
                self._proc.stdin.write(request)
            except OSError:
                self._stop()
                if not took:
                    raise ExtractionFailed("the document reader stopped") from None
                self._start()  # the spare died just as it took over (killed by the reader before it): a fresh one
                try:
                    self._proc.stdin.write(request)
                except OSError:
                    self._stop()
                    raise ExtractionFailed("the document reader stopped") from None
            self._used = True
            deadline = time.monotonic() + self.timeout_s
            too_slow = f"reading took longer than {max(1, round(self.timeout_s / 60))} minutes"
            r = self._receive(deadline, too_slow, watch)
            while "progress" in r:  # how far it has got, then the answer
                if watch is not None and (progress := _progress_from_json(r["progress"])) is not None:
                    watch.report(progress)
                r = self._receive(deadline, too_slow, watch)
            if not r.get("ok") and r.get("crashed"):  # nobody planned for it: its type and where, never its message
                kind, where = _crash_from_json(r["crashed"], r.get("where"))
                if "?" in (kind, where):
                    self._stop()  # a report not in its shape: a reader that sends one isn't trusted with the next document
                raise ReaderCrashed(kind, where)
            if not r.get("ok"):
                detail = r.get("detail") if isinstance(r.get("detail"), dict) else {}
                raise ExtractionFailed(str(r.get("error") or "the document couldn't be read")[:limits.reader.failure_chars], str(r.get("code") or "document.unreadable"),
                                       **{k: v for k, v in detail.items() if k in ("pages", "max", "minutes") and isinstance(v, int)})
            try:
                return Extraction(document=_document_from_json(r["document"]), pages=int(r["pages"]),
                                  ocr_pages=int(r["ocr_pages"]), mixed_pages=int(r["mixed_pages"]),
                                  page_texts=[str(t) for t in r["page_texts"]],
                                  page_boxes=_boxes(r.get("page_boxes", [])),
                                  timings={str(k): float(v) for k, v in r["timings"].items()},
                                  layout_failed_pages=[int(n) for n in r.get("layout_failed_pages", [])],
                                  passages=_passages_from_json(r.get("passages")),
                                  furniture=_strings(r.get("furniture", [])),
                                  warnings=noticed(r))
            except (KeyError, TypeError, ValueError, AttributeError) as e:
                self._stop()  # a reader that sends malformed answers isn't trusted with the next document
                raise ExtractionFailed(f"the document reader sent an invalid answer ({type(e).__name__})") from None

    def close(self) -> None:
        with self._lock:
            self._stop()
            self._drop_spare()


def _continue(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGCONT)
    except (ProcessLookupError, PermissionError):  # gone, or (sandboxed as another user) not ours to signal
        pass


def _signal_kill(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        try:
            proc.kill()
        except ProcessLookupError:
            pass


def _kill(proc: subprocess.Popen) -> None:
    """Kill a reader and everything it started (OCRmyPDF runs Ghostscript and Tesseract)."""
    _signal_kill(proc)
    proc.wait()
    for pipe in (proc.stdin, proc.stdout):
        if pipe:
            pipe.close()


def _progress_from_json(data) -> Progress | None:
    """A progress line from the reader, every field checked (it is not trusted); None if malformed."""
    if not isinstance(data, dict) or data.get("step") not in ("read", "ocr", "layout", "store"):
        return None
    n = lambda v: v if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 100_000 else None
    return Progress(data["step"], n(data.get("done")), n(data.get("total")))


# What a reader may say of a crash: a Python name, and places as `unplanned` writes them ("pdf.py:12 parse < …"),
# the shapes core's messages module keeps for a reference's log line. The reader is untrusted (a document may have
# taken it over): anything else is "?", never written to the log.


def _crash_from_json(kind, where) -> tuple[str, str]:
    """A crash the reader sent, as the gateway logs it: its type and its places, each only if it has their shape."""
    places = where.split(" < ") if isinstance(where, str) and len(where) <= limits.reader.crash_places_chars else []
    return (kind if isinstance(kind, str) and ERROR_TYPE.fullmatch(kind) else "?",
            " < ".join(places) if places and all(PLACE.fullmatch(p) for p in places) else "?")


def make_extractor(settings: ReaderSettings):
    """The extractor to use: isolated in its own process, unless ``SUVERYN_EXTRACT_ISOLATION=off``."""
    if settings.isolate_extraction:
        return IsolatedExtractor(settings)
    from .extract import Extractor

    return Extractor(settings)


# ---------------------------------------------------------------------- the reader's side
def serve(extract: Callable[..., Extraction], requests: IO[bytes], answers: IO[bytes],
          before_first: Callable[[], None] | None = None) -> None:
    """Answer ``{"file": path}`` lines with one JSON line each, until the gateway closes ``requests``;
    before it, ``{"progress": ...}`` lines as reading goes (``reading.Progress``). A failure carries its
    ``code`` and ``detail`` (``reading.Unreadable``), so the interface can say why in its own language.
    ``before_first`` runs when the first request arrives: a spare reader clears the work folder only then,
    once the reader before it is killed."""
    lock = threading.Lock()  # OCRmyPDF reports progress from its own thread

    def send(message: dict) -> None:
        with lock:
            answers.write(json.dumps(message, ensure_ascii=False).encode() + b"\n")
            answers.flush()

    watch = Watch(report=lambda p: send({"progress": {"step": p.step, "done": p.done, "total": p.total}}))

    send({"ready": True})
    for line in requests:
        if before_first is not None:
            before_first, first = None, before_first
            first()
        try:
            ex = extract(Path(json.loads(line)["file"]), watch=watch)
            doc = ex.document.export_to_dict() if hasattr(ex.document, "export_to_dict") else ex.document
            passages = None if ex.passages is None else [
                {"text": p.text, "headings": p.headings, "place": p.place, "page": p.page} for p in ex.passages]
            send({"ok": True, "document": doc, "pages": ex.pages, "ocr_pages": ex.ocr_pages,
                  "mixed_pages": ex.mixed_pages, "page_texts": ex.page_texts, "page_boxes": ex.page_boxes, "timings": ex.timings,
                  "layout_failed_pages": ex.layout_failed_pages, "passages": passages, "furniture": ex.furniture,
                  "warnings": ex.warnings})
        except Unreadable as e:  # a reason the reader knows: its own sentence, its code and numbers
            send({"ok": False, "error": str(e)[:limits.reader.error_chars], "code": e.code, "detail": e.detail})
        except Exception as e:  # noqa: BLE001 - reported to the gateway; the reader carries on
            # nobody planned for it: its type and where it was raised, never its message, which may quote the document
            send({"ok": False, "crashed": type(e).__name__, "where": unplanned(e)[1]})


def not_dumpable() -> None:
    """Make this reader's /proc files (its pipes in /proc/<pid>/fd, its memory) closed to other processes of
    its user, as OpenSSH does for its own processes (prctl PR_SET_DUMPABLE 0). A spare waits beside a working
    reader as the same user (suveryn-tracker#385): without this, a reader a document took over could write a
    forged answer into the spare's pipe, to be taken as the next owner's document. Linux only; elsewhere a no-op."""
    if not sys.platform.startswith("linux"):
        return
    import ctypes

    if ctypes.CDLL(None, use_errno=True).prctl(4, 0, 0, 0, 0) != 0:  # PR_SET_DUMPABLE
        raise OSError(ctypes.get_errno(), "could not make the reader not dumpable")


def protocol_streams() -> tuple[IO[bytes], IO[bytes]]:
    """(requests, answers) for the reader, on private copies of stdin and stdout that programs the reader starts
    don't inherit (Python's new descriptors are not inheritable, PEP 446): stdin becomes /dev/null and stdout
    points at stderr. Libraries that print to stdout would corrupt the answers; and a program a library runs
    (Docling's import runs ``uname``) is dumpable again, so another reader could reach the gateway's pipes
    through it (Inspector Clauseau, suveryn-tracker#385). First the reader is made not dumpable (``not_dumpable``),
    then it says so (``{"locked": true}``), before anything else."""
    not_dumpable()
    requests = os.fdopen(os.dup(sys.stdin.fileno()), "rb")
    answers = os.fdopen(os.dup(sys.stdout.fileno()), "wb")
    null = os.open(os.devnull, os.O_RDONLY)
    os.dup2(null, sys.stdin.fileno())
    os.close(null)
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    answers.write(b'{"locked": true}\n')
    answers.flush()
    return requests, answers


def own_workspace(work_dir: Path) -> None:
    """The reader's scratch space: its work folder (0700), also for temporary files.

    The inherited TMPDIR is the gateway's private folder, which a sandboxed reader (another user)
    can't write to. The leftovers of a reader that was killed are removed later (``clear_leftovers``).
    """
    work_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(work_dir, 0o700)
    os.environ["TMPDIR"] = tempfile.tempdir = str(work_dir)


def clear_leftovers(work_dir: Path) -> None:
    """Remove the OCR work folders of a reader that was killed, by their owner. A reader started alone does it at
    its start; a spare on its first document, as it starts while another reader still works in the same folder."""
    for leftover in work_dir.glob("doc-*"):
        shutil.rmtree(leftover, ignore_errors=True)


def reader_settings(options: dict) -> ReaderSettings:
    """The reader process's own settings, from what the gateway hands it on its command line: never the database,
    never another reader process. A number the gateway didn't hand over keeps its default."""
    numbers = {name: int(options[name]) for name in ("max_pages", "chunk_max_tokens", "layout_batch_size", "table_batch_size")
               if name in options}
    return ReaderSettings(device=options["device"], ocr_languages=options["ocr_languages"],
                       ocr_jobs=int(options["ocr_jobs"]), work_dir=Path(options["work_dir"]), isolate_extraction=False,
                       **numbers)


def main() -> None:
    import resource

    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))  # a core dump would contain document text
    requests, answers = protocol_streams()
    try:
        from .extract import Extractor

        settings = reader_settings(json.loads(sys.argv[1]))
        own_workspace(settings.work_dir)
        spare = sys.argv[-1] == SPARE_FLAG
        if not spare:  # no other reader is alive: clear a killed reader's leftovers now
            clear_leftovers(settings.work_dir)
        extractor = Extractor(settings)
    except Exception as e:  # noqa: BLE001 - reported to the gateway, which fails its start-up
        answers.write(json.dumps({"ready": False, "error": type(e).__name__}).encode() + b"\n")  # never its message
        answers.flush()
        raise SystemExit(1) from None
    serve(extractor.extract, requests, answers, before_first=(lambda: clear_leftovers(settings.work_dir)) if spare else None)


if __name__ == "__main__":
    main()
