"""Office files with macros that run when the file is opened, made for the tests (suveryn-tracker#444).

Nothing is kept in the repository: a file with a working macro is what a virus scanner looks for. The macros are written as
Word keeps them: a compound file (MS-CFB) with the project's own list of its modules and their text (MS-OVBA), stored
uncompressed. Each writes its name to the file that ``RAN`` names, and nothing else. No library that writes such a project
was found (oletools reads them)."""

import struct
import zipfile
from pathlib import Path

RAN = "SUVERYN_TEST_MACRO_RAN"  # the variable that says where a macro tells it ran
SECRET = "a line of the macro itself"

MACRO_TYPE = {".docm": ("wordprocessingml.document.main+xml", "application/vnd.ms-word.document.macroEnabled.main+xml", "word"),
              ".xlsm": ("spreadsheetml.sheet.main+xml", "application/vnd.ms-excel.sheet.macroEnabled.main+xml", "xl"),
              ".pptm": ("presentationml.presentation.main+xml", "application/vnd.ms-powerpoint.presentation.macroEnabled.main+xml", "ppt")}


def _stored(data: bytes) -> bytes:
    """MS-OVBA's container, its chunks of 4,096 bytes kept as they are (2.4.1)."""
    data += b"\n" * (-len(data) % 4096)
    return b"\x01" + b"".join(struct.pack("<H", 0x3FFF) + data[i:i + 4096] for i in range(0, len(data), 4096))


def _record(number: int, data: bytes) -> bytes:
    return struct.pack("<HI", number, len(data)) + data


def _modules(names: list[tuple[str, bool]]) -> bytes:
    """The stream ``dir``: the project, then each module with its stream; True for the document's own module (2.3.4.2)."""
    number, short = (lambda n: struct.pack("<I", n)), (lambda n: struct.pack("<H", n))
    out = (_record(0x01, number(1)) + _record(0x02, number(0x409)) + _record(0x14, number(0x409)) + _record(0x03, short(1252))
           + _record(0x04, b"Project") + b"".join(_record(n, b"") for n in (0x05, 0x40, 0x06, 0x3D)) + _record(0x07, number(0))
           + _record(0x08, number(0)) + struct.pack("<HIIH", 0x09, 4, 1, 1) + _record(0x0C, b"") + _record(0x3C, b"")
           + _record(0x0F, short(len(names))) + _record(0x13, short(0xFFFF)))
    for name, is_document in names:
        plain, wide = name.encode(), name.encode("utf-16le")
        out += (_record(0x19, plain) + _record(0x47, wide) + _record(0x1A, plain) + _record(0x32, wide) + _record(0x1C, b"")
                + _record(0x48, b"") + _record(0x31, number(0)) + _record(0x1E, number(0)) + _record(0x2C, short(0xFFFF))
                + _record(0x22 if is_document else 0x21, b"") + _record(0x2B, b""))
    return out + _record(0x10, b"")


def _compound(top: dict[str, bytes], vba: dict[str, bytes]) -> bytes:
    """A compound file with the streams ``top`` in its root and ``vba`` in its storage "VBA". Each stream is at least 4,096
    bytes, so all stand in ordinary sectors."""
    entries = [("Root Entry", 5, b""), ("VBA", 1, b"")] + [(n, 2, d) for n, d in [*top.items(), *vba.items()]]
    first, after = {}, {}
    for storage, members in ((0, range(1, 2 + len(top))), (1, range(2 + len(top), len(entries)))):
        ordered = sorted(members, key=lambda i: (len(entries[i][0]), entries[i][0].upper()))  # as MS-CFB orders names
        first[storage] = ordered[0]
        after.update(zip(ordered, ordered[1:]))
    sectors, table, starts = b"", [], {}

    def add(data: bytes) -> int:
        nonlocal sectors
        start, count = len(table), -(-len(data) // 512)
        sectors += data.ljust(count * 512, b"\0")
        table.extend([*range(start + 1, start + count), -2])
        return start

    for i, (_, kind, data) in enumerate(entries):
        if kind == 2:
            assert len(data) >= 4096
            starts[i] = add(data)
    directory = b""
    for i, (name, kind, data) in enumerate(entries):
        wide = (name + "\0").encode("utf-16le")
        directory += (wide.ljust(64, b"\0") + struct.pack("<HBBiii", len(wide), kind, 1, -1, after.get(i, -1), first.get(i, -1))
                      + b"\0" * 36 + struct.pack("<iQ", starts.get(i, -2 if kind == 5 else 0), len(data)))
    while len(directory) % 512:
        directory += b"\0" * 64 + struct.pack("<HBBiii", 0, 0, 0, -1, -1, -1) + b"\0" * 48
    at = add(directory)
    assert len(table) < 128  # one sector of the table is enough for these files
    own = len(table)
    table += [-3] + [-1] * (127 - own)
    header = (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 16 + struct.pack("<HHHHH", 0x3E, 3, 0xFFFE, 9, 6) + b"\0" * 6
              + struct.pack("<iiiIIiiii", 0, 1, at, 0, 4096, -2, 0, -2, 0) + struct.pack("<109i", own, *[-1] * 108))
    return header + sectors + struct.pack("<128i", *table)


def project() -> bytes:
    """A project with a macro in a module of its own (AutoOpen) and one in the document's (Document_Open)."""
    def macro(name: str) -> str:
        return (f"Sub {name}()\r\n  ' {SECRET}\r\n  Open Environ(\"{RAN}\") For Append As #1\r\n"
                f"  Print #1, \"{name}\"\r\n  Close #1\r\nEnd Sub\r\n")
    document = ('Attribute VB_Name = "ThisDocument"\r\nAttribute VB_Base = "0{00020906-0000-0000-C000-000000000046}"\r\n'
                "Attribute VB_GlobalNameSpace = False\r\nAttribute VB_Creatable = False\r\nAttribute VB_PredeclaredId = True\r\n"
                "Attribute VB_Exposed = True\r\n" + macro("Document_Open"))
    about = ('ID="{00000000-0000-0000-0000-000000000000}"\r\nDocument=ThisDocument/&H00000000\r\nModule=Module1\r\n'
             'Name="Project"\r\nHelpContextID="0"\r\nVersionCompatible32="393222000"\r\n')
    return _compound({"PROJECT": about.encode().ljust(4200, b"\n")},
                     {"dir": _stored(_modules([("ThisDocument", True), ("Module1", False)])),
                      "_VBA_PROJECT": b"\xcc\x61\xff\xff\0\0\0".ljust(4200, b"\0"),
                      "ThisDocument": _stored(document.encode()),
                      "Module1": _stored(('Attribute VB_Name = "Module1"\r\n' + macro("AutoOpen")).encode())})


def with_macros(source: Path, to: Path) -> Path:
    """The .docx, .xlsx or .pptx at ``source`` as the file with macros that ``to`` names."""
    usual, ours, folder = MACRO_TYPE[to.suffix]
    main = {"word": "document", "xl": "workbook", "ppt": "presentation"}[folder]
    with zipfile.ZipFile(source) as old, zipfile.ZipFile(to, "w", zipfile.ZIP_DEFLATED) as new:
        for part in old.namelist():
            data = old.read(part)
            if part == "[Content_Types].xml":
                text = data.decode("utf-8")
                assert usual in text
                data = (text.replace(f"application/vnd.openxmlformats-officedocument.{usual}", ours).replace(
                    "</Types>", f'<Override PartName="/{folder}/vbaProject.bin" ContentType="application/vnd.ms-office.vbaProject"/></Types>')).encode()
            if part == f"{folder}/_rels/{main}.xml.rels":
                data = data.replace(b"</Relationships>", b'<Relationship Id="rIdMacros" Target="vbaProject.bin" '
                                    b'Type="http://schemas.microsoft.com/office/2006/relationships/vbaProject"/></Relationships>')
            new.writestr(part, data)
        new.writestr(f"{folder}/vbaProject.bin", project())
    return to
