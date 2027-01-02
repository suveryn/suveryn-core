"""Uploads read directly (suveryn_documents.formats): Excel, PowerPoint, OpenDocument, Markdown, CSV and TSV, text,
JSON, XML, HTML and an email's message: passages with their section, cells, path or slide, nothing left out, and sūveryn's export mark found
wherever the export puts it. Fictional documents only."""
import re
import zipfile
from datetime import datetime
from pathlib import Path

import pytest

openpyxl = pytest.importorskip("openpyxl")
from macro_files import SECRET, with_macros
from suveryn_documents import formats
from suveryn_documents.formats import (
    Passage,
    cell_text,
    column_letter,
    kind_of,
    read,
    rows_in_passages,
    sheet_ref,
    split_text,
)
from suveryn_documents.marks import find_mark
from suveryn_documents.reading import Unreadable

FIXTURES = Path(__file__).with_name("fixtures")
LIMIT = 1152  # chunk_max_tokens * 3, as the reader is configured


def texts(reading):
    return [(p.headings, p.text, p.place) for p in reading.passages]


# ---------------------------------------------------------------------- the pieces
def test_kinds_by_extension():
    assert [kind_of(n) for n in ("a.PDF", "b.docx", "c.xlsx", "d.md", "e.markdown", "f.csv")] == \
        ["pdf", "docx", "xlsx", "md", "md", "csv"]
    assert [kind_of(n) for n in ("a.TXT", "b.tsv", "c.json", "d.xml", "e.html", "f.htm", "g.eml")] == \
        ["txt", "tsv", "json", "xml", "html", "html", "eml"]
    assert [kind_of(n) for n in ("a.pptx", "b.ODT", "c.ods", "d.odp")] == ["pptx", "odt", "ods", "odp"]
    assert [kind_of(n) for n in ("a.doc", "b.xls", "e.ppt")] == ["doc", "xls", "ppt"]  # through LibreOffice (#289)
    assert [kind_of(n) for n in ("c.xltm", "d.rtf", "f.xlsb", "noextension")] == [None] * 4
    assert [kind_of(n) for n in ("a.docm", "b.XLSM", "c.pptm")] == ["docm", "xlsm", "pptm"]  # with macros (#444)


def test_cell_references_are_written_as_excel_writes_them():
    assert [column_letter(n) for n in (1, 26, 27, 52, 703)] == ["A", "Z", "AA", "AZ", "AAA"]
    assert sheet_ref("Prices") == "Prices" and sheet_ref("Sheet_2") == "Sheet_2"
    assert sheet_ref("Price list") == "'Price list'" and sheet_ref("O'Brien") == "'O''Brien'"
    assert sheet_ref("2026") == "'2026'"


def test_cell_values_as_text():
    assert [cell_text(v) for v in (None, 300000.0, 0.21, True, "  two\nlines ")] == ["", "300000", "0.21", "TRUE", "two lines"]
    assert cell_text(datetime(2026, 10, 19)) == "2026-10-19"  # noqa: DTZ001 - Excel dates have no time zone
    assert cell_text(datetime(2026, 10, 19, 14, 30)) == "2026-10-19 14:30"  # noqa: DTZ001


def test_long_text_is_cut_at_a_sentence_or_line_and_nothing_is_lost():
    text = " ".join(f"Sentence number {i} says something." for i in range(100))
    pieces = split_text(text, 200)
    assert all(len(p) <= 200 for p in pieces) and all(p.endswith(".") for p in pieces)
    assert " ".join(pieces) == text
    assert split_text("x" * 450, 200) == ["x" * 200, "x" * 200, "x" * 50]  # no space at all: a hard cut


def test_rows_are_split_with_the_first_row_repeated_and_their_cells_named():
    rows = [(1, ["Item", "Amount"])] + [(n, [f"item {n}", str(n * 100)]) for n in range(2, 40)]
    passages = rows_in_passages(rows, 200, sheet="Prices", cells=True)
    assert len(passages) > 1 and passages[0].place.startswith("Prices!A1:B")
    for p in passages[1:]:
        assert p.text.startswith("| Item | Amount |\n")
        assert len(p.text) <= 200
    first_rows = [int(p.place.split("!A")[1].split(":")[0]) for p in passages]
    last_rows = [int(p.place.rsplit("B", 1)[1]) for p in passages]
    assert first_rows[0] == 1 and last_rows[-1] == 39
    assert all(first == last + 1 for first, last in zip(first_rows[1:], last_rows, strict=False))  # no row twice, none left out


# ---------------------------------------------------------------------- Excel and CSV
def test_every_sheet_by_rows_with_their_cells(tmp_path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Prices"
    ws.append(["Item", "Amount", "Date"])
    ws.append(["Price", 300000, datetime(2026, 10, 19)])  # noqa: DTZ001 - Excel dates have no time zone
    ws.append([])                     # an empty row is skipped, its number isn't reused
    ws.append([None, None, "late"])   # a row starting in column C
    hidden = wb.create_sheet("Price list")
    hidden.sheet_state = "hidden"     # hidden sheets are read too: their text is in the file
    hidden["B2"] = "=1+1"             # a formula never written by Excel has no value to read
    hidden["A3"] = "Note"
    path = tmp_path / "t.xlsx"
    wb.save(path)
    assert texts(read(path, "xlsx", LIMIT)) == [
        ([], "| Item | Amount | Date |\n| Price | 300000 | 2026-10-19 |\n|  |  | late |", "Prices!A1:C4"),
        ([], "| Note |", "'Price list'!A3:A3"),
    ]


def test_an_excel_table_exported_by_the_chat_carries_the_mark():
    """fixtures/marked-table.xlsx: a table exported to Excel by the chat UI (lib/office.ts); the mark is
    the last row of the sources sheet."""
    r = read(FIXTURES / "marked-table.xlsx", "xlsx", LIMIT)
    assert [p.place for p in r.passages] == ["Table!A1:C2", "Sources!A1:D4"]
    found = find_mark([p.text for p in r.passages])
    assert found and found["ref"] == "A-31710045"


def test_csv_with_semicolons_commas_or_tabs_and_in_windows_encoding(tmp_path):
    for content, encoding in [("Name;Amount\nA;1,5\nRené;2\n", "cp1252"), ("Name,Amount\nA,\"1,5\"\nRené,2\n", "utf-8-sig"),
                              ("Name\tAmount\nA\t1,5\nRené\t2\n", "utf-8")]:
        path = tmp_path / "t.csv"
        path.write_bytes(content.encode(encoding))
        assert texts(read(path, "csv", LIMIT)) == [([], "| Name | Amount |\n| A | 1,5 |\n| René | 2 |", "A1:B3")]


def test_a_spreadsheet_too_large_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(formats, "MAX_CELLS", 5)
    path = tmp_path / "t.csv"
    path.write_text("a;b\nc;d\ne;f\n")
    with pytest.raises(ValueError, match="more than 5 filled cells"):
        read(path, "csv", LIMIT)


# ---------------------------------------------------------------------- Markdown
def test_markdown_by_section_with_comments_as_furniture(tmp_path):
    path = tmp_path / "t.md"
    path.write_text("# Deed\n\nIntroduction.\n\n## Price\nThe price is EUR 300,000.\n\nOccupancy\n---------\n\nVacant.\n\n"
                    "# Annexes\n<!-- Made by sūveryn: answer · sūveryn-ref A-0123abcd -->\n"
                    "```\n# a comment in code, not a heading\n```\n\n# Nothing under this\n", encoding="utf-8")
    r = read(path, "md", LIMIT)
    assert texts(r) == [
        (["Deed"], "Introduction.", None),
        (["Deed", "Price"], "The price is EUR 300,000.", None),
        (["Deed", "Occupancy"], "Vacant.", None),
        (["Annexes"], "```\n# a comment in code, not a heading\n```", None),
        ([], "Nothing under this", None),
    ]
    assert find_mark(r.furniture)["ref"] == "A-0123abcd"


# ---------------------------------------------------------------------- broken files
@pytest.mark.parametrize("kind, content, says", [
    ("xlsx", b"PK\x03\x04 not really a zip", "not a valid Excel file"),
])
def test_a_broken_office_file_is_refused_with_a_reason(tmp_path, kind, content, says):
    path = tmp_path / f"t.{kind}"
    path.write_bytes(content)
    with pytest.raises(ValueError, match=says):
        read(path, kind, LIMIT)


def test_an_office_file_that_unpacks_too_large_is_refused(tmp_path, monkeypatch):
    path = tmp_path / "t.xlsx"
    openpyxl.Workbook().save(path)
    monkeypatch.setattr(formats, "MAX_UNPACKED_BYTES", 100)
    with pytest.raises(ValueError, match="too large once unpacked"):
        read(path, "xlsx", LIMIT)


def test_passages_are_plain_data():
    assert Passage("x") == Passage("x", [], None)


def test_the_reader_reads_these_formats_without_the_pdf_pipeline(tmp_path):
    """The reader process's Extractor sends an .xlsx, .md or .csv to formats (no OCR, no layout model)."""
    from suveryn_documents.config import ReaderSettings
    from suveryn_documents.extract import Extractor

    reader = Extractor.__new__(Extractor)  # without loading Docling's models
    reader.settings = ReaderSettings(chunk_max_tokens=100)
    path = tmp_path / "notes.md"
    path.write_text("# Price\n\n" + "The price is fixed. " * 40)
    ex = reader.extract(path)
    assert ex.document is None and ex.pages == 0 and ex.furniture == []
    assert all(p.headings == ["Price"] and len(p.text) <= 300 for p in ex.passages) and len(ex.passages) > 1


# ---------------------------------------------------------------------- text and data files (suveryn-tracker#267)
def write(tmp_path: Path, name: str, data: str | bytes) -> Path:
    path = tmp_path / name
    path.write_bytes(data.encode() if isinstance(data, str) else data)
    return path


def test_a_text_file_is_read_by_paragraph_in_whatever_encoding_windows_wrote_it(tmp_path):
    text = "Article 1.\r\nThe price is € 300 000.\r\n\r\n  \r\nArticle 2.\r\nThe parties agree.\r\n"
    for encoding in ("utf-8", "utf-8-sig", "utf-16", "cp1252"):
        reading = read(write(tmp_path, f"deed-{encoding}.txt", text.encode(encoding)), "txt", LIMIT)
        assert texts(reading) == [([], "Article 1.\nThe price is € 300 000.\n\nArticle 2.\nThe parties agree.", None)], encoding
    many = "\n\n".join(f"Paragraph {i} says something." for i in range(200))
    reading = read(write(tmp_path, "long.txt", many), "txt", LIMIT)
    assert len(reading.passages) > 1 and all(len(p.text) <= LIMIT for p in reading.passages)
    assert "\n\n".join(p.text for p in reading.passages) == many  # nothing lost


def test_a_utf16_text_file_isnt_taken_for_a_binary_one():
    assert formats.looks_like("txt", "Dear".encode("utf-16")[:8]) and formats.looks_like("csv", (b"\xfe\xff" + "a;b".encode("utf-16-be"))[:8])
    assert not formats.looks_like("txt", b"MZ\x90\x00\x03")


def test_a_tsv_file_is_read_by_cell_range(tmp_path):
    reading = read(write(tmp_path, "prices.tsv", "Item\tAmount, EUR\nchair\t100\n\ntable\t200\n"), "tsv", LIMIT)
    assert texts(reading) == [([], "| Item | Amount, EUR |\n| chair | 100 |\n| table | 200 |", "A1:B4")]


def test_json_is_read_value_by_value_each_at_its_json_pointer(tmp_path):
    data = ('{"deed": {"parties": [{"name": "Lotte Verbeke", "role": "seller"}, {"name": "Jan Peeters"}],'
            ' "price": 300000, "signed": true, "notary": null, "a/b~c": "escaped", "none": {}, "text": "two\\n lines"}}')
    reading = read(write(tmp_path, "deed.json", data), "json", LIMIT)
    assert texts(reading) == [([], "\n".join([
        "/deed/parties/0/name: Lotte Verbeke", "/deed/parties/0/role: seller", "/deed/parties/1/name: Jan Peeters",
        "/deed/price: 300000", "/deed/signed: true", "/deed/notary: null", "/deed/a~1b~0c: escaped", "/deed/text: two lines"]), "/deed")]
    rows = read(write(tmp_path, "rows.json", "[" + ",".join(f'{{"n": {i}, "item": "item {i}"}}' for i in range(200)) + "]"), "json", 300)
    assert len(rows.passages) > 1 and all(len(p.text) <= 300 for p in rows.passages)
    assert rows.passages[0].place is None and rows.passages[0].text.startswith("/0/n: 0\n/0/item: item 0")
    assert read(write(tmp_path, "one.json", '"just text"'), "json", LIMIT).passages == [Passage("just text", [], None)]


def test_json_too_deep_or_broken_is_refused_with_a_reason(tmp_path):
    for name, data in [("broken.json", '{"a": '), ("deeper.json", "[" * 100_000 + "]" * 100_000)]:
        with pytest.raises(Unreadable) as e:
            read(write(tmp_path, name, data), "json", LIMIT)
        assert e.value.code == "document.damaged", name


def test_xml_is_read_by_element_each_at_its_xpath(tmp_path):
    data = ('<?xml version="1.0" encoding="UTF-8"?><deed xmlns="urn:example:deed" id="7"><party><name>Lotte Verbeke</name></party>'
            '<party role="buyer"><name>Jan Peeters</name></party><clause>The price is <b>€ 300 000</b>, paid at signing.</clause></deed>')
    reading = read(write(tmp_path, "deed.xml", data), "xml", LIMIT)
    assert texts(reading) == [([], "\n".join([
        "/deed/@id: 7", "/deed/party[1]/name: Lotte Verbeke", "/deed/party[2]/@role: buyer", "/deed/party[2]/name: Jan Peeters",
        "/deed/clause: The price is € 300 000, paid at signing."]), "/deed")]  # prose with markup: as it reads


@pytest.mark.parametrize("data, code", [
    ('<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;">]><x>&b;</x>', "document.unreadable"),
    ('<?xml version="1.0"?><!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]><x>&e;</x>', "document.unreadable"),
    ("<deed><unclosed></deed>", "document.damaged"),
])
def test_xml_with_entities_or_outside_files_is_never_expanded(tmp_path, data, code):
    with pytest.raises(Unreadable) as e:
        read(write(tmp_path, "x.xml", data), "xml", LIMIT)
    assert e.value.code == code


def test_html_is_read_by_section_without_its_scripts_and_styles(tmp_path):
    page = ('<!DOCTYPE html><html><head><meta charset="windows-1252"><title>Deed</title><style>p {color: red}</style>'
            '<script>document.write("hidden")</script></head><body><!-- a comment --><h1>Article 1</h1>'
            '<p>The price is <b>€ 300 000</b>.</p><p>Paid at<br>signing.</p><h2>Parties</h2>'
            '<table><tr><th>Name</th><th>Role</th></tr><tr><td>Lotte <i>Verbeke</i></td><td>seller</td></tr></table>'
            '<pre>Line 1\n    Line 2</pre><h1>Article 2</h1><h1>Article 3</h1><ul><li>One</li><li>Two</li></ul>'
            '</body></html>')
    reading = read(write(tmp_path, "deed.html", page.encode("cp1252")), "html", LIMIT)
    assert texts(reading) == [
        (["Article 1"], "The price is € 300 000.\n\nPaid at\nsigning.", None),
        (["Article 1", "Parties"], "| Name | Role |\n| Lotte Verbeke | seller |", None),
        (["Article 1", "Parties"], "Line 1\nLine 2", None),
        ([], "Article 2", None),  # a heading with nothing under it is text
        (["Article 3"], "One\n\nTwo", None)]
    assert reading.furniture == ["Deed", "a comment"]
    assert "hidden" not in str(reading) and "color" not in str(reading)


def test_html_says_its_encoding_or_is_read_as_any_text_file():
    assert formats.decode_html('<meta charset="iso-8859-1"><p>€</p>'.encode("cp1252")).endswith("<p>€</p>")
    assert formats.decode_html('<meta http-equiv="Content-Type" content="text/html; charset=utf-8"><p>é</p>'.encode()).endswith("é</p>")
    assert formats.decode_html("<p>é</p>".encode("cp1252")) == "<p>é</p>"  # no meta tag, not UTF-8
    assert formats.decode_html('<meta charset="nonsense"><p>é</p>'.encode()).endswith("é</p>")


def email_bytes(html: bool = False) -> bytes:
    from email.message import EmailMessage
    m = EmailMessage()
    m["From"], m["To"], m["Cc"] = "Lotte Verbeke <lotte@firm.example>", "jan@firm.example", "an@firm.example"
    m["Subject"], m["Date"] = "Deed draft", "Wed, 25 Nov 2026 10:00:00 +0100"
    if html:
        m.set_content("<h1>Draft</h1><p>Dear Jan, the <b>draft</b>.</p><script>x()</script>", subtype="html")
    else:
        m.set_content("Dear Jan,\n\nThe draft is attached.\n\nLotte")
        m.add_alternative("<p>Dear Jan, HTML version</p>", subtype="html")
    m.add_attachment(b"%PDF-1.7", maintype="application", subtype="pdf", filename="deed.pdf")
    return bytes(m)


def test_an_email_is_read_with_who_when_and_what_under_its_subject(tmp_path):
    reading = read(write(tmp_path, "m.eml", email_bytes()), "eml", LIMIT)
    assert texts(reading) == [(["Deed draft"], "\n".join([
        "From: Lotte Verbeke <lotte@firm.example>", "To: jan@firm.example", "Cc: an@firm.example",
        "Date: Wed, 25 Nov 2026 10:00:00 +0100", "Subject: Deed draft"]) +
        "\n\nDear Jan,\n\nThe draft is attached.\n\nLotte", None)]  # the plain text, not the HTML alternative
    html = read(write(tmp_path, "h.eml", email_bytes(html=True)), "eml", LIMIT)
    assert [(p.headings, p.text.splitlines()[-1]) for p in html.passages] == [
        (["Deed draft"], "Subject: Deed draft"), (["Deed draft", "Draft"], "Dear Jan, the draft.")]


def test_every_part_of_an_email_is_read_or_listed_but_the_bodys_other_renderings(tmp_path):
    """Nothing left out unsaid (suveryn-tracker#267's review): a second text part shown inline (a list's footer),
    a picture in the HTML, a PDF sent inline, a part with no name are all read or listed."""
    from email.message import EmailMessage
    m = EmailMessage()
    m["Subject"] = "Deed"
    m.make_mixed()
    body = EmailMessage()
    body.set_content("The body.")
    body.add_alternative("<p>The body, in HTML.</p><img src='cid:logo'>", subtype="html")
    body.get_payload()[1].add_related(b"png", maintype="image", subtype="png", cid="<logo>")
    m.attach(body)
    footer = EmailMessage()
    footer.set_content("The list's footer.", disposition="inline")
    m.attach(footer)
    inline = EmailMessage()
    inline.set_content(b"%PDF-1.7", maintype="application", subtype="pdf", disposition="inline", filename="akte.pdf")
    inline["Content-ID"] = "<pdf>"
    m.attach(inline)
    unnamed = EmailMessage()
    unnamed.set_content(b"%PDF-1.7", maintype="application", subtype="pdf")
    m.attach(unnamed)
    parts = formats.email_parts(m)
    assert [p.get_content() for p in parts.texts] == ["The body.\n", "The list's footer.\n"]
    # the picture in the HTML rendering isn't text: listed, though the plain text is the body read; it is a picture
    # the message shows, not a photo to read (#285); the PDF sent inline is an attachment like any other
    assert [n for n, _ in parts.attachments] == ["attachment-1.png", "akte.pdf", "attachment-3.pdf"]
    assert parts.pictures == [parts.attachments[0][1]]
    # a photo pasted into the text (as Outlook and Apple Mail send one) is too large for a logo: read, not skipped
    pasted = EmailMessage()
    pasted.set_content("<p>The deed:</p><img src='cid:photo'>", subtype="html")
    pasted.add_related(b"\xff\xd8\xff" + b"\0" * formats.MAX_LAYOUT_PICTURE_BYTES, maintype="image", subtype="jpeg",
                       cid="<photo>", filename="IMG_1234.jpeg")
    found = formats.email_parts(pasted)
    assert [n for n, _ in found.attachments] == ["IMG_1234.jpeg"] and found.pictures == []
    reading = read(write(tmp_path, "m.eml", bytes(m)), "eml", LIMIT)
    assert reading.passages[0].text.endswith("The body.\n\nThe list's footer.")
    html_body = EmailMessage()
    html_body.set_content("<p>Only HTML</p><img src='cid:logo'>", subtype="html")
    html_body.add_related(b"png", maintype="image", subtype="png", cid="<logo>")
    assert [n for n, _ in formats.email_parts(html_body).attachments] == ["attachment-1.png"]  # shown in the body read
    cal = EmailMessage()
    cal.set_content("x")
    cal.add_attachment(b"BEGIN:VCALENDAR", maintype="text", subtype="calendar", disposition="attachment")
    assert [n for n, _ in formats.email_parts(cal).attachments] == ["attachment-1.ics"]


def test_a_plain_email_of_one_part_is_read(tmp_path):
    data = b"From: lotte@firm.example\nTo: jan@firm.example\nSubject: Deed\n\nThe deed is ready.\n"
    parts = formats.email_parts(formats.parse_email(data))
    assert len(parts.texts) == 1 and parts.attachments == []
    assert texts(read(write(tmp_path, "m.eml", data), "eml", LIMIT)) == [
        (["Deed"], "From: lotte@firm.example\nTo: jan@firm.example\nSubject: Deed\n\nThe deed is ready.", None)]


def test_a_file_in_the_html_rendering_is_listed_when_the_plain_text_is_read():
    """As Apple Mail sends HTML mail with a file placed in its text: alternative{plain, mixed{html, pdf, html}}."""
    from email.message import EmailMessage
    m = EmailMessage()
    m.make_alternative()
    plain, mixed = EmailMessage(), EmailMessage()
    plain.set_content("The text.")
    mixed.make_mixed()
    for part in ("<p>Before</p>", None, "<p>After</p>"):
        p = EmailMessage()
        if part is None:
            p.set_content(b"%PDF-1.7", maintype="application", subtype="pdf", filename="akte.pdf", disposition="inline")
        else:
            p.set_content(part, subtype="html")
        mixed.attach(p)
    m.attach(plain)
    m.attach(mixed)
    parts = formats.email_parts(m)
    assert [p.get_content() for p in parts.texts] == ["The text.\n"] and [n for n, _ in parts.attachments] == ["akte.pdf"]
    invitation = EmailMessage()  # as Outlook sends one: alternative{plain, html, calendar}
    invitation.set_content("Meeting.")
    invitation.add_alternative("<p>Meeting.</p>", subtype="html")
    invitation.add_alternative("BEGIN:VCALENDAR", subtype="calendar")
    assert [n for n, _ in formats.email_parts(invitation).attachments] == ["attachment-1.ics"]


def test_an_email_with_more_parts_than_any_real_one_is_refused_before_parsing(monkeypatch):
    monkeypatch.setattr(formats, "MAX_EMAIL_PARTS", 3)
    # parts with no Content-Type (plain text, by MIME's default) count as well: by their boundary lines
    data = b"Content-Type: multipart/mixed; boundary=b\n\n" + b"".join(b"--b\nContent-Disposition: inline\n\nx\n" for _ in range(5))
    with pytest.raises(Unreadable) as e:
        formats.parse_email(data)
    assert e.value.code == "document.too_large"


def test_an_email_with_a_header_that_cant_be_parsed_is_still_read(tmp_path):
    data = b"From: " + b"(" * 5000 + b"\nSubject: Deed\n\nThe deed is ready.\n"
    reading = read(write(tmp_path, "m.eml", data), "eml", LIMIT)
    text = "\n".join(p.text for p in reading.passages)  # the long header is cut into passages
    assert text.startswith("From: (((") and "Subject: Deed" in text and text.endswith("The deed is ready.")


def test_an_email_nested_past_any_mail_program_is_refused_with_a_reason(tmp_path):
    deep = b"Content-Type: multipart/mixed; boundary=b0\n\n" + b"".join(
        f"--b{i}\nContent-Type: multipart/mixed; boundary=b{i + 1}\n\n".encode() for i in range(1000))
    for data in (deep, b"Content-Disposition: attachment; filename=" + b"(" * 5000 + b"\n\nx"):
        with pytest.raises(Unreadable) as e:
            formats.email_parts(formats.parse_email(data))
        assert e.value.code == "document.damaged"


def test_html_that_leaves_out_its_end_tags_is_read_as_browsers_read_it(tmp_path):
    page = "<html><head><title>T</title><meta charset=utf-8><body><p>Body text one.</p><object><p>Fallback</p>"
    reading = read(write(tmp_path, "p.html", page), "html", LIMIT)
    assert texts(reading) == [([], "Body text one.\n\nFallback", None)] and reading.furniture == ["T"]
    reading = read(write(tmp_path, "q.html", "<title>Only a title"), "html", LIMIT)
    assert texts(reading) == [([], "Only a title", None)]  # a title never closed: the rest is the page
    reading = read(write(tmp_path, "r.html", "<head><title>T</title><meta charset=utf-8>Loose text<br>more"), "html", LIMIT)
    assert texts(reading) == [([], "Loose text\nmore", None)]  # text in the head: the body has begun


def test_json_or_xml_nested_too_deep_is_refused(tmp_path):
    for name, kind, data in [("deep.json", "json", "[" * 150 + "]" * 150), ("deep.xml", "xml", "<a>" * 150 + "</a>" * 150)]:
        with pytest.raises(Unreadable) as e:
            read(write(tmp_path, name, data), kind, LIMIT)
        assert e.value.code == "document.too_large", name


def test_a_kept_text_file_is_served_in_the_character_set_it_was_read_in():
    assert formats.content_type("é".encode(), "txt") == "text/plain; charset=utf-8"
    assert formats.content_type("é".encode("cp1252"), "csv") == "text/plain; charset=windows-1252"
    assert formats.content_type("é".encode("utf-16"), "txt") == "text/plain; charset=utf-16"
    assert formats.content_type('<meta charset="iso-8859-15"><p>€</p>'.encode("iso-8859-15"), "html") == "text/plain; charset=iso8859-15"
    assert formats.content_type(b"%PDF", "pdf") == "application/pdf" and formats.content_type(b"x", "eml") == "message/rfc822"


def test_json_and_xml_with_too_many_values_are_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(formats, "MAX_CELLS", 10)
    for name, kind, data in [("many.json", "json", "[" + ",".join(["1"] * 20) + "]"),
                             ("many.xml", "xml", "<r>" + "<v>1</v>" * 20 + "</r>")]:
        with pytest.raises(Unreadable) as e:
            read(write(tmp_path, name, data), kind, LIMIT)
        assert e.value.code == "document.too_large", name


# ---------------------------------------------------------------------- OpenDocument and PowerPoint (suveryn-tracker#271)
# fixtures/deed.odt, prices.ods and deck.odp are LibreOffice 24.2's own conversions of a fictional Word file, workbook
# and deck (python-docx, openpyxl, python-pptx); fixtures/deck.pptx is that deck.
def test_an_opendocument_text_is_read_by_section_as_word_is():
    reading = read(FIXTURES / "deed.odt", "odt", LIMIT)
    assert texts(reading) == [
        (["Article 1"], "The price is EUR 300 000.", None),
        (["Article 1", "Parties"], "| Name | Role |\n| Lotte Verbeke | seller |", None),
        (["Article 2"], "Signed at the office.", None)]
    assert reading.furniture == ["Footer: Office Testdorp"]  # a footer: checked for the mark, not stored


def test_an_opendocument_spreadsheet_is_read_as_the_same_workbook_in_excel(tmp_path):
    import openpyxl as xl
    wb = xl.Workbook()
    ws = wb.active
    ws.title = "Prices"
    for row in (["Item", "Amount", "Date", "Paid"], ["chair", 100.5, datetime(2026, 10, 19), True],  # noqa: DTZ001
                ["table", 200, datetime(2026, 11, 1), False]):  # noqa: DTZ001
        ws.append(row)
    ws["A10"] = "far"
    wb.create_sheet("Price list")["B2"] = "x"
    wb.save(tmp_path / "prices.xlsx")
    assert texts(read(FIXTURES / "prices.ods", "ods", LIMIT)) == texts(read(tmp_path / "prices.xlsx", "xlsx", LIMIT)) == [
        ([], "| Item | Amount | Date | Paid |\n| chair | 100.5 | 2026-10-19 | TRUE |\n| table | 200 | 2026-11-01 | FALSE |\n| far |",
         "Prices!A1:D10"),
        ([], "|  | x |", "'Price list'!A2:B2")]


@pytest.mark.parametrize("name, kind", [("deck.pptx", "pptx"), ("deck.odp", "odp")])
def test_a_deck_is_read_slide_by_slide_each_numbered_as_a_page(name, kind):
    reading = read(FIXTURES / name, kind, LIMIT)
    assert reading.pages == 3  # the third slide is empty: counted, nothing to read on it
    assert [(p.headings, p.text, p.page) for p in reading.passages] == [
        (["Deed intake"], "First point\nSecond point\n\nSay this aloud.", 1),  # the speaker notes after the slide's text
        (["Parties"], "In a group", 2),  # text in a group of shapes
        (["Parties"], "| Name | Role |\n| Lotte | seller |", 2)]


def odf(tmp_path: Path, kind: str, content: str, mimetype: str | None = None, manifest: str = "") -> Path:
    path = tmp_path / f"x.{kind}"
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", mimetype or formats.ODF_TYPES[kind])
        z.writestr("content.xml", content)
        if manifest:
            z.writestr("META-INF/manifest.xml", manifest)
    return path


NS = ('xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0" xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0" '
      'xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0"')


@pytest.mark.parametrize("fonts, said", [  # LibreOffice 24.2's way to name a style's font, and 26.2's
    ('<office:font-face-decls><style:font-face style:name="F1" svg:font-family="Wingdings"/></office:font-face-decls>', 'style:font-name="F1"'),
    ("", 'fo:font-family="Wingdings"'), ("", "fo:font-family=\"'Wingdings 2'\"")])
def test_a_ticked_box_of_a_symbol_font_is_read_however_the_font_is_named(tmp_path, fonts, said):
    spaces = " ".join(f'xmlns:{k}="urn:oasis:names:tc:opendocument:xmlns:{v}:1.0"' for k, v in
                      (("style", "style"), ("fo", "xsl-fo-compatible"), ("svg", "svg-compatible")))
    box = "\uf052" if "Wingdings 2" in said else "\uf0fe"
    content = (f'<office:document-content {NS} {spaces}>{fonts}<office:automatic-styles><style:style style:name="T1" style:family="text">'
               f'<style:text-properties {said}/></style:style></office:automatic-styles><office:body><office:text>'
               f'<text:p>Agreed: <text:span text:style-name="T1">{box}</text:span></text:p></office:text></office:body></office:document-content>')
    assert texts(read(odf(tmp_path, "odt", content), "odt", LIMIT)) == [([], "Agreed: ☑", None)]


def test_an_opendocument_texts_spaces_notes_comments_and_deletions_are_read_as_it_reads(tmp_path):
    content = (f'<office:document-content {NS}><office:body><office:text>'
               '<text:tracked-changes><text:changed-region><text:deletion><text:p>deleted words</text:p></text:deletion>'
               '</text:changed-region></text:tracked-changes>'
               '<text:h text:outline-level="2">Price</text:h>'
               '<text:p>EUR<text:s text:c="2"/>300<text:tab/>000<text:note><text:note-citation>1</text:note-citation>'
               '<text:note-body><text:p>Before costs.</text:p></text:note-body></text:note>.'
               '<office:annotation><text:p>Check this</text:p></office:annotation></text:p>'
               '<text:list><text:list-item><text:p>One</text:p></text:list-item><text:list-item><text:p>Two</text:p></text:list-item></text:list>'
               '</office:text></office:body></office:document-content>')
    reading = read(odf(tmp_path, "odt", content), "odt", LIMIT)
    assert texts(reading) == [(["Price"], "EUR  300\t000.\n\nBefore costs.\n\nOne\n\nTwo", None)]
    assert reading.furniture == ["Check this"]


def test_a_spreadsheets_million_empty_rows_and_repeated_cells_are_counted_not_written_out(tmp_path, monkeypatch):
    rows = ('<table:table-row table:number-rows-repeated="1048570"><table:table-cell table:number-columns-repeated="1024"/></table:table-row>'
            '<table:table-row><table:table-cell table:number-columns-repeated="3"/><table:table-cell office:value-type="float" '
            'office:value="2.0"><text:p>2,00</text:p></table:table-cell><table:table-cell table:number-columns-repeated="16000"/></table:table-row>')
    content = f'<office:document-content {NS}><office:body><office:spreadsheet><table:table table:name="S">{rows}</table:table></office:spreadsheet></office:body></office:document-content>'
    assert texts(read(odf(tmp_path, "ods", content), "ods", LIMIT)) == [([], "|  |  |  | 2 |", "S!A1048571:D1048571")]
    monkeypatch.setattr(formats, "MAX_CELLS", 10)
    many = (f'<office:document-content {NS}><office:body><office:spreadsheet><table:table table:name="S">'
            '<table:table-row table:number-rows-repeated="1000000"><table:table-cell table:number-columns-repeated="16384" '
            'office:value-type="string"><text:p>x</text:p></table:table-cell></table:table-row></table:table></office:spreadsheet>'
            '</office:body></office:document-content>')  # a few hundred bytes for 16 billion cells
    with pytest.raises(Unreadable) as e:
        read(odf(tmp_path, "ods", many), "ods", LIMIT)
    assert e.value.code == "document.too_large"
    wide = content.replace('table:number-columns-repeated="16000"', 'table:number-columns-repeated="999999999"')
    assert texts(read(odf(tmp_path, "ods", wide), "ods", LIMIT))[0][2] == "S!A1048571:D1048571"  # an empty run costs nothing


@pytest.mark.parametrize("mimetype, manifest, code", [
    ("application/vnd.oasis.opendocument.spreadsheet", "", "document.damaged"),  # an .ods named .odt
    (None, '<manifest:manifest><manifest:file-entry><manifest:encryption-data/></manifest:file-entry></manifest:manifest>',
     "document.password_protected"),
])
def test_an_opendocument_that_isnt_what_it_says_or_is_encrypted_is_refused(tmp_path, mimetype, manifest, code):
    with pytest.raises(Unreadable) as e:
        read(odf(tmp_path, "odt", f"<office:document-content {NS}/>", mimetype, manifest), "odt", LIMIT)
    assert e.value.code == code


def test_opendocument_xml_with_entities_is_never_expanded(tmp_path):
    content = '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><x>&a;</x>'
    with pytest.raises(Unreadable) as e:
        read(odf(tmp_path, "odt", content), "odt", LIMIT)
    assert e.value.code == "document.unreadable"


def test_tables_across_an_opendocument_text_share_one_limit(tmp_path, monkeypatch):
    monkeypatch.setattr(formats, "MAX_CELLS", 100)
    table = '<table:table><table:table-row table:number-rows-repeated="60"><table:table-cell><text:p>x</text:p></table:table-cell></table:table-row></table:table>'
    content = f'<office:document-content {NS}><office:body><office:text>{table * 2}</office:text></office:body></office:document-content>'
    with pytest.raises(Unreadable) as e:  # 60 cells each, 120 together
        read(odf(tmp_path, "odt", content), "odt", LIMIT)
    assert e.value.code == "document.too_large"


DRAW = 'xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0"'


def test_text_boxes_inside_text_boxes_are_read_once_and_quickly(tmp_path):
    """suveryn-tracker#271's review: 24 nested boxes in 591 bytes took 84 s and 4 GB, the innermost read 2^23 times."""
    inner = "<text:p>Innermost.</text:p>"
    for _ in range(24):
        inner = f"<text:p>Box<draw:frame><draw:text-box>{inner}</draw:text-box></draw:frame></text:p>"
    content = f'<office:document-content {NS} {DRAW}><office:body><office:text>{inner}</office:text></office:body></office:document-content>'
    reading = read(odf(tmp_path, "odt", content), "odt", LIMIT)
    text = "\n".join(p.text for p in reading.passages)
    assert text.count("Innermost.") == 1 and text.count("Box") == 24


def test_a_drawing_anchored_in_a_paragraph_is_read_after_it(tmp_path):
    content = (f'<office:document-content {NS} {DRAW}><office:body><office:text><text:p>The plan.<draw:custom-shape>'
               '<text:p>Fictional price EUR 123.456</text:p></draw:custom-shape></text:p></office:text></office:body></office:document-content>')
    assert texts(read(odf(tmp_path, "odt", content), "odt", LIMIT)) == [([], "The plan.\n\nFictional price EUR 123.456", None)]


def test_a_merged_cell_keeps_the_columns_where_they_are(tmp_path):
    """As LibreOffice writes a merged A1:B1: the cell it covers stays a column."""
    rows = ('<table:table-row><table:table-cell table:number-columns-spanned="2"><text:p>Item and kind</text:p></table:table-cell>'
            '<table:covered-table-cell/><table:table-cell><text:p>Amount</text:p></table:table-cell></table:table-row>'
            '<table:table-row><table:table-cell><text:p>Total</text:p></table:table-cell><table:table-cell/>'
            '<table:table-cell office:value-type="float" office:value="350"><text:p>350</text:p></table:table-cell></table:table-row>')
    for kind, body in [("ods", "spreadsheet"), ("odt", "text")]:
        content = f'<office:document-content {NS}><office:body><office:{body}><table:table table:name="S">{rows}</table:table></office:{body}></office:body></office:document-content>'
        reading = read(odf(tmp_path, kind, content), kind, LIMIT)
        assert reading.passages[0].text == "| Item and kind |  | Amount |\n| Total |  | 350 |", kind


def test_comments_on_cells_and_slides_are_furniture_not_text(tmp_path):
    cell = ('<table:table-cell><text:p>Price</text:p><office:annotation><text:p>Check with Jan</text:p></office:annotation></table:table-cell>'
            '<table:table-cell><office:annotation><text:p>Only a comment</text:p></office:annotation></table:table-cell>')
    content = f'<office:document-content {NS}><office:body><office:spreadsheet><table:table table:name="S"><table:table-row>{cell}</table:table-row></table:table></office:spreadsheet></office:body></office:document-content>'
    reading = read(odf(tmp_path, "ods", content), "ods", LIMIT)
    assert texts(reading) == [([], "| Price |", "S!A1:A1")] and reading.furniture == ["Check with Jan", "Only a comment"]
    slide = (f'<office:document-content {NS} {DRAW} xmlns:presentation="urn:oasis:names:tc:opendocument:xmlns:presentation:1.0" '
             'xmlns:officeooo="http://openoffice.org/2009/office"><office:body><office:presentation><draw:page>'
             '<draw:frame presentation:class="outline"><draw:text-box><text:p>Point</text:p></draw:text-box></draw:frame>'
             '<officeooo:annotation><text:p>A reviewer\'s remark</text:p></officeooo:annotation></draw:page>'
             '</office:presentation></office:body></office:document-content>')
    reading = read(odf(tmp_path, "odp", slide), "odp", LIMIT)
    assert [(p.text, p.page) for p in reading.passages] == [("Point", 1)] and reading.furniture == ["A reviewer's remark"]


def test_odd_numbers_in_an_opendocument_are_read_past_not_refused(tmp_path):
    content = (f'<office:document-content {NS}><office:body><office:text><text:h text:outline-level="one">Price</text:h>'
               '<text:p>A<text:s text:c="two"/>B</text:p></office:text></office:body></office:document-content>')
    assert texts(read(odf(tmp_path, "odt", content), "odt", LIMIT)) == [(["Price"], "A B", None)]


def test_an_opendocument_title_is_the_heading_above_the_rest(tmp_path):
    content = (f'<office:document-content {NS} xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0"><office:automatic-styles>'
               '<style:style style:name="P1" style:parent-style-name="Title"/></office:automatic-styles><office:body><office:text>'
               '<text:p text:style-name="P1">Deed of sale</text:p><text:h text:outline-level="1">Price</text:h><text:p>EUR 300.</text:p>'
               '</office:text></office:body></office:document-content>')
    assert texts(read(odf(tmp_path, "odt", content), "odt", LIMIT)) == [(["Deed of sale", "Price"], "EUR 300.", None)]


@pytest.mark.parametrize("kind", ["xlsx", "pptx"])
def test_an_office_file_protected_with_a_password_is_refused_as_such(tmp_path, kind):
    """fixtures/protected.docx: a fictional note encrypted by msoffcrypto-tool (MS-OFFCRYPTO, as Office does);
    fixtures/old.doc: LibreOffice's .doc of it, unencrypted. Both are compound files, not zips."""
    protected, old = (FIXTURES / "protected.docx").read_bytes(), (FIXTURES / "old.doc").read_bytes()
    assert formats.looks_like(kind, protected[:8])
    for data, code in [(protected, "document.password_protected"), (old, "document.damaged")]:  # a .doc renamed
        with pytest.raises(Unreadable) as e:
            read(write(tmp_path, f"x.{kind}", data), kind, LIMIT)
        assert e.value.code == code


def test_a_table_in_a_cell_and_a_footnote_in_a_cell_are_read_with_the_cell(tmp_path):
    inner = '<table:table><table:table-row><table:table-cell><text:p>Inner value</text:p></table:table-cell></table:table-row></table:table>'
    cell = (f'<table:table-cell><text:p>Outer</text:p>{inner}</table:table-cell>'
            '<table:table-cell><text:p>Price<text:note><text:note-body><text:p>Before costs.</text:p></text:note-body></text:note></text:p></table:table-cell>')
    content = (f'<office:document-content {NS}><office:body><office:text><table:table><table:table-row>{cell}</table:table-row>'
               '</table:table></office:text></office:body></office:document-content>')
    assert texts(read(odf(tmp_path, "odt", content), "odt", LIMIT)) == [([], "| Outer Inner value | Price Before costs. |", None)]


# ---------------------------------------------------------------- Excel formulas that were never calculated (suveryn-tracker#443)

def rewritten(source: Path, to: Path, changes: dict[str, tuple[str, str]]) -> Path:
    """The workbook at ``source`` with one piece of text changed in each part named."""
    with zipfile.ZipFile(source) as old, zipfile.ZipFile(to, "w") as new:
        for part in old.namelist():
            data = old.read(part).decode("utf-8")
            if part in changes:
                before, after = changes[part]
                assert before in data
                data = data.replace(before, after)
            new.writestr(part, data)
    return to


def made_by(library: str, path: Path, formula: bool = True) -> Path:
    total = "=SUM(B1:B2)" if formula else 300
    if library == "openpyxl":
        workbook = openpyxl.Workbook()
        for row in (["Price", 100], ["Costs", 200], ["Total", total]):
            workbook.active.append(row)
        workbook.save(path)
    else:
        with pytest.importorskip("xlsxwriter").Workbook(path) as workbook:
            sheet = workbook.add_worksheet()
            for number, row in enumerate((["Price", 100], ["Costs", 200], ["Total", total])):
                sheet.write_row(number, 0, row)
    return path


@pytest.mark.parametrize("library, total", [("openpyxl", "| Total |"), ("xlsxwriter", "| Total | 0 |")])
def test_formulas_their_software_never_calculated_are_told(tmp_path, library, total):
    """Both libraries write a formula without calculating it: openpyxl saves no result, XlsxWriter a 0."""
    reading = read(made_by(library, tmp_path / "x.xlsx"), "xlsx", LIMIT)
    assert total in reading.passages[0].text and reading.warnings == ["document.formulas_unverified"]
    assert read(made_by(library, tmp_path / "y.xlsx", formula=False), "xlsx", LIMIT).warnings == []  # nothing to calculate


def test_a_workbook_excel_calculated_gives_no_warning():
    """fixtures/calculated.xlsx: saved by Excel 16 for Mac; the author's name and folder taken out. One formula shows an
    empty text, which Excel saves as an empty result in a cell marked as text."""
    reading = read(FIXTURES / "calculated.xlsx", "xlsx", LIMIT)
    assert "2876.4" in reading.passages[0].text and reading.warnings == []


SHEET, BOOK = "xl/worksheets/sheet1.xml", "xl/workbook.xml"


@pytest.mark.parametrize("changes, told", [
    ({SHEET: ("<v>2876.4</v>", "")}, True),                                                       # no result
    ({SHEET: ("<v>2876.4</v>", "<v></v>")}, True),                                                # an empty one
    ({BOOK: ('<calcPr calcId="181029"/>', '<calcPr calcId="181029" fullCalcOnLoad="1"/>')}, True),   # asks to be calculated
    ({BOOK: ('<calcPr calcId="181029"/>', '<calcPr calcId="181029" fullCalcOnLoad="0"/>')}, False),
    ({SHEET: ('<c r="C5"><f>SUM(C3:C4)</f><v>2876.4</v>', '<c r="C5" t="inlineStr"><f>SUM(C3:C4)</f><is><t>abc</t></is>')}, False),
    ({SHEET: ("<v>2876.4</v>", "<is><t>abc</t></is>")}, True),                                    # a text openpyxl doesn't read
    ({SHEET: ("<sheetData>", '<x:y xmlns:x="a b:c d"/><sheetData>')}, True),                        # read, but not by lxml
    ({BOOK: ('<calcPr calcId="181029"/>', "")}, False),                                           # says nothing
])
def test_the_marks_of_a_workbook_that_was_not_calculated(tmp_path, changes, told):
    path = rewritten(FIXTURES / "calculated.xlsx", tmp_path / "x.xlsx", changes)
    assert read(path, "xlsx", LIMIT).warnings == (["document.formulas_unverified"] if told else [])


def test_every_sheet_of_the_workbook_is_looked_at_wherever_it_is_and_no_other(tmp_path):
    """A sheet's place in the file is the workbook's to say; a sheet left behind, which the workbook doesn't name, isn't read."""
    source = tmp_path / "moved.xlsx"
    with zipfile.ZipFile(FIXTURES / "calculated.xlsx") as old, zipfile.ZipFile(source, "w") as new:
        for part in old.namelist():
            data = old.read(part).decode("utf-8").replace("worksheets/sheet1.xml", "first.xml")
            new.writestr(part.replace("worksheets/sheet1.xml", "first.xml"), data)
        new.writestr("xl/worksheets/left.xml", old.read(SHEET).decode("utf-8").replace("<v>2876.4</v>", ""))
    assert read(source, "xlsx", LIMIT).warnings == []
    path = rewritten(source, tmp_path / "x.xlsx", {"xl/first.xml": ("<v>2876.4</v>", "")})
    assert read(path, "xlsx", LIMIT).warnings == ["document.formulas_unverified"]


def test_looking_at_forty_thousand_formulas_takes_less_than_a_second(tmp_path):
    import time

    rows = "".join(f'<row r="{n}"><c r="A{n}"><f>1+{n}</f><v>{n + 1}</v></c><c r="B{n}"><f>2+{n}</f><v>{n + 2}</v></c></row>'
                   for n in range(1, 20_001))
    sheet = zipfile.ZipFile(FIXTURES / "calculated.xlsx").read(SHEET).decode("utf-8")
    data = sheet[sheet.index("<sheetData>"):sheet.index("</sheetData>")]
    path = rewritten(FIXTURES / "calculated.xlsx", tmp_path / "x.xlsx", {SHEET: (data, "<sheetData>" + rows)})
    started = time.monotonic()
    assert formats.not_calculated(path, [SHEET]) is False  # each one looked at
    assert time.monotonic() - started < 1


# ---------------------------------------------------------------- "Strict Open XML" (suveryn-tracker#446)

def strict(source: Path, to: Path) -> Path:
    """The file with the names the strict form of ECMA-376 has for the same things."""
    with zipfile.ZipFile(source) as old, zipfile.ZipFile(to, "w") as new:
        for part in old.namelist():
            new.writestr(part, re.sub(rb"http://schemas\.openxmlformats\.org/(\w+)/2006/", rb"http://purl.oclc.org/ooxml/\1/", old.read(part)))
    return to


@pytest.mark.parametrize("name", ["calculated.xlsx", "marked-table.xlsx", "deck.pptx", "deck-footer.pptx"])
def test_a_strict_file_reads_as_the_usual_one(tmp_path, name):
    kind = name.partition(".")[2]
    usual = read(FIXTURES / name, kind, LIMIT)
    assert usual.passages and read(strict(FIXTURES / name, tmp_path / name), kind, LIMIT) == usual


def test_a_strict_workbook_saved_by_excel():
    """fixtures/strict.xlsx: saved by Excel 16 for Mac as Strict Open XML Spreadsheet, the author's name and folder taken out.
    Excel wrote 14:30 as 14:29:59.9999999999968050, and one text holds a name of the strict form."""
    reading = read(FIXTURES / "strict.xlsx", "xlsx", LIMIT)
    assert reading.passages[0].text.split("\n") == [
        "| Item | Value |", "| Price | 412500 |", "| Costs | 1250.5 |", "| Total | 413750.5 |", "| Signed on | 2027-01-02 |",
        "| At | 14:30:00 |", "| Keys handed over | 2027-03-01 09:15 |", "| Nothing |",
        "| Text | see http://purl.oclc.org/ooxml/spreadsheetml/main |"]
    assert reading.warnings == []


@pytest.mark.parametrize("written, read_as", [
    ("09:15:00", "09:15:00"), ("09:14:59.5", "09:14:59.500000"), ("23:59:59.9999999", "00:00:00"),
    ("2026-12-31T23:59:59.9999999", "2027-01-01"), ("9999-12-31T23:59:59.9999999", "9999-12-31 23:59"), ("1899-12-30", "1899-12-30")])
def test_a_time_in_a_strict_workbook_is_the_one_that_was_meant(tmp_path, written, read_as):
    path = rewritten(FIXTURES / "strict.xlsx", tmp_path / "x.xlsx", {SHEET: ("<v>14:29:59.9999999999968050</v>", f"<v>{written}</v>")})
    assert f"| At | {read_as} |" in read(path, "xlsx", LIMIT).passages[0].text


def test_a_text_that_holds_a_name_of_the_strict_form_stays_as_written(tmp_path):
    text = 'x="http://purl.oclc.org/ooxml/a/b" or http://purl.oclc.org/ooxml/c/d'
    path = rewritten(FIXTURES / "strict.xlsx", tmp_path / "x.xlsx", {"xl/sharedStrings.xml": ("see http://purl.oclc.org/ooxml/spreadsheetml/main", text)})
    assert f"| Text | {text} |" in read(path, "xlsx", LIMIT).passages[0].text


def test_a_strict_workbook_nobody_calculated_is_told(tmp_path):
    path = rewritten(FIXTURES / "strict.xlsx", tmp_path / "x.xlsx", {SHEET: ("<v>413750.5</v>", "")})
    assert read(path, "xlsx", LIMIT).warnings == ["document.formulas_unverified"]


def test_a_usual_file_is_read_where_it_is_and_a_strict_one_stays_as_it_was(tmp_path):
    usual = FIXTURES / "calculated.xlsx"
    assert formats.in_usual_form(usual, BOOK, "Excel") is usual
    path = strict(usual, tmp_path / "x.xlsx")
    before = path.read_bytes()
    read(path, "xlsx", LIMIT)
    assert path.read_bytes() == before


def test_a_damaged_strict_file_is_damaged_unless_only_a_picture_is(tmp_path):
    path = strict(FIXTURES / "calculated.xlsx", tmp_path / "x.xlsx")
    with zipfile.ZipFile(path, "a") as file:
        file.writestr("xl/media/image1.png", b"picture " * 50)
    good = read(path, "xlsx", LIMIT)
    data = path.read_bytes()
    path.write_bytes(data.replace(b"picture picture", b"pictxre picture", 1))  # its checksum is wrong now
    assert read(path, "xlsx", LIMIT) == good
    path.write_bytes(data.replace(b"<v>2876.4</v>", b"<v>9876.4</v>", 1))
    with pytest.raises(Unreadable) as e:
        read(path, "xlsx", LIMIT)
    assert e.value.code == "document.damaged"


# ---------------------------------------------------------------- Office files with macros (suveryn-tracker#444)

@pytest.mark.parametrize("source, kind", [("calculated.xlsx", "xlsm"), ("deck.pptx", "pptm")])
def test_a_workbook_and_a_deck_with_macros_read_as_without_them(tmp_path, source, kind):
    path = with_macros(FIXTURES / source, tmp_path / f"x.{kind}")
    reading = read(path, kind, LIMIT)
    assert reading == read(FIXTURES / source, formats.WITHOUT_MACROS[kind], LIMIT) and reading.passages
    assert SECRET not in "".join(p.text for p in reading.passages)
    assert formats.looks_like(kind, path.read_bytes()[:formats.HEAD_BYTES]) and not formats.looks_like(kind, b"%PDF-1.7")
    assert formats.content_type(b"", kind).endswith(".macroEnabled.12")  # and the original goes back as what it is


def test_a_sheet_of_excels_older_macros_is_left_out(tmp_path):
    """Made from the workbook Excel saved: a second sheet whose type says it holds macros, as Excel 4 kept them in cells."""
    path = tmp_path / "x.xlsm"
    sheet = ('<?xml version="1.0"?><xm:macrosheet xmlns:xm="http://schemas.microsoft.com/office/excel/2006/main" '
             'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData><row r="1"><c r="A1" t="str">'
             '<f>ALERT("x")</f></c></row><row r="2"><c r="A2" t="inlineStr"><is><t>PrintAllPages</t></is></c></row></sheetData></xm:macrosheet>')
    added = {"[Content_Types].xml": ("</Types>", '<Override PartName="/xl/macrosheets/sheet1.xml" ContentType="application/vnd.ms-excel.macrosheet+xml"/></Types>'),
             BOOK: ("</sheets>", '<sheet name="Macro1" sheetId="9" r:id="rId99"/></sheets>'),
             "xl/_rels/workbook.xml.rels": ("</Relationships>", '<Relationship Id="rId99" Type="http://schemas.microsoft.com/office/2006/relationships/xlMacrosheet" Target="macrosheets/sheet1.xml"/></Relationships>')}
    rewritten(FIXTURES / "calculated.xlsx", path, added)
    with zipfile.ZipFile(path, "a") as file:
        file.writestr("xl/macrosheets/sheet1.xml", sheet)
    assert len(openpyxl.load_workbook(path, read_only=True).worksheets) == 2  # openpyxl takes it for a sheet like any other
    assert read(path, "xlsm", LIMIT) == read(FIXTURES / "calculated.xlsx", "xlsx", LIMIT)


def test_a_list_of_types_that_declares_an_entity_is_no_reason_to_refuse_a_workbook(tmp_path):
    path = rewritten(FIXTURES / "calculated.xlsx", tmp_path / "y.xlsx", {"[Content_Types].xml": ("</Types>", "<!-- a remark --></Types>")})
    assert read(path, "xlsx", LIMIT).passages
    path = rewritten(FIXTURES / "calculated.xlsx", tmp_path / "x.xlsx", {"[Content_Types].xml": ("<Types", '<!DOCTYPE Types [<!ENTITY a "b">]><!-- made by hand --><Types')})
    assert read(path, "xlsx", LIMIT) == read(FIXTURES / "calculated.xlsx", "xlsx", LIMIT)


@pytest.mark.parametrize("name, kind", [("deck-footer.pptx", "pptx"), ("deck-footer.odp", "odp")])
def test_a_slides_footer_and_date_are_furniture(name, kind):
    """fixtures/deck-footer.pptx: python-pptx, a slide with its layout's footer and date; .odp: LibreOffice's of it,
    which declares the footer once for the deck (presentation:footer-decl)."""
    reading = read(FIXTURES / name, kind, LIMIT)
    assert [(p.text, p.page) for p in reading.passages] == [("Point", 1)]
    assert {"Office Testdorp, confidential", "25 November 2026"} <= set(reading.furniture)


@pytest.mark.parametrize("name, kind", [("prices.ods", "ods"), ("deck.odp", "odp"), ("deed.odt", "odt"), ("deck.pptx", "pptx")])
def test_a_damaged_package_is_refused_as_damaged_not_as_a_crash(tmp_path, name, kind):
    data = bytearray((FIXTURES / name).read_bytes())
    with zipfile.ZipFile(FIXTURES / name) as z:  # the compressed bytes of the main part, garbled
        info = z.getinfo({"ods": "content.xml", "odp": "content.xml", "odt": "content.xml", "pptx": "ppt/slides/slide1.xml"}[kind])
    start = info.header_offset + 30 + len(info.filename.encode()) + len(info.extra)
    data[start + 10:start + 40] = b"\xff" * 30
    with pytest.raises(Unreadable) as e:
        read(write(tmp_path, name, bytes(data)), kind, LIMIT)
    assert e.value.code == "document.damaged"


@pytest.mark.parametrize("member", ["mimetype", "META-INF/manifest.xml"])
def test_an_opendocument_with_a_damaged_small_part_is_damaged_too(tmp_path, member):
    data = bytearray((FIXTURES / "deed.odt").read_bytes())
    with zipfile.ZipFile(FIXTURES / "deed.odt") as z:
        info = z.getinfo(member)
    start = info.header_offset + 30 + len(info.filename.encode()) + len(info.extra)
    data[start:start + min(info.compress_size, 8)] = b"\xff" * min(info.compress_size, 8)
    with pytest.raises(Unreadable) as e:
        read(write(tmp_path, "x.odt", bytes(data)), "odt", LIMIT)
    assert e.value.code == "document.damaged"


def test_a_deck_that_lists_a_slide_it_doesnt_hold_is_damaged(tmp_path):
    path = tmp_path / "x.pptx"
    with zipfile.ZipFile(FIXTURES / "deck.pptx") as src, zipfile.ZipFile(path, "w") as out:
        for info in src.infolist():
            if info.filename != "ppt/slides/slide1.xml":
                out.writestr(info, src.read(info))
    with pytest.raises(Unreadable) as e:
        read(path, "pptx", LIMIT)
    assert e.value.code == "document.damaged"


def test_an_amount_over_two_lines_is_one_amount_in_every_kind_of_file(tmp_path):
    """Each kind of file that hands on a line end inside a sentence (suveryn-tracker#423)."""
    from email.message import EmailMessage
    from suveryn_harness.values import read as amounts
    cut = "The purchase price is one million\ntwo hundred thousand euros."
    mail = EmailMessage()
    mail["Subject"] = "Price"
    mail.set_content(cut)
    files = {"txt": cut.encode(), "md": cut.encode(), "eml": bytes(mail), "html": f"<p>{cut.replace(chr(10), '<br>')}</p>".encode()}
    for kind, content in files.items():
        (tmp_path / f"test.{kind}").write_bytes(content)
    paths = {kind: tmp_path / f"test.{kind}" for kind in files}
    for kind, path in paths.items():
        text = "\n\n".join(p.text for p in read(path, kind, LIMIT).passages)
        assert "million\ntwo" in text, kind
        assert [int(f.value) for f in amounts(text) if f.measure == "EUR"] == [1_200_000], kind


def test_the_paragraphs_of_a_slide_never_make_one_amount(tmp_path):
    """The reader puts one line end between a slide's paragraphs, without their bullets (suveryn-tracker#423)."""
    from pptx import Presentation
    from suveryn_harness.values import read as amounts
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[1])
    slide.shapes.title.text = "Sale"
    slide.placeholders[1].text = "Apartments sold: 12\n300 parking spaces are left\nPrice: one million\nTwo hundred thousand euros on signing"
    deck.save(tmp_path / "test.pptx")
    text = "\n\n".join(p.text for p in read(tmp_path / "test.pptx", "pptx", LIMIT).passages)
    assert "12\n300" in text
    assert [int(f.value) for f in amounts(text)] == [12, 300, 1_000_000, 200_000]
