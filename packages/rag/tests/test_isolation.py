"""suveryn-tracker#15: uploaded PDFs are read in a separate process without the gateway's secrets.

The reader here is ``fake_reader.py`` (the real reader loop with a fake extraction), so no models
are needed; test_e2e.py runs the real one on the GPU machine.
"""

import os
import signal
import sys
import time
from pathlib import Path

import pytest

pytest.importorskip("docling_core")

from suveryn_rag.config import RagSettings
from suveryn_rag.isolation import ExtractionFailed, IsolatedExtractor, child_env
from suveryn_rag.reading import ReaderCrashed

FAKE = [sys.executable, "-I", str(Path(__file__).with_name("fake_reader.py"))]


@pytest.fixture
def reader(tmp_path):
    r = IsolatedExtractor(RagSettings(work_dir=tmp_path), command=FAKE, timeout_s=3)
    yield r
    r.close()


def test_a_document_comes_back_as_validated_json(reader):
    from docling_core.types.doc import DoclingDocument

    ex = reader.extract(Path("deed.pdf"))
    assert isinstance(ex.document, DoclingDocument) and ex.document.texts[0].text == "A deed."
    assert (ex.pages, ex.ocr_pages, ex.page_texts) == (1, 0, ["A deed."])


def test_a_spreadsheet_comes_back_as_passages_with_their_cells(reader):
    ex = reader.extract(Path("prices.xlsx"))
    assert ex.document is None and ex.pages == 0
    assert [(p.text, p.headings, p.place) for p in ex.passages] == [("| Item | Amount |\n| Price | 300000 |", [], "Prices!A1:B2")]
    assert ex.furniture == ["a footer"]


def test_a_decks_slides_come_back_numbered_as_pages(reader):
    ex = reader.extract(Path("deck.pptx"))
    assert ex.pages == 2 and [(p.text, p.headings, p.page) for p in ex.passages] == [("First point", ["Intake"], 1), ("Second", [], 2)]


@pytest.mark.parametrize("name", ["bad.xlsx", "bad.pptx"])
def test_malformed_passages_are_refused_and_the_reader_replaced(reader, name):
    with pytest.raises(ExtractionFailed, match="invalid answer"):
        reader.extract(Path(name))
    assert reader.extract(Path("next.pdf")).pages == 1


def test_the_reader_gets_no_secrets(reader, monkeypatch):
    env = {"SUVERYN_DATABASE_URL": "postgresql://u:pw@db/x", "SUVERYN_OIDC_CLIENT_SECRET": "x",
           "SUVERYN_OIDC_ISSUER": "http://kc", "PGPASSWORD": "x", "HF_TOKEN": "x", "RUNPOD_API_KEY": "x",
           "MY_SECRET_FILE": "x", "SSH_AUTH_SOCK": "/s", "PATH": "/usr/bin", "HF_HOME": "/models",
           "SUVERYN_OCR_JOBS": "8", "CUDA_VISIBLE_DEVICES": "0", "TMPDIR": "/w"}
    assert set(child_env(env)) == {"PATH", "HF_HOME", "SUVERYN_OCR_JOBS", "CUDA_VISIBLE_DEVICES"}
    # Nothing that points into the gateway's private temporary folder: torch sets its cache there.
    gateway_tmp = {"TMPDIR": "/srv/work/tmp/4242", "TORCHINDUCTOR_CACHE_DIR": "/srv/work/tmp/4242/torchinductor_suveryn",
                   "TRITON_CACHE_DIR": "/srv/work/tmp/4242/triton", "HF_HOME": "/models", "PATH": "/usr/bin"}
    assert child_env(gateway_tmp) == {"HF_HOME": "/models", "PATH": "/usr/bin"}
    # ...and the process really starts with that environment
    monkeypatch.setenv("SUVERYN_DATABASE_URL", "postgresql://u:pw@db/x")
    monkeypatch.setenv("SUVERYN_OIDC_CLIENT_SECRET", "x")
    reader.close()
    with pytest.raises(ExtractionFailed) as e:
        reader.extract(Path("env.pdf"))
    assert "SUVERYN_DATABASE_URL" not in str(e.value) and "SUVERYN_OIDC_CLIENT_SECRET" not in str(e.value)
    assert "PATH" in str(e.value)


def test_a_crash_fails_only_that_document(reader):
    with pytest.raises(ExtractionFailed, match="stopped"):
        reader.extract(Path("crash.pdf"))
    assert reader.extract(Path("next.pdf")).pages == 1  # a fresh reader for the next one


def test_a_hang_is_killed_after_the_time_limit(reader):
    with pytest.raises(ExtractionFailed, match="longer than"):
        reader.extract(Path("hang.pdf"))
    assert reader.extract(Path("next.pdf")).pages == 1


def test_garbage_from_the_reader_is_refused_and_the_reader_replaced(reader):
    with pytest.raises(ExtractionFailed, match="unreadable"):
        reader.extract(Path("garbage.pdf"))
    assert reader.extract(Path("next.pdf")).pages == 1


def test_a_reading_error_is_reported_and_the_reader_carries_on(reader):
    with pytest.raises(ReaderCrashed) as e:
        reader.extract(Path("fails.pdf"))
    # nobody planned for it: its type and where it was raised, never its message, which may quote the document
    assert (e.value.kind, "no pages" in str(e.value) + e.value.where) == ("ValueError", False)
    assert "fake_reader.py" in e.value.where and "fails" not in e.value.where.replace("fake_reader", "")
    assert reader.extract(Path("next.pdf")).pages == 1


def test_a_crash_report_is_taken_only_in_its_shape(reader):
    """The reader is untrusted: what it says of a crash reaches the log and the API only as a Python name and places
    in the shape `unplanned` writes; a forged line or a quote becomes "?", and that reader is replaced (the review of
    #268)."""
    with pytest.raises(ReaderCrashed) as e:
        reader.extract(Path("hostile.pdf"))
    assert (e.value.kind, e.value.where) == ("?", "?")
    assert reader.extract(Path("next.pdf")).pages == 1


def test_a_reader_that_cant_start_fails_at_start_up(tmp_path):
    with pytest.raises(ExtractionFailed, match="didn't start: ModuleNotFoundError"):
        IsolatedExtractor(RagSettings(work_dir=tmp_path), command=[*FAKE, "broken"])


def test_isolation_is_on_by_default_and_the_wrapper_prefixes_the_command(tmp_path, monkeypatch):
    monkeypatch.delenv("SUVERYN_EXTRACT_ISOLATION", raising=False)
    assert RagSettings.from_env().isolate_extraction
    monkeypatch.setenv("SUVERYN_EXTRACT_ISOLATION", "off")
    assert not RagSettings.from_env().isolate_extraction
    monkeypatch.setattr(IsolatedExtractor, "_start", lambda self: None)
    r = IsolatedExtractor(RagSettings(work_dir=tmp_path, extract_wrapper="systemd-run --user --scope"))
    assert r._command[:3] == ["systemd-run", "--user", "--scope"]
    assert r._command[4:7] == ["-I", "-m", "suveryn_rag.isolation"]
    assert "database_url" not in r._command[-1]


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


def test_another_owners_document_gets_a_fresh_reader(reader):
    first = reader._proc.pid
    reader.extract(Path("a1.pdf"), owner="user-a")
    reader.extract(Path("a2.pdf"), owner="user-a")
    assert reader._proc.pid == first  # the same owner: the models stay loaded
    reader.extract(Path("b1.pdf"), owner="user-b")
    assert reader._proc.pid != first  # someone else's: a reader that never saw user-a's PDFs


# ---------------------------------------------------------------- the next fresh reader, started ahead (suveryn-tracker#385)

def _spare_pid(reader) -> int:
    thread, box = reader._spare
    thread.join(10)
    return box["reader"][0].pid


def test_the_next_fresh_reader_is_started_while_one_reads_and_takes_over_for_another_owner(reader):
    assert reader._spare is None  # nothing read yet: no second reader
    reader.extract(Path("a1.pdf"), owner="user-a")
    first, spare = reader._proc.pid, _spare_pid(reader)
    assert spare != first
    reader.extract(Path("a2.pdf"), owner="user-a")
    assert (reader._proc.pid, _spare_pid(reader)) == (first, spare)  # the same owner: same reader, the spare waits
    reader.extract(Path("b1.pdf"), owner="user-b")
    assert reader._proc.pid == spare  # someone else's: the spare, which has read nothing
    with pytest.raises(ProcessLookupError):
        os.kill(first, 0)  # the reader that read user-a's documents is gone
    assert _spare_pid(reader) not in (first, spare)  # and the next one is starting


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="prctl is Linux's")
def test_a_reader_is_not_dumpable_so_another_reader_cant_open_its_pipes(reader):
    """The spare and the working reader run as one user. Not dumpable, the spare's /proc/<pid>/fd belongs to root:
    the working reader can't write a forged answer into its pipe (the attack: sandbox test on the GPU machine)."""
    with pytest.raises(ExtractionFailed, match="dumpable 0"):
        reader.extract(Path("dumpable.pdf"), owner="user-a")
    pid = _spare_pid(reader)
    assert os.stat(f"/proc/{pid}/fd").st_uid == 0 and os.stat(f"/proc/{reader._proc.pid}/fd").st_uid == 0


def test_the_working_reader_gets_its_document_only_once_the_spare_is_not_dumpable(reader, monkeypatch, caplog):
    order = []
    real = IsolatedExtractor._prepare_spare
    def prepare(self):
        real(self)
        order.append(("spare locked", bool(self._spare and self._spare[1].get("locked"))))
    monkeypatch.setattr(IsolatedExtractor, "_prepare_spare", prepare)
    reader.extract(Path("a1.pdf"), owner="user-a")
    assert order == [("spare locked", True)]  # _prepare_spare returns before the document is written

    # a spare that doesn't say it is locked in time is dropped; the document is read all the same
    from suveryn_rag import isolation
    reader.close()
    monkeypatch.setattr(isolation, "LOCK_TIMEOUT_S", 0.2)
    def never_locks(self, started=None):
        time.sleep(1)
        raise ExtractionFailed("the document reader didn't start: it stopped")
    monkeypatch.setattr(IsolatedExtractor, "_launch", never_locks)
    with caplog.at_level("WARNING", logger="suveryn.rag"):
        reader._prepare_spare()
    assert reader._spare is None
    assert "spare document reader didn't say it was locked" in caplog.text  # seen, not silent


def test_a_spare_starts_only_beside_a_reader_that_has_read_nothing(reader):
    reader.extract(Path("a1.pdf"), owner="user-a")
    reader._drop_spare()  # e.g. it didn't say it was locked in time
    reader.extract(Path("a2.pdf"), owner="user-a")
    assert reader._spare is None  # not beside a reader that has read a document: it could reach the spare
    reader.extract(Path("b1.pdf"), owner="user-b")
    assert reader._spare is not None  # beside the fresh reader, before b1 was sent to it


def test_a_spare_killed_as_it_takes_over_is_replaced_and_the_document_read(reader, monkeypatch):
    reader.extract(Path("a1.pdf"), owner="user-a")
    real = IsolatedExtractor._take_spare
    def killed_just_after(self):
        took = real(self)
        os.killpg(self._proc.pid, signal.SIGKILL)
        self._proc.wait()  # the write that follows fails for certain
        return took
    monkeypatch.setattr(IsolatedExtractor, "_take_spare", killed_just_after)
    assert reader.extract(Path("b1.pdf"), owner="user-b").pages == 1


def test_a_spare_stopped_while_waiting_goes_on_when_it_takes_over(reader):
    reader.extract(Path("a1.pdf"), owner="user-a")
    os.kill(_spare_pid(reader), signal.SIGSTOP)  # what a reader a document took over could do to it
    start = time.monotonic()
    assert reader.extract(Path("b1.pdf"), owner="user-b").pages == 1
    assert time.monotonic() - start < 20  # not the time-out (600 s)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="/proc is Linux's")
def test_programs_a_reader_starts_dont_get_its_pipes(reader):
    """A program a library runs is dumpable again: with the request pipe as its stdin, another reader could reach
    the spare through it (Inspector Clauseau, #385). The reader keeps its pipes on private, non-inherited copies."""
    with pytest.raises(ExtractionFailed, match="reader /dev/null child /dev/null"):
        reader.extract(Path("stdin.pdf"), owner="user-a")


def test_a_spare_stopped_while_still_loading_goes_on_when_it_takes_over(tmp_path, monkeypatch):
    monkeypatch.setenv("SUVERYN_FAKE_SPARE_LOADING_S", "2")
    r = IsolatedExtractor(RagSettings(work_dir=tmp_path), command=FAKE, timeout_s=10)
    try:
        r.extract(Path("a1.pdf"), owner="user-a")  # the spare said it is locked and is now "loading" for 2 s
        thread, box = r._spare
        os.kill(box["proc"].pid, signal.SIGSTOP)
        start = time.monotonic()
        assert r.extract(Path("b1.pdf"), owner="user-b").pages == 1
        assert time.monotonic() - start < 20  # its loading (2 s), not the start-up time-out (600 s)
    finally:
        r.close()


def test_a_spare_that_died_or_didnt_start_is_not_used(reader, monkeypatch):
    reader.extract(Path("a1.pdf"), owner="user-a")
    dead = _spare_pid(reader)
    os.kill(dead, signal.SIGKILL)
    reader.extract(Path("b1.pdf"), owner="user-b")
    assert reader._proc.pid != dead and reader.extract(Path("b2.pdf"), owner="user-b").pages == 1

    reader.close()
    def fails(self, started=None):
        raise ExtractionFailed("the document reader didn't start: it stopped")
    monkeypatch.setattr(IsolatedExtractor, "_launch", fails)
    reader._prepare_spare()
    assert not reader._take_spare()  # the caller then starts one the usual way


def test_a_cancelled_or_crashed_document_hands_over_to_the_spare(reader):
    reader.extract(Path("a1.pdf"), owner="user-a")
    spare = _spare_pid(reader)
    with pytest.raises(ExtractionFailed):
        reader.extract(Path("crash.pdf"), owner="user-a")
    assert reader.extract(Path("a2.pdf"), owner="user-a").pages == 1 and reader._proc.pid == spare


def test_closing_while_the_spare_loads_stops_it_without_a_warning(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("SUVERYN_FAKE_SPARE_LOADING_S", "5")
    r = IsolatedExtractor(RagSettings(work_dir=tmp_path), command=FAKE, timeout_s=10)
    r.extract(Path("a1.pdf"), owner="user-a")
    pid = r._spare[1]["proc"].pid
    with caplog.at_level("WARNING", logger="suveryn.rag"):
        r.close()
    with pytest.raises(ProcessLookupError):
        os.kill(pid, 0)
    assert "spare document reader" not in caplog.text  # stopped by the gateway: nothing went wrong


def test_closing_stops_the_spare_too(reader):
    reader.extract(Path("a1.pdf"), owner="user-a")
    spare = _spare_pid(reader)
    reader.close()
    with pytest.raises(ProcessLookupError):
        os.kill(spare, 0)


def test_without_a_spare_readers_start_only_when_needed(tmp_path):
    r = IsolatedExtractor(RagSettings(work_dir=tmp_path, extract_spare=False), command=FAKE, timeout_s=3)
    try:
        first = r._proc.pid
        r.extract(Path("a1.pdf"), owner="user-a")
        assert r._spare is None
        r.extract(Path("b1.pdf"), owner="user-b")
        assert r._proc.pid != first and r._spare is None
    finally:
        r.close()


def test_the_spare_setting(monkeypatch):
    assert RagSettings.from_env().extract_spare
    monkeypatch.setenv("SUVERYN_EXTRACT_SPARE", "off")
    assert not RagSettings.from_env().extract_spare


def test_a_reader_clears_the_work_folder_on_its_first_document_not_at_its_start():
    """A spare starts while another reader works in the same folder: clearing it then would delete that reader's
    OCR files mid-document. It clears on its first document, when the reader before it has been killed."""
    import io

    from suveryn_rag.isolation import serve

    events = []
    def extract(pdf, watch=None):
        events.append(f"read {pdf.name}")
        raise ValueError("not a real reader")
    requests = io.BytesIO(b'{"file": "a.pdf"}\n{"file": "b.pdf"}\n')
    answers = io.BytesIO()
    serve(extract, requests, answers, before_first=lambda: events.append("clear"))
    assert events == ["clear", "read a.pdf", "read b.pdf"]
    assert answers.getvalue().startswith(b'{"ready": true}')
    serve(extract, io.BytesIO(b""), io.BytesIO(), before_first=lambda: events.append("clear again"))
    assert "clear again" not in events  # a spare never used clears nothing


def test_a_reader_without_a_sandbox_is_refused_unless_asked_for(tmp_path, monkeypatch):
    monkeypatch.setattr(IsolatedExtractor, "_start", lambda self: None)
    with pytest.raises(RuntimeError, match="needs a sandbox"):
        IsolatedExtractor(RagSettings(work_dir=tmp_path))
    IsolatedExtractor(RagSettings(work_dir=tmp_path, extract_wrapper="bwrap --unshare-net"))
    IsolatedExtractor(RagSettings(work_dir=tmp_path, extract_unsandboxed=True))  # development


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


def test_the_reader_works_in_its_own_folder(tmp_path, monkeypatch):
    import json
    import os
    import tempfile

    from suveryn_rag.isolation import clear_leftovers, own_workspace

    monkeypatch.setattr(IsolatedExtractor, "_start", lambda self: None)
    r = IsolatedExtractor(RagSettings(work_dir=tmp_path / "gateway", extract_work_dir=tmp_path / "reader", extract_unsandboxed=True))
    assert json.loads(r._command[-1])["work_dir"] == str(tmp_path / "reader")

    reader = tmp_path / "reader"
    (reader / "doc-left-by-a-killed-reader").mkdir(parents=True)
    monkeypatch.setenv("TMPDIR", str(tmp_path / "gateway-private-tmp"))
    monkeypatch.setattr(tempfile, "tempdir", None)
    own_workspace(reader)
    assert os.environ["TMPDIR"] == str(reader) and tempfile.gettempdir() == str(reader)
    assert list(reader.glob("doc-*")) and (reader.stat().st_mode & 0o777) == 0o700  # not at start: a spare (#374)
    clear_leftovers(reader)
    assert not list(reader.glob("doc-*"))


# ---------------------------------------------------------------------- progress, cancelling, reasons (chat-ui.md §5)

from suveryn_rag.reading import Cancelled, Progress, Watch


def test_progress_comes_through_page_by_page_before_the_answer(reader, tmp_path):
    seen: list[Progress] = []
    ex = reader.extract(Path("progress.pdf"), watch=Watch(report=seen.append))
    assert [(p.step, p.done, p.total) for p in seen] == [("ocr", 1, 3), ("ocr", 2, 3), ("ocr", 3, 3), ("layout", None, 3)]
    assert ex.pages == 1  # and the answer still arrives whole
    assert reader.extract(Path("next.pdf")).pages == 1  # nothing left over for the next document


def test_a_cancelled_document_stops_the_reader_at_once_and_the_next_one_is_read(reader, tmp_path):
    asked = {"stop": False}
    seen: list[Progress] = []

    def report(p):
        seen.append(p)
        asked["stop"] = p.step == "layout"  # the person cancels once reading has started

    started = time.monotonic()
    with pytest.raises(Cancelled):
        reader.extract(Path("slow.pdf"), watch=Watch(report=report, cancelled=lambda: asked["stop"]))
    assert time.monotonic() - started < 3  # not the minute "slow" would take
    assert reader.extract(Path("after.pdf")).pages == 1


def test_a_reason_comes_with_its_code_and_numbers(reader, tmp_path):
    with pytest.raises(ExtractionFailed) as e:
        reader.extract(Path("locked.pdf"))
    assert e.value.code == "document.password_protected" and str(e.value) == "the PDF is protected with a password"
    with pytest.raises(ExtractionFailed) as e:
        reader.extract(Path("big.pdf"))
    assert e.value.code == "document.pages_too_many" and e.value.detail == {"pages": 900, "max": 500}
    with pytest.raises(ExtractionFailed) as e:
        reader.extract(Path("env.pdf"))
    assert e.value.code == "document.unreadable"  # a reason with no code of its own: the generic one
    with pytest.raises(ExtractionFailed) as e:
        reader.extract(Path("crash.pdf"))
    assert e.value.code == "document.damaged"


def test_malformed_progress_from_the_reader_is_ignored():
    from suveryn_rag.isolation import _progress_from_json
    assert _progress_from_json({"step": "ocr", "done": 2, "total": 9}) == Progress("ocr", 2, 9)
    assert _progress_from_json({"step": "rm -rf", "done": 1}) is None
    assert _progress_from_json({"step": "ocr", "done": "2", "total": -1}) == Progress("ocr", None, None)
    assert _progress_from_json(["ocr"]) is None


def test_line_positions_from_the_reader_are_taken_only_in_their_shape():
    """suveryn-tracker#349: where each line is drawn crosses from the reader to the gateway. Anything not in the
    shape line_boxes makes is no positions at all: the reading-order check then leaves the pages alone."""
    from suveryn_rag.isolation import _boxes
    assert _boxes([[[1, 2, 3, 4], None], []]) == [[(1.0, 2.0, 3.0, 4.0), None], []]
    for bad in ("boxes", [[[1, 2, 3]]], [[["a", 2, 3, 4]]], [["x"]], {"page": 1}):
        assert _boxes(bad) == []
