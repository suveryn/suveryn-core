"""Old Office files (suveryn-tracker#289): .doc and .ppt through LibreOffice (``suveryn_rag.old_office``), .xls read as
stored (``formats.read_xls``).

The fixtures are LibreOffice's own .doc, .xls and .ppt of the fictional deed.odt, prices.ods and deck.odp beside
them; protected.doc and protected.xls the same saved with a password; formula.xls a fictional sum. Each must read
exactly as its original. LibreOffice can't save a protected .ppt, so none is tested. The LibreOffice tests need
``soffice``: skipped without it, except where SUVERYN_REQUIRE_LIBREOFFICE is set (CI's reader job), where a missing
LibreOffice, or a missing network namespace, fails them instead of hiding it."""

import http.server
import os
import shutil
import struct
import threading
import time
import zipfile
from dataclasses import replace
from pathlib import Path

import pytest

from suveryn_rag import formats, old_office
from suveryn_rag.reading import Unreadable

FIXTURES = Path(__file__).parent / "fixtures"
LIMIT = 1500
REQUIRED = bool(os.environ.get("SUVERYN_REQUIRE_LIBREOFFICE"))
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
    monkeypatch.setattr(old_office, "without_network", lambda: [])  # no network namespace can be made here
    monkeypatch.delenv("SUVERYN_READER_OFFLINE", raising=False)
    (tmp_path / "x").mkdir()
    with pytest.raises(Unreadable) as e:
        old_office.convert(FIXTURES / "deed.doc", "doc", tmp_path / "x")
    assert e.value.code == "document.converter_unavailable"  # never with a network nobody vouched for
    assert not any((tmp_path / "x").iterdir())  # refused before LibreOffice runs
    monkeypatch.setenv("SUVERYN_READER_OFFLINE", "0")  # only "1" vouches: a "0" meant no
    with pytest.raises(Unreadable) as e:
        old_office.convert(FIXTURES / "deed.doc", "doc", tmp_path / "x")
    assert e.value.code == "document.converter_unavailable"
    monkeypatch.setenv("SUVERYN_SOFFICE", "no-such-libreoffice")
    with pytest.raises(Unreadable) as e:
        old_office.convert(FIXTURES / "deed.doc", "doc", tmp_path)
    assert e.value.code == "document.converter_unavailable"  # a part of the installation, not the file


@needs_libreoffice
def test_a_picture_a_document_links_to_on_the_web_is_never_fetched(tmp_path):
    """A .doc can name a picture by its web address; LibreOffice would fetch it while converting. It runs without a
    network, so the server below must hear nothing."""
    if REQUIRED:
        assert old_office.without_network(), "CI's reader job must be able to run LibreOffice without a network"
    elif not old_office.without_network():
        pytest.skip("no network namespace can be made here")
    heard = []

    class Listener(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802 - the standard library's name
            heard.append(self.path)
            self.send_response(404)
            self.end_headers()
        do_HEAD = do_OPTIONS = do_GET  # noqa: N815

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Listener)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/linked.png"
        # a .docx whose only picture is linked by address (TargetMode External), saved as .doc by LibreOffice itself
        docx = tmp_path / "linked.docx"
        with zipfile.ZipFile(FIXTURES / "marked-answer.docx") as src, zipfile.ZipFile(docx, "w") as dst:
            for item in src.infolist():
                data = src.read(item.filename)
                if item.filename == "word/_rels/document.xml.rels":
                    data = data.replace(b"</Relationships>", (
                        f'<Relationship Id="rIdWeb" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/image" '
                        f'Target="{url}" TargetMode="External"/></Relationships>').encode())
                if item.filename == "word/document.xml":
                    picture = ('<w:p><w:r><w:drawing><wp:inline xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing">'
                               '<wp:extent cx="914400" cy="914400"/><wp:docPr id="9" name="Linked"/>'
                               '<a:graphic xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"><a:graphicData '
                               'uri="http://schemas.openxmlformats.org/drawingml/2006/picture"><pic:pic '
                               'xmlns:pic="http://schemas.openxmlformats.org/drawingml/2006/picture"><pic:nvPicPr><pic:cNvPr id="9" name="Linked"/>'
                               '<pic:cNvPicPr/></pic:nvPicPr><pic:blipFill><a:blip xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
                               'r:link="rIdWeb"/></pic:blipFill><pic:spPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="914400" cy="914400"/></a:xfrm>'
                               '<a:prstGeom prst="rect"/></pic:spPr></pic:pic></a:graphicData></a:graphic></wp:inline></w:drawing></w:r></w:p>')
                    data = data.replace(b"<w:body>", b"<w:body>" + picture.encode(), 1)
                dst.writestr(item, data)
        (tmp_path / "make").mkdir()
        doc = convert_with_filter(docx, tmp_path / "make", "doc:MS Word 97", allow_network=True)
        assert heard, "the test's own .doc doesn't link to the server: it would prove nothing"
        heard.clear()
        (tmp_path / "read").mkdir()
        old_office.convert(doc, "doc", tmp_path / "read")
        time.sleep(0.5)
        assert heard == []
    finally:
        server.shutdown()


def convert_with_filter(path: Path, work: Path, target: str, allow_network: bool) -> Path:
    """LibreOffice saving ``path`` in another format, with the network (to make the test's own linked .doc)."""
    import subprocess
    profile = work / "profile"
    subprocess.run([shutil.which(os.environ.get("SUVERYN_SOFFICE", "soffice")), "--headless", "--norestore",
                    f"-env:UserInstallation={profile.as_uri()}", "--convert-to", target, "--outdir", str(work), str(path)],
                   check=True, capture_output=True, timeout=180, env={**os.environ, "HOME": str(work)})
    return work / (path.stem + "." + target.split(":")[0])


def test_a_conversion_over_its_time_limit_is_stopped_with_everything_it_started(tmp_path, monkeypatch):
    """A stand-in for LibreOffice that starts a child and both wait: the time limit kills both."""
    stand_in = tmp_path / "soffice"
    marker = tmp_path / "child.pid"
    stand_in.write_text(f"#!/bin/sh\nsleep 600 &\necho $! > {marker}\nwait\n")
    stand_in.chmod(0o700)
    monkeypatch.setenv("SUVERYN_SOFFICE", str(stand_in))
    monkeypatch.setenv("SUVERYN_READER_OFFLINE", "1")  # the stand-in needs no namespace to show the time limit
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

    settings = replace(RagSettings(), work_dir=tmp_path / "work")
    ex = Extractor.__new__(Extractor)  # the old-Office paths need no models
    ex.settings = settings
    for name in ("deck.ppt", "prices.xls"):
        upload = tmp_path / f"upload-{name}"
        upload.write_bytes((FIXTURES / name).read_bytes())
        result = ex.extract(upload)
        assert result.passages and upload.read_bytes() == (FIXTURES / name).read_bytes()  # the upload is only read
    assert result.passages[0].place == "Prices!A1:D10"
    assert not any((tmp_path / "work").rglob("*"))
