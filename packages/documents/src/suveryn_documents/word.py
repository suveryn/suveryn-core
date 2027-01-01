"""Word files (.docx, .doc), opened by LibreOffice and read as OpenDocument text is (``formats.read_odt``).

A Word file doesn't store what a person sees: "Article 2.2" is a list Word counts when it shows the page. LibreOffice
counts as Word does and gives each number (``suveryn_harness.libreoffice.numbered``), and its OpenDocument holds the
footnotes in their place, a text box once, and what stands in a fill-in field. Tried against Word itself, with
Docling, pandoc and python-docx beside it: suveryn-tracker#442.

LibreOffice runs as it does for old PowerPoint files (``old_office``): in the reader's private work directory and process
group, no macros, no links, never with a network, within a time limit. ``SUVERYN_SOFFICE`` and
``SUVERYN_SOFFICE_PYTHON`` say where it is.

LibreOffice is given a copy of a .docx that says what was saved (``_as_saved``): it would fill in a date field with the
day it is read, and leaves the changes of a protected file as they are. A .doc can't be changed so; there such a field is
left out. What can't be read right is told (``WARNINGS``).
"""

import re
import shutil
import zipfile
import zlib
from pathlib import Path

from lxml import etree

from . import formats, old_office
from .reading import Unreadable
from suveryn_harness import libreoffice
from suveryn_harness.config import LibreOfficeSettings
from suveryn_limits import limits

SECONDS = limits.reader.libreoffice_seconds
EQUATION, FIELD, NUMBERS, SYMBOL = WARNINGS = (
    "document.equation_unsupported", "document.field_unsupported", "document.numbers_unverified", "document.symbol_unsupported")

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
# The same two in a file saved as "Strict Open XML": other names for the same things, made the usual ones in the copy.
STRICT = {b"http://purl.oclc.org/ooxml/wordprocessingml/main": W[1:-1].encode(), b"http://purl.oclc.org/ooxml/officeDocument/math": M[1:-1].encode()}
STORY = ("word/document.xml", "word/footnotes.xml", "word/endnotes.xml")  # the parts a person reads
# Fields LibreOffice shows from what the file says, without a saved result: a form's tick box and list.
SHOWN = {"FORMCHECKBOX", "FORMDROPDOWN"}
SYMBOL_FIELD = re.compile(r'\s*SYMBOL\s+(\d{1,3})\b.*?\\f\s*"?((?:Wingdings|Webdings|Symbol)[ 23]*)', re.IGNORECASE)
COUNTED = {"AUTONUM", "AUTONUMLGL", "AUTONUMOUT", "LISTNUM"}  # numbers Word makes in a field and doesn't save


# A button Word shows as its text ("Click here and type a name"); a double click runs a macro or goes somewhere.
BUTTON = re.compile(r'\s*(?:MACROBUTTON|GOTOBUTTON)\s+(?:"[^"]*"|\S+)(?:\s|$)', re.IGNORECASE)


def _name(code: str) -> str:
    return (code.split() or [""])[0].upper()


def _unsaved(code: str, warnings: set[str]):
    """What stands for a field that saves no result: a symbol as Word otherwise inserts one, a button's text; else None, and
    an equation or a number is told."""
    name = _name(code)
    if (button := BUTTON.match(code)) and (text := code[button.end():].strip()):
        shown = etree.Element(f"{W}t")
        shown.text = text
        return shown
    if name == "SYMBOL":
        if found := SYMBOL_FIELD.match(code):
            return etree.Element(f"{W}sym", {f"{W}font": found[2].strip(), f"{W}char": f"F0{int(found[1]) & 0xFF:02X}"})
    elif name in COUNTED:
        warnings.add(NUMBERS)
    elif name == "EQ":
        warnings.add(EQUATION)
    return None


def _button(field: dict) -> bool:
    """Whether the field is a button. What it shows stands in its code, after the macro's name or the place it goes to: kept
    where it is, with its tabs, breaks and symbols."""
    if not (button := BUTTON.match(field["code"])):
        return False
    before, kept = button.end(), []
    for p in field["parts"]:
        if p.tag in (f"{W}instrText", f"{W}t"):
            text = p.text or ""
            if len(text) > before:
                p.text, p.tag = text[before:], f"{W}t"
                p.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
                kept.append(p)
            before = max(0, before - len(text))
        elif p.tag != f"{W}fldChar" and not before:
            kept.append(p)
    if kept and kept[-1].tag == f"{W}t":
        kept[-1].text = kept[-1].text.rstrip()  # the space before the field's end
    if not any(p.tag != f"{W}t" or p.text for p in kept):
        return False  # its code shows nothing: a result saved with it stays
    field["parts"] = [p for p in field["parts"] if p not in kept] + field["shown"]
    return True


def _as_saved(story, warnings: set[str]) -> None:
    """Each field replaced by the result saved with it, in place; ``warnings`` hears of an equation or a number that has
    none. A field runs from its begin mark over its code to a separator, its result and its end mark, and may hold others."""
    for simple in list(story.iter(f"{W}fldSimple")):
        if _name(code := simple.get(f"{W}instr", "")) not in SHOWN:
            saved = [child for child in simple if child.tag != f"{W}fldData"]
            if (made := _unsaved(code, warnings)) is not None:
                saved = [etree.Element(f"{W}r")]
                saved[0].append(made)
            parent, at = simple.getparent(), simple.getparent().index(simple)
            parent[at:at + 1] = saved
    for bound in list(story.iter(f"{W}dataBinding")):  # a control bound to other data: what it shows was saved
        bound.getparent().remove(bound)
    open_fields: list[dict] = []
    for run in list(story.iter(f"{W}r")):
        for part in [p for p in run if p.tag != f"{W}rPr"]:
            kind = part.get(f"{W}fldCharType") if part.tag == f"{W}fldChar" else None
            if kind == "begin":
                open_fields.append({"parts": [part], "shown": [], "code": "", "result": False})
            elif kind and open_fields:
                open_fields[-1]["parts"].append(part)
                if kind == "separate":
                    open_fields[-1]["result"] = True
                elif kind == "end":
                    field = open_fields.pop()
                    if _name(field["code"]) not in SHOWN:
                        if _button(field):
                            pass
                        elif (made := _unsaved(field["code"], warnings)) is not None:
                            part.addprevious(made)
                            field["parts"] += field["shown"]  # the same, saved
                        elif _name(field["code"]) == "SYMBOL" and not field["shown"]:
                            unknown = etree.Element(f"{W}t")
                            unknown.text = "\ufffd"
                            part.addprevious(unknown)
                            warnings.add(SYMBOL)
                        for p in field["parts"]:
                            if p.getparent() is not None:
                                p.getparent().remove(p)
            elif (field := next((f for f in reversed(open_fields) if not f["result"]), None)) is not None:
                field["parts"].append(part)  # the code, or what a field inside it gave
                field["code"] += part.text or "" if part.tag in (f"{W}instrText", f"{W}t") else ""
            elif open_fields:
                open_fields[-1]["shown"].append(part)
    for field in open_fields:  # never closed: a damaged file, whose text LibreOffice would leave out from there on
        for mark in [p for p in field["parts"] if p.tag in (f"{W}fldChar", f"{W}instrText") and p.getparent() is not None]:
            mark.getparent().remove(mark)


def _copy(path: Path, to: Path) -> set[str]:
    """The .docx at ``path`` copied to ``to`` as it was saved: its fields by their results (``_as_saved``), and without its
    protection, which would keep LibreOffice from accepting tracked changes. Returns the warnings. lxml reads no
    entities and nothing outside the file."""
    warnings: set[str] = set()
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    with zipfile.ZipFile(path) as source, zipfile.ZipFile(to, "w", zipfile.ZIP_DEFLATED) as copy:
        for name in dict.fromkeys(source.namelist()):
            data = source.read(name)
            if name in (*STORY, "word/settings.xml"):
                for strict, usual in STRICT.items():
                    data = data.replace(strict, usual)
                part = etree.fromstring(data, parser)
                if name in STORY:
                    _as_saved(part, warnings)
                    objects = (o.get("ProgID", "") for o in part.iter("{urn:schemas-microsoft-com:office:office}OLEObject"))
                    if part.find(f".//{M}oMath") is not None or any(o.startswith("Equation") for o in objects):
                        warnings.add(EQUATION)
                else:
                    for locked in [e for e in part if e.tag in (f"{W}documentProtection", f"{W}writeProtection", f"{W}trackRevisions")]:
                        part.remove(locked)
                data = etree.tostring(part, xml_declaration=True, encoding="UTF-8", standalone=True)
            copy.writestr(name, data)
    return warnings


def _old_equation(path: Path) -> bool:
    """Whether a .doc holds an equation: Word keeps its own in the file as the XML a .docx has, the old editor's as an
    object with a stream of its own."""
    import olefile

    with open(path, "rb") as f:
        if b"oMath" in f.read():
            return True
    try:
        with olefile.OleFileIO(str(path)) as ole:
            return any(stream[-1] == "Equation Native" for stream in ole.listdir())
    except Exception:  # noqa: BLE001 - olefile raises many kinds for a broken compound file; LibreOffice says it is damaged
        return False


def _numbers_in_a_box(odt: Path) -> bool:
    """Whether a text box holds a numbered paragraph: LibreOffice gives no number there."""
    def used(element, style: str | None = None, level: int = 0):
        """The list style and level of each paragraph in ``element``; a list inside one has its style, a level deeper."""
        for child in element:
            if child.tag == f"{formats.T}list":
                yield from used(child, child.get(f"{formats.T}style-name") or style, level + 1)
            elif child.tag in (f"{formats.T}p", f"{formats.T}h") and level:
                yield style, str(level)
            else:
                yield from used(child, style, level)

    content = formats._odf_part(odt, "odt", "content.xml")
    levels = {u for tag in ("custom-shape", "text-box") for shape in content.iter(f"{formats.D}{tag}") for u in used(shape)}
    return bool(levels) and any(
        (style.get(f"{formats.S}name"), numbered.get(f"{formats.T}level")) in levels
        for part in (content, formats._odf_part(odt, "odt", "styles.xml")) for style in part.iter(f"{formats.T}list-style")
        for numbered in style.iter(f"{formats.T}list-level-style-number"))


def _plain(text: str, warnings: set[str]) -> str:
    """``text`` with each character only a symbol font knows as the sign for an unknown one."""
    if not any("\ue000" <= c <= "\uf8ff" for c in text):
        return text
    warnings.add(SYMBOL)
    return "".join("\ufffd" if "\ue000" <= c <= "\uf8ff" else c for c in text)


def read(path: Path, kind: str, work: Path, limit: int) -> formats.Reading:
    """Read the Word file at ``path`` (``kind``: "docx", "docm" or "doc") in ``work``, a private work directory; passages of at
    most ``limit`` characters where they can be split. Raises ``Unreadable`` with a code when it can't be read."""
    source = work / f"document.{formats.WITHOUT_MACROS.get(kind, kind)}"
    if kind != "doc":
        formats.check_zip(path, "word/document.xml", "Word")
        try:
            warnings = _copy(path, source)
        except (zipfile.BadZipFile, zlib.error, EOFError, OSError, RuntimeError, NotImplementedError, etree.XMLSyntaxError):
            raise Unreadable("the file is not a valid Word file", "document.damaged") from None
    else:
        if old_office.protected(path, "doc"):
            raise Unreadable("the file is protected with a password", "document.password_protected")
        warnings = {EQUATION} if _old_equation(path) else set()
        shutil.copyfile(path, source)
    office = LibreOfficeSettings.from_env()
    with old_office.refusals("Word"):
        made = libreoffice.numbered(source, work, program=office.program, python=office.python, seconds=SECONDS,
                                    check_seconds=limits.reader.sandbox_check_seconds)
    if made is None:
        raise Unreadable("the file is not a valid Word file", "document.damaged")
    odt, noticed = made
    warnings |= {{"numbers": NUMBERS, "fields": FIELD}[n] for n in noticed}
    if _numbers_in_a_box(odt):
        warnings.add(NUMBERS)
    reading = formats.read(odt, "odt", limit)
    reading.passages = [formats.Passage(_plain(p.text, warnings), [_plain(h, warnings) for h in p.headings], p.place, p.page)
                        for p in reading.passages]
    reading.warnings = sorted(warnings)
    return reading
