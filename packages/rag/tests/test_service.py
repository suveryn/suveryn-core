"""DocumentService's worker and queue under failure (suveryn-core review 2026-10-13): a database that
stays down while the worker reconnects, a worker thread that dies, and uploads arriving at once.
Fake ingestion and database; no models or PostgreSQL needed."""

import re
import io
import threading
import time
import uuid
from pathlib import Path

import pytest

pytest.importorskip("psycopg")
import psycopg  # noqa: E402

from suveryn_rag import service  # noqa: E402
from suveryn_rag.config import RagSettings  # noqa: E402
from suveryn_rag.service import DocumentService, UploadRejected  # noqa: E402


class FakeStore:
    def __init__(self, failing_reconnects: int):
        self.failing_reconnects, self.reconnects = failing_reconnects, 0

    def reconnect(self):
        self.reconnects += 1
        if self.reconnects <= self.failing_reconnects:
            raise psycopg.OperationalError("connection refused")


class FakeIngest:
    """Fails with a lost connection for the first ``down`` documents, then reads them."""

    def __init__(self, down: int, failing_reconnects: int):
        self.down, self.store, self.calls = down, FakeStore(failing_reconnects), 0

    def ingest(self, path, filename, owner, case_id=None, watch=None):
        self.calls += 1
        if self.calls <= self.down:
            raise psycopg.OperationalError("server closed the connection unexpectedly")
        return type("R", (), {"document_id": uuid.uuid4(), "status": "ok", "pages": 1, "ocr_pages": 0, "warnings": [], "noticed": None})()


def running(tmp_path: Path, ingest) -> DocumentService:
    docs = DocumentService(RagSettings(work_dir=tmp_path))
    docs._ingest, docs.state = ingest, "ready"
    docs._worker = threading.Thread(target=docs._work, daemon=True)
    docs._worker.start()
    return docs


def wait(condition, seconds: float = 5.0) -> bool:
    end = time.time() + seconds
    while time.time() < end:
        if condition():
            return True
        time.sleep(0.01)
    return False


def test_a_database_that_stays_down_while_reconnecting_doesnt_stop_the_worker(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "RECONNECT_DELAYS_S", (0.05,))
    ingest = FakeIngest(down=1, failing_reconnects=3)  # the reconnect itself fails three times
    docs = running(tmp_path, ingest)
    job = docs.accept_upload(io.BytesIO(b"%PDF-1.7 a"), "a.pdf", "user-a")
    assert wait(lambda: docs.state == "failed")  # /health says so while the database is down
    assert docs.error == "the document database can't be reached"
    assert wait(lambda: docs.job(job.id, "user-a").status == "ready")  # read once it is back, not failed
    assert docs.state == "ready" and docs.error is None and ingest.store.reconnects == 4
    later = docs.accept_upload(io.BytesIO(b"%PDF-1.7 b"), "b.pdf", "user-a")
    assert wait(lambda: docs.job(later.id, "user-a").status == "ready")  # the worker is still there


def test_a_document_that_keeps_meeting_a_lost_connection_fails_alone(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "RECONNECT_DELAYS_S", (0.01,))
    docs = running(tmp_path, FakeIngest(down=10**6, failing_reconnects=0))
    job = docs.accept_upload(io.BytesIO(b"%PDF-1.7"), "a.pdf", "user-a")
    assert wait(lambda: docs.job(job.id, "user-a").status == "failed")
    assert job.db_retries == service.MAX_DB_RETRIES and job.error == "OperationalError"
    assert "db_retries" not in job.public()


def test_a_file_stored_before_is_said_to_be_the_stored_copy(tmp_path, caplog):
    """Round 4, finding 2: a second upload of the same file gave the stored copy, but the job didn't say so and the
    log read as a second reading. The job carries ``already_present``, and the log says the stored copy."""
    stored = uuid.uuid4()

    class Again:
        def ingest(self, path, filename, owner, case_id=None, watch=None):
            return type("R", (), {"document_id": stored, "status": "ok", "pages": 0, "ocr_pages": 0, "warnings": [],
                                  "noticed": None, "already_present": True, "timings": {}})()

    caplog.set_level("INFO", logger="suveryn.rag")
    docs = running(tmp_path, Again())
    job = docs.accept_upload(io.BytesIO(b"%PDF-1.7 a"), "a.pdf", "user-a")
    assert wait(lambda: docs.job(job.id, "user-a").status == "ready")
    out = docs.job(job.id, "user-a").public()
    assert out["already_present"] is True and out["document_id"] == str(stored)
    lines = [r.getMessage() for r in caplog.records]
    assert any(m.startswith("document already stored: job ") for m in lines)
    assert not any(m.startswith("document read:") for m in lines)


def test_a_worker_that_stopped_is_not_reported_ready(tmp_path):
    docs = DocumentService(RagSettings(work_dir=tmp_path))
    docs.state = "ready"
    docs._worker = threading.Thread(target=lambda: None)
    docs._worker.start()
    docs._worker.join()
    assert docs.state == "failed"


class SlowUpload(io.RawIOBase):
    """A PDF arriving slowly, so uploads overlap while their files are copied."""

    def __init__(self):
        self.parts = [b"%PDF-", b"1.7"] + [b"x" * 1024] * 20

    def read(self, n=-1):
        time.sleep(0.005)
        return self.parts.pop(0) if self.parts else b""


def test_simultaneous_uploads_cant_exceed_the_queue_limits(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "MAX_QUEUED_PER_OWNER", 3)
    monkeypatch.setattr(service, "MAX_QUEUED", 5)
    docs = DocumentService(RagSettings(work_dir=tmp_path))  # no worker: everything stays queued
    results: list[str] = []
    lock = threading.Lock()

    def upload(owner):
        try:
            docs.accept_upload(SlowUpload(), "a.pdf", owner)
            outcome = owner
        except UploadRejected as e:
            outcome = f"refused {e.status}"
        with lock:
            results.append(outcome)

    threads = [threading.Thread(target=upload, args=(owner,)) for owner in ["user-a"] * 10 + ["user-b"] * 10]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results.count("user-a") == 3 and results.count("user-b") == 2  # per owner 3; 5 in all
    assert results.count("refused 429") == 15
    assert len(list((tmp_path / "uploads").glob("*.pdf"))) == 5  # no refused upload left a file


def test_a_failed_upload_releases_its_reservation(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "MAX_QUEUED_PER_OWNER", 1)
    docs = DocumentService(RagSettings(work_dir=tmp_path))
    with pytest.raises(UploadRejected):
        docs.accept_upload(io.BytesIO(b"not a pdf"), "a.pdf", "user-a")
    docs.accept_upload(io.BytesIO(b"%PDF-1.7"), "a.pdf", "user-a")  # the slot is free again


def test_every_kind_read_is_accepted_and_kept_with_its_extension(tmp_path):
    docs = DocumentService(RagSettings(work_dir=tmp_path))  # no worker: everything stays queued
    for name, head in [("deed.pdf", b"%PDF-1.7"), ("Notes.DOCX", b"PK\x03\x04rest"), ("prices.xlsx", b"PK\x03\x04rest"),
                       ("notes.md", b"# Title\n"), ("list.csv", b"name;amount\n"), ("list.tsv", b"name\tamount\n"),
                       ("letter.txt", b"Dear"), ("windows.txt", "Dear".encode("utf-16")), ("data.json", b"{}"),
                       ("deed.xml", b"<deed/>"), ("page.htm", b"<p>x</p>"), ("deck.pptx", b"PK\x03\x04rest"),
                       ("deed.odt", b"PK\x03\x04rest"), ("prices.ods", b"PK\x03\x04rest"), ("deck.odp", b"PK\x03\x04rest"),
                       ("photo.JPG", b"\xff\xd8\xff\xe0"), ("scan.png", b"\x89PNG\r\n\x1a\n"), ("copier.tiff", b"II*\x00"),
                       ("fax.tif", b"MM\x00*"), ("form.docm", b"PK\x03\x04rest"), ("sheet.XLSM", b"PK\x03\x04rest"), ("deck.pptm", b"PK\x03\x04rest"), ("phone.webp", b"RIFF\x00\x00\x00\x00WEBPVP8 ")]:
        job = docs.accept_upload(io.BytesIO(head), name, f"user-{name}")  # each its own: a person has 20 waiting at most
        assert job.filename == name
    stored = sorted(p.suffix for p in (tmp_path / "uploads").iterdir())
    assert stored == [".csv", ".docm", ".docx", ".html", ".jpg", ".json", ".md", ".odp", ".ods", ".odt", ".pdf", ".png", ".pptm", ".pptx", ".tif", ".tif",
                      ".tsv", ".txt", ".txt", ".webp", ".xlsm", ".xlsx", ".xml"]  # the reader goes by the extension


@pytest.mark.parametrize("name, head, says", [
    ("template.dotm", b"PK\x03\x04", r"only PDF, Word \(\.docx, \.docm, \.doc\), Excel \(\.xlsx, \.xlsm, \.xls\), PowerPoint \(\.pptx, \.pptm, \.ppt\), OpenDocument"),
    ("old.doc", b"PK\x03\x04", "not a valid Word file"),  # an old Office file is a compound file (#289)
    ("binary.txt", b"MZ\x90\x00", "not a valid text file"),
    ("binary.xlsb", b"PK\x03\x04", "only PDF"),
    ("renamed.docx", b"%PDF-1.7", "not a valid Word file"),   # the content must fit the extension
    ("binary.csv", b"ab\x00cd", "not a valid CSV file"),
    ("deed.pdf", b"PK\x03\x04", "not a valid PDF file"),
    ("empty.md", b"", "empty"),
    ("photo.jpg", b"\x89PNG\r\n\x1a\n", "not a valid JPEG file"),  # an image's signature must fit its extension (#285)
    ("phone.webp", b"RIFF\x00\x00\x00\x00WAVEfmt ", "not a valid WebP file"),
    ("photo.heic", b"\x00\x00\x00\x18ftypheic", "HEIC photos aren't read: send the photo as JPEG"),
    ("photo.HEIF", b"\x00\x00\x00\x18ftypmif1", "HEIC photos aren't read"),
])
def test_other_files_are_refused_and_leave_nothing_behind(tmp_path, name, head, says):
    docs = DocumentService(RagSettings(work_dir=tmp_path))
    with pytest.raises(UploadRejected, match=says) as e:
        docs.accept_upload(io.BytesIO(head), name, "user-a")
    assert e.value.status == 415
    assert not list((tmp_path / "uploads").glob("*")) if (tmp_path / "uploads").exists() else True
    assert not docs.pending_jobs("user-a")


# ------------------------------------------------------------------ progress, cancelling, reasons (chat-ui.md §5)
from suveryn_documents.reading import Progress, ReaderCrashed, Unreadable


class WatchedIngest:
    """Reports a page, then waits until it is cancelled (or ``finish`` is set); or fails with ``fails``."""

    def __init__(self, fails: Exception | None = None):
        self.store, self.fails, self.started, self.finish = FakeStore(0), fails, threading.Event(), threading.Event()

    def ingest(self, path, filename, owner, case_id=None, watch=None):
        if self.fails:
            raise self.fails
        watch.report(Progress("ocr", 1, 4))
        self.started.set()
        while not self.finish.is_set():
            watch.check()
            time.sleep(0.01)
        return type("R", (), {"document_id": uuid.uuid4(), "status": "ok", "pages": 4, "ocr_pages": 1, "warnings": [], "noticed": None})()


def test_a_job_shows_how_far_reading_has_got_and_can_be_cancelled(tmp_path):
    ingest = WatchedIngest()
    docs = running(tmp_path, ingest)
    job = docs.accept_upload(io.BytesIO(b"%PDF-1.7 a"), "a.pdf", "user-a")
    assert ingest.started.wait(5)
    assert docs.job(job.id, "user-a").public()["progress"] == {"step": "ocr", "done": 1, "total": 4}
    assert docs.cancel(job.id, "user-b") is None  # someone else's
    assert docs.cancel(job.id, "user-a") is True
    assert wait(lambda: job.status == "cancelled")
    assert job.progress is None and "cancel_requested" not in job.public()
    assert job not in docs.pending_jobs("user-a")  # not a failure to show
    assert not list((tmp_path / "uploads").glob("*"))  # its file is gone


def test_a_waiting_upload_cancelled_is_never_read_and_a_finished_one_cant_be(tmp_path):
    ingest = WatchedIngest()
    docs = running(tmp_path, ingest)
    first = docs.accept_upload(io.BytesIO(b"%PDF-1.7 a"), "a.pdf", "user-a")
    waiting = docs.accept_upload(io.BytesIO(b"%PDF-1.7 b"), "b.pdf", "user-a")
    assert ingest.started.wait(5)
    assert docs.cancel(waiting.id, "user-a") is True and waiting.status == "cancelled"
    ingest.finish.set()
    assert wait(lambda: first.status == "ready")
    assert docs.cancel(first.id, "user-a") is False  # a document now: delete it instead
    time.sleep(0.1)
    assert waiting.status == "cancelled" and waiting.progress is None  # never read


def test_a_failure_carries_its_code_for_the_interface(tmp_path):
    docs = running(tmp_path, WatchedIngest(fails=Unreadable("the document has 900 pages; at most 500 can be read",
                                                            "document.pages_too_many", pages=900, max=500)))
    job = docs.accept_upload(io.BytesIO(b"%PDF-1.7 a"), "a.pdf", "user-a")
    assert wait(lambda: job.status == "failed")
    out = job.public()
    assert out["failure"] == {"kind": "refused", "code": "document.pages_too_many", "params": {"pages": 900, "max": 500}}  # nothing was read
    assert "error_code" not in out and "error_detail" not in out  # one way to say it: the registry's code
    assert out["error"] == "the document has 900 pages; at most 500 can be read"  # the English sentence stays for the API
    docs2 = running(tmp_path / "2", WatchedIngest(fails=RuntimeError("Purchase price 385,000 euro, plot 123")))  # fictional
    other = docs2.accept_upload(io.BytesIO(b"%PDF-1.7 a"), "a.pdf", "user-a")
    assert wait(lambda: other.status == "failed")
    assert other.public()["error"] == "RuntimeError"  # only its type: the message may quote the document
    failure = other.public()["failure"]  # a crash nobody planned for: internal, with the reference its log line has
    assert (failure["kind"], failure["code"]) == ("internal", "system.internal") and re.fullmatch(r"[2-9A-Z]{4}-[2-9A-Z]{4}", failure["params"]["ref"])
    assert "error_ref" not in other.public()


def test_a_crash_in_the_reader_is_internal_with_a_reference_its_log_line_has(tmp_path, caplog, handed_over):
    """The isolated reader, by default on an appliance, failed while it read in a way nobody planned for: the job fails
    as system.internal with a reference, never as a file that can't be read, and the log has the reference with the
    reader's exception type and where it was raised (the review of #268)."""
    docs = running(tmp_path, WatchedIngest(fails=ReaderCrashed("ValueError", "pdf.py:12 parse < isolation.py:290 serve")))
    job = docs.accept_upload(io.BytesIO(b"%PDF-1.7 a"), "a.pdf", "user-a")
    assert wait(lambda: job.status == "failed")
    out = job.public()
    assert (out["failure"]["kind"], out["failure"]["code"], out["error"]) == ("internal", "system.internal", "ValueError")
    line = next(r.getMessage() for r in caplog.records if out["failure"]["params"]["ref"] in r.getMessage())
    assert line.endswith("ValueError at pdf.py:12 parse < isolation.py:290 serve (in the reader)")
    assert handed_over() == {out["failure"]["params"]["ref"]: "document"}  # for Status (suveryn-tracker#294)
    [entry] = handed_over(whole=True).values()  # with the reader's own type and place, for Copy on Status (#300)
    assert (entry["error"], entry["where"], entry["request"]) == ("ValueError", "pdf.py:12 parse < isolation.py:290 serve", None)


def test_a_document_read_again_after_a_lost_connection_is_staged_again(tmp_path, monkeypatch):
    """Pod check of cbccd38: the first upload after a PostgreSQL restart always failed with FileExistsError,
    because the retry staged the file in the inbox again (O_EXCL) without removing the first copy."""
    monkeypatch.setattr(service, "RECONNECT_DELAYS_S", (0.01,))
    inbox = tmp_path / "inbox"
    inbox.mkdir(mode=0o750)
    docs = DocumentService(RagSettings(work_dir=tmp_path / "work", extract_inbox=inbox))
    docs._ingest, docs.state = FakeIngest(down=1, failing_reconnects=0), "ready"
    docs._worker = threading.Thread(target=docs._work, daemon=True)
    docs._worker.start()
    job = docs.accept_upload(io.BytesIO(b"%PDF-1.7"), "a.pdf", "user-a")
    assert wait(lambda: docs.job(job.id, "user-a").status in ("ready", "failed"))
    assert job.status == "ready" and job.db_retries == 1 and not job.error
    assert not list(inbox.glob("*.pdf"))  # and nothing left behind


# ------------------------------------------------------------------ archives (.zip)
import unicodedata
import zipfile

from suveryn_rag.service import FairQueue, Job


def zipped(entries: dict, method=zipfile.ZIP_DEFLATED) -> io.BytesIO:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", method) as z:
        for name, data in entries.items():
            z.writestr(name, data)
    buf.seek(0)
    return buf


def uploads(tmp_path: Path) -> list[str]:
    return sorted(p.suffix for p in (tmp_path / "uploads").iterdir())


def test_each_document_in_a_zip_becomes_a_job_named_after_its_file(tmp_path):
    docs = DocumentService(RagSettings(work_dir=tmp_path))  # no worker: everything stays queued
    a = docs.accept_archive(zipped({
        "Dataroom/Project Kestrel FR.docx": b"PK\x03\x04 word", "Dataroom/Book1.xlsx": b"PK\x03\x04 excel",
        "deed.pdf": b"%PDF-1.7", "notes.md": b"# Notes\n", "Dataroom/": b"",
        "__MACOSX/Dataroom/._Book1.xlsx": b"junk", ".DS_Store": b"junk", "Thumbs.db": b"junk",
        "old.doc": b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "form.xltm": b"PK\x03\x04", "inner.zip": b"PK\x05\x06", "empty.csv": b"", "renamed.pdf": b"PK\x03\x04",
    }), "Dataroom.zip", "user-a")
    assert a.filename == "Dataroom.zip"
    assert sorted(j.filename for j in a.jobs) == ["Book1.xlsx", "Project Kestrel FR.docx", "deed.pdf", "notes.md", "old.doc"]
    assert all(j.status == "queued" and j.owner == "user-a" and j.archive == "Dataroom.zip" for j in a.jobs)
    # why each was left out: a code of the registry (suveryn-tracker#158)
    assert [(s["name"], s["failure"]["code"]) for s in a.skipped] == [
        ("empty.csv", "upload.empty"), ("form.xltm", "upload.unsupported"), ("inner.zip", "upload.archive_inside_unsupported"),
        ("renamed.pdf", "upload.content_mismatch")]
    assert uploads(tmp_path) == [".zip"]  # nothing unpacked yet: each entry waits in the archive
    assert len(docs.pending_jobs("user-a")) == 5
    assert a.public()["jobs"][0]["archive"] == "Dataroom.zip"
    assert {"owner", "upload"}.isdisjoint(a.public()["jobs"][0])


@pytest.mark.parametrize("data, says, status", [
    (b"", "empty", 415),
    (b"%PDF-1.7", "not a valid ZIP archive", 415),
    (b"PK\x03\x04 truncated", "not a valid ZIP archive", 415),
    (zipped({"folder/": b"", "__MACOSX/._x": b"junk"}).getvalue(), "the archive is empty", 415),
])
def test_an_archive_that_cant_be_used_adds_nothing_and_leaves_nothing(tmp_path, data, says, status):
    docs = DocumentService(RagSettings(work_dir=tmp_path))
    with pytest.raises(UploadRejected, match=says) as e:
        docs.accept_archive(io.BytesIO(data), "a.zip", "user-a")
    assert e.value.status == status
    assert not list((tmp_path / "uploads").iterdir())
    assert not docs.pending_jobs("user-a")


def test_an_encrypted_file_in_a_zip_is_left_out_as_protected_with_a_password(tmp_path):
    data = bytearray(zipped({"deed.pdf": b"%PDF-1.7 a deed", "locked.pdf": b"%PDF-1.7 protected"}, zipfile.ZIP_STORED).getvalue())
    # mark locked.pdf encrypted, as an encrypted entry says of itself (bit 0 of its flags), in its local header and
    # in the central directory; Python's zipfile writes no encrypted entries
    for sig, at in ((b"PK\x03\x04", 6), (b"PK\x01\x02", 8)):
        i = data.index(sig, data.index(sig) + 1)  # the second entry's
        data[i + at] |= 0x1
    docs = DocumentService(RagSettings(work_dir=tmp_path))
    a = docs.accept_archive(io.BytesIO(bytes(data)), "a.zip", "user-a")
    assert [j.filename for j in a.jobs] == ["deed.pdf"]
    assert [(s["name"], s["failure"]["code"]) for s in a.skipped] == [("locked.pdf", "document.password_protected")]


def test_an_archive_with_nothing_to_read_says_why_for_each_file(tmp_path, monkeypatch):
    # The VM check of adccf00: one 400 MB entry was refused as "holds no PDF, Word…", which said nothing.
    monkeypatch.setattr(service, "MAX_UPLOAD_BYTES", 1024 * 1024)
    docs = DocumentService(RagSettings(work_dir=tmp_path))
    a = docs.accept_archive(zipped({"scan.pdf": b"%PDF-1.7" + b"\0" * (2 * 1024 * 1024), "photo.heic": b"\0\0\0\x18ftypheic"}),
                            "a.zip", "user-a")
    assert a.jobs == []
    assert [(s["name"], s["failure"]["code"]) for s in a.skipped] == [("photo.heic", "upload.heic_unsupported"), ("scan.pdf", "upload.too_large")]
    assert a.skipped[1]["failure"]["params"]["max_mb"] > 0  # with the limit
    assert not list((tmp_path / "uploads").iterdir()) and not docs.pending_jobs("user-a")


def test_an_archive_counts_as_one_upload_however_many_documents_it_holds(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "MAX_QUEUED_PER_OWNER", 3)
    docs = DocumentService(RagSettings(work_dir=tmp_path))
    docs.accept_upload(io.BytesIO(b"%PDF-1.7"), "x.pdf", "user-a")
    a = docs.accept_archive(zipped({f"{n:02}.pdf": b"%PDF-1.7" for n in range(60)}), "data room.zip", "user-a")
    assert len(a.jobs) == 60  # a data room of 60 files: one upload
    assert len(docs.pending_jobs("user-a")) == 61
    docs.accept_upload(io.BytesIO(b"%PDF-1.7"), "y.pdf", "user-a")  # the third upload
    with pytest.raises(UploadRejected) as e:
        docs.accept_archive(zipped({"a.pdf": b"%PDF-1.7"}), "more.zip", "user-a")
    assert e.value.status == 429
    assert uploads(tmp_path) == [".pdf", ".pdf", ".zip"]  # the refused archive left nothing
    docs.accept_upload(io.BytesIO(b"%PDF-1.7"), "z.pdf", "user-b")  # someone else's limit is their own


def test_the_queue_takes_uploaders_in_turns():
    q = FairQueue()
    job = lambda owner, name: (Job(id=name, filename=name, owner=owner), Path(name))
    for n in range(4):
        q.put(job("anne", f"room-{n}"))
    q.put(job("bert", "deed"))
    q.put(job("carl", "letter"))
    q.put(job("bert", "deed-2"))
    order = [q.get()[0].id for _ in range(len(q))]
    assert order == ["room-0", "deed", "letter", "room-1", "deed-2", "room-2", "room-3"]
    q.put(job("anne", "a"))
    q.put(job("anne", "retry"), first=True)  # a document read again after a lost connection goes first
    assert [q.get()[0].id, q.get()[0].id] == ["retry", "a"]


def test_an_uploader_whose_queue_was_empty_for_a_moment_doesnt_jump_a_colleague():
    """VM check 2: Alice's scans arrive one by one, so her queue is empty while her first is read. Her
    second, arriving before Bob's deed, must not put her ahead of him again: Bob is next."""
    q = FairQueue()
    job = lambda owner, name: (Job(id=name, filename=name, owner=owner), Path(name))
    q.put(job("alice", "scan-00"))
    assert q.get()[0].id == "scan-00"       # being read; Alice's queue is empty now
    q.put(job("alice", "scan-01"))
    q.put(job("bob", "deed"))
    q.put(job("alice", "scan-02"))
    assert [q.get()[0].id for _ in range(3)] == ["deed", "scan-01", "scan-02"]


def test_someone_who_comes_later_is_next_but_gets_no_run_of_turns():
    q = FairQueue()
    job = lambda owner, name: (Job(id=name, filename=name, owner=owner), Path(name))
    for n in range(5):
        q.put(job("anne", f"room-{n}"))
    assert [q.get()[0].id for _ in range(3)] == ["room-0", "room-1", "room-2"]
    q.put(job("bert", "deed"))
    q.put(job("bert", "deed-2"))
    assert [q.get()[0].id for _ in range(len(q))] == ["deed", "room-3", "deed-2", "room-4"]


def test_an_archive_is_unpacked_one_document_at_a_time_and_then_deleted(tmp_path):
    seen: list[list[str]] = []

    class Reading:
        store = FakeStore(0)

        def ingest(self, path, filename, owner, case_id=None, watch=None):
            seen.append(uploads(tmp_path))
            assert Path(path).read_bytes().startswith(b"%PDF-1.7 " + filename.encode())
            return type("R", (), {"document_id": uuid.uuid4(), "status": "ok", "pages": 1, "ocr_pages": 0, "warnings": [], "noticed": None})()

    docs = DocumentService(RagSettings(work_dir=tmp_path))
    a = docs.accept_archive(zipped({f"{n}.pdf": b"%PDF-1.7 " + f"{n}.pdf".encode() for n in "abc"}), "a.zip", "user-a")
    docs.cancel(a.jobs[1].id, "user-a")
    docs._ingest, docs.state = Reading(), "ready"
    docs._worker = threading.Thread(target=docs._work, daemon=True)
    docs._worker.start()
    assert wait(lambda: a.jobs[2].status == "ready")
    assert [j.status for j in a.jobs] == ["ready", "cancelled", "ready"]
    # While the first is read: the archive and that one document. The second was cancelled, which lets go
    # of its entry; once the last is unpacked the archive is no longer needed and is gone.
    assert seen == [[".pdf", ".zip"], [".pdf"]]
    assert wait(lambda: not list((tmp_path / "uploads").iterdir()))


def test_a_mac_file_name_is_stored_in_one_unicode_form(tmp_path):
    docs = DocumentService(RagSettings(work_dir=tmp_path))
    mac = unicodedata.normalize("NFD", "zvlm Lucrèce.docx")
    assert docs.accept_upload(io.BytesIO(b"PK\x03\x04"), mac, "user-a").filename == "zvlm Lucrèce.docx"
    a = docs.accept_archive(zipped({unicodedata.normalize("NFD", "Akte Hélène.pdf"): b"%PDF-1.7"}), "a.zip", "user-a")
    assert a.jobs[0].filename == unicodedata.normalize("NFC", "Akte Hélène.pdf")


def test_a_zip_bomb_stops_at_the_limit_and_adds_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "MAX_ARCHIVE_UNPACKED", 4 * 1024 * 1024)
    docs = DocumentService(RagSettings(work_dir=tmp_path))
    bomb = zipped({"a.pdf": b"%PDF-1.7" + b"\0" * (3 * 1024 * 1024), "b.pdf": b"%PDF-1.7" + b"\0" * (3 * 1024 * 1024)})
    assert len(bomb.getvalue()) < 100_000  # small packed, large unpacked
    with pytest.raises(UploadRejected, match="unpacks to more than 4 MB") as e:
        docs.accept_archive(bomb, "bomb.zip", "user-a")
    assert e.value.status == 413
    assert not list((tmp_path / "uploads").iterdir()) and not docs.pending_jobs("user-a")


def test_an_archive_that_says_it_unpacks_too_large_is_refused_before_reading(tmp_path, monkeypatch):
    """VM regression e0f2e26, finding 15: one entry declaring gigabytes was accepted (202) and only then skipped."""
    monkeypatch.setattr(service, "MAX_ARCHIVE_UNPACKED", 4 * 1024 * 1024)
    docs = DocumentService(RagSettings(work_dir=tmp_path))
    bomb = zipped({"a.pdf": b"%PDF-1.7" + b"\0" * (5 * 1024 * 1024)})
    monkeypatch.setattr(service.DocumentService, "_check_entry", staticmethod(lambda *a: pytest.fail("read before refusing")))
    with pytest.raises(UploadRejected, match="unpacks to more than 4 MB") as e:
        docs.accept_archive(bomb, "bom.zip", "user-a")
    assert e.value.status == 413 and not list((tmp_path / "uploads").iterdir())


def test_an_entry_larger_than_an_upload_or_damaged_is_left_out(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "MAX_UPLOAD_BYTES", 1024 * 1024)
    docs = DocumentService(RagSettings(work_dir=tmp_path))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("big.pdf", b"%PDF-1.7" + b"\0" * (2 * 1024 * 1024), zipfile.ZIP_DEFLATED)
        z.writestr("ok.pdf", b"%PDF-1.7 fine")
        z.writestr("bad.pdf", b"%PDF-1.7" + b"x" * 5000)  # stored as it is, so one byte can be changed
    data = buf.getvalue()
    i = data.index(b"x" * 5000)
    data = data[:i] + b"y" + data[i + 1:]  # one byte changed: the entry's checksum no longer fits
    a = docs.accept_archive(io.BytesIO(data), "a.zip", "user-a")
    assert [j.filename for j in a.jobs] == ["ok.pdf"]
    assert [(s["name"], s["failure"]["code"]) for s in a.skipped] == [("bad.pdf", "document.damaged"), ("big.pdf", "upload.too_large")]
    assert uploads(tmp_path) == [".zip"]


def test_each_document_read_is_logged_with_its_stage_times_and_never_its_name():
    """suveryn-tracker#58: the stage times were measured but never logged, so a check couldn't say where
    the time went. One line per document: the job, the file type, pages and seconds per stage."""
    import time

    from suveryn_rag.service import reading_line
    job = Job(id="job-1", filename="Verkoopakte Peeters.PDF", owner="u")
    job.pages, job.ocr_pages, job.created_at = 38, 38, time.time() - 5
    line = reading_line(job, {"classify": 0.1, "ocr": 24.1, "layout": 9.52, "layout_on_cpu": 1.0, "chunk": 0.4,
                              "embed": 1.83, "embed_on_cpu": 1.0, "store": 0.62}, time.time() - 1)
    assert line.startswith("document read: job job-1 pdf pages=38 ocr_pages=38 ocr=24.10 layout=9.52 chunk=0.40 embed=1.83 store=0.62")
    assert "layout_on_cpu embed_on_cpu" in line and "waited=4." in line and "total=1." in line
    assert "Peeters" not in line and "Verkoopakte" not in line
    odd = Job(id="j", filename="no extension", owner="u")
    assert " ? pages=" in reading_line(odd, {}, time.time())


def test_the_reader_gets_no_setting_that_is_only_ours(monkeypatch):
    """The database's address holds a password: it isn't among the reader's settings at all, never printed, and not in
    what the gateway hands the reader's process."""
    from suveryn_documents.config import ReaderSettings
    from suveryn_documents.isolation import _settings_for_child
    monkeypatch.setenv("SUVERYN_DATABASE_URL", "postgresql://suveryn:a-test-password@db/suveryn")
    made = RagSettings.from_env()
    assert "a-test-password" in made.database_url and "a-test-password" not in repr(made)
    assert "database_url" not in ReaderSettings.model_fields and "a-test-password" not in str(_settings_for_child(made))
    monkeypatch.setenv("SUVERYN_MARK_BY_MEANING", "7")
    with pytest.raises(ValueError, match="SUVERYN_MARK_BY_MEANING") as stopped:
        RagSettings.from_env()
    assert "a-test-password" not in str(stopped.value)


def test_batch_sizes_come_from_the_environment_and_reach_the_reader(monkeypatch):
    """#58: Docling's layout and table batches and the embedder's, set per appliance to measure them."""
    from suveryn_rag.config import RagSettings
    from suveryn_documents.isolation import _settings_for_child
    for k, v in (("SUVERYN_LAYOUT_BATCH_SIZE", "16"), ("SUVERYN_TABLE_BATCH_SIZE", "8"), ("SUVERYN_EMBED_BATCH_SIZE", "64")):
        monkeypatch.setenv(k, v)
    s = RagSettings.from_env()
    assert (s.layout_batch_size, s.table_batch_size, s.embed_batch_size) == (16, 8, 64)
    child = _settings_for_child(s)
    assert (child["layout_batch_size"], child["table_batch_size"]) == (16, 8)  # the reader builds Docling
    assert RagSettings().layout_batch_size == 4 and RagSettings().embed_batch_size == 16  # unchanged until measured


def test_the_intake_benchmark_reads_the_cpu_and_sums_the_stages_without_names():
    """#58: the measuring tool for the VM: its parts that need no GPU or database."""
    import argparse
    import importlib.machinery
    import importlib.util

    import pytest
    path = Path(__file__).parent.parent / "scripts" / "intake-benchmark"
    loader = importlib.machinery.SourceFileLoader("intake_benchmark", str(path))
    spec = importlib.util.spec_from_loader("intake_benchmark", loader)
    b = importlib.util.module_from_spec(spec)
    loader.exec_module(b)
    assert b.parse_config("layout=16,table=8,embed=64") == {"layout": 16, "table": 8, "embed": 64}
    for bad in ("layout=0", "colour=4", "embed=x", "layout=999"):
        with pytest.raises(argparse.ArgumentTypeError):
            b.parse_config(bad)
    assert b.cpu_times("cpu  100 0 50 800 50 0 0 0 0 0\ncpu0 1 2 3 4\n") == (150, 1000)
    sampler = b.Sampler()
    sampler.cpu, sampler.gpu, sampler.mem = [50.0, 70.0], [10.0, 90.0], [22000.0, 23500.0]
    s = b.summary([{"filename": "Verkoopakte Peeters.pdf", "pages": 38, "ocr_pages": 38, "status": "ok",
                    "timings_s": {"ocr": 24.0, "layout": 9.5, "layout_on_cpu": 0.0}},
                   {"filename": "x.docx", "pages": 0, "ocr_pages": 0, "status": "failed", "timings_s": {"read": 2.0}}], sampler, 40.0)
    assert s["stages_s"]["ocr"] == 24.0 and s["stages_s"]["read"] == 2.0 and s["failed"] == 1
    assert (s["cpu_mean_pct"], s["gpu_mean_pct"], s["gpu_peak_mib"]) == (60.0, 50.0, 23500.0)
    assert "Peeters" not in __import__("json").dumps(s)


def test_similarity_by_the_search_embedder(tmp_path):
    """Marking by meaning (suveryn-tracker#25): per claim, the cosine to each sentence, from the search's model."""
    import numpy as np

    from suveryn_rag.service import SearchUnavailable

    docs = DocumentService(RagSettings(work_dir=tmp_path))
    with pytest.raises(SearchUnavailable):
        docs.similarity(["a claim"], ["a sentence"])  # not loaded yet

    class Unit:  # fixed unit vectors per text
        def fell_back(self):
            return False

        def embed(self, texts):
            table = {"claim": [1.0, 0.0], "same": [1.0, 0.0], "other": [0.0, 1.0], "half": [0.6, 0.8]}
            return np.array([table[t] for t in texts], dtype=np.float32)

    class Search:
        embedder = Unit()

    docs._search, docs.state = Search(), "ready"
    scores = docs.similarity(["claim"], ["same", "other", "half"])
    assert [[round(x, 2) for x in row] for row in scores] == [[1.0, 0.0, 0.6]]


def test_everyones_jobs_are_counted_for_the_administrators_status(tmp_path):
    """Administration › Status: documents being read and waiting, counts only."""
    docs = DocumentService(RagSettings(work_dir=tmp_path))
    assert docs.job_counts() == (0, 0)


def test_marking_by_meaning_is_on_and_zero_turns_it_off(monkeypatch):
    """suveryn-tracker#123: on at the measured 0.6 by default; ``SUVERYN_MARK_BY_MEANING=0`` turns it off."""
    from suveryn_rag.config import RagSettings
    monkeypatch.delenv("SUVERYN_MARK_BY_MEANING", raising=False)
    assert RagSettings.from_env().mark_by_meaning == 0.6
    monkeypatch.setenv("SUVERYN_MARK_BY_MEANING", "0")
    assert RagSettings.from_env().mark_by_meaning == 0.0
    monkeypatch.setenv("SUVERYN_MARK_BY_MEANING", "0.7")
    assert RagSettings.from_env().mark_by_meaning == 0.7


def test_the_reader_says_its_reasons_and_notes_as_the_registrys_codes_and_keeps_no_list_of_its_own():
    """suveryn-tracker#158: the reader kept its reasons (reading.CODES) and its notes (integrity.KINDS) as words of its
    own, made into codes one step later. Now each is the registry's code where it is made: a reason is a refusal of
    the document area (nothing was read) or a missing part (unavailable), a note a warning; anything else is
    document.unreadable."""
    import ast
    from pathlib import Path
    from suveryn_harness.messages import CODES as REGISTRY, message
    from suveryn_documents import reading
    from suveryn_rag import integrity
    from suveryn_rag.integrity import IntegrityWarning
    from suveryn_documents.reading import Unreadable
    assert not hasattr(reading, "CODES") and not hasattr(integrity, "KINDS")
    said = {"Unreadable": set(), "ExtractionFailed": set(), "IntegrityWarning": set()}
    sources = [path for module in (reading, integrity) for path in Path(module.__file__).parent.glob("*.py")]
    for path in sources:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            name = getattr(getattr(node, "func", None), "id", None)
            if isinstance(node, ast.Call) and name in said:
                said[name] |= {a.value for a in node.args[1:2] if isinstance(a, ast.Constant) and isinstance(a.value, str)}
    reasons, notes = said["Unreadable"] | said["ExtractionFailed"], said["IntegrityWarning"]
    # and every code the reader writes anywhere else (a passage kept outside the layout carries its note's code)
    written = {n.value for path in sources for n in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
               if isinstance(n, ast.Constant) and isinstance(n.value, str) and re.fullmatch(r"(document|upload)\.[a-z_]+", n.value)
               and n.value != "document.pdf"}  # a file name, not a code
    assert written <= set(REGISTRY), written - set(REGISTRY)
    # a reason is a refusal, or a part of the installation that is missing (no LibreOffice: #289)
    assert len(reasons) >= 6 and {REGISTRY[c].kind for c in reasons} == {"refused", "unavailable"} and all(c.startswith("document.") for c in reasons)
    assert {c for c in reasons if REGISTRY[c].kind == "unavailable"} == {"document.converter_unavailable"}
    assert len(notes) >= 3 and {REGISTRY[c].kind for c in notes} == {"warning"} and all(c.startswith("document.") for c in notes)
    assert Unreadable("x", "damaged").code == "document.unreadable"  # a word of its own is no code
    assert Unreadable("x", "document.page_coverage_low").code == "document.unreadable"  # a warning is no reason
    assert IntegrityWarning(4, "document.page_coverage_low", "12% read").message() == {
        "kind": "warning", "code": "document.page_coverage_low", "params": {"page": 4}, "detail": "12% read"}
    assert IntegrityWarning(None, "document.instruction_like_text", "x").message()["params"] == {}
    assert message("document.pages_too_many", pages=900, max=500)["params"] == {"pages": 900, "max": 500}
    assert message("document.reading_too_slow", minutes=30)["params"] == {"minutes": 30}


# ------------------------------------------------------------------ an email: the message and its attachments
from email.message import EmailMessage  # noqa: E402


def mail(attachments: list[tuple[str, bytes | EmailMessage]], body: str = "Dear Jan,\n\nThe draft.\n") -> io.BytesIO:
    """A fictional email with an HTML alternative, a picture inside the HTML, and ``attachments``."""
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = "Lotte Verbeke <lotte@firm.example>", "jan@firm.example", "Deed draft"
    m.set_content(body)
    m.add_alternative("<p>Dear Jan,</p><img src='cid:logo'>", subtype="html")
    m.get_payload()[1].add_related(b"\x89PNG logo", maintype="image", subtype="png", cid="<logo>")
    for name, data in attachments:
        if isinstance(data, EmailMessage):
            m.add_attachment(data)
        else:
            m.add_attachment(data, maintype="application", subtype="octet-stream", filename=name)
    return io.BytesIO(bytes(m))


def test_old_office_files_attached_to_an_email_are_read_and_a_renamed_one_is_not(tmp_path):
    """suveryn-tracker#289: a .doc, .xls and .ppt attached become jobs; one that isn't a compound file is refused."""
    fixtures = Path(__file__).parents[2] / "documents" / "tests" / "fixtures"
    docs = DocumentService(RagSettings(work_dir=tmp_path))
    a = docs.accept_archive(mail([("deed.doc", (fixtures / "deed.doc").read_bytes()), ("prices.xls", (fixtures / "prices.xls").read_bytes()),
                                  ("deck.ppt", (fixtures / "deck.ppt").read_bytes()), ("letter.doc", b"{\\rtf1 not a compound file}")]),
                            "Files.eml", "user-a")
    assert [j.filename for j in a.jobs] == ["Files.eml", "deed.doc", "prices.xls", "deck.ppt"]
    assert [(s["name"], s["failure"]["code"]) for s in a.skipped] == [
        ("attachment-1.png", "upload.picture_not_attached"), ("letter.doc", "upload.content_mismatch")]


def test_office_files_with_macros_are_read_from_a_zip_and_an_email_too(tmp_path):
    import zipfile

    docs = DocumentService(RagSettings(work_dir=tmp_path))
    files = [("form.docm", b"PK\x03\x04rest"), ("sheet.xlsm", b"PK\x03\x04rest"), ("deck.pptm", b"PK\x03\x04rest")]
    with zipfile.ZipFile(packed := io.BytesIO(), "w") as z:
        for name, data in [*files, ("renamed.docm", b"%PDF-1.7")]:
            z.writestr(name, data)
    packed.seek(0)
    for archive, name in ((packed, "Files.zip"), (mail([*files, ("renamed.docm", b"%PDF-1.7")]), "Files.eml")):
        a = docs.accept_archive(archive, name, "user-a")
        assert [j.filename for j in a.jobs if j.filename != "Files.eml"] == [n for n, _ in files]
        assert ("renamed.docm", "upload.content_mismatch") in [(s["name"], s["failure"]["code"]) for s in a.skipped]


def test_an_email_becomes_its_message_and_a_job_per_attachment_read(tmp_path):
    docs = DocumentService(RagSettings(work_dir=tmp_path))
    forwarded = EmailMessage()
    forwarded["Subject"] = "Earlier"
    forwarded.set_content("Before.")
    a = docs.accept_archive(mail([("deed.pdf", b"%PDF-1.7 a deed"), ("prices.csv", b"a;b\n1;2\n"), ("room.zip", b"PK\x03\x04"),
                                  ("photo.heic", b"heic"), ("renamed.pdf", b"PK\x03\x04"), ("empty.txt", b""),
                                  ("", forwarded)]), "Deed draft.eml", "user-a")
    assert a.filename == "Deed draft.eml"
    assert [j.filename for j in a.jobs] == ["Deed draft.eml", "deed.pdf", "prices.csv"]  # the message first
    assert all(j.archive == "Deed draft.eml" and j.status == "queued" for j in a.jobs)
    # the picture the HTML shows is listed as part of the message, not read as a photo (#285); a forwarded email
    # isn't opened, as an archive inside one isn't; a HEIC photo says to send it as JPEG
    assert [(s["name"], s["failure"]["code"]) for s in a.skipped] == [
        ("attachment-1.png", "upload.picture_not_attached"), ("attachment-8.eml", "upload.archive_inside_unsupported"),
        ("empty.txt", "upload.empty"),
        ("photo.heic", "upload.heic_unsupported"), ("renamed.pdf", "upload.content_mismatch"),
        ("room.zip", "upload.archive_inside_unsupported")]
    assert uploads(tmp_path) == [".csv", ".eml", ".pdf"]  # taken apart once: each attachment read, privately
    assert len(docs.pending_jobs("user-a")) == 3


def test_an_email_is_taken_apart_one_document_at_a_time_and_then_deleted(tmp_path):
    seen: list[tuple[str, bytes]] = []

    class Reading:
        store = FakeStore(0)

        def ingest(self, path, filename, owner, case_id=None, watch=None):
            seen.append((Path(path).suffix, Path(path).read_bytes()[:9]))
            return type("R", (), {"document_id": uuid.uuid4(), "status": "ok", "pages": 1, "ocr_pages": 0, "warnings": [], "noticed": None})()

    docs = DocumentService(RagSettings(work_dir=tmp_path))
    a = docs.accept_archive(mail([("deed.pdf", b"%PDF-1.7 a deed"), ("notes.txt", b"A note.")]), "m.eml", "user-a")
    docs._ingest, docs.state = Reading(), "ready"
    docs._worker = threading.Thread(target=docs._work, daemon=True)
    docs._worker.start()
    assert wait(lambda: all(j.status == "ready" for j in a.jobs))
    assert [s for s, _ in seen] == [".eml", ".pdf", ".txt"]
    assert seen[1][1] == b"%PDF-1.7 " and seen[2][1] == b"A note."  # the attachments' own bytes, decoded from base64
    assert wait(lambda: not list((tmp_path / "uploads").iterdir()))


DEEP = b"Content-Type: multipart/mixed; boundary=b0\n\n" + b"".join(
    f"--b{i}\nContent-Type: multipart/mixed; boundary=b{i + 1}\n\n".encode() for i in range(1000))


@pytest.mark.parametrize("data, says", [(b"", "empty"), (b"\x00\x01binary", "not a valid email file"),
                                        (DEEP, "not a valid email")])
def test_an_email_that_cant_be_used_adds_nothing_and_leaves_nothing(tmp_path, data, says):
    docs = DocumentService(RagSettings(work_dir=tmp_path))
    with pytest.raises(UploadRejected, match=says):
        docs.accept_archive(io.BytesIO(data), "m.eml", "user-a")
    assert not list((tmp_path / "uploads").iterdir())
    assert not docs.pending_jobs("user-a")


def test_an_email_in_a_zip_is_listed_not_opened(tmp_path):
    docs = DocumentService(RagSettings(work_dir=tmp_path))
    a = docs.accept_archive(zipped({"deed.pdf": b"%PDF-1.7", "mail.eml": b"From: a@b.example\n\nHi"}), "a.zip", "user-a")
    assert [j.filename for j in a.jobs] == ["deed.pdf"]
    assert [(s["name"], s["failure"]["code"]) for s in a.skipped] == [("mail.eml", "upload.archive_inside_unsupported")]


def test_an_email_is_never_read_as_one_document_alone(tmp_path):
    with pytest.raises(ValueError, match="accept_archive"):
        DocumentService(RagSettings(work_dir=tmp_path)).accept_upload(io.BytesIO(b"From: a@b.example\n\nHi"), "m.eml", "user-a")


def test_a_full_queue_refuses_an_email_before_taking_it_apart(tmp_path, monkeypatch):
    docs = DocumentService(RagSettings(work_dir=tmp_path))
    monkeypatch.setattr(service, "parse_email", lambda data: pytest.fail("parsed"))
    monkeypatch.setattr(docs, "_check_room", lambda owner: (_ for _ in ()).throw(UploadRejected("full", "upload.too_many")))
    with pytest.raises(UploadRejected, match="full"):
        docs.accept_archive(mail([]), "m.eml", "user-a")
    assert not list((tmp_path / "uploads").iterdir())


def test_a_plain_email_of_one_part_becomes_its_message(tmp_path):
    docs = DocumentService(RagSettings(work_dir=tmp_path))
    a = docs.accept_archive(io.BytesIO(b"From: lotte@firm.example\nSubject: Deed\n\nThe deed is ready.\n"), "m.eml", "user-a")
    assert [j.filename for j in a.jobs] == ["m.eml"] and a.skipped == []


def test_an_email_with_more_parts_than_any_real_one_is_refused(tmp_path, monkeypatch):
    from suveryn_documents import formats
    monkeypatch.setattr(formats, "MAX_EMAIL_PARTS", 3)
    docs = DocumentService(RagSettings(work_dir=tmp_path))
    with pytest.raises(UploadRejected) as e:
        docs.accept_archive(mail([("a.txt", b"a"), ("b.txt", b"b"), ("c.txt", b"c")]), "m.eml", "user-a")
    assert e.value.code == "upload.archive_files_too_many"
    assert not list((tmp_path / "uploads").iterdir())


# ---------------------------------------------------------------- a reader running as another user
# suveryn-tracker#15 (appliance): the sandboxed reader can't enter the gateway's 0700 work folder, so
# uploads wait in a provisioned inbox (group = the reader's, 2750) and the reader has its own folder.

def test_uploads_wait_privately_and_only_the_one_being_read_is_in_the_inbox(tmp_path):
    import io
    import stat

    from suveryn_rag.service import DocumentService, UploadRejected

    inbox = tmp_path / "inbox"
    inbox.mkdir(mode=0o750)
    docs = DocumentService(RagSettings(work_dir=tmp_path / "work", extract_inbox=inbox))
    job = docs.accept_upload(io.BytesIO(b"%PDF-1.7 test"), "deed.pdf", "user-a")
    docs.accept_upload(io.BytesIO(b"%PDF-1.7 other"), "b.pdf", "user-b")
    # waiting: in the gateway's private folder, not where the reader can see them (security review)
    assert not list(inbox.glob("*.pdf"))
    [mine] = (tmp_path / "work" / "uploads").glob(f"{job.id}.pdf")
    assert stat.S_IMODE(mine.stat().st_mode) == 0o600
    staged = docs._stage(job, mine)  # what the worker does when it reads this one
    assert staged.parent == inbox and stat.S_IMODE(staged.stat().st_mode) == 0o640  # the reader's group may read it
    assert [f.name for f in inbox.glob("*.pdf")] == [mine.name]  # only the document being read
    (inbox / "keep.txt").write_text("not ours")
    docs.stop()  # removes waiting uploads, never the provisioned folder or other files
    assert inbox.is_dir() and not list(inbox.glob("*.pdf")) and (inbox / "keep.txt").exists()

    inbox.chmod(0o755)  # world-readable: refused rather than exposing uploads to every user
    with pytest.raises(UploadRejected, match="readable by other users"):
        docs.accept_upload(io.BytesIO(b"%PDF-1.7"), "b.pdf", "user-a")
    with pytest.raises(UploadRejected, match="doesn't exist"):
        DocumentService(RagSettings(work_dir=tmp_path / "w", extract_inbox=tmp_path / "missing")).accept_upload(
            io.BytesIO(b"%PDF-1.7"), "c.pdf", "user-a")


def test_one_user_cant_fill_the_queue(tmp_path, monkeypatch):
    import io

    from suveryn_rag import service
    from suveryn_rag.service import DocumentService, UploadRejected

    monkeypatch.setattr(service, "MAX_QUEUED_PER_OWNER", 2)
    monkeypatch.setattr(service, "MAX_QUEUED", 3)
    docs = DocumentService(RagSettings(work_dir=tmp_path))
    for _ in range(2):
        docs.accept_upload(io.BytesIO(b"%PDF-1.7"), "a.pdf", "user-a")
    with pytest.raises(UploadRejected) as e:
        docs.accept_upload(io.BytesIO(b"%PDF-1.7"), "a.pdf", "user-a")
    assert e.value.status == 429
    docs.accept_upload(io.BytesIO(b"%PDF-1.7"), "b.pdf", "user-b")  # someone else still can
    with pytest.raises(UploadRejected):  # until the whole queue is full
        docs.accept_upload(io.BytesIO(b"%PDF-1.7"), "c.pdf", "user-c")


def test_the_inbox_copy_is_group_readable_whatever_the_umask(tmp_path):
    import io
    import os
    import stat

    from suveryn_rag.service import DocumentService

    inbox = tmp_path / "inbox"
    inbox.mkdir(mode=0o750)
    docs = DocumentService(RagSettings(work_dir=tmp_path / "work", extract_inbox=inbox))
    job = docs.accept_upload(io.BytesIO(b"%PDF-1.7 test"), "deed.pdf", "user-a")
    [mine] = (tmp_path / "work" / "uploads").glob(f"{job.id}.pdf")
    old = os.umask(0o077)  # a gateway started from a strict shell (the Pod's test runner)
    try:
        staged = docs._stage(job, mine)
    finally:
        os.umask(old)
    assert stat.S_IMODE(staged.stat().st_mode) == 0o640
    docs.stop()


def test_without_an_inbox_uploads_stay_private(tmp_path):
    import io
    import stat

    from suveryn_rag.service import DocumentService

    DocumentService(RagSettings(work_dir=tmp_path)).accept_upload(io.BytesIO(b"%PDF-1.7"), "a.pdf", "user-a")
    [f] = (tmp_path / "uploads").glob("*.pdf")
    assert stat.S_IMODE(f.stat().st_mode) == 0o600 and stat.S_IMODE(f.parent.stat().st_mode) == 0o700
