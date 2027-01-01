"""Document service for the HTTP API: an upload queue, one ingestion worker, listing and search.

Why a queue with a single worker: ingestion uses the GPU heavily and redirects the process-wide
TMPDIR (see ``workspace``), and the benchmark showed heavy jobs must be queued, not run side by
side. Uploads are accepted immediately and processed one at a time in a background thread; the
client polls the job. The queue takes uploaders in turns (``FairQueue``): someone who adds a data
room of sixty files doesn't make a colleague's one deed wait behind all sixty; it is read next.

Two ``Rag`` instances share one embedding model: one owned by the worker (with a PDF reader
process that runs Docling and the OCR, see ``isolation``), one for search and listing (no reader),
each with its own database connection. Search calls are
serialised with a lock (one connection); they take milliseconds.

Confidentiality: an uploaded file is written only to ``<work_dir>/uploads`` (0700) under a random
name and deleted as soon as its job ends, successfully or not. Files left behind by a crash or power
loss (uploads, and ``doc-*`` OCR work folders) are deleted when the service starts. File names are
kept in memory (jobs, for ``JOB_RETENTION_S`` after they finish) and in the database (documents);
they can be personal data.

Ownership: every upload, job and document is uploaded by one user (the Keycloak user id the
gateway passes as ``owner``) into one scope: their personal space, or a case (``case_id``; the
gateway has checked they may contribute to it, see its ``cases``). Listing, deletion and retrieval
take the ``Scope`` the caller may see (``suveryn_rag.store.Scope``) and only ever see that scope's
documents; a document elsewhere is answered exactly like a missing one. Job status is the
uploader's. De-duplication by content hash is per scope too, so uploading a file someone else
stored in their own space creates your own copy instead of handing you theirs.

Archives: a .zip upload (``accept_archive``) becomes one job per file inside it that sūveryn reads
(``formats.KINDS``), each read like an upload of its own; what can't be read (another kind of file, an
archive or an email inside the archive, an encrypted, too large, empty or damaged entry) is listed with a
reason. An email (.eml) is taken apart the same way: a job for the message itself (``formats.read_email``),
and one per attachment sūveryn reads. Unlike a .zip, it is taken apart here, in the gateway's process, at
once: Python's email package parses its headers and MIME structure and decodes each attachment read (base64
or quoted-printable) to a private upload of its own; what each says is read in the sandboxed reader.

- **Checked at once, unpacked one by one.** On upload every entry is read through once, writing
  nothing, to check it and count the bytes it really unpacks to (a zip bomb stops at the limit). The
  archive is then kept, private, and each entry is unpacked only when its turn comes, just before
  the reader reads it; the archive is deleted once its last document is read or cancelled. So a
  data room waiting to be read takes the archive's space on disk, never all its files unpacked.
- **One upload in the limits.** An archive counts as one upload against the queue limits (20 waiting
  per user, 200 in all), however many documents it holds (at most ``MAX_ARCHIVE_ENTRIES`` entries).
  The limits are about disk and fairness; unpacking late and taking turns already cover both.
- **Unpacked here, not in the reader:** only entries' bytes are copied out, never to a path the
  archive names, and each entry then goes to the sandboxed reader like any upload. Unpacking needs
  nothing beyond zlib.

Database connections are reopened once after a connection error (e.g. PostgreSQL restarted); if
that fails too, ``SearchUnavailable`` is raised, which the gateway reports as 503.
"""

import logging
import os
import re
import shutil
import threading
import time
import unicodedata
import uuid
import zipfile
from collections import Counter, deque
from dataclasses import asdict, dataclass, field
from pathlib import Path, PurePosixPath
from typing import BinaryIO, Literal
from zlib import error as zlib_error

from suveryn_harness import Citation
from suveryn_harness.language import document_language
from suveryn_harness.messages import Problem, message, unplanned

from .config import RagSettings
from suveryn_documents.formats import HEAD_BYTES, MAX_EMAIL_PARTS, ODF_NAMES, SUFFIX, email_parts, kind_of, looks_like, parse_email, unsupported
from suveryn_documents.reading import Cancelled, Progress, ReaderCrashed, Unreadable, Watch
from .store import Scope
from .naming import named_document
from suveryn_limits import limits

log = logging.getLogger("suveryn.rag")

MAX_UPLOAD_BYTES = limits.upload.file_bytes
# Uploads waiting or being read, per user and in all, so no one fills the disk with uploads (security
# review 2026-10-11). An upload over either is refused with 429. An archive is one upload, however many
# documents it holds: it waits as one file, unpacked one entry at a time. Nobody's documents wait behind
# someone else's many: the queue takes uploaders in turns (FairQueue).
MAX_QUEUED_PER_OWNER = limits.upload.waiting_per_person_uploads
MAX_QUEUED = limits.upload.waiting_uploads
# While the database is unreachable the worker waits and tries again, longest wait last; the
# document waits too, and is read once the database is back (at most MAX_DB_RETRIES times).
RECONNECT_DELAYS_S = (1, 2, 5, 10, 30)
MAX_DB_RETRIES = limits.upload.database_tries
# The states of an upload: coming in, waiting, being read; then a document (ready, or needs_review when its reading
# left a warning to check), failed, or cancelled by the person. The gateway describes them (its routes/documents.py).
JobStatus = Literal["receiving", "queued", "processing", "ready", "needs_review", "failed", "cancelled"]
WAITING = ("receiving", "queued", "processing")  # counted against the queue limits, an archive as one upload
JOB_RETENTION_S = limits.upload.finished_kept_seconds


# What an upload may be (formats.py); said when anything else is uploaded.
ACCEPTED = ("PDF, Word (.docx, .docm, .doc), Excel (.xlsx, .xlsm, .xls), PowerPoint (.pptx, .pptm, .ppt), OpenDocument (.odt, .ods, .odp), Markdown (.md), "
            "CSV, TSV, text (.txt), JSON, XML and HTML files, emails (.eml), photos and scans (JPEG, PNG, TIFF, WebP), "
            "or a .zip of them")
# An archive: at most this many entries listed, and this much unpacked in all (each entry is also held
# to MAX_UPLOAD_BYTES). Its documents count against the queue limits like separate uploads.
MAX_ARCHIVE_ENTRIES = limits.upload.archive_entries
MAX_ARCHIVE_UNPACKED = limits.upload.unpacked_bytes
LABELS = {"pdf": "PDF", "docx": "Word", "xlsx": "Excel", "pptx": "PowerPoint", **ODF_NAMES, "md": "Markdown", "csv": "CSV", "tsv": "TSV", "txt": "text",
          "json": "JSON", "xml": "XML", "html": "HTML", "eml": "email", "jpeg": "JPEG", "png": "PNG", "tiff": "TIFF",
          "webp": "WebP", "doc": "Word", "xls": "Excel", "ppt": "PowerPoint", "docm": "Word", "xlsm": "Excel", "pptm": "PowerPoint"}


class UploadRejected(Problem):
    """The upload is not a file type sūveryn reads, is empty, or is too large: a code of the registry of messages
    (``upload.*``; ``suveryn_harness.messages``) with its numbers, which the interface words in its reader's language;
    the detail is English, for developers. Its ``status`` is the HTTP status the registry gives the code."""

    def __init__(self, detail: str, code: str, **params):
        super().__init__(code, detail, **params)


@dataclass
class Archive:
    """What an uploaded .zip became: a job per document in it, and the entries left out, with a reason
    (unsupported, archive, encrypted, too_large, empty, invalid or damaged, for the interface to say in its
    language). Holds names only, never content."""

    filename: str
    jobs: list["Job"]
    skipped: list[dict]

    def public(self) -> dict:
        return {"archive": self.filename, "jobs": [j.public() for j in self.jobs], "skipped": self.skipped}


@dataclass
class _ArchiveFile:
    """An uploaded archive, kept private until the last of its documents has been unpacked or cancelled."""

    path: Path
    remaining: int
    lock: threading.Lock = field(default_factory=threading.Lock)

    def done_with_one(self) -> None:
        with self.lock:
            self.remaining -= 1
            if self.remaining <= 0:
                self.path.unlink(missing_ok=True)


@dataclass
class _Entry:
    """A document still inside its archive: unpacked when its turn comes (``DocumentService._unpack_entry``)."""

    archive: _ArchiveFile
    name: str        # the entry's name in the archive, as the archive spells it
    kind: str
    released: bool = False

    def release(self) -> None:
        """This document no longer needs the archive (unpacked, or cancelled). Once per entry."""
        if not self.released:
            self.released = True
            self.archive.done_with_one()


Source = Path | _Entry  # what a queued job reads: an upload on disk, or an entry still in its archive


class FairQueue:
    """The documents waiting to be read, taken in turns per uploader: the next document comes from the
    uploader who has had the fewest turns, and among those the one waiting longest; each uploader's own
    documents in the order they came. A colleague's one deed is read next, not after someone else's
    data room.

    Turns are counted, not just queued (VM check 2: one person's data room got two turns before a
    colleague's deed). Uploads arrive one by one, so an uploader's queue is often empty for a moment
    while their document is read; without the count, their next upload would rejoin as if new, ahead
    of a colleague who came a moment later. Someone who starts uploading is counted from the turn
    being given now (``_round``), so they are next, but never get a run of turns for the time they
    weren't there."""

    def __init__(self):
        self._by_owner: dict[str, deque] = {}
        self._turns: dict[str, int] = {}    # turns each uploader has had (kept while their queue is empty)
        self._since: dict[str, int] = {}    # when each waiting uploader joined the line, or last had a turn
        self._clock = 0
        self._round = 0                     # the turn count of the document last given out
        self._ready = threading.Condition()

    def put(self, item: tuple["Job", Source], first: bool = False) -> None:
        """Queue ``(job, source)``; ``first``: at the front of its uploader's documents (a retry)."""
        owner = item[0].owner
        with self._ready:
            if owner not in self._by_owner:
                self._by_owner[owner] = deque()
                self._turns[owner] = max(self._turns.get(owner, 0), self._round)
                self._since[owner] = self._tick()
            q = self._by_owner[owner]
            q.appendleft(item) if first else q.append(item)
            self._ready.notify()

    def get(self) -> tuple["Job", Source]:
        """The next document, waiting until there is one."""
        with self._ready:
            while not self._by_owner:
                self._ready.wait()
            owner = min(self._by_owner, key=lambda o: (self._turns[o], self._since[o]))
            q = self._by_owner[owner]
            item = q.popleft()
            self._round = self._turns[owner]
            self._turns[owner] += 1
            if q:
                self._since[owner] = self._tick()  # to the back of those with as many turns
            else:
                del self._by_owner[owner], self._since[owner]
            return item

    def _tick(self) -> int:
        self._clock += 1
        return self._clock

    def __len__(self) -> int:
        with self._ready:
            return sum(len(q) for q in self._by_owner.values())


STAGES = ("read", "ocr", "layout", "chunk", "embed", "store")


def reading_line(job: "Job", timings: dict[str, float], started: float) -> str:
    """Where a document's reading time went (suveryn-tracker#58), for the log: the job, its kind (the
    file type only), its pages, and the seconds per stage, waiting included. Never a file name or text."""
    kind = PurePosixPath(job.filename).suffix.lower().lstrip(".")[:8] or "?"
    stages = " ".join(f"{s}={timings[s]:.2f}" for s in STAGES if s in timings)
    cpu = "".join(f" {flag}" for flag in ("layout_on_cpu", "embed_on_cpu") if timings.get(flag))
    return (f"document read: job {job.id} {kind if kind.isalnum() else '?'} pages={job.pages} ocr_pages={job.ocr_pages} "
            f"{stages}{cpu} waited={started - job.created_at:.2f} total={time.time() - started:.2f}")


def clean_name(name: str) -> str:
    """A file name as stored and shown: its last part, in one Unicode form (NFC). A Mac writes "è" as
    "e" plus an accent (NFD); stored as it came, it wouldn't match the same name typed elsewhere."""
    return unicodedata.normalize("NFC", PurePosixPath(name.replace("\\", "/")).name)[:limits.upload.file_name_chars]


def is_archive(filename: str | None) -> bool:
    return Path(filename or "").suffix.lower() == ".zip"


def is_email(filename: str | None) -> bool:
    return Path(filename or "").suffix.lower() == ".eml"


def holds_documents(filename: str | None) -> bool:
    """A .zip or an .eml: taken apart into documents (``accept_archive``), not read as one."""
    return is_archive(filename) or is_email(filename)


def junk(name: PurePosixPath) -> bool:
    """Entries an archiver adds that nobody chose: macOS's __MACOSX folder and dot files, Windows's Thumbs.db."""
    return any(part == "__MACOSX" or part.startswith(".") for part in name.parts) or name.name.lower() in ("thumbs.db", "desktop.ini")


class DocumentNotFound(LookupError):
    """A requested document doesn't exist or belongs to another user (deliberately the same answer)."""


class SearchUnavailable(RuntimeError):
    """Documents can't be read or searched right now. ``code`` says which part is down, a code of the registry of
    messages (``suveryn_harness.messages``): the database, or document handling itself."""

    def __init__(self, detail: str, code: str = "document.unavailable"):
        super().__init__(detail)
        self.code = code


@dataclass
class Job:
    """One uploaded document on its way into the store. Holds no document text.

    ``owner`` is the uploader (Keycloak user id); it is not part of ``public()``. ``case_id`` is the
    case it goes into, or None for the uploader's personal space.
    """

    id: str
    filename: str
    owner: str
    case_id: uuid.UUID | None = None
    status: JobStatus = "queued"
    document_id: str | None = None
    error: str | None = None
    pages: int | None = None
    ocr_pages: int | None = None
    warnings: list[dict] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)
    db_retries: int = 0     # how often the database was unreachable while reading it
    noticed: dict | None = None  # the file carries sūveryn's export mark (marks.py): not a source until confirmed
    progress: Progress | None = None  # how far reading has got (reading.Progress), while processing
    error_code: str | None = None     # why it failed, a code of the registry: the API says it as ``failure`` (public)
    error_detail: dict = field(default_factory=dict)  # the numbers that message needs (pages, max, minutes)
    error_ref: str | None = None      # it failed in a way nobody planned for: the reference its log line has
    cancel_requested: bool = False    # the person cancelled it while it was read; the worker stops it
    already_present: bool = False     # the same file was stored in this scope before: the stored copy, not read again
    archive: str | None = None        # the .zip it came from, by name, for the interface
    upload: str | None = None         # the upload it belongs to, for the queue limits (an archive's id)

    finished_at: float | None = None

    def public(self) -> dict:
        """The job as JSON for the API (no document text; the file name may be personal data)."""
        out = asdict(self)
        out.pop("owner")
        out.pop("db_retries")
        out.pop("cancel_requested")
        out.pop("upload")
        out["case_id"] = str(self.case_id) if self.case_id else None
        # why it failed, as a code of the registry with its numbers: the interface words it (docs/design/messages.md)
        # A reason the reader knows is refused (nothing was read: another file, or try again); a crash is internal,
        # with the reference the log has, as any unplanned failure is.
        code, detail, ref = out.pop("error_code"), out.pop("error_detail"), out.pop("error_ref")
        out["failure"] = message("system.internal", ref=ref) if ref else message(code, **detail) if code else None
        return out


def _too_large() -> dict:
    """A file larger than an upload may be, with the limit."""
    return message("upload.too_large", max_mb=MAX_UPLOAD_BYTES // (1024 * 1024))


def _crashed(e: Exception) -> str:
    """A reference for a reading that failed in a way nobody planned for, logged with the exception's type and where
    it was raised, never its message, which may name the file or quote it (the decision of 12 November, rule 5)."""
    crashed = isinstance(e, ReaderCrashed)  # it failed in the reader: its type and place, as the reader sent them
    ref, where = unplanned(e, "document", error=e.kind if crashed else None, where=e.where if crashed else None)
    if crashed:
        log.error("document failed: internal %s: %s at %s (in the reader)", ref, e.kind, e.where)
    else:
        log.error("document failed: internal %s: %s at %s", ref, type(e).__name__, where)
    return ref


def job_status(document_status: str) -> str:
    """Job status for a stored document: "ready", or "needs_review" when text may be missing."""
    return "needs_review" if document_status == "needs_review" else "ready"


class DocumentService:
    """Owns the ingestion worker and the search connection. ``start()`` loads the models in the background."""

    def __init__(self, settings: RagSettings):
        self.settings = settings
        self._state = "starting"  # starting | ready | failed
        self.error: str | None = None
        self._worker: threading.Thread | None = None
        self._queue = FairQueue()
        self._jobs: dict[str, Job] = {}
        self._jobs_lock = threading.Lock()
        self._search_lock = threading.Lock()
        self._search = None
        self._ingest = None
        # Uploads wait in the gateway's private folder. With an inbox (sandboxed reader, see
        # ReaderSettings.extract_inbox) only the document being read is put there, group-readable: the
        # reader never sees the other users' waiting documents.
        self._inbox = settings.extract_inbox
        self._uploads = settings.work_dir / "uploads"

    @property
    def state(self) -> str:
        """starting | ready | failed. A worker thread that stopped is never "ready" (/health must say so)."""
        if self._state == "ready" and self._worker is not None and not self._worker.is_alive():
            return "failed"
        return self._state

    @state.setter
    def state(self, value: str) -> None:
        self._state = value

    def start(self) -> None:
        """Delete leftovers of an earlier crash, then load the models and run the worker in a background thread."""
        self._remove_leftovers()
        self._worker = threading.Thread(target=self._run, name="suveryn-ingest", daemon=True)
        self._worker.start()

    def _run(self) -> None:
        try:
            from .embed import Embedder
            from .pipeline import Rag

            embedder = Embedder(self.settings.embedding_model, self.settings.device, self.settings.embed_batch_size)
            self._ingest = Rag(self.settings, embedder=embedder)
            self._search = Rag(self.settings, load_extractor=False, embedder=embedder)
            self.state = "ready"
        except Exception as e:  # noqa: BLE001 - reported through state, not raised in a thread
            # The message can name hosts and users (a database URL): in the server log only, the kind for others.
            log.error("document handling failed to start: %s: %s", type(e).__name__, str(e)[:limits.reader.error_chars])
            self.state, self.error = "failed", type(e).__name__
            return
        self._work()

    def _work(self) -> None:
        """Read queued documents one at a time, for as long as the process runs. Nothing escapes this
        loop: a document that fails is marked failed, and an unreachable database is waited for
        (suveryn-core review 2026-10-13: a failed reconnect used to end the worker silently)."""
        while True:
            job, source = self._queue.get()
            if job.status == "cancelled":  # cancelled while it waited: never read
                self._discard(self._path_for(job, source), source)
                continue
            try:
                self._process(job, source)
            except Exception as e:  # noqa: BLE001 - last resort: the worker must outlive any one document
                job.status, job.error, job.finished_at = "failed", type(e).__name__, time.time()
                job.error_ref = _crashed(e)
                self._discard(self._path_for(job, source), source)

    def _path_for(self, job: Job, source: Source) -> Path:
        """Where the job's file is (or will be, for an entry still in its archive)."""
        return source if isinstance(source, Path) else self._uploads / f"{job.id}{SUFFIX[source.kind]}"

    def _process(self, job: Job, source: Source) -> None:
        job.status, started = "processing", time.time()
        watch = Watch(report=lambda p: setattr(job, "progress", p), cancelled=lambda: job.cancel_requested)
        path = self._path_for(job, source)
        try:
            if isinstance(source, _Entry):
                try:
                    self._unpack_entry(source, path)
                finally:
                    source.release()
            staged = self._stage(job, path)
            r = self._ingest.ingest(staged, filename=job.filename, owner=job.owner, case_id=job.case_id,  # the file on disk has a random name
                                    watch=watch)
            # The document's status is "ok" or "needs_review"; the job's is "ready" or "needs_review".
            job.document_id, job.status = str(r.document_id), job_status(r.status)
            job.pages, job.ocr_pages, job.warnings = r.pages, r.ocr_pages, r.warnings
            job.already_present = bool(getattr(r, "already_present", False))
            if job.already_present:  # not read: said apart, so the log doesn't read as a second reading (round 4, finding 2)
                log.info("document already stored: job %s, the stored copy", job.id)
            else:
                log.info("%s", reading_line(job, getattr(r, "timings", None) or {}, started))
            job.noticed = r.noticed
        except Cancelled:
            job.status = "cancelled"
        except Exception as e:  # noqa: BLE001 - a failed document must not stop the worker
            if _is_connection_error(e) and job.db_retries < MAX_DB_RETRIES:
                # Not the document's fault: wait for the database, then read it again.
                job.db_retries += 1
                self._unstage(path)  # the next try stages it again (O_EXCL): Pod check of cbccd38
                self._wait_for_database()
                job.status = "queued"
                self._queue.put((job, path), first=True)  # unpacked now: read from the file
                return
            # A reason sūveryn knows is its own sentence; anything else only the exception's type: its message may
            # quote the document or name the file, and the job's `error` reaches the API (the code review of 25 November).
            job.status, job.error = "failed", str(e)[:limits.reader.error_chars] if isinstance(e, Unreadable) else e.kind if isinstance(e, ReaderCrashed) else type(e).__name__
            if isinstance(e, Unreadable):
                job.error_code, job.error_detail = e.code, e.detail
            else:  # nobody planned for it: a reference for the person, and the log line under it
                job.error_ref = _crashed(e)
        job.progress = None
        job.finished_at = time.time()
        self._discard(path, source)

    def _discard(self, path: Path, source: Source | None = None) -> None:
        path.unlink(missing_ok=True)
        self._unstage(path)
        if isinstance(source, _Entry):
            source.release()

    def _unpack_entry(self, entry: _Entry, path: Path) -> None:
        """Copy one checked entry out of its archive to ``path``, its bytes counted again as they come.
        Raises ``Unreadable`` if it has changed since it was checked (it can't have, but nothing is assumed)."""
        try:
            with zipfile.ZipFile(entry.archive.path) as z, z.open(entry.name) as src, \
                    open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as out:
                size = 0
                while block := src.read(1 << 20):
                    size += len(block)
                    if size > MAX_UPLOAD_BYTES:
                        raise Unreadable("the file in the archive is too large", "document.too_large")
                    out.write(block)
        except (OSError, KeyError, zipfile.BadZipFile, EOFError, NotImplementedError, RuntimeError, zlib_error):
            path.unlink(missing_ok=True)
            raise Unreadable("the file couldn't be unpacked from its archive", "document.damaged") from None

    def _unstage(self, path: Path) -> None:
        """Remove the reader's copy in the inbox, if any; the private upload stays."""
        if self._inbox is not None:
            (self._inbox / path.name).unlink(missing_ok=True)

    def _wait_for_database(self) -> None:
        """Reconnect until the database answers. Meanwhile document handling reports "failed" (and
        /health with it), and is "ready" again as soon as it is back. Waiting documents stay queued."""
        attempt = 0
        while True:
            try:
                self._ingest.store.reconnect()
            except Exception as e:  # noqa: BLE001 - any failure to reconnect means: wait and try again
                if self._state == "ready":
                    log.error("document database unreachable (%s); waiting for it", type(e).__name__)
                self._state, self.error = "failed", "the document database can't be reached"
                time.sleep(RECONNECT_DELAYS_S[min(attempt, len(RECONNECT_DELAYS_S) - 1)])
                attempt += 1
                continue
            if self._state == "failed":
                log.info("document database reachable again")
            self._state, self.error = "ready", None
            return

    def _stage(self, job: Job, path: Path) -> Path:
        """The file the reader reads: the private upload, or a group-readable copy in the inbox."""
        if self._inbox is None:
            return path
        self._check_inbox()
        staged = self._inbox / path.name
        with open(os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o640), "wb") as out, open(path, "rb") as src:
            # Set, not left to the umask: under umask 077 the reader's group couldn't read it, and every
            # upload failed as "damaged" (Pod check of 5e9a539, the test runner started from a shell).
            os.fchmod(out.fileno(), 0o640)
            shutil.copyfileobj(src, out)
        return staged

    def _remove_uploads(self) -> None:
        """Delete every waiting upload, and the provisioned inbox's files (not the inbox itself)."""
        shutil.rmtree(self._uploads, ignore_errors=True)
        if self._inbox is not None:
            suffixes = set(SUFFIX.values())
            for leftover in self._inbox.iterdir():  # uploads only, by their names (a job's id): other files aren't ours
                if leftover.suffix in suffixes and re.fullmatch(r"[0-9a-f]{32}", leftover.stem):
                    leftover.unlink(missing_ok=True)

    def _prepare_uploads(self) -> None:
        self._uploads.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self._uploads, 0o700)
        if self._inbox is not None:
            self._check_inbox()

    def _check_inbox(self) -> None:
        if not self._inbox.is_dir():  # provisioned, not created here: its group must be the reader's
            raise UploadRejected("the upload inbox doesn't exist; provision it (owner the gateway, group the reader, 2750)", "upload.inbox_unavailable")
        if self._inbox.stat().st_mode & 0o007:
            raise UploadRejected("the upload inbox is readable by other users; fix its permissions (2750)", "upload.inbox_unavailable")

    def _remove_leftovers(self) -> None:
        """Uploads and OCR work folders left by a process that didn't shut down cleanly."""
        self._remove_uploads()
        for leftover in self.settings.work_dir.glob("doc-*"):
            shutil.rmtree(leftover, ignore_errors=True)

    # ------------------------------------------------------------------ uploads and jobs
    def accept_upload(self, src: BinaryIO, filename: str, owner: str, case_id: uuid.UUID | None = None) -> Job:
        """Store an uploaded file privately and queue it, uploaded by ``owner`` into the case ``case_id``
        (or their personal space). A kind of file sūveryn reads (``formats.KINDS``), by its extension, and its
        first bytes must fit (``formats.looks_like``); the reader checks the rest. Raises ``UploadRejected``."""
        if holds_documents(filename):
            raise ValueError("a .zip or .eml is taken apart into documents: accept_archive")
        kind = kind_of(filename or "document.pdf")
        if kind is None:
            code = unsupported(filename or "")
            raise UploadRejected("HEIC photos aren't read: send the photo as JPEG" if code == "upload.heic_unsupported"
                                 else f"only {ACCEPTED} can be added", code)
        self._prepare_uploads()
        job = Job(id=uuid.uuid4().hex, filename=clean_name(filename or "document.pdf"), owner=owner,
                  case_id=case_id, status="receiving")
        # Check and reserve in one step, before the file is copied: simultaneous uploads can't all pass
        # the same check (suveryn-core review 2026-10-13). The reservation counts as waiting.
        with self._jobs_lock:
            self._check_room(owner)
            self._jobs[job.id] = job
        path = self._uploads / f"{job.id}{SUFFIX[kind]}"  # the reader goes by the extension
        size = 0
        try:
            with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as out:
                head = src.read(HEAD_BYTES)
                if not head:
                    raise UploadRejected("the file is empty", "upload.empty")
                if not looks_like(kind, head):
                    raise UploadRejected(f"the file is not a valid {LABELS[kind]} file", "upload.content_mismatch")
                out.write(head)
                size = len(head)
                while block := src.read(1 << 20):
                    size += len(block)
                    if size > MAX_UPLOAD_BYTES:
                        raise UploadRejected(f"the file is larger than {MAX_UPLOAD_BYTES // (1024 * 1024)} MB", "upload.too_large", max_mb=MAX_UPLOAD_BYTES // (1024 * 1024))
                    out.write(block)
        except BaseException:
            path.unlink(missing_ok=True)
            with self._jobs_lock:
                self._jobs.pop(job.id, None)  # release the reservation
            raise
        with self._jobs_lock:
            if job.status == "cancelled":  # cancelled while it was still arriving
                path.unlink(missing_ok=True)
                return job
            job.status = "queued"
        self._queue.put((job, path))
        return job

    def _check_room(self, owner: str) -> None:
        """Refuse a new upload when 20 of the owner's (or 200 in all) wait; an archive counts as one.
        Call with ``_jobs_lock`` held, and reserve before letting go of it."""
        self._prune()
        waiting = {(j.owner, j.upload or j.id) for j in self._jobs.values() if j.status in WAITING}
        if len(waiting) >= MAX_QUEUED or sum(o == owner for o, _ in waiting) >= MAX_QUEUED_PER_OWNER:
            raise UploadRejected("too many documents are waiting to be read; try again when some are done", "upload.too_many")

    def accept_archive(self, src: BinaryIO, filename: str, owner: str, case_id: uuid.UUID | None = None) -> Archive:
        """A .zip upload: each file inside that sūveryn reads becomes a job of its own, named
        after the file (its folders in the archive left out), queued in turn; the rest is listed in
        ``skipped``, each with why as a message of the registry (``failure``). Every entry is checked now; each is unpacked only when it is read (see
        the module's notes). An .eml upload the same way (``_accept_email``). Raises ``UploadRejected`` when the
        archive itself can't be used, is empty, or no upload may wait now; then nothing is added."""
        if is_email(filename):
            return self._accept_email(src, filename, owner, case_id)
        name = clean_name(filename or "archive.zip")
        self._prepare_uploads()
        upload = uuid.uuid4().hex
        path = self._uploads / f"{upload}.zip"
        keep = False
        try:
            self._receive(src, path, lambda head: head[:4] in (b"PK\x03\x04", b"PK\x05\x06"),
                          UploadRejected("the file is not a valid ZIP archive", "upload.not_a_zip"))
            try:
                with zipfile.ZipFile(path) as z:
                    entries = z.infolist()
                    if len(entries) > MAX_ARCHIVE_ENTRIES:
                        raise UploadRejected(f"the archive holds more than {MAX_ARCHIVE_ENTRIES} files", "upload.archive_files_too_many", max=MAX_ARCHIVE_ENTRIES)
                    # What the archive says it unpacks to, before anything is read: a zip bomb declares its size,
                    # and is refused here rather than accepted and its entry skipped later (VM regression
                    # e0f2e26, finding 15). An archive that lies is still stopped by the reading below.
                    if sum(e.file_size for e in entries) > MAX_ARCHIVE_UNPACKED:
                        raise UploadRejected(f"the archive unpacks to more than {MAX_ARCHIVE_UNPACKED // (1024 * 1024)} MB", "upload.archive_too_large", max_mb=MAX_ARCHIVE_UNPACKED // (1024 * 1024))
                    wanted, skipped = self._sort_entries(entries)
                    if not wanted and not skipped:
                        raise UploadRejected("the archive is empty", "upload.archive_empty")
                    good, unpacked = [], 0
                    for entry, kind in wanted:
                        failure, size = self._check_entry(z, entry, kind, MAX_ARCHIVE_UNPACKED - unpacked)
                        unpacked += size
                        if failure:
                            skipped.append({"name": clean_name(entry.filename), "failure": failure})
                        else:
                            good.append((entry, kind))
            except zipfile.BadZipFile:
                raise UploadRejected("the file is not a valid ZIP archive", "upload.not_a_zip") from None
            skipped.sort(key=lambda e: e["name"].lower())
            if not good:  # nothing to read: say why for each file, and keep nothing
                return Archive(filename=name, jobs=[], skipped=skipped)
            kept = _ArchiveFile(path=path, remaining=len(good))
            jobs = [(Job(id=uuid.uuid4().hex, filename=clean_name(e.filename), owner=owner, case_id=case_id,
                         status="queued", archive=name, upload=upload), _Entry(kept, e.filename, kind)) for e, kind in good]
            with self._jobs_lock:
                self._check_room(owner)
                for job, _ in jobs:
                    self._jobs[job.id] = job
            keep = True
        finally:
            if not keep:
                path.unlink(missing_ok=True)
        for item in jobs:
            self._queue.put(item)
        return Archive(filename=name, jobs=[j for j, _ in jobs], skipped=skipped)

    @staticmethod
    def _receive(src: BinaryIO, path: Path, fits, mismatch: UploadRejected) -> None:
        """Copy an upload privately to ``path``; refuse it when it is empty, its first bytes don't ``fit``
        (``mismatch``), or it is larger than an upload may be."""
        with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as out:
            head = src.read(8)
            if not head:
                raise UploadRejected("the file is empty", "upload.empty")
            if not fits(head):
                raise mismatch
            out.write(head)
            size = len(head)
            while block := src.read(1 << 20):
                size += len(block)
                if size > MAX_UPLOAD_BYTES:
                    raise UploadRejected(f"the file is larger than {MAX_UPLOAD_BYTES // (1024 * 1024)} MB", "upload.too_large", max_mb=MAX_UPLOAD_BYTES // (1024 * 1024))
                out.write(block)

    def _accept_email(self, src: BinaryIO, filename: str, owner: str, case_id: uuid.UUID | None) -> Archive:
        """An .eml upload: a job for the message itself, read as an email (sender, recipients, date, subject,
        text), and one per attachment sūveryn reads, named after it; the other attachments listed in ``skipped``
        with why. The email is taken apart once, now: each attachment read is written to a private upload of its
        own, as a single upload is, so the email isn't parsed again for each."""
        name = clean_name(filename or "message.eml")
        self._prepare_uploads()
        with self._jobs_lock:
            self._check_room(owner)  # before parsing: a full queue isn't kept busy taking emails apart
        upload = uuid.uuid4().hex
        path = self._uploads / f"{upload}.eml"
        written: list[Path] = [path]
        keep = False
        jobs: list[tuple[Job, Path]] = []
        try:
            self._receive(src, path, lambda head: looks_like("eml", head),
                          UploadRejected(f"the file is not a valid {LABELS['eml']} file", "upload.content_mismatch"))
            try:
                parts = email_parts(parse_email(path.read_bytes()))
                attachments, pictures = parts.attachments, {id(p) for p in parts.pictures}
            except Unreadable as e:  # too many parts, nested past any mail program, or not an email at all
                if e.code == "document.too_large":
                    raise UploadRejected(str(e), "upload.archive_files_too_many", max=MAX_EMAIL_PARTS) from None
                raise UploadRejected("the file is not a valid email", "upload.content_mismatch") from None
            if len(attachments) > MAX_ARCHIVE_ENTRIES:
                raise UploadRejected(f"the email has more than {MAX_ARCHIVE_ENTRIES} attachments", "upload.archive_files_too_many", max=MAX_ARCHIVE_ENTRIES)
            wanted: list[tuple[str, Path]] = [(name, path)]
            skipped: list[dict] = []
            for attachment, part in attachments:
                attachment = clean_name(attachment)
                kind = kind_of(attachment)
                data = b""
                if part.get_content_type() == "message/rfc822" or holds_documents(attachment):
                    failure = message("upload.archive_inside_unsupported")
                elif id(part) in pictures:  # a logo the message shows: part of the message, not a photo to read
                    failure = message("upload.picture_not_attached")
                elif kind is None:
                    failure = message(unsupported(attachment))
                else:
                    data = part.get_payload(decode=True) or b""
                    failure = (message("upload.empty") if not data else _too_large() if len(data) > MAX_UPLOAD_BYTES
                               else message("upload.content_mismatch") if not looks_like(kind, data[:HEAD_BYTES]) else None)
                if failure:
                    skipped.append({"name": attachment, "failure": failure})
                    continue
                file = self._uploads / f"{uuid.uuid4().hex}{SUFFIX[kind]}"  # the reader goes by the extension
                written.append(file)
                with open(os.open(file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as out:
                    out.write(data)
                wanted.append((attachment, file))
            skipped.sort(key=lambda e: e["name"].lower())
            jobs = [(Job(id=uuid.uuid4().hex, filename=file, owner=owner, case_id=case_id, status="queued", archive=name,
                         upload=upload), source) for file, source in wanted]
            with self._jobs_lock:
                self._check_room(owner)
                for job, _ in jobs:
                    self._jobs[job.id] = job
            keep = True
        finally:
            if not keep:
                for file in written:
                    file.unlink(missing_ok=True)
        for item in jobs:
            self._queue.put(item)
        return Archive(filename=name, jobs=[j for j, _ in jobs], skipped=skipped)

    @staticmethod
    def _sort_entries(entries: list[zipfile.ZipInfo]) -> tuple[list[tuple[zipfile.ZipInfo, str]], list[dict]]:
        """The entries to read, with their kind, and those left out with why (a message of the registry); folders
        and junk are ignored. An entry larger than an upload by what the archive says is left out unread."""
        wanted, skipped = [], []
        for e in entries:
            name = PurePosixPath(e.filename.replace("\\", "/"))
            if e.is_dir() or not name.name or junk(name):
                continue
            kind = kind_of(name.name)
            failure = (message("upload.archive_inside_unsupported") if holds_documents(name.name) else message(unsupported(name.name)) if kind is None
                       else message("document.password_protected") if e.flag_bits & 0x1
                       else _too_large() if e.file_size > MAX_UPLOAD_BYTES else message("upload.empty") if e.file_size == 0 else None)
            if failure:
                skipped.append({"name": clean_name(e.filename), "failure": failure})
            else:
                wanted.append((e, kind))
        return wanted, skipped

    @staticmethod
    def _check_entry(z: zipfile.ZipFile, entry: zipfile.ZipInfo, kind: str, room: int) -> tuple[dict | None, int]:
        """Read one entry through, writing nothing: whether its first bytes fit its kind, its checksum holds,
        and how many bytes it really unpacks to (not what the archive says). Returns (why it can't be used, a
        message of the registry, or None; bytes read). Raises ``UploadRejected`` when the archive's total would
        pass ``room``: then nothing of it is added."""
        size = 0
        try:
            with z.open(entry) as src:
                head = src.read(HEAD_BYTES)
                if not head:
                    return message("upload.empty"), 0
                if not looks_like(kind, head):
                    return message("upload.content_mismatch"), 0
                size = len(head)
                while block := src.read(1 << 20):
                    size += len(block)
                    if size > room:
                        raise UploadRejected(f"the archive unpacks to more than {MAX_ARCHIVE_UNPACKED // (1024 * 1024)} MB",
                                             "upload.archive_too_large", max_mb=MAX_ARCHIVE_UNPACKED // (1024 * 1024))
                    if size > MAX_UPLOAD_BYTES:
                        return _too_large(), size
        except (zipfile.BadZipFile, EOFError, NotImplementedError, RuntimeError, zlib_error):
            return message("document.damaged"), size  # a bad CRC, a truncated entry, a compression method zipfile doesn't know
        return None, size

    def _prune(self) -> None:
        """Forget jobs that finished more than ``JOB_RETENTION_S`` ago. Call with ``_jobs_lock`` held."""
        cutoff = time.time() - JOB_RETENTION_S
        for job_id in [j.id for j in self._jobs.values() if j.finished_at and j.finished_at < cutoff]:
            del self._jobs[job_id]

    def job(self, job_id: str, owner: str) -> Job | None:
        """The owner's job by id, or None if unknown, someone else's, or already forgotten."""
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            return job if job is not None and job.owner == owner else None

    def cancel(self, job_id: str, owner: str) -> bool | None:
        """Cancel the owner's upload: one still arriving or waiting is never read; one being read is
        stopped (the reader with it) before it is stored, but one already being stored finishes and is
        a document like any other. True if cancelled or asked to stop, False if it has finished (it is a
        document now: delete that instead), None if unknown or someone else's."""
        with self._jobs_lock:
            job = self._jobs.get(job_id)
            if job is None or job.owner != owner:
                return None
            if job.status == "cancelled":
                return True
            if job.status in ("receiving", "queued"):
                job.status, job.finished_at = "cancelled", time.time()
                return True
            if job.status == "processing":
                job.cancel_requested = True
                return True
            return False

    def job_counts(self) -> tuple[int, int]:
        """Everyone's documents being read now, and waiting to be (Administration › Status): counts only."""
        with self._jobs_lock:
            jobs = list(self._jobs.values())
        return (sum(j.status == "processing" for j in jobs), sum(j.status in ("receiving", "queued") for j in jobs))

    def pending_jobs(self, owner: str, scope: Scope | None = None) -> list[Job]:
        """The owner's jobs not yet in the store: queued, processing, or failed (not one still being
        received). With a ``scope``, only those going into it (the personal space or one case)."""
        with self._jobs_lock:
            self._prune()
            return [j for j in self._jobs.values()
                    if j.owner == owner and j.status in ("queued", "processing", "failed")
                    and (scope is None or j.case_id == scope.case_id)]

    # ------------------------------------------------------------------ stored documents and search
    def _require_ready(self):
        if self.state != "ready":
            raise RuntimeError(f"document service is {self.state}")
        return self._search

    def _with_search(self, call):
        """Run ``call(rag)`` under the search lock; reconnect once after a connection error."""
        rag = self._require_ready()
        with self._search_lock:
            try:
                return call(rag)
            except Exception as e:
                if not _is_connection_error(e):
                    raise
                try:
                    rag.store.reconnect()
                    return call(rag)
                except Exception as again:
                    if _is_connection_error(again):
                        raise SearchUnavailable("the document database can't be reached", "system.database_unavailable") from again
                    raise

    def documents(self, scope: Scope) -> list[dict]:
        """The scope's stored documents (no text): id, file name, pages, status, warnings, chunks,
        created, origin, who uploaded it."""
        return self._with_search(lambda rag: rag.store.list_documents(scope))

    def documents_many(self, owner: str, case_ids: list[uuid.UUID]) -> list[dict]:
        """The owner's personal documents and those of the cases given, with ``case_id`` (no text)."""
        return self._with_search(lambda rag: rag.store.list_documents_many(owner, case_ids))

    def document_language(self, document_ids: list[str]) -> str | None:
        """The language most of these documents are written in, each by the harness's reader
        (``language.document_language``: its content, the file name only when that says little; a mixed document
        says none); None when none says or two languages tie (suveryn-tracker#131: what a playbook's document is
        written in, when nobody chose; #371: one reader of a text's language)."""
        ids = [uuid.UUID(d) for d in document_ids]
        if not ids:
            return None
        samples = self._with_search(lambda rag: rag.store.document_samples(ids))
        found = Counter(lang for name, passages in samples.values() if (lang := document_language(passages, name)))
        ranked = found.most_common(2)
        if not ranked or (len(ranked) == 2 and ranked[0][1] == ranked[1][1]):
            return None
        return ranked[0][0]

    def store_text(self, filename: str, text: str, scope: Scope, origin: str, provenance: dict | None = None,
                   content: dict | None = None, by: str | None = None) -> str:
        """Store text sūveryn produced (a playbook's result, a saved answer) as a document in the scope, with
        its origin, provenance and content (what rebuilds its file); its id. ``by`` is who stored it, when a
        person did. Never a source for answers (``Rag.store_text``)."""
        return str(self._with_search(lambda rag: rag.store_text(filename, text, by or scope.owner, scope.case_id, origin,
                                                                 provenance, content)))

    def saved_answer(self, scope: Scope, message: str) -> tuple[str, str] | None:
        """(id, file name) of the answer ``message`` already saved in the scope, or None."""
        found = self._with_search(lambda rag: rag.store.saved_answer(scope, message))
        return (str(found[0]), found[1]) if found else None

    def content(self, document_id: str, scope: Scope) -> tuple[str, str, dict] | None:
        """(file name, origin, content) of a document sūveryn made, in the scope, or None."""
        return self._with_search(lambda rag: rag.store.content(uuid.UUID(document_id), scope))

    def original(self, document_id: str, scope: Scope):
        """(file name, ``Original``) of a document in the scope whose file is kept, or None (board G11)."""
        return self._with_search(lambda rag: rag.store.original(uuid.UUID(document_id), scope))

    def withdraw(self, document_id: str, scope: Scope, by: str, reason: str = "") -> bool:
        """Mark a playbook's result withdrawn after its run was cancelled (the document stays); whether it was there."""
        return self._with_search(lambda rag: rag.store.withdraw(uuid.UUID(document_id), scope, by, reason))

    def confirm_source(self, document_id: str, scope: Scope, by: str) -> dict | None:
        """Use a noticed upload as a source anyway (docs/design/chat-ui.md §6); the mark, or None."""
        return self._with_search(lambda rag: rag.store.confirm_source(uuid.UUID(document_id), scope, by))

    def delete(self, document_id: str, scope: Scope) -> bool:
        """Delete a document in the scope and its passages; False if it doesn't exist or is elsewhere."""
        return self._with_search(lambda rag: rag.store.delete_document(uuid.UUID(document_id), scope))

    def delete_all(self, scope: Scope) -> int:
        """Delete every document in the scope (a case being deleted); how many."""
        return self._with_search(lambda rag: rag.store.delete_scope(scope))

    def existing(self, document_ids: list[str], scope: Scope) -> set[str]:
        """Which of these ids are documents in ``scope`` that still exist."""
        ids = [uuid.UUID(d) for d in document_ids]
        return {str(i) for i in self._with_search(lambda rag: rag.store.in_scope(ids, scope))} if ids else set()

    def in_scope(self, document_ids: list[str], scope: Scope, sources_only: bool = False) -> bool:
        """True if every one of these documents exists in ``scope`` (and, with ``sources_only``, was
        uploaded: sūveryn's own output is never a source for an answer)."""
        ids = [uuid.UUID(d) for d in document_ids]
        return self._with_search(lambda rag: rag.store.in_scope(ids, scope, sources_only)) == set(ids)

    def retrieve(self, question: str | list[str], document_ids: list[str], k: int,
                 scope: Scope, max_chars: int | None = None) -> tuple[list[tuple[Citation, str]], bool, str | None]:
        """Passages to answer from, as (citation, file name), whether they are the complete documents, and the
        file name of the one document read when the question named it (else None).

        Only uploaded documents in ``scope``: if any id is elsewhere (or doesn't exist, or is
        sūveryn's own output), ``DocumentNotFound`` is raised before anything is read, so another
        scope's text never reaches the prompt. Small documents are given whole; larger ones give
        the ``k`` best search hits (``Rag.passages``). A question that names one document among them
        ("de Franstalige volmacht") reads only that one (``naming``; decision, 1 November 2026).
        """
        ids = [uuid.UUID(d) for d in document_ids]

        def scoped_passages(rag):
            if rag.store.in_scope(ids, scope, sources_only=True) != set(ids):
                raise DocumentNotFound("unknown document")
            narrowed = None
            if len(ids) > 1 and isinstance(question, str):  # a read's searches name facts, never a document
                samples = rag.store.document_samples(ids)
                if (named := named_document(question, samples)) is not None:
                    narrowed = samples[named][0]
                    return (*rag.passages(question, [uuid.UUID(named)], k, max_chars), narrowed)
            return (*rag.passages(question, ids, k, max_chars), narrowed)

        hits, complete, narrowed = self._with_search(scoped_passages)
        return [(h.citation, h.filename) for h in hits], complete, narrowed

    def similarity(self, claims: list[str], sentences: list[str]) -> list[list[float]]:
        """Per claim, its cosine similarity to each sentence, by the embedding model the search uses
        (marking by meaning, suveryn-tracker#25). Shares the model, and its lock, with document intake."""
        if self.state != "ready" or self._search is None:
            raise SearchUnavailable("the embedding model isn't loaded")
        vectors = self._search.embedder.embed([*claims, *sentences])
        return (vectors[:len(claims)] @ vectors[len(claims):].T).tolist()

    def stop(self) -> None:
        """Remove queued uploads that were never processed (on shutdown)."""
        self._remove_uploads()


def _is_connection_error(e: Exception) -> bool:
    """True for a lost or refused database connection (psycopg ``OperationalError``/``InterfaceError``)."""
    try:
        import psycopg
    except ImportError:
        return False
    return isinstance(e, (psycopg.OperationalError, psycopg.InterfaceError))
