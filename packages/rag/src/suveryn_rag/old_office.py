"""Old Word and PowerPoint files (.doc, .ppt: the binary formats of Office 97 to 2003) turned into .docx and .pptx by
LibreOffice, then read as Word and PowerPoint files are (``formats``). Old Excel (.xls) is not converted: LibreOffice
recalculates every formula, so ``formats.read_xls`` reads its values as stored.

The old formats are compound files of records, poorly documented and full of special cases; LibreOffice is the
maintained tool that opens them (suveryn-tracker#289, the founder's choice over a small reader per format). It runs
in the isolated reader, like OCR, never in the gateway:

- **Headless, in the private work directory**: a copy of the upload, a fresh LibreOffice profile and the converted
  file all live in the reader's work directory and are deleted with it.
- **In the reader's process group**: when a document is cancelled or the reader is replaced, the gateway kills the
  reader's group, LibreOffice with it, as it does OCRmyPDF's Ghostscript and Tesseract.
- **No macros, no links, no network**: the profile switches macros off and never updates links (``PROFILE``). A
  document can still name a picture on the web, which LibreOffice would fetch; so core checks, every time, that
  LibreOffice can't reach a network (``no_network_prefix``), and never trusts a setting that says so (suveryn-tracker#297):
  where the reader can't open a network socket at all (the appliance's sandbox refuses every socket but local ones),
  LibreOffice runs as it is; where it can, LibreOffice runs in a network namespace of its own, with no network
  (``unshare``, ``without_network``); where neither holds, the file is refused. Not covered by either: a link written
  as a host name may make the system's resolver look the name up through a local socket (to check on the appliance
  image); it holds for both, since local sockets are reachable inside a namespace too.
- **A time limit** (``TIMEOUT_S``): LibreOffice and everything it started are killed, and the file is refused.
- **Protected files** are refused as such before LibreOffice sees them: Word's "encrypted" flag, PowerPoint's
  encrypted-summary stream (MS-DOC, MS-PPT; read with olefile).
- **Without LibreOffice**, or without a way to run it offline, an old Word or PowerPoint file is refused with
  ``document.converter_unavailable``: a part of this installation is missing, not a fault of the file.

``SUVERYN_SOFFICE`` names the program; by default ``soffice`` on the PATH.
"""

import functools
import logging
import os
import shutil
import signal
import struct
import subprocess
from pathlib import Path

from .reading import Unreadable
from suveryn_limits import limits
from .config import ConverterSettings

log = logging.getLogger(__name__)

# The old kind, and the modern one LibreOffice writes and ``formats`` reads.
MODERN = {"doc": "docx", "ppt": "pptx"}
FILTERS = {"docx": "docx:MS Word 2007 XML", "pptx": "pptx:Impress MS PowerPoint 2007 XML"}
NAMES = {"doc": "Word", "ppt": "PowerPoint"}
TIMEOUT_S = limits.reader.old_office_seconds
NO_NETWORK = ["unshare", "--net", "--map-root-user"]  # util-linux: a new network namespace, with only a loopback that is down

# The profile's settings: no macros, no links updated (Writer and Impress: 1 is "never"), no referer to untrusted links.
PROFILE = """<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry" xmlns:xs="http://www.w3.org/2001/XMLSchema"
           xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="DisableMacrosExecution" oor:op="fuse"><value>true</value></prop></item>
<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop></item>
<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="BlockUntrustedRefererLinks" oor:op="fuse"><value>true</value></prop></item>
<item oor:path="/org.openoffice.Office.Writer/Content/Update"><prop oor:name="Link" oor:op="fuse"><value>1</value></prop></item>
<item oor:path="/org.openoffice.Office.Impress/Content/Update"><prop oor:name="Link" oor:op="fuse"><value>1</value></prop></item>
</oor:items>
"""


def protected(path: Path, kind: str) -> bool:
    """Whether the old Word or PowerPoint file is encrypted with a password. False for one that can't be opened as a
    compound file: LibreOffice then says it is damaged."""
    import olefile

    try:
        with olefile.OleFileIO(str(path)) as ole:
            if kind == "doc":  # MS-DOC 2.5.2: the FIB's fEncrypted bit
                flags = struct.unpack("<H", ole.openstream("WordDocument").read(12)[10:12])[0]
                return bool(flags & 0x0100)
            return ole.exists("EncryptedSummary")  # MS-PPT 2.1.3: an encrypted presentation's summary stream
    except Exception:  # noqa: BLE001 - olefile and struct raise many kinds for a broken compound file
        return False


@functools.cache
def without_network() -> list[str]:
    """The prefix that runs a program with no network (``NO_NETWORK``), or [] where the system allows no namespace (a
    sandbox that forbids nesting one)."""
    tool = shutil.which(NO_NETWORK[0])
    if tool:
        try:
            if subprocess.run([tool, *NO_NETWORK[1:], "true"], capture_output=True, timeout=limits.reader.sandbox_check_seconds).returncode == 0:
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


def no_network_prefix() -> list[str]:
    """How LibreOffice runs without a network here: [] where the reader can't open a network socket at all, the
    namespace's prefix where one can be made. Raises ``Unreadable`` where neither: never with a network."""
    if network_refused():
        return []
    prefix = without_network()
    if prefix:
        return prefix
    log.warning("the reader can reach a network and no network namespace can be made: old Word and PowerPoint files are refused")
    raise Unreadable("LibreOffice can't be run without a network here", "document.converter_unavailable")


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


def convert(path: Path, kind: str, work: Path) -> Path:
    """Convert the old Word or PowerPoint file at ``path`` (of ``kind``: ``MODERN``) to its modern format in ``work``
    (a private work directory) and return the converted file. Raises ``Unreadable`` with a code when it can't be
    read."""
    name = NAMES[kind]
    if protected(path, kind):
        raise Unreadable("the file is protected with a password", "document.password_protected")
    soffice = shutil.which(ConverterSettings.from_env().program)
    if soffice is None:
        raise Unreadable(f"LibreOffice isn't installed for the reader: old {name} files can't be read",
                         "document.converter_unavailable")
    offline = no_network_prefix()  # checked, never assumed: [] only where the reader can't open a network socket
    source = work / f"document.{kind}"
    shutil.copyfile(path, source)
    profile = work / "libreoffice"
    (profile / "user").mkdir(parents=True)
    (profile / "user" / "registrymodifications.xcu").write_text(PROFILE, encoding="utf-8")
    out = work / "converted"
    modern = MODERN[kind]
    command = [*offline, soffice, "--headless", "--norestore", "--nolockcheck", "--nologo", "--nodefault",
               f"-env:UserInstallation={profile.as_uri()}", "--convert-to", FILTERS[modern], "--outdir", str(out), str(source)]
    env = {**os.environ, "HOME": str(work)}
    process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, env=env)
    try:
        process.wait(timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        _stop(process)
        raise Unreadable(f"LibreOffice took longer than {TIMEOUT_S} seconds", "document.reading_too_slow",
                         minutes=max(1, TIMEOUT_S // 60)) from None
    converted = out / f"document.{modern}"
    if process.returncode != 0 or not converted.is_file() or converted.stat().st_size == 0:
        raise Unreadable(f"the file is not a valid {name} file", "document.damaged")
    return converted
