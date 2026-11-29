"""Old Office files (Word .doc, Excel .xls, PowerPoint .ppt: the binary formats of Office 97 to 2003) turned into
their modern formats by LibreOffice, then read as Word, Excel and PowerPoint files are (``formats``).

The old formats are compound files of records, poorly documented and full of special cases; LibreOffice is the
maintained tool that opens them (suveryn-tracker#289, the founder's choice over a small reader per format). It runs
in the isolated reader, like OCR, never in the gateway:

- **Headless, in the private work directory**: a copy of the upload, a fresh LibreOffice profile and the converted
  file all live in the reader's work directory and are deleted with it.
- **Nothing runs, nothing is fetched**: the profile switches macros off and links to other files or the web are
  never updated (``PROFILE``). On the appliance the reader's sandbox has no network either.
- **A time limit**: a file LibreOffice takes longer than ``TIMEOUT_S`` over is refused, its process group killed.
- **Protected files** are refused as such before LibreOffice sees them: Word's "encrypted" flag, Excel's FILEPASS
  record, PowerPoint's encrypted-summary stream (MS-DOC, MS-XLS, MS-PPT; read with olefile).
- **Without LibreOffice** (a development machine without it) an old Office file is refused, ``document.unsupported``.

``SUVERYN_SOFFICE`` names the program; by default ``soffice`` on the PATH.
"""

import os
import shutil
import signal
import struct
import subprocess
from pathlib import Path

from .reading import Unreadable

# The old kind, and the modern one LibreOffice writes and ``formats`` reads.
MODERN = {"doc": "docx", "xls": "xlsx", "ppt": "pptx"}
FILTERS = {"docx": "docx:MS Word 2007 XML", "xlsx": "xlsx:Calc MS Excel 2007 XML",
           "pptx": "pptx:Impress MS PowerPoint 2007 XML"}
NAMES = {"doc": "Word", "xls": "Excel", "ppt": "PowerPoint"}
TIMEOUT_S = 180

# The profile's settings: no macros, no links updated (Writer and Calc: 1 is "never"), no referer to untrusted links.
PROFILE = """<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry" xmlns:xs="http://www.w3.org/2001/XMLSchema"
           xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="DisableMacrosExecution" oor:op="fuse"><value>true</value></prop></item>
<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop></item>
<item oor:path="/org.openoffice.Office.Common/Security/Scripting"><prop oor:name="BlockUntrustedRefererLinks" oor:op="fuse"><value>true</value></prop></item>
<item oor:path="/org.openoffice.Office.Writer/Content/Update"><prop oor:name="Link" oor:op="fuse"><value>1</value></prop></item>
<item oor:path="/org.openoffice.Office.Calc/Content/Update"><prop oor:name="Link" oor:op="fuse"><value>1</value></prop></item>
</oor:items>
"""


def protected(path: Path, kind: str) -> bool:
    """Whether the old Office file is encrypted with a password. False for one that can't be opened as a compound
    file: LibreOffice then says it is damaged."""
    import olefile

    try:
        with olefile.OleFileIO(str(path)) as ole:
            if kind == "doc":  # MS-DOC 2.5.2: the FIB's fEncrypted bit
                flags = struct.unpack("<H", ole.openstream("WordDocument").read(12)[10:12])[0]
                return bool(flags & 0x0100)
            if kind == "xls":  # MS-XLS 2.4.117: a FILEPASS record (0x002F) right after the workbook's BOF
                data = ole.openstream("Workbook").read(64 * 1024)
                at = 0
                for _ in range(16):
                    record, length = struct.unpack("<HH", data[at:at + 4])
                    if record == 0x002F:
                        return True
                    at += 4 + length
                return False
            return ole.exists("EncryptedSummary")  # MS-PPT 2.1.3: an encrypted presentation's summary stream
    except Exception:  # noqa: BLE001 - olefile and struct raise many kinds for a broken compound file
        return False


def convert(path: Path, kind: str, work: Path) -> Path:
    """Convert the old Office file at ``path`` (of ``kind``: ``MODERN``) to its modern format in ``work`` (a private
    work directory) and return the converted file. Raises ``Unreadable`` with a code when it can't be read."""
    name = NAMES[kind]
    if protected(path, kind):
        raise Unreadable("the file is protected with a password", "document.password_protected")
    soffice = shutil.which(os.environ.get("SUVERYN_SOFFICE", "soffice"))
    if soffice is None:
        raise Unreadable(f"LibreOffice isn't installed for the reader: old {name} files can't be read", "document.unsupported")
    source = work / f"document.{kind}"
    shutil.copyfile(path, source)
    profile = work / "libreoffice"
    (profile / "user").mkdir(parents=True)
    (profile / "user" / "registrymodifications.xcu").write_text(PROFILE, encoding="utf-8")
    out = work / "converted"
    modern = MODERN[kind]
    command = [soffice, "--headless", "--norestore", "--nolockcheck", "--nologo", "--nodefault",
               f"-env:UserInstallation={profile.as_uri()}", "--convert-to", FILTERS[modern], "--outdir", str(out), str(source)]
    env = {**os.environ, "HOME": str(work)}
    process = subprocess.Popen(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                               env=env, start_new_session=True)
    try:
        process.wait(timeout=TIMEOUT_S)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.wait()
        raise Unreadable(f"LibreOffice took longer than {TIMEOUT_S} seconds", "document.reading_too_slow",
                         minutes=TIMEOUT_S // 60) from None
    converted = out / f"document.{modern}"
    if process.returncode != 0 or not converted.is_file() or converted.stat().st_size == 0:
        raise Unreadable(f"the file is not a valid {name} file", "document.damaged")
    return converted
