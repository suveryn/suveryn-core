"""Old Word and PowerPoint files (.doc, .ppt: the binary formats of Office 97 to 2003) turned into .docx and .pptx by
LibreOffice, then read as Word and PowerPoint files are (``formats``). Old Excel (.xls) is not converted: LibreOffice
recalculates every formula, so ``formats.read_xls`` reads its values as stored.

The old formats are compound files of records, poorly documented and full of special cases; LibreOffice is the
maintained tool that opens them (suveryn-tracker#289, the founder's choice over a small reader per format). It runs
in the isolated reader, like OCR, never in the gateway (how it is run: ``suveryn_harness.libreoffice``, which the
calculator uses too):

- **Headless, in the private work directory**: a copy of the upload, a fresh LibreOffice profile and the converted
  file all live in the reader's work directory and are deleted with it.
- **In the reader's process group**: when a document is cancelled or the reader is replaced, the gateway kills the
  reader's group, LibreOffice with it, as it does OCRmyPDF's Ghostscript and Tesseract.
- **No macros, no links, no network**: the profile switches macros off and never updates links (``libreoffice.PROFILE``). A
  document can still name a picture on the web, which LibreOffice would fetch; so core checks, every time, that
  LibreOffice can't reach a network (``libreoffice.no_network_prefix``), and never trusts a setting that says so (suveryn-tracker#297):
  where the reader can't open a network socket at all (the appliance's sandbox refuses every socket but local ones),
  LibreOffice runs as it is; where it can, LibreOffice runs in a network namespace of its own, with no network
  (``unshare``); where neither holds, the file is refused. Not covered by either: a link written
  as a host name may make the system's resolver look the name up through a local socket (to check on the appliance
  image); it holds for both, since local sockets are reachable inside a namespace too.
- **A time limit** (``TIMEOUT_S``): LibreOffice and everything it started are killed, and the file is refused.
- **Protected files** are refused as such before LibreOffice sees them: Word's "encrypted" flag, PowerPoint's
  encrypted-summary stream (MS-DOC, MS-PPT; read with olefile).
- **Without LibreOffice**, or without a way to run it offline, an old Word or PowerPoint file is refused with
  ``document.converter_unavailable``: a part of this installation is missing, not a fault of the file.

``SUVERYN_SOFFICE`` names the program; by default ``soffice`` on the PATH.
"""

import shutil
import struct
from pathlib import Path

from .reading import Unreadable
from suveryn_limits import limits
from suveryn_harness import libreoffice
from suveryn_harness.config import LibreOfficeSettings

# The old kind, and the modern one LibreOffice writes and ``formats`` reads.
MODERN = {"doc": "docx", "ppt": "pptx"}
FILTERS = {"docx": "docx:MS Word 2007 XML", "pptx": "pptx:Impress MS PowerPoint 2007 XML"}
NAMES = {"doc": "Word", "ppt": "PowerPoint"}
TIMEOUT_S = limits.reader.old_office_seconds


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


def convert(path: Path, kind: str, work: Path) -> Path:
    """Convert the old Word or PowerPoint file at ``path`` (of ``kind``: ``MODERN``) to its modern format in ``work``
    (a private work directory) and return the converted file. Raises ``Unreadable`` with a code when it can't be
    read."""
    name = NAMES[kind]
    if protected(path, kind):
        raise Unreadable("the file is protected with a password", "document.password_protected")
    source = work / f"document.{kind}"
    shutil.copyfile(path, source)
    try:
        converted = libreoffice.convert(source, FILTERS[MODERN[kind]], work, program=LibreOfficeSettings.from_env().program,
                                        seconds=TIMEOUT_S, check_seconds=limits.reader.sandbox_check_seconds)
    except libreoffice.Unavailable as e:
        source.unlink()
        raise Unreadable(f"old {name} files can't be read: {e}", "document.converter_unavailable") from None
    except libreoffice.TooSlow:
        raise Unreadable(f"LibreOffice took longer than {TIMEOUT_S} seconds", "document.reading_too_slow",
                         minutes=max(1, TIMEOUT_S // 60)) from None
    if converted is None:
        raise Unreadable(f"the file is not a valid {name} file", "document.damaged")
    return converted
