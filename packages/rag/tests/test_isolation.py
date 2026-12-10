"""suveryn-tracker#15: uploaded PDFs are read in a separate process without the gateway's secrets.

The reader here is ``fake_reader.py`` (the real reader loop with a fake extraction), so no models
are needed; test_e2e.py runs the real one on the GPU machine.
"""

import sys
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

    from suveryn_rag.isolation import own_workspace

    monkeypatch.setattr(IsolatedExtractor, "_start", lambda self: None)
    r = IsolatedExtractor(RagSettings(work_dir=tmp_path / "gateway", extract_work_dir=tmp_path / "reader", extract_unsandboxed=True))
    assert json.loads(r._command[-1])["work_dir"] == str(tmp_path / "reader")

    reader = tmp_path / "reader"
    (reader / "doc-left-by-a-killed-reader").mkdir(parents=True)
    monkeypatch.setenv("TMPDIR", str(tmp_path / "gateway-private-tmp"))
    monkeypatch.setattr(tempfile, "tempdir", None)
    own_workspace(reader)
    assert os.environ["TMPDIR"] == str(reader) and tempfile.gettempdir() == str(reader)
    assert not list(reader.glob("doc-*")) and (reader.stat().st_mode & 0o777) == 0o700


# ---------------------------------------------------------------------- progress, cancelling, reasons (chat-ui.md §5)
import time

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
