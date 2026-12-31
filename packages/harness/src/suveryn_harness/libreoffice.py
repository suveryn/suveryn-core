"""LibreOffice, run without a network: for old Word and PowerPoint files (``suveryn_rag.old_office``) and as the
calculator's engine (``spreadsheet``).

- **Headless, with a fresh profile**: no macros, no links updated (``PROFILE``).
- **Never with a network** (suveryn-tracker#297): checked every time, never taken from a setting (``no_network_prefix``).
  Where this process can't open a network socket at all (the appliance's sandbox refuses every socket but local ones),
  LibreOffice runs as it is; where it can, in a network namespace of its own (``unshare``); where neither holds, it
  doesn't run (``Unavailable``).
- **A time limit**: LibreOffice and everything it started are killed (``TooSlow``).

Run as a program (``python -I libreoffice.py``) it is the calculator's engine, in a process of its own: formulas in as
JSON, values out as JSON (``main``). It imports the standard library only, so it starts in a moment.
"""

import functools
import json
import logging
import os
import shutil
import signal
import subprocess
import sys
import tempfile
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


def convert(source: Path, to: str, work: Path, *, program: str, seconds: float, check_seconds: float) -> Path | None:
    """Convert ``source`` in ``work`` (a private work directory) with LibreOffice's filter ``to`` ("docx:MS Word 2007
    XML"); the converted file, or None when LibreOffice made none. Raises ``Unavailable`` before anything runs, or
    ``TooSlow``."""
    soffice = shutil.which(program)
    if soffice is None:
        raise Unavailable("LibreOffice isn't installed here")
    offline = no_network_prefix(check_seconds)  # checked, never assumed: [] only where no network socket can be opened
    profile = work / "libreoffice"
    (profile / "user").mkdir(parents=True)
    (profile / "user" / "registrymodifications.xcu").write_text(PROFILE, encoding="utf-8")
    out = work / "converted"
    command = [*offline, soffice, "--headless", "--norestore", "--nolockcheck", "--nologo", "--nodefault",
               f"-env:UserInstallation={profile.as_uri()}", "--convert-to", to, "--outdir", str(out), str(source)]
    process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                               env={**os.environ, "HOME": str(work)},
                               cwd=work)  # its start script stops when it can't go back to the folder it was started from
    try:
        process.wait(timeout=seconds)
    except subprocess.TimeoutExpired:
        _stop(process)
        raise TooSlow from None
    converted = out / f"{source.stem}.{to.partition(':')[0]}"
    return converted if process.returncode == 0 and converted.is_file() and converted.stat().st_size else None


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
    main()
