"""LibreOffice, run without a network: for Word files (``suveryn_documents.word``) and old PowerPoint files
(``suveryn_documents.old_office``), and as the calculator's engine (``spreadsheet``).

- **Headless, with a fresh profile**: no macros, no links updated (``PROFILE``).
- **Never with a network** (suveryn-tracker#297): checked every time, never taken from a setting (``no_network_prefix``).
  Where this process can't open a network socket at all (the appliance's sandbox refuses every socket but local ones),
  LibreOffice runs as it is; where it can, in a network namespace of its own (``unshare``); where neither holds, it
  doesn't run (``Unavailable``).
- **A time limit**: LibreOffice and everything it started are killed (``TooSlow``).

Run as a program (``python -I libreoffice.py``) it is the calculator's engine, in a process of its own: formulas in as
JSON, values out as JSON (``main``). Run with ``number`` it asks LibreOffice for the numbers in a Word file (``_number``),
under the system's Python, which has LibreOffice's own module for that (``uno``). It imports the standard library only
otherwise, so it starts in a moment.
"""

import functools
import json
import logging
import os
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET
from html import escape
from pathlib import Path

log = logging.getLogger(__name__)

NO_NETWORK = ["unshare", "--net", "--map-root-user"]  # util-linux: a new network namespace, with only a loopback that is down

# The profile's settings: no macros, no links updated (Writer and Impress: 1 is "never"; Calc: 1 is "never" too), no
# referer to untrusted links.
PROFILE = """<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry" xmlns:xs="http://www.w3.org/2001/XMLSchema"
           xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="DisableMacrosExecution" oor:op="fuse"><value>true</value></prop></item>
<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop></item>
<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="BlockUntrustedRefererLinks" oor:op="fuse"><value>true</value></prop></item>
<item oor:path="/org.openoffice.Office.Writer/Content/Update"><prop oor:name="Link" oor:op="fuse"><value>1</value></prop></item>
<item oor:path="/org.openoffice.Office.Impress/Content/Update"><prop oor:name="Link" oor:op="fuse"><value>1</value></prop></item>
<item oor:path="/org.openoffice.Office.Calc/Content/Update"><prop oor:name="Link" oor:op="fuse"><value>1</value></prop></item>
</oor:items>
"""


class Unavailable(Exception):
    """LibreOffice isn't installed here, or can't be run without a network."""


class TooSlow(Exception):
    """LibreOffice took longer than its time limit, and was stopped."""


@functools.cache
def without_network(check_seconds: float) -> list[str]:
    """The prefix that runs a program with no network (``NO_NETWORK``), or [] where the system allows no namespace (a
    sandbox that forbids nesting one)."""
    tool = shutil.which(NO_NETWORK[0])
    if tool:
        try:
            if subprocess.run([tool, *NO_NETWORK[1:], "true"], capture_output=True, timeout=check_seconds).returncode == 0:
                return [tool, *NO_NETWORK[1:]]
        except (OSError, subprocess.SubprocessError):
            pass
    return []


def network_refused() -> bool:
    """Whether this process can't open a network socket at all: IPv4 and IPv6, TCP and UDP (name lookups travel by
    UDP), each refused by the system (EACCES or EPERM, as the appliance's seccomp filter answers) or its family not
    available (EAFNOSUPPORT, as systemd's RestrictAddressFamilies answers). A socket opened, or any other error
    (too many files open, say), is no proof: then the network counts as reachable. Checked each time."""
    import errno
    import socket

    refused = (errno.EACCES, errno.EPERM, errno.EAFNOSUPPORT)
    for family in (socket.AF_INET, socket.AF_INET6):
        for kind in (socket.SOCK_STREAM, socket.SOCK_DGRAM):
            try:
                socket.socket(family, kind).close()
            except OSError as e:
                if e.errno in refused:
                    continue
            return False  # opened, or failed for a reason that proves nothing
    return True


def no_network_prefix(check_seconds: float) -> list[str]:
    """How LibreOffice runs without a network here: [] where this process can't open a network socket at all, the
    namespace's prefix where one can be made. Raises ``Unavailable`` where neither: never with a network."""
    if network_refused():
        return []
    prefix = without_network(check_seconds)
    if prefix:
        return prefix
    log.warning("a network can be reached and no network namespace can be made: LibreOffice doesn't run")
    raise Unavailable("LibreOffice can't be run without a network here")


def _descendants(pid: int) -> list[int]:
    """The processes ``pid`` started, and theirs (Linux: /proc), so a time limit stops LibreOffice's own children."""
    children: dict[int, list[int]] = {}
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit():
            try:
                parent = int((entry / "stat").read_text().rsplit(")", 1)[1].split()[1])
            except (OSError, ValueError, IndexError):
                continue
            children.setdefault(parent, []).append(int(entry.name))
    found, todo = [], [pid]
    while todo:
        for child in children.get(todo.pop(), []):
            found.append(child)
            todo.append(child)
    return found


def _stop(process: subprocess.Popen) -> None:
    for pid in [process.pid, *_descendants(process.pid)]:
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    process.wait()


def _command(work: Path, program: str, check_seconds: float) -> tuple[list[str], list[str]]:
    """How LibreOffice starts in ``work`` (a private work directory): the prefix that keeps it off the network, and
    LibreOffice itself with a fresh profile. Raises ``Unavailable`` before anything runs."""
    soffice = shutil.which(program)
    if soffice is None:
        raise Unavailable("LibreOffice isn't installed here")
    offline = no_network_prefix(check_seconds)  # checked, never assumed: [] only where no network socket can be opened
    profile = work / "libreoffice"
    (profile / "user").mkdir(parents=True)
    (profile / "user" / "registrymodifications.xcu").write_text(PROFILE, encoding="utf-8")
    return offline, [soffice, "--headless", "--norestore", "--nolockcheck", "--nologo", "--nodefault",
                     f"-env:UserInstallation={profile.as_uri()}"]


def _run(command: list[str], work: Path, seconds: float) -> int:
    """Run ``command`` in ``work``; its exit code. Past ``seconds`` it and all it started are killed (``TooSlow``)."""
    process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                               env={**os.environ, "HOME": str(work)},
                               cwd=work)  # its start script stops when it can't go back to the folder it was started from
    try:
        return process.wait(timeout=seconds)
    except subprocess.TimeoutExpired:
        _stop(process)
        raise TooSlow from None


def convert(source: Path, to: str, work: Path, *, program: str, seconds: float, check_seconds: float) -> Path | None:
    """Convert ``source`` in ``work`` (a private work directory) with LibreOffice's filter ``to`` ("pptx:Impress MS
    PowerPoint 2007 XML"); the converted file, or None when LibreOffice made none. Raises ``Unavailable`` before anything
    runs, or ``TooSlow``."""
    offline, soffice = _command(work, program, check_seconds)
    out = work / "converted"
    code = _run([*offline, *soffice, "--convert-to", to, "--outdir", str(out), str(source)], work, seconds)
    converted = out / f"{source.stem}.{to.partition(':')[0]}"
    return converted if code == 0 and converted.is_file() and converted.stat().st_size else None


# ------------------------------------------------------------------------------------ the numbers in a Word file

def numbered(source: Path, work: Path, *, program: str, python: str, seconds: float, check_seconds: float) -> tuple[Path, list[str]] | None:
    """The Word file ``source`` as OpenDocument, each numbered paragraph starting with the number a person sees ("2.2",
    "Article 8."), which Word works out and doesn't store; and what it noticed (``_number``): "numbers", "fields". None when
    LibreOffice can't open the file. ``python`` is a Python with LibreOffice's module ``uno``: on Ubuntu the system's
    own (python3-uno, which LibreOffice's packages recommend). LibreOffice without a screen also needs
    libreoffice-uiconfig-writer (Ubuntu 24.04 and 26.04): without it, it stops on a file with a comment
    (suveryn-tracker#442). Raises as ``convert`` does."""
    offline, soffice = _command(work, program, check_seconds)
    out, said = work / "numbered.odt", work / "numbered.json"
    code = _run([*offline, python, "-I", str(Path(__file__).resolve()), "number", str(source), str(out), str(said), *soffice],
                work, seconds)
    if code == os.EX_UNAVAILABLE:
        raise Unavailable(f"{python} has no LibreOffice module (python3-uno)")
    if code != 0:
        why = said.read_text(encoding="utf-8") if said.is_file() else "nothing said"  # a kind of error, never its message
        log.warning("LibreOffice couldn't read a Word file: exit %s, %s", code, why)
        return None
    return out, json.loads(said.read_text(encoding="utf-8"))


def _number(source: str, out: str, said: str, *soffice: str) -> int:
    """``numbered``'s own process: opens the file through LibreOffice's programming interface (UNO), over a local pipe
    with a random name, asks for each paragraph's number (``ListLabelString``) and writes it into the paragraph.

    Two things are noticed and told. "numbers": a number that may not be Word's. In the old .doc format LibreOffice counts
    a list a person restarted as a list of its own: going back to the first list, Word counts on from the restarted one
    (Article 7, then 8) and LibreOffice from the first (Article 7, then 4), seen in a file saved by Word
    (suveryn-tracker#442); and in a protected file it leaves deleted articles in the count. "fields": in a .doc, a date, a
    page number or the like that LibreOffice fills in anew; it is taken out, since what was saved can't be had."""
    try:
        import uno
        from com.sun.star.beans import PropertyValue
        from com.sun.star.style.NumberingType import CHAR_SPECIAL
        from com.sun.star.text.ReferenceFieldPart import PAGE, PAGE_DESC
    except ImportError:
        return os.EX_UNAVAILABLE

    def values(**settings) -> tuple:
        out = []
        for name, value in settings.items():
            p = PropertyValue()
            p.Name, p.Value = name, value
            out.append(p)
        return tuple(out)

    def numbered(text):
        """Each paragraph with a number: itself, the number, its list and level. Every question to LibreOffice is a trip
        over the pipe, thousands in a long file, so they are few."""
        for item in text:
            try:
                label, style, level = item.getPropertyValues(("ListLabelString", "NumberingStyleName", "NumberingLevel"))
            except Exception:  # noqa: BLE001 - UNO's own: not a paragraph
                if item.supportsService("com.sun.star.text.TextTable"):
                    for name in item.CellNames if may_number(item) else ():
                        yield from numbered(item.getCellByName(name))
                continue
            if label and any(c.isalnum() for c in label) and not is_bullet(item, style, level) and item.String.strip():
                yield item, label.strip(), style

    def may_number(table) -> bool:
        """Asked once for a whole table, which can have thousands of cells: "" is no list in any of them."""
        names = table.CellNames
        try:
            return table.getCellRangeByName(f"{names[0]}:{names[-1]}").getPropertyValue("NumberingStyleName") != ""
        except Exception:  # noqa: BLE001 - UNO's own, for a table whose cells aren't a plain grid
            return True

    def filled_in_anew(document):
        """The fields of the text itself, not of a header or footer, that LibreOffice works out when it opens a file."""
        for field in document.TextFields:
            kinds = [k for k in ("DateTime", "FileName", "PageNumber", "PageCount", "WordCount", "CharacterCount", "docinfo.EditTime",
                                   "GetReference")
                     if field.supportsService(f"com.sun.star.text.textfield.{k}")]
            if kinds == ["GetReference"] and field.ReferenceFieldPart not in (PAGE, PAGE_DESC) and not field.getPresentation(False).startswith("Error:"):
                continue  # a reference to an article or a text is what the file says; a page's number is not, nor a broken one
            if kinds and not (kinds == ["DateTime"] and field.IsFixed) and field.Anchor.Text.ImplementationName != "SwXHeadFootText":
                yield field

    def texts(document):
        yield document.Text
        for some in (document.Footnotes, document.Endnotes, document.TextFrames):
            for i in range(some.Count):
                yield some.getByIndex(i)

    kinds: dict[tuple[str, int], int] = {}  # a list's level: what it numbers with, asked once

    def is_bullet(paragraph, style: str, level: int) -> bool:
        if (style, level) not in kinds:
            kinds[style, level] = next((p.Value for p in paragraph.NumberingRules.getByIndex(level) if p.Name == "NumberingType"), 0)
        return kinds[style, level] == CHAR_SPECIAL

    pipe = f"suveryn-{secrets.token_hex(16)}"
    office = subprocess.Popen([*soffice, f"--accept=pipe,name={pipe};urp;"])
    try:
        local = uno.getComponentContext()
        resolver = local.ServiceManager.createInstanceWithContext("com.sun.star.bridge.UnoUrlResolver", local)
        while True:  # until it listens; ``numbered``'s time limit ends a wait that never does
            try:
                context = resolver.resolve(f"uno:pipe,name={pipe};urp;StarOffice.ComponentContext")
                break
            except Exception:  # noqa: BLE001 - UNO's own exceptions: not listening yet
                if office.poll() is not None:
                    return 1
                time.sleep(0.05)
        desktop = context.ServiceManager.createInstanceWithContext("com.sun.star.frame.Desktop", context)
        document = desktop.loadComponentFromURL(Path(source).as_uri(), "_blank", 0,
                                                values(Hidden=True, MacroExecutionMode=0, UpdateDocMode=0))  # never, never
        if document is None or not document.supportsService("com.sun.star.text.TextDocument"):
            return 1
        document.lockControllers()  # no page is laid out again for each change: half the time for a long file
        # the document as it now reads: an article deleted with changes tracked has no number any more
        context.ServiceManager.createInstanceWithContext("com.sun.star.frame.DispatchHelper", context).executeDispatch(
            document.CurrentController.Frame, ".uno:AcceptAllTrackedChanges", "", 0, ())
        noticed = {"numbers"} if any(True for _ in document.Redlines) else set()
        if source.endswith(".doc") and (fields := list(filled_in_anew(document))):
            noticed.add("fields")
            for field in fields:
                field.dispose()
        found, before, restarted_after = [], set(), set()
        for text in texts(document):
            for paragraph, label, style in numbered(text):
                found.append((paragraph, label))
                if source.endswith(".doc"):
                    if not style.startswith("WW8Num"):  # a list LibreOffice made for a restart
                        restarted_after = set(before)
                    elif style in restarted_after:
                        noticed.add("numbers")
                    before.add(style)
        for paragraph, label in found:  # all numbers first: a change could make LibreOffice count again
            paragraph.Start.String = f"{label} "
        styles = document.StyleFamilies.getByName("ParagraphStyles")
        for level in range(1, 10):  # Word knows its headings by name; a file need not give them an outline level
            if styles.hasByName(f"Heading {level}") and not (style := styles.getByName(f"Heading {level}")).OutlineLevel:
                style.OutlineLevel = level
        document.storeToURL(Path(out).as_uri(), values(FilterName="writer8"))
        Path(said).write_text(json.dumps(sorted(noticed)), encoding="utf-8")
        return 0
    except Exception as e:  # noqa: BLE001 - UNO raises many kinds for a file it can't read
        Path(said).write_text(type(e).__name__, encoding="utf-8")
        return 1
    finally:
        _stop(office)


# ------------------------------------------------------------------------------------ the calculator's engine

_NS = {"office": "urn:oasis:names:tc:opendocument:xmlns:office:1.0", "table": "urn:oasis:names:tc:opendocument:xmlns:table:1.0",
       "text": "urn:oasis:names:tc:opendocument:xmlns:text:1.0"}
_SHEET = ('<?xml version="1.0" encoding="UTF-8"?>'
          '<office:document xmlns:office="{office}" xmlns:table="{table}" xmlns:of="urn:oasis:names:tc:opendocument:xmlns:of:1.2" '
          'office:version="1.2" office:mimetype="application/vnd.oasis.opendocument.spreadsheet"><office:body><office:spreadsheet>'
          '<table:table table:name="s">{rows}</table:table></office:spreadsheet></office:body></office:document>')


def calculate(formulas: list[str], work: Path, **how) -> list[dict]:
    """The value of each formula (OpenFormula, the standard LibreOffice Calc computes): one cell each in a sheet of its
    own (Flat ODF), which LibreOffice recalculates and writes back. ``{"value": "49500"}`` (15 digits at most, as a
    spreadsheet keeps), ``{"date": "2027-02-28"}`` or ``{"error": "#DIV/0!"}``."""
    rows = "".join(f'<table:table-row><table:table-cell table:formula="of:={escape(f)}"/></table:table-row>' for f in formulas)
    source = work / "sheet.fods"
    source.write_text(_SHEET.format(rows=rows, **_NS), encoding="utf-8")
    made = convert(source, "fods", work, **how)
    if made is None:
        raise Unavailable("LibreOffice gave no result (is Calc installed?)")
    cells = [c for c in ET.parse(made).iterfind(".//table:table-cell", _NS) if c.get(f"{{{_NS['table']}}}formula")]
    if len(cells) != len(formulas):
        raise Unavailable("LibreOffice gave another sheet back")
    return [_value(c) for c in cells]


def _value(cell: ET.Element) -> dict:
    office = f"{{{_NS['office']}}}"
    if (day := cell.get(office + "date-value")) is not None:
        return {"date": day.partition("T")[0]}
    if (value := cell.get(office + "value")) is not None:
        return {"value": value}
    return {"error": "".join(cell.itertext()).strip()}


def main() -> None:
    """One request on standard input, ``{"formulas": [...], "program", "seconds", "check_seconds"}``; on standard output
    ``{"values": [...]}``, or ``{"unavailable": why}``."""
    request = json.load(sys.stdin)
    formulas = request.pop("formulas")
    try:
        with tempfile.TemporaryDirectory(prefix="calculator-") as work:
            answer = {"values": calculate(formulas, Path(work), **request)}
    except TooSlow:
        answer = {"unavailable": "LibreOffice took too long"}
    except (Unavailable, OSError, ET.ParseError) as e:
        answer = {"unavailable": str(e) or type(e).__name__}
    json.dump(answer, sys.stdout)


if __name__ == "__main__":
    if sys.argv[1:2] == ["number"]:
        # at once, without Python's closing down: LibreOffice's module can crash in it, after the work is done, which would
        # refuse a good file (3 of 390 with four read at a time, none of 780 so; suveryn-tracker#442)
        os._exit(_number(*sys.argv[2:]))
    main()
