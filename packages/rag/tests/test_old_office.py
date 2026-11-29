"""Old Office files (.doc, .xls, .ppt) read through LibreOffice (``suveryn_rag.old_office``, suveryn-tracker#289).

The fixtures are LibreOffice's own .doc, .xls and .ppt of the fictional deed.odt, prices.ods and deck.odp beside
them, and protected.doc and protected.xls the same saved with a password. Each must read exactly as its original.
Needs LibreOffice (``soffice``): skipped without it, except where SUVERYN_REQUIRE_LIBREOFFICE is set (CI's reader
job), where a missing LibreOffice fails the test instead of hiding it."""

import os
import shutil
from dataclasses import replace
from pathlib import Path

import pytest

from suveryn_rag import formats, old_office
from suveryn_rag.reading import Unreadable

FIXTURES = Path(__file__).parent / "fixtures"
LIMIT = 1500
HAVE = shutil.which(os.environ.get("SUVERYN_SOFFICE", "soffice")) is not None
needs_libreoffice = pytest.mark.skipif(not HAVE and not os.environ.get("SUVERYN_REQUIRE_LIBREOFFICE"),
                                       reason="LibreOffice (soffice) not installed")


def as_read(reading) -> list:
    return [(p.text, p.headings, p.place, p.page) for p in reading.passages]


def test_old_office_files_are_kinds_of_their_own_checked_as_compound_files():
    assert [formats.kind_of(n) for n in ("a.doc", "b.XLS", "c.ppt")] == ["doc", "xls", "ppt"]
    assert formats.OLD_OFFICE_KINDS == set(old_office.MODERN)
    ole = (FIXTURES / "deed.doc").read_bytes()[:formats.HEAD_BYTES]
    assert all(formats.looks_like(kind, ole) for kind in ("doc", "xls", "ppt"))
    assert not formats.looks_like("doc", b"PK\x03\x04") and not formats.looks_like("xls", b"%PDF-1.7")
    assert formats.content_type(b"", "doc") == "application/msword"
    assert formats.content_type(b"", "xls") == "application/vnd.ms-excel"
    assert formats.content_type(b"", "ppt") == "application/vnd.ms-powerpoint"


def test_a_protected_old_office_file_is_told_from_an_open_one():
    assert old_office.protected(FIXTURES / "protected.doc", "doc") and not old_office.protected(FIXTURES / "deed.doc", "doc")
    assert old_office.protected(FIXTURES / "protected.xls", "xls") and not old_office.protected(FIXTURES / "prices.xls", "xls")
    assert not old_office.protected(FIXTURES / "deck.ppt", "ppt")
    assert not old_office.protected(FIXTURES / "deck.pptx", "doc")  # not a compound file: LibreOffice says it is damaged


@needs_libreoffice
@pytest.mark.parametrize("old, original", [("deed.doc", "deed.odt"), ("prices.xls", "prices.ods"), ("deck.ppt", "deck.odp")])
def test_an_old_office_file_reads_as_its_original(tmp_path, old, original):
    kind = formats.kind_of(old)
    converted = old_office.convert(FIXTURES / old, kind, tmp_path)
    assert converted.parent.parent == tmp_path and converted.suffix == f".{old_office.MODERN[kind]}"
    got = formats.read(converted, old_office.MODERN[kind], LIMIT)
    want = formats.read(FIXTURES / original, formats.kind_of(original), LIMIT)
    assert as_read(got) == as_read(want) and got.pages == want.pages  # sections, cell ranges, slides as pages


@needs_libreoffice
def test_protected_damaged_and_missing_libreoffice_each_say_so(tmp_path, monkeypatch):
    for name, kind in [("protected.doc", "doc"), ("protected.xls", "xls")]:
        with pytest.raises(Unreadable) as e:
            old_office.convert(FIXTURES / name, kind, tmp_path / name)
        assert e.value.code == "document.password_protected"
    damaged = tmp_path / "cut.doc"
    damaged.write_bytes((FIXTURES / "deed.doc").read_bytes()[:3000])
    (tmp_path / "w").mkdir()
    with pytest.raises(Unreadable) as e:
        old_office.convert(damaged, "doc", tmp_path / "w")
    assert e.value.code == "document.damaged"
    monkeypatch.setenv("SUVERYN_SOFFICE", "no-such-libreoffice")
    with pytest.raises(Unreadable) as e:
        old_office.convert(FIXTURES / "deed.doc", "doc", tmp_path)
    assert e.value.code == "document.unsupported"


@needs_libreoffice
def test_the_reader_reads_an_old_office_file_and_leaves_nothing_in_its_work_directory(tmp_path):
    from suveryn_rag.config import RagSettings
    from suveryn_rag.extract import Extractor

    settings = replace(RagSettings(), work_dir=tmp_path / "work")
    upload = tmp_path / "upload.xls"
    upload.write_bytes((FIXTURES / "prices.xls").read_bytes())
    ex = Extractor.__new__(Extractor)  # the old-Office path needs no models
    ex.settings = settings
    result = ex.extract(upload)
    assert [p.place for p in result.passages] == ["Prices!A1:D10", "'Price list'!A2:B2"]
    assert upload.read_bytes() == (FIXTURES / "prices.xls").read_bytes()  # the upload is only read
    assert not any((tmp_path / "work").rglob("*"))
