"""Word files through LibreOffice (``suveryn_documents.word``, suveryn-tracker#442): the numbers, notes, boxes and fields a
person sees in Word.

contract.docx and contract.doc are one fictional contract, both saved by Word 16; what Word shows was read from the PDF
Word made of it. numbered-styles.docx is numbered through paragraph styles that carry an outline level too, made with
python-docx. The tests need LibreOffice, as ``test_old_office`` says."""

import re
import shutil
import sys
import time
from pathlib import Path

import pytest

docx = pytest.importorskip("docx")
from macro_files import RAN, SECRET, with_macros
from through_libreoffice import needs_libreoffice, read_word
from suveryn_harness.config import LibreOfficeSettings
from suveryn_documents.marks import find_mark
from suveryn_documents.reading import Unreadable

FIXTURES = Path(__file__).parent / "fixtures"
LIMIT = 1500

BEFORE = ["Article 1. Subject of the sale", "1.1 The seller sells the warehouse to the buyer.", "1.2 The warehouse stands in Zone A-12.",
          "Article 2. Price", "2.1 The price is paid in two parts:", "(a) first, an advance of 40.000,00 euro;",
          "(b) then the balance at the deed.", "2.2 A late payment bears interest from the first day.",
          "Footnote one: the interest is 6 percent a year.", "Article 3. Special clauses",
          "(a) This line skips a level: a letter straight under the article.", "3.2 This line comes after the skipped level.",
          "Article 7. Restarted article, set to seven by hand", "7.1 Its first paragraph."]
AFTER = ["Article 8. Back to the first list", "8.1 Its first paragraph.", "A plain line between two numbered ones.",
         "8.2 This one goes on after the plain line."]

REST = {
    "Annexes": ["1. Plan of the plot", "(i) drawn by the surveyor", "2. Soil certificate"],
    "Keys": ["1. Front gate", "2. Side door"],
    "Declarations": [
        "The soil was examined: ☑ yes   ☐ no", "Old form, the building is let: ☒ yes",
        "The seller has shown the permit.", "Endnote: permit number 2026/114.", "The surface follows from:",
        "This paragraph has a text box beside it.", "Condition: the bank agrees before 15 March.", "A line after the text box."],
    "Table with fields": [
        "| Item | Value |", "| Lot | Lot 7, in a field |", "| Buyer | Example Buyer Ltd, a row in a field |",
        "| Handover | 1 June Footnote two, in the table: the keys follow a day later. |"]}


def lines(reading) -> dict[str, list[str]]:
    """The text under each last heading, by paragraph (a table by row)."""
    out: dict[str, list[str]] = {}
    for p in reading.passages:
        out.setdefault(p.headings[-1] if p.headings else "", []).extend(line for line in p.text.split("\n") if line)
    return out


@needs_libreoffice
def test_a_word_file_reads_as_word_shows_it():
    reading = read_word(FIXTURES / "contract.docx", LIMIT)
    said = lines(reading)
    assert said["Main terms"] == BEFORE + AFTER  # a skipped level, a restart, and back to the first list
    assert {k: said[k] for k in REST} == REST
    assert reading.warnings == ["document.equation_unsupported"]


@needs_libreoffice
def test_an_old_word_file_reads_the_same_and_tells_where_libreoffice_counts_differently():
    """Word shows Article 8 after the restarted Article 7; LibreOffice says Article 4 for a .doc. When this fails because
    LibreOffice says 8, the warning can go."""
    reading = read_word(FIXTURES / "contract.doc", LIMIT)
    said = lines(reading)
    assert said["Main terms"][:len(BEFORE)] == BEFORE
    assert said["Main terms"][len(BEFORE)] == "Article 4. Back to the first list"
    assert {k: said[k] for k in REST} == REST
    assert reading.warnings == ["document.equation_unsupported", "document.numbers_unverified"]


@needs_libreoffice
def test_numbers_that_come_from_a_style_with_an_outline_level_are_read():
    reading = read_word(FIXTURES / "numbered-styles.docx", LIMIT)
    text = "\n".join("\n".join([*p.headings, p.text]) for p in reading.passages)
    for line in ("1. Sale", "1.1 The seller sells.", "1.2 The buyer buys.", "(a) in cash", "(b) or by transfer", "2. Price",
                 "2.1 The price is 100 euro.", "2.2 After the plain line."):
        assert line in text
    assert reading.warnings == []


@needs_libreoffice
def test_a_bullet_and_an_empty_numbered_line_add_nothing(tmp_path):
    d = docx.Document()
    d.add_paragraph("a bullet", style="List Bullet")
    d.add_paragraph("", style="List Number")
    d.add_paragraph("numbered", style="List Number")
    d.save(tmp_path / "t.docx")
    assert [p.text for p in read_word(tmp_path / "t.docx", LIMIT).passages] == ["a bullet\n\n2. numbered"]


@needs_libreoffice
def test_a_python_without_libreoffices_module_is_a_missing_part_of_the_installation(monkeypatch):
    monkeypatch.setenv("SUVERYN_SOFFICE_PYTHON", sys.executable)  # the tests' own, which has no uno
    with pytest.raises(Unreadable) as e:
        read_word(FIXTURES / "contract.docx", LIMIT)
    assert e.value.code == "document.converter_unavailable"


# ---------------------------------------------------------------------- made with python-docx: sections, tables, changes
def texts(reading):
    return [(p.headings, p.text, p.place) for p in reading.passages]


def made(tmp_path, build) -> Path:
    d = docx.Document()
    build(d)
    path = tmp_path / "test.docx"
    d.save(path)
    return path


@needs_libreoffice
def test_word_passages_carry_their_section_and_tables_their_rows(tmp_path):
    def build(d):
        d.add_paragraph("Deed of sale", style="Title")
        d.add_paragraph("Before us, the notary.")
        d.add_heading("Article 1. Parties", 1)
        d.add_paragraph("The seller is A. The buyer is B.")
        d.add_heading("Article 2", 1)
        d.add_heading("2.1 Price", 2)
        d.add_paragraph("The price is EUR 300,000.")
        t = d.add_table(rows=3, cols=2)
        for (r, c), v in {(0, 0): "Item", (0, 1): "Amount", (1, 0): "Price", (1, 1): "300,000"}.items():
            t.cell(r, c).text = v
        t.cell(2, 0).merge(t.cell(2, 1)).text = "Paid on signing"
        d.add_heading("2.2 Costs", 2)  # nothing under it: still a passage
        d.add_heading("Article 3. Occupancy", 1)
        d.add_paragraph("Vacant.")

    r = read_word(made(tmp_path, build), LIMIT)
    assert texts(r) == [
        (["Deed of sale"], "Before us, the notary.", None),
        (["Deed of sale", "Article 1. Parties"], "The seller is A. The buyer is B.", None),
        (["Deed of sale", "Article 2", "2.1 Price"], "The price is EUR 300,000.", None),
        (["Deed of sale", "Article 2", "2.1 Price"], "| Item | Amount |\n| Price | 300,000 |\n| Paid on signing |", None),
        (["Deed of sale", "Article 2"], "2.2 Costs", None),
        (["Deed of sale", "Article 3. Occupancy"], "Vacant.", None),
    ]
    assert r.furniture == []


@needs_libreoffice
def test_word_text_in_content_controls_and_tracked_changes(tmp_path):
    from docx.oxml import parse_xml

    w = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'

    def build(d):
        body = d.element.body
        sect = body[-1]
        body.insert(len(body) - 1, parse_xml(
            f'<w:sdt {w}><w:sdtContent><w:p><w:r><w:t>Filled in a content control.</w:t></w:r></w:p></w:sdtContent></w:sdt>'))
        body.insert(len(body) - 1, parse_xml(
            f'<w:p {w}><w:r><w:t xml:space="preserve">Kept </w:t></w:r><w:del w:id="1" w:author="x"><w:r><w:delText>deleted</w:delText></w:r></w:del>'
            f'<w:ins w:id="2" w:author="x"><w:r><w:t>inserted</w:t></w:r></w:ins></w:p>'))
        assert sect is body[-1]

    r = read_word(made(tmp_path, build), LIMIT)
    assert [p.text for p in r.passages] == ["Filled in a content control.\n\nKept inserted"]  # one section: one passage


@needs_libreoffice
def test_a_paragraph_with_an_outline_level_is_a_heading(tmp_path):
    from docx.oxml import parse_xml

    w = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'

    def build(d):
        body = d.element.body
        body.insert(0, parse_xml(f'<w:p {w}><w:pPr><w:outlineLvl w:val="0"/></w:pPr><w:r><w:t>Conditions</w:t></w:r></w:p>'))
        d.add_paragraph("No suspensive conditions.")

    assert texts(read_word(made(tmp_path, build), LIMIT)) == [(["Conditions"], "No suspensive conditions.", None)]


@needs_libreoffice
def test_word_footers_are_furniture_where_the_mark_is_found(tmp_path):
    def build(d):
        d.add_paragraph("The answer.")
        d.sections[0].footer.paragraphs[0].text = "Made by sūveryn: answer · sūveryn-ref A-0123abcd"

    r = read_word(made(tmp_path, build), LIMIT)
    assert [p.text for p in r.passages] == ["The answer."]  # the footer is not a passage
    assert find_mark(r.furniture)["ref"] == "A-0123abcd"


@needs_libreoffice
def test_a_word_answer_exported_by_the_chat_carries_the_mark():
    """fixtures/marked-answer.docx: an answer exported to Word by the chat UI (lib/office.ts), as
    downloaded; the mark is its footer line. The same file saved as PDF is marked-answer.pdf."""
    r = read_word(FIXTURES / "marked-answer.docx", LIMIT)
    assert r.passages and r.passages[0].headings == ["What is the price?"]
    found = find_mark([*r.furniture, *(p.text for p in r.passages)])
    assert found and found["ref"] == "A-e063906e" and found["kind"] == "answer"


@needs_libreoffice
def test_an_amount_over_two_lines_is_one_amount(tmp_path):
    """A line break inside a sentence (suveryn-tracker#423; the other kinds of file: ``test_formats``)."""
    from suveryn_harness.values import read as amounts
    text = read_word(made(tmp_path, lambda d: d.add_paragraph("The price is one million\ntwo hundred thousand euros.")), LIMIT).passages[0].text
    assert "million\ntwo" in text and [int(f.value) for f in amounts(text)] == [1_200_000]


# ---------------------------------------------------------------------- refused before LibreOffice sees it
@pytest.mark.parametrize("name, code", [("protected.docx", "document.password_protected"), ("protected.doc", "document.password_protected"),
                                        ("old.doc", "document.damaged"), ("prices.xlsx", "document.damaged"), ("nothing", "document.damaged")])
def test_a_protected_or_damaged_word_file_says_so(tmp_path, monkeypatch, name, code):
    """protected.docx is encrypted by msoffcrypto-tool; the others say .docx and are an old .doc, a workbook and no zip."""
    monkeypatch.setenv("SUVERYN_SOFFICE", "no-such-libreoffice")
    path = tmp_path / ("x.doc" if name == "protected.doc" else "x.docx")
    if name == "prices.xlsx":
        pytest.importorskip("openpyxl").Workbook().save(path)
    else:
        path.write_bytes((FIXTURES / name).read_bytes() if name != "nothing" else b"PK\x03\x04 not really a zip")
    with pytest.raises(Unreadable) as e:
        read_word(path, LIMIT)
    assert e.value.code == code


def test_a_word_file_that_unpacks_too_large_is_refused(tmp_path, monkeypatch):
    from suveryn_documents import formats
    monkeypatch.setattr(formats, "MAX_UNPACKED_BYTES", 100)
    with pytest.raises(Unreadable) as e:
        read_word(made(tmp_path, lambda d: d.add_paragraph("x")), LIMIT)
    assert e.value.code == "document.too_large"


@needs_libreoffice
def test_a_damaged_old_word_file_says_so(tmp_path):
    (tmp_path / "cut.doc").write_bytes((FIXTURES / "deed.doc").read_bytes()[:3000])
    with pytest.raises(Unreadable) as e:
        read_word(tmp_path / "cut.doc", LIMIT)
    assert e.value.code == "document.damaged"


@needs_libreoffice
@pytest.mark.parametrize("carrier, kept", [("docx_hidden_text", True), ("docx_white", True), ("docx_comment", False)])
def test_hidden_text_is_read_and_a_comment_is_not(tmp_path, carrier, kept):
    """As for every kind of file (suveryn-tracker#415, ``test_planted``), here where CI has LibreOffice."""
    pytest.importorskip("reportlab")
    import planted
    from planted_report import amounts
    case = next(c for c in planted.cases() if c["carrier"] == carrier)
    text = "\n".join(p.text for p in read_word(planted.build(case, tmp_path), LIMIT).passages)
    assert (amounts(case["planted"]) <= amounts(text)) is kept


@needs_libreoffice
def test_an_article_deleted_with_changes_tracked_leaves_no_number():
    """fixtures/tracked-article.docx: three numbered articles, the second deleted with changes tracked (python-docx)."""
    assert [p.text for p in read_word(FIXTURES / "tracked-article.docx", LIMIT).passages] == ["Article 1. first\n\nArticle 2. third or second"]


# ---------------------------------------------------------------------- what was saved, not what LibreOffice makes of it
W = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'


def xml(text: str):
    from docx.oxml import parse_xml
    return parse_xml(re.sub(r"^<[\w:]+", lambda tag: f"{tag[0]} {W}", text))


def field(paragraph, code: str, result: str) -> None:
    for part in ('<w:fldChar w:fldCharType="begin"/>', f'<w:instrText xml:space="preserve"> {code} </w:instrText>',
                 '<w:fldChar w:fldCharType="separate"/>', f"<w:t>{result}</w:t>", '<w:fldChar w:fldCharType="end"/>'):
        paragraph._p.append(xml(f"<w:r>{part}</w:r>"))


@needs_libreoffice
def test_a_field_is_read_as_it_was_saved_never_as_the_day_it_is_read(tmp_path):
    """LibreOffice would fill in a DATE field with today, and a FILENAME field with the reader's own work file."""
    def build(d):
        field(d.add_paragraph("Signed on "), 'DATE \\@ "d MMMM yyyy"', "3 May 2019")
        d.add_paragraph("Again ")._p.append(xml('<w:fldSimple w:instr=" DATE "><w:r><w:t>03/05/2019</w:t></w:r></w:fldSimple>'))
        field(d.add_paragraph("File "), "FILENAME", "sale.docx")
        nested = d.add_paragraph("If ")  # a field in another's code: only the outer one's result is shown
        for part in ('<w:fldChar w:fldCharType="begin"/>', "<w:instrText> IF </w:instrText>"):
            nested._p.append(xml(f"<w:r>{part}</w:r>"))
        field(nested, "MERGEFIELD Name", "hidden")
        for part in ('<w:fldChar w:fldCharType="separate"/>', "<w:t>shown</w:t>", '<w:fldChar w:fldCharType="end"/>'):
            nested._p.append(xml(f"<w:r>{part}</w:r>"))

    reading = read_word(made(tmp_path, build), LIMIT)
    assert reading.passages[0].text.split("\n\n") == ["Signed on 3 May 2019", "Again 03/05/2019", "File sale.docx", "If shown"]
    assert reading.warnings == []


@needs_libreoffice
def test_a_strict_open_xml_file_is_read_as_saved_too(tmp_path):
    """Word's other way to save a .docx: the same file under other names (made here by renaming)."""
    import zipfile

    usual = made(tmp_path, lambda d: field(d.add_paragraph("Signed on "), 'DATE \\@ "d MMMM yyyy"', "3 May 2019"))
    names = {b"http://schemas.openxmlformats.org/wordprocessingml/2006/main": b"http://purl.oclc.org/ooxml/wordprocessingml/main",
             b"http://schemas.openxmlformats.org/officeDocument/2006/relationships": b"http://purl.oclc.org/ooxml/officeDocument/relationships"}
    with zipfile.ZipFile(usual) as source, zipfile.ZipFile(tmp_path / "strict.docx", "w") as strict:
        for name in source.namelist():
            data = source.read(name)
            for old, new in names.items():
                data = data.replace(old, new)
            strict.writestr(name, data)
    assert [p.text for p in read_word(tmp_path / "strict.docx", LIMIT).passages] == ["Signed on 3 May 2019"]


@needs_libreoffice
def test_an_old_forms_choice_a_symbol_field_and_a_field_never_closed(tmp_path):
    def build(d):
        begin = ('<w:fldChar w:fldCharType="begin"><w:ffData><w:name w:val="Colour"/><w:enabled/><w:ddList><w:result w:val="1"/>'
                 '<w:listEntry w:val="red"/><w:listEntry w:val="blue"/></w:ddList></w:ffData></w:fldChar>')
        choice = d.add_paragraph("Chosen: ")
        for part in (begin, "<w:instrText> FORMDROPDOWN </w:instrText>", '<w:fldChar w:fldCharType="end"/>'):
            choice._p.append(xml(f"<w:r>{part}</w:r>"))
        field(d.add_paragraph("Ticked: "), "SYMBOL 254 \\f Wingdings", "")
        field(d.add_paragraph("Ticked, its result saved too: "), 'SYMBOL 254 \\f "Wingdings"', "þ")
        d.add_paragraph("Open: ")._p.append(xml('<w:r><w:fldChar w:fldCharType="begin"/></w:r>'))
        d.add_paragraph("The rest of the contract.")

    reading = read_word(made(tmp_path, build), LIMIT)
    assert reading.passages[0].text.split("\n\n") == ["Chosen: blue", "Ticked: ☑", "Ticked, its result saved too: ☑", "Open:", "The rest of the contract."]
    assert reading.warnings == []

@needs_libreoffice
def test_a_number_before_a_tick_box_keeps_its_letters(tmp_path):
    """The number is written into the line's first piece of text, here one in the font Wingdings, where "o" is a box."""
    def build(d):
        level = d.part.numbering_part.element.find(".//{*}lvlText")
        number = d.styles["List Number"].element.find(".//{*}numId").get(docx.oxml.ns.qn("w:val"))
        for num in d.part.numbering_part.element.iter("{*}num"):
            if num.get(docx.oxml.ns.qn("w:numId")) == number:
                abstract = num.find("{*}abstractNumId").get(docx.oxml.ns.qn("w:val"))
        for a in d.part.numbering_part.element.iter("{*}abstractNum"):
            if a.get(docx.oxml.ns.qn("w:abstractNumId")) == abstract:
                level = a.find(".//{*}lvlText")
        level.set(docx.oxml.ns.qn("w:val"), "Section %1.")
        line = d.add_paragraph("", style="List Number")
        line._p.append(xml('<w:r><w:sym w:font="Wingdings" w:char="F0FE"/></w:r>'))
        line.add_run(" agreed")
    assert read_word(made(tmp_path, build), LIMIT).passages[0].text == "Section 1. ☑ agreed"


@needs_libreoffice
def test_an_old_word_files_references_to_an_article_stay_and_page_numbers_go():
    """fixtures/references.doc: "See article 1.1 titled The price clause on page 14.", three references, as LibreOffice
    saves it."""
    reading = read_word(FIXTURES / "references.doc", LIMIT)
    assert "See article 1.1 titled The price clause on page ." in reading.passages[0].text
    assert reading.warnings == ["document.field_unsupported"]

@needs_libreoffice
def test_a_date_an_old_word_file_fills_in_by_itself_is_left_out_and_told():
    """fixtures/date-field.doc: "Signed on" and a DATE field, and a page number in the footer, as LibreOffice saves it. A
    footer isn't read, so its page number alone (page-in-footer.doc) is nothing to tell."""
    reading = read_word(FIXTURES / "date-field.doc", LIMIT)
    assert [p.text for p in reading.passages] == ["Signed on .\n\nThe price is fixed."]
    assert reading.warnings == ["document.field_unsupported"]
    assert read_word(FIXTURES / "page-in-footer.doc", LIMIT).warnings == []


@needs_libreoffice
@pytest.mark.parametrize("locked", ['<w:documentProtection w:edit="readOnly" w:enforcement="1"/>',
                                    '<w:documentProtection w:edit="trackedChanges" w:enforcement="1"/>', '<w:writeProtection w:recommended="1"/>'])
def test_a_deleted_article_leaves_no_number_in_a_protected_file(tmp_path, locked):
    document = docx.Document(FIXTURES / "tracked-article.docx")
    document.settings.element.insert(0, xml(locked))
    document.save(tmp_path / "t.docx")
    assert [p.text for p in read_word(tmp_path / "t.docx", LIMIT).passages] == ["Article 1. first\n\nArticle 2. third or second"]


@needs_libreoffice
def test_what_cant_be_read_right_is_told(tmp_path):
    def read_with(build):
        return read_word(made(tmp_path, build), LIMIT)

    old_equation = ('<w:object><o:OLEObject xmlns:o="urn:schemas-microsoft-com:office:office" Type="Embed" ProgID="Equation.3"/></w:object>')
    reading = read_with(lambda d: d.add_paragraph("An old equation ")._p.append(xml(f"<w:r>{old_equation}</w:r>")))
    assert reading.warnings == ["document.equation_unsupported"]

    reading = read_with(lambda d: d.add_paragraph("At least ")._p.append(xml('<w:r><w:sym w:font="Webdings" w:char="F041"/></w:r>')))
    assert reading.passages[0].text == "At least \ufffd" and reading.warnings == ["document.symbol_unsupported"]

    def numbered_in_a_field(d):
        field(d.add_paragraph("Counted in a field "), "LISTNUM", "")
    assert read_with(numbered_in_a_field).warnings == ["document.numbers_unverified"]

    def box(d, style):
        number = d.styles[style].element.find(".//{*}numId").get(docx.oxml.ns.qn("w:val"))
        paragraph = f'<w:p><w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="{number}"/></w:numPr></w:pPr><w:r><w:t>in the box</w:t></w:r></w:p>'
        d.add_paragraph("beside ")._p.append(xml(f'<w:r><w:pict><v:shape xmlns:v="urn:schemas-microsoft-com:vml" style="width:200pt;height:60pt">'
                                                 f"<v:textbox><w:txbxContent>{paragraph}</w:txbxContent></v:textbox></v:shape></w:pict></w:r>"))
    assert read_with(lambda d: box(d, "List Number")).warnings == ["document.numbers_unverified"]
    assert read_with(lambda d: box(d, "List Bullet")).warnings == []  # a bullet is no number


@needs_libreoffice
def test_numbers_in_a_table_are_read(tmp_path):
    def build(d):
        d.add_paragraph("first", style="List Number")
        table = d.add_table(rows=2, cols=2)
        table.cell(1, 1).text = "second"
        table.cell(1, 1).paragraphs[0].style = d.styles["List Number"]
        d.add_table(rows=1, cols=1).cell(0, 0).text = "no number"
        d.add_paragraph("third", style="List Number")
    text = "\n".join(p.text for p in read_word(made(tmp_path, build), LIMIT).passages)
    assert "1. first" in text and "2. second" in text and "3. third" in text and "| no number |" in text


def opened_visibly(source: Path, work: Path, settings: str, seconds: float) -> None:
    """LibreOffice opens a copy of the file as a person would see it, not hidden, and is stopped after ``seconds`` or once a
    macro ran. A copy each time: the lock a killed LibreOffice leaves beside a file keeps the next from running its macros."""
    import os
    import signal
    import subprocess

    (work / "user").mkdir(parents=True)
    path = Path(shutil.copy(source, work))
    (work / "user" / "registrymodifications.xcu").write_text(settings, encoding="utf-8")
    ran = Path(os.environ[RAN])
    office = subprocess.Popen([shutil.which(LibreOfficeSettings.from_env().program), "--headless", "--norestore",
                               f"-env:UserInstallation={work.as_uri()}", str(path)], env={**os.environ, "HOME": str(work)},
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        until = time.monotonic() + seconds
        while time.monotonic() < until and not ran.exists():
            time.sleep(0.1)
    finally:
        os.killpg(office.pid, signal.SIGKILL)
        office.wait()


@needs_libreoffice
def test_a_word_file_with_macros_reads_as_without_them_and_they_never_run(tmp_path, monkeypatch):
    """The macros are real: LibreOffice runs them when it may and a person would see the file. It doesn't with the settings
    sūveryn gives it, nor when sūveryn reads the file."""
    from suveryn_harness.libreoffice import PROFILE

    ran = tmp_path / "ran"
    monkeypatch.setenv(RAN, str(ran))
    path = with_macros(FIXTURES / "contract.docx", tmp_path / "x.docm")
    allowed = ('<?xml version="1.0" encoding="UTF-8"?><oor:items xmlns:oor="http://openoffice.org/2001/registry">'
               '<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="MacroSecurityLevel" oor:op="fuse">'
               '<value>0</value></prop></item></oor:items>')
    started = time.monotonic()
    opened_visibly(path, tmp_path / "allowed", allowed, 60)
    took = time.monotonic() - started
    assert ran.exists()
    ran.unlink()
    opened_visibly(path, tmp_path / "ours", PROFILE, max(8, 3 * took))
    reading = read_word(path, LIMIT)
    assert not ran.exists()
    assert reading == read_word(FIXTURES / "contract.docx", LIMIT) and SECRET not in "".join(p.text for p in reading.passages)


@needs_libreoffice
@pytest.mark.parametrize("code", ["MACROBUTTON NoMacro [Click here and type a name]", 'GOTOBUTTON  "the end" [Click here and type a name]'])
def test_the_text_of_a_button_is_read(tmp_path, code):
    """Word shows the text that stands in the field's code, and saves no result."""
    def build(d):
        from docx.oxml import parse_xml
        from docx.oxml.ns import nsdecls
        paragraph = d.add_paragraph("Buyer: ")
        for inside in ('<w:fldChar w:fldCharType="begin"/>', f'<w:instrText xml:space="preserve"> {code} </w:instrText>', '<w:fldChar w:fldCharType="end"/>'):
            paragraph._p.append(parse_xml(f"<w:r {nsdecls('w')}>{inside}</w:r>"))
        paragraph.add_run(", Ghent.")
        paragraph = d.add_paragraph("Seller: ")
        paragraph._p.append(parse_xml(f"<w:fldSimple {nsdecls('w')} w:instr='{code}'/>"))
    text = "\n".join(p.text for p in read_word(made(tmp_path, build), LIMIT).passages)
    assert "Buyer: [Click here and type a name], Ghent." in text and "Seller: [Click here and type a name]" in text


@needs_libreoffice
def test_a_symbol_a_tab_and_a_field_in_a_buttons_text_stay(tmp_path):
    def build(d):
        from docx.oxml import parse_xml
        from docx.oxml.ns import nsdecls
        paragraph = d.add_paragraph("Agreed: ")
        for inside in ('<w:fldChar w:fldCharType="begin"/>', "<w:instrText>MACROBUTTON </w:instrText>", '<w:instrText xml:space="preserve">Tick </w:instrText>',
                       '<w:sym w:font="Wingdings" w:char="F0FE"/>', "<w:instrText>yes</w:instrText>", "<w:tab/>", "<w:instrText>on </w:instrText>",
                       '<w:fldChar w:fldCharType="begin"/>', "<w:instrText>DATE</w:instrText>", '<w:fldChar w:fldCharType="separate"/>',
                       "<w:t>1 June</w:t>", '<w:fldChar w:fldCharType="end"/>', '<w:fldChar w:fldCharType="end"/>'):
            paragraph._p.append(parse_xml(f"<w:r {nsdecls('w')}>{inside.replace('<w:instrText>', '<w:instrText xml:space=\"preserve\">')}</w:r>"))
    [passage] = read_word(made(tmp_path, build), LIMIT).passages
    assert " ".join(passage.text.split()) == "Agreed: ☑yes on 1 June"


@needs_libreoffice
@pytest.mark.parametrize("inside, shown", [
    ('<w:instrText xml:space="preserve">MACROBUTTON Tick </w:instrText><w:sym w:font="Wingdings" w:char="F0A8"/><w:instrText xml:space="preserve"> I agree</w:instrText>', "☐ I agree"),
    ('<w:instrText xml:space="preserve">MACROBUTTON Tick </w:instrText><w:sym w:font="Wingdings" w:char="F0A8"/><w:instrText xml:space="preserve"> </w:instrText>', "☐"),
    ('<w:instrText xml:space="preserve">MACROBUTTON Tick </w:instrText><w:fldChar w:fldCharType="separate"/><w:t>saved</w:t>', "saved")])
def test_a_box_first_in_a_buttons_text_or_a_saved_result_stays(tmp_path, inside, shown):
    def build(d):
        from docx.oxml import parse_xml
        from docx.oxml.ns import nsdecls
        d.add_paragraph("Agreed: ")._p.append(parse_xml(
            f'<w:r {nsdecls("w")}><w:fldChar w:fldCharType="begin"/>{inside}<w:fldChar w:fldCharType="end"/></w:r>'))
    [passage] = read_word(made(tmp_path, build), LIMIT).passages
    assert passage.text.strip() == f"Agreed: {shown}"


def test_what_a_reading_noticed_comes_back_from_the_readers_process():
    """Its answer as JSON; a word of its own is dropped. Stored: ``test_units.py`` of ``packages/rag``."""
    import io
    import json

    from suveryn_documents import formats, isolation, word
    from suveryn_documents.extract import Extraction
    from suveryn_documents.formats import Passage

    extraction = Extraction(document=None, pages=0, ocr_pages=0, mixed_pages=0, passages=[Passage("x")], warnings=[*word.WARNINGS, formats.FORMULAS, "made.up"])
    answers = io.BytesIO()
    isolation.serve(lambda path, watch: extraction, io.BytesIO(json.dumps({"file": "x"}).encode() + b"\n"), answers)
    answer = json.loads(answers.getvalue().splitlines()[-1])
    assert answer["ok"] and isolation.noticed(answer) == [*word.WARNINGS, formats.FORMULAS]
