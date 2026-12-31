"""Old Office files (suveryn-tracker#289): .doc and .ppt through LibreOffice (``suveryn_rag.old_office``), .xls read as
stored (``formats.read_xls``).

The fixtures are LibreOffice's own .doc, .xls and .ppt of the fictional deed.odt, prices.ods and deck.odp beside
them; protected.doc and protected.xls the same saved with a password; formula.xls a fictional sum; linked.doc a
picture linked on the web. Each must read
exactly as its original. LibreOffice can't save a protected .ppt, so none is tested. The LibreOffice tests need
``soffice``: skipped without it, except where SUVERYN_REQUIRE_LIBREOFFICE is on (CI's reader job), where a missing
LibreOffice, or a missing network namespace, fails them instead of hiding it."""

import http.server
import os
import shutil
import struct
import threading
import time
from pathlib import Path

import pytest

from suveryn_harness import libreoffice
from suveryn_harness.settings import switch_is_on
from suveryn_rag import formats, old_office
from suveryn_rag.reading import Unreadable

FIXTURES = Path(__file__).parent / "fixtures"
LIMIT = 1500
REQUIRED = switch_is_on("SUVERYN_REQUIRE_LIBREOFFICE")
HAVE = shutil.which(os.environ.get("SUVERYN_SOFFICE", "soffice")) is not None
needs_libreoffice = pytest.mark.skipif(not HAVE and not REQUIRED, reason="LibreOffice (soffice) not installed")


def as_read(reading) -> list:
    return [(p.text, p.headings, p.place, p.page) for p in reading.passages]


def test_old_office_files_are_kinds_of_their_own_checked_as_compound_files():
    assert [formats.kind_of(n) for n in ("a.doc", "b.XLS", "c.ppt")] == ["doc", "xls", "ppt"]
    assert formats.OLD_OFFICE_KINDS == set(old_office.MODERN) == {"doc", "ppt"}  # .xls is read, not converted
    ole = (FIXTURES / "deed.doc").read_bytes()[:formats.HEAD_BYTES]
    assert all(formats.looks_like(kind, ole) for kind in ("doc", "xls", "ppt"))
    assert not formats.looks_like("doc", b"PK\x03\x04") and not formats.looks_like("xls", b"%PDF-1.7")
    assert [formats.content_type(b"", k) for k in ("doc", "xls", "ppt")] == \
        ["application/msword", "application/vnd.ms-excel", "application/vnd.ms-powerpoint"]


def test_an_old_excel_file_reads_as_its_original_its_values_as_stored(tmp_path):
    assert as_read(formats.read(FIXTURES / "prices.xls", "xls", LIMIT)) == as_read(formats.read(FIXTURES / "prices.ods", "ods", LIMIT))
    # formula.xls: B2 is =A2*2 with A2 = 21. Its stored result is changed to 41: what Excel last saved is read, not
    # a recalculation (LibreOffice would say 42; a TODAY() would say the day it was read).
    import olefile
    data = (FIXTURES / "formula.xls").read_bytes()
    path = tmp_path / "formula.xls"
    path.write_bytes(data)
    with olefile.OleFileIO(str(path), write_mode=True) as ole:
        book = bytearray(ole.openstream("Workbook").read())
        at = 0
        while at + 4 <= len(book):
            record, length = struct.unpack("<HH", book[at:at + 4])
            if record == 0x0006:  # FORMULA: row, column, format, then the stored result as a double
                assert struct.unpack("<d", book[at + 10:at + 18])[0] == 42.0
                book[at + 10:at + 18] = struct.pack("<d", 41.0)
            at += 4 + length
        ole.write_stream("Workbook", bytes(book))
    assert as_read(formats.read(path, "xls", LIMIT)) == [("| Base | Twice |\n| 21 | 41 |", [], "Sums!A1:B2", None)]


def test_a_sparse_old_excel_sheet_is_read_by_its_filled_cells_not_its_corners():
    """sparse.xls: one sheet with only A1 and IV60000 filled. Padding every row to the widest would read 15 million
    cells from 5 kilobytes; each row is as long as its own last cell."""
    import time as clock
    start = clock.perf_counter()
    reading = formats.read(FIXTURES / "sparse.xls", "xls", LIMIT)
    assert clock.perf_counter() - start < 3
    assert reading.passages[0].text.startswith("| Corner |") and reading.passages[-1].text.rstrip().endswith("| Far |")


def test_a_protected_or_damaged_old_file_says_so(tmp_path):
    assert old_office.protected(FIXTURES / "protected.doc", "doc") and not old_office.protected(FIXTURES / "deed.doc", "doc")
    assert not old_office.protected(FIXTURES / "deck.ppt", "ppt")
    assert not old_office.protected(FIXTURES / "deck.pptx", "doc")  # not a compound file: LibreOffice says it is damaged
    with pytest.raises(Unreadable) as e:
        formats.read(FIXTURES / "protected.xls", "xls", LIMIT)
    assert e.value.code == "document.password_protected"
    cut = tmp_path / "cut.xls"
    cut.write_bytes((FIXTURES / "prices.xls").read_bytes()[:2000])
    with pytest.raises(Unreadable) as e:
        formats.read(cut, "xls", LIMIT)
    assert e.value.code == "document.damaged"


@needs_libreoffice
@pytest.mark.parametrize("old, original", [("deed.doc", "deed.odt"), ("deck.ppt", "deck.odp")])
def test_an_old_word_or_powerpoint_file_reads_as_its_original(tmp_path, old, original):
    kind = formats.kind_of(old)
    converted = old_office.convert(FIXTURES / old, kind, tmp_path)
    assert converted.parent.parent == tmp_path and converted.suffix == f".{old_office.MODERN[kind]}"
    got = formats.read(converted, old_office.MODERN[kind], LIMIT)
    want = formats.read(FIXTURES / original, formats.kind_of(original), LIMIT)
    assert as_read(got) == as_read(want) and got.pages == want.pages  # sections, slides as pages


@needs_libreoffice
def test_protected_damaged_and_missing_libreoffice_each_say_so(tmp_path, monkeypatch):
    with pytest.raises(Unreadable) as e:
        old_office.convert(FIXTURES / "protected.doc", "doc", tmp_path)
    assert e.value.code == "document.password_protected"
    damaged = tmp_path / "cut.doc"
    damaged.write_bytes((FIXTURES / "deed.doc").read_bytes()[:3000])
    (tmp_path / "w").mkdir()
    with pytest.raises(Unreadable) as e:
        old_office.convert(damaged, "doc", tmp_path / "w")
    assert e.value.code == "document.damaged"
    monkeypatch.setattr(libreoffice, "network_refused", lambda: False)  # the reader can reach a network
    monkeypatch.setattr(libreoffice, "without_network", lambda seconds: [])  # and no network namespace can be made here
    (tmp_path / "x").mkdir()
    with pytest.raises(Unreadable) as e:
        old_office.convert(FIXTURES / "deed.doc", "doc", tmp_path / "x")
    assert e.value.code == "document.converter_unavailable"  # never with a network
    assert not any((tmp_path / "x").iterdir())  # refused before LibreOffice runs
    monkeypatch.setenv("SUVERYN_SOFFICE", "no-such-libreoffice")
    with pytest.raises(Unreadable) as e:
        old_office.convert(FIXTURES / "deed.doc", "doc", tmp_path)
    assert e.value.code == "document.converter_unavailable"  # a part of the installation, not the file


@needs_libreoffice
def test_a_picture_a_document_links_to_on_the_web_is_never_fetched(tmp_path):
    """fixtures/linked.doc names a picture by its web address (http://127.0.0.1:8765/linked.png, a Word INCLUDEPICTURE
    field), made by LibreOffice from a fictional .docx; LibreOffice with a network fetches it while converting (seen
    when the fixture was made). It runs without a network, so the server below must hear nothing."""
    if REQUIRED:
        assert libreoffice.without_network(10), "CI's reader job must be able to run LibreOffice without a network"
    elif not libreoffice.without_network(10):
        pytest.skip("no network namespace can be made here")
    assert b"http://127.0.0.1:8765/linked.png" in (FIXTURES / "linked.doc").read_bytes()  # what the test is about
    heard = []

    class Listener(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - the standard library's name
            heard.append(self.path)
            self.send_response(404)
            self.end_headers()
        do_HEAD = do_OPTIONS = do_GET  # noqa: N815

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 8765), Listener)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        # the namespace itself cuts the network: the server is reached without it and not through it, whatever
        # LibreOffice does with a link (CI's -nogui packages may not fetch one at all)
        import subprocess
        import sys
        reach = [sys.executable, "-c", "import socket; socket.create_connection(('127.0.0.1', 8765), 5).close()"]
        assert subprocess.run(reach, capture_output=True, timeout=30).returncode == 0
        assert subprocess.run([*libreoffice.without_network(10), *reach], capture_output=True, timeout=30).returncode != 0
        heard.clear()
        old_office.convert(FIXTURES / "linked.doc", "doc", tmp_path)
        time.sleep(0.5)
        assert heard == []
    finally:
        server.shutdown()
        server.server_close()


def test_core_checks_the_network_itself_and_never_runs_libreoffice_with_one(tmp_path, monkeypatch):
    """suveryn-tracker#297: no setting says the reader is offline; core checks. Every network socket refused (the
    appliance's sandbox) runs LibreOffice as it is; any one allowed runs it in a namespace; allowed and no namespace
    refuses."""
    import errno
    import socket as sockets
    real = sockets.socket
    namespace = ["unshare", "--net", "--map-root-user"]
    monkeypatch.setattr(libreoffice, "without_network", lambda seconds: namespace)

    def sockets_that(answer):
        """socket.socket, with each network family and kind answered by ``answer``: an errno raises it, None opens."""
        class Opened:  # a socket opened, whatever this machine itself allows
            def close(self):
                pass

        def make(family=sockets.AF_INET, kind=sockets.SOCK_STREAM, *args):
            if family in (sockets.AF_INET, sockets.AF_INET6):
                code = answer(family, kind)
                if code is not None:
                    raise OSError(code, "refused")
                return Opened()
            return real(family, kind, *args)
        return make

    cases = [  # (what each network socket answers, whether that is proof of no network)
        (lambda f, k: errno.EACCES, True),  # as the appliance's seccomp filter answers
        (lambda f, k: errno.EPERM, True),
        (lambda f, k: errno.EAFNOSUPPORT, True),  # as systemd's RestrictAddressFamilies answers
        (lambda f, k: errno.EAFNOSUPPORT if f == sockets.AF_INET6 else errno.EACCES, True),  # a kernel without IPv6
        (lambda f, k: errno.EMFILE, False),  # too many files open: no proof
        (lambda f, k: None if f == sockets.AF_INET6 else errno.EACCES, False),  # IPv6 left open
        (lambda f, k: None if f == sockets.AF_INET else errno.EACCES, False),  # IPv4 left open
        (lambda f, k: None if k == sockets.SOCK_DGRAM else errno.EACCES, False),  # UDP left open: name lookups
        (lambda f, k: None, False),  # a machine with a network
    ]
    for answer, refused in cases:
        monkeypatch.setattr(sockets, "socket", sockets_that(answer))
        assert libreoffice.network_refused() is refused, cases.index((answer, refused))  # which case failed
        assert libreoffice.no_network_prefix(10) == ([] if refused else namespace)
    monkeypatch.setattr(sockets, "socket", real)
    monkeypatch.setattr(libreoffice, "without_network", lambda seconds: [])
    with pytest.raises(libreoffice.Unavailable):
        libreoffice.no_network_prefix(10)
    assert "SUVERYN_READER_OFFLINE" not in Path(libreoffice.__file__).read_text()  # no setting to trust

    # what convert() runs: LibreOffice itself where every socket is refused, through the namespace where not
    import subprocess
    run = []

    class Stop(Exception):
        pass

    def popen(command, **kwargs):
        run.append(command)
        raise Stop
    monkeypatch.setattr(libreoffice, "without_network", lambda seconds: namespace)
    monkeypatch.setattr(subprocess, "Popen", popen)
    monkeypatch.setenv("SUVERYN_SOFFICE", "/bin/true")  # convert() only needs a program it can find
    for answer, first in [(lambda f, k: errno.EACCES, "/bin/true"), (lambda f, k: None, "unshare")]:
        monkeypatch.setattr(sockets, "socket", sockets_that(answer))
        work = tmp_path / first.strip("/").replace("/", "-")
        work.mkdir()
        with pytest.raises(Stop):
            old_office.convert(FIXTURES / "deed.doc", "doc", work)
        assert run[-1][0] == first and "--convert-to" in run[-1]


def test_a_conversion_over_its_time_limit_is_stopped_with_everything_it_started(tmp_path, monkeypatch):
    """A stand-in for LibreOffice that starts a child and both wait: the time limit kills both."""
    stand_in = tmp_path / "soffice"
    marker = tmp_path / "child.pid"
    stand_in.write_text(f"#!/bin/sh\nsleep 600 &\necho $! > {marker}\nwait\n")
    stand_in.chmod(0o700)
    monkeypatch.setenv("SUVERYN_SOFFICE", str(stand_in))
    monkeypatch.setattr(libreoffice, "no_network_prefix", lambda seconds: [])  # the stand-in needs no namespace to show the time limit
    monkeypatch.setattr(old_office, "TIMEOUT_S", 1)
    work = tmp_path / "work"
    work.mkdir()
    with pytest.raises(Unreadable) as e:
        old_office.convert(FIXTURES / "deed.doc", "doc", work)
    assert e.value.code == "document.reading_too_slow"
    child = int(marker.read_text())
    time.sleep(0.2)
    assert not Path(f"/proc/{child}").exists() or "Z" in Path(f"/proc/{child}/stat").read_text().split()[2]


@needs_libreoffice
def test_the_reader_reads_an_old_file_and_leaves_nothing_in_its_work_directory(tmp_path):
    from suveryn_rag.config import RagSettings
    from suveryn_rag.extract import Extractor

    settings = RagSettings(work_dir=tmp_path / "work")
    ex = Extractor.__new__(Extractor)  # the old-Office paths need no models
    ex.settings = settings
    for name in ("deck.ppt", "prices.xls"):
        upload = tmp_path / f"upload-{name}"
        upload.write_bytes((FIXTURES / name).read_bytes())
        result = ex.extract(upload)
        assert result.passages and upload.read_bytes() == (FIXTURES / name).read_bytes()  # the upload is only read
    assert result.passages[0].place == "Prices!A1:D10"
    assert not any((tmp_path / "work").rglob("*"))
