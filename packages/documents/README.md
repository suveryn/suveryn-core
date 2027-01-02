# documents

Reading an uploaded file into passages, in a process of its own: PDF, Word, Excel, PowerPoint, OpenDocument, text and web formats, email, photos and scans. It knows nothing of the database, the search or the gateway: [`rag`](../rag/README.md) stores what it gives and finds it again. A test holds that border (`test_boundary.py`).

It is a package, not a service with an address of its own: reading already runs in a separate process that the gateway starts, so on one machine a service would add an API, access control and a start of its own, and nothing an office notices. The package's door is `isolation.make_extractor`; whatever answers there could later stand on another machine.

Writing documents comes here too (suveryn-tracker#22, not built). LibreOffice is run by [`suveryn_harness.libreoffice`](../harness/README.md), which the calculator shares.

## What each kind of file goes through

PDFs go through *PDF and scans* below, and so do **photos and scans (JPEG, PNG, TIFF, WebP)**, once made into a PDF in the
reader's private work directory ([`images.py`](src/suveryn_documents/images.py)): a page per image or TIFF page, upright
(EXIF orientation), at the image's resolution (300 dpi when it has none worth trusting), a JPEG embedded unchanged;
over 100 million pixels refused before decoding. HEIC photos are refused (`upload.heic_unsupported`: send it as JPEG),
and a small picture an email shows in its own text (under 100 KB: a logo) is listed as part of the message
(`upload.picture_not_attached`). A TIFF cut short is refused as damaged. **Word files (.docx, .docm, .doc)** are opened by LibreOffice, which counts
their articles and lists as Word does (a Word file doesn't store "2.2"), and read as OpenDocument ([`word.py`](src/suveryn_documents/word.py)); what can't be read right (an equation, an unknown symbol, a number
that may not be Word's) gives a warning. **Old PowerPoint files (.ppt)** are made into .pptx by LibreOffice ([`old_office.py`](src/suveryn_documents/old_office.py)). Both in the reader's private work directory:
headless, a fresh profile with macros off and links never updated, no network (checked each time: sockets refused,
as in the appliance's sandbox, or a network namespace of its own; refused where neither; a link written as a host
name may still cause a name lookup through a local socket, to check on the appliance image), a time limit; a protected one refused before it runs. **Old Excel (.xls)** is read with
xlrd, its values as last saved (LibreOffice would recalculate them). **Excel (.xlsx, .xlsm), PowerPoint (.pptx, .pptm), OpenDocument (.odt, .ods,
.odp), Markdown (.md), CSV, TSV, text (.txt), JSON, XML, HTML and email (.eml)** files are read directly ([`formats.py`](src/suveryn_documents/formats.py)), in the same
sandboxed reader: their text and structure are in the file, so there is no OCR, layout model or page check.
Each passage keeps its place: the section (the headings above it) in Word, OpenDocument text, Markdown and HTML,
a deck's slide numbered as a page (under its title), the cells in Excel notation (`Prices!A2:D31`) in a
spreadsheet (Excel or OpenDocument), CSV or TSV, the path in JSON (a JSON Pointer,
`/parties/0/name`) and XML (an XPath, `/deed/party[2]/name`). XML is read with defusedxml (no entities, no
outside files; so is OpenDocument's). Spreadsheet values are read as last calculated, never as formulas; an .xlsx whose formulas were never calculated (other software made it) gives a warning, and isn't calculated here (`not_calculated`); a sheet's first row is repeated in
every passage of that sheet; a long Word or HTML table is split by rows. Headers and footers, comments (Word,
OpenDocument, Markdown, HTML), a slide's footer and number and an HTML page's title are not stored, only checked for sūveryn's export mark ([`marks.py`](src/suveryn_documents/marks.py)).
An Excel or PowerPoint file saved as "Strict Open XML", the same standard with other names inside, is read from a copy in memory with the usual names; a Word file is too ([`word.py`](src/suveryn_documents/word.py)). An Office file with macros (.docm, .xlsm, .pptm) is read as the same file without them: its macros never run and their code is never read, also Excel's older ones, which stand in a sheet of their own. The original is kept as it came, macros and all: sūveryn says nothing about them, and Office decides when a person opens it.
Limits: 300 MB unpacked for an Office or OpenDocument file, 250,000 filled cells and 5 million characters in one file, counted as it is read (OpenDocument's repeated rows and cells included).

## PDF and scans

**Extraction (`extract.py`)** uses the `ocr_fast` approach from the [October 2026 benchmark](https://github.com/suveryn/suveryn-docs/blob/main/benchmarks/2026-10-hardware-benchmark.md#document-extraction):

- Pages with a usable text layer (at least 50 characters) and no large images are not OCR'd; their exact text is kept.
- [OCRmyPDF](https://github.com/ocrmypdf/OCRmyPDF) (Tesseract, `nld+fra+eng`) runs in parallel, in `redo_ocr` mode, on:
  - scans, including scans with a thin digital layer such as a copier label or e-stamp, which OCRmyPDF's `skip_text` would wrongly skip;
  - born-digital pages whose images cover at least 10% of the page, such as a pasted-in scan.

  `redo_ocr` keeps visible digital text exactly and reads only what is drawn as an image. Small images (logos, signatures, stamps; 1–5% of a page) don't trigger OCR, so text inside them is not read.
- **Digitally signed PDFs and PDFs with form fields** (common for deeds) are OCR'd from a private copy with the form flattened: each field's visible content stays on the page, the form and the signature are dropped from that copy. OCRmyPDF refuses such files otherwise. The uploaded original is never changed, and sūveryn does not check signatures.
- [Docling](https://github.com/docling-project/docling) then reads the text layer with `do_ocr=False`, running only its layout and table models on the GPU.

What it gives is checked against the page by `rag` ([no silent text loss](../rag/README.md#no-silent-text-loss-integritypy)).

## Confidential data

- Intermediate files (searchable PDFs, OCR work files) are written only to a private `0700` directory under `SUVERYN_WORK_DIR`. They are deleted as soon as a document is processed, also on errors. While a document is processed, both `tempfile` and `TMPDIR` point there, so OCRmyPDF and its subprocesses do not use `/tmp`.
- **Uploaded files are read in a separate process** ([`isolation.py`](src/suveryn_documents/isolation.py)), Word and Excel files too. The PDF parsers (pypdfium2, qpdf, Ghostscript, Tesseract, Docling) run there, without the database URL, the sign-in settings or anything named like a secret in its environment, and with no core dumps. Only JSON comes back (validated, never pickle). A crash or a document that takes longer than `SUVERYN_EXTRACT_TIMEOUT_S` fails that document only: the reader and everything it started are killed, and a fresh one reads the next. A document of another user also gets a fresh reader, so a reader taken over by one user's PDF never sees another's. Waiting uploads stay in the gateway's private folder; only the document being read is in the reader's inbox. A separate user, no network and seccomp are for the appliance to add through `SUVERYN_EXTRACT_WRAPPER`; without it the gateway refuses to read documents unless `SUVERYN_EXTRACT_UNSANDBOXED=on` (development). At most 20 documents per user (200 in all) wait at once, and a PDF over `SUVERYN_MAX_PAGES` pages is refused. While it reads, the reader reports how far it has got (`reading.Progress`: text recognition page by page, through an OCRmyPDF progress plugin, `ocr_progress.py`; then the layout, which Docling reports as a whole; then storing), and a cancelled upload stops it at once: the reader is killed and a fresh one reads the next. A document it can't read fails with a code (`reading.Unreadable`: a password, damaged, too many pages, too large, no text, a time-out) that the interface says in its own language. Anything else that fails in it, nobody planned for: it sends only the exception's type and where it was raised (`reading.ReaderCrashed`), never its message, which may quote the document, and the job fails as `system.internal` with a reference the gateway's log has. The reader has its own copy of Docling's models, and on a GPU its own CUDA context (about 0.9 GB of GPU memory, measured on an RTX 4090). While a reader works, the next fresh one is started beside it (suveryn-tracker#385), so another user's document doesn't wait the 7 to 8 s a reader takes to start; that spare has read nothing, takes over only after the old reader is killed, and holds about 1 GB of GPU memory while it waits (L40S, 18 December 2026). Every reader makes itself not dumpable and keeps its pipes on private copies no program it starts inherits, so a reader a document took over can't reach the spare (Inspector Clauseau, #385); the working reader gets its document only once the spare has said so. `SUVERYN_EXTRACT_SPARE=off` starts readers only when needed.

## Settings

Settings come from environment variables, read by `ReaderSettings` (`config.py`, on the harness's `Settings`): an empty variable counts as not set, and a value that doesn't fit (a word for a number, zero pages) stops the reader with the variable's name. `rag`'s `RagSettings` adds its own; the database's address is there, never here. Word files also need LibreOffice's ([harness](../harness/README.md)).

| Variable | Default |
|---|---|
| `SUVERYN_RAG_DEVICE` | `cuda` |
| `SUVERYN_OCR_LANGUAGES` | `nld+fra+eng` |
| `SUVERYN_OCR_JOBS` | all available cores |
| `SUVERYN_CHUNK_MAX_TOKENS` | `384` |
| `SUVERYN_WORK_DIR` | `~/.local/state/suveryn/work` |
| `SUVERYN_EXTRACT_TIMEOUT_S` | `1800`: the longest one document may take to read |
| `SUVERYN_EXTRACT_WRAPPER` | unset; a command prefix for the PDF reader process, e.g. a sandbox (suveryn-appliance's `reader-sandbox`). Required, unless `SUVERYN_EXTRACT_UNSANDBOXED=on` |
| `SUVERYN_EXTRACT_SPARE` | on; `off` starts a fresh reader only when a document needs one, instead of while the last one works |
| `SUVERYN_EXTRACT_UNSANDBOXED` | unset; `on` lets the reader run without a wrapper, as the gateway's user with network access (development only) |
| `SUVERYN_MAX_PAGES` | `2000`: a PDF with more pages is refused before OCR |
| `SUVERYN_LAYOUT_BATCH_SIZE`, `SUVERYN_TABLE_BATCH_SIZE` | `4`: pages Docling's layout and table models take at once on the GPU (suveryn-tracker#58) |
| `SUVERYN_EXTRACT_INBOX` | unset: uploads wait in `SUVERYN_WORK_DIR/uploads` (0700). Set when the reader runs as its own user: a provisioned folder, owner the gateway, group the reader, mode 2750; uploads in it are 0640 |
| `SUVERYN_EXTRACT_WORK_DIR` | unset: `SUVERYN_WORK_DIR`. The reader's own folder for OCR intermediate files and temporary files (0700), when it runs as its own user |
| `SUVERYN_EXTRACT_ISOLATION` | on; `off` reads PDFs inside the gateway process (debugging only) |

## Tests

```bash
uv run pytest packages/documents
```

- `test_boundary.py`: this package uses only `harness` and `limits`, and the reader starts without the database or the search.
- `test_isolation.py` checks the separate reader with a fake one (`fake_reader.py`): no secrets in its environment, JSON only, a crash, a hang and garbage fail only that document, progress arrives before the answer, a cancel stops the reader at once, a reason comes with its code, and an exception nobody planned for with its type and place only (a report not in that shape is "?", and its reader replaced).
- `test_formats.py` checks the Excel, PowerPoint, OpenDocument, Markdown, CSV, TSV, text, JSON, XML, HTML and email readers (`fixtures/deed.odt`, `prices.ods`, `deck.odp`: LibreOffice's conversions of fictional files; `protected.docx`, encrypted by msoffcrypto-tool, and `old.doc`): sections, cell ranges, tables, nothing left out, the limits, and the mark in the chat's own Excel export (`fixtures/marked-table.xlsx`).
- `test_word.py` reads one fictional contract Word itself saved (`fixtures/contract.docx`, `contract.doc`) and compares it with what Word shows: numbers, notes, boxes, fields; and sections, tables, tracked changes and the mark in the chat's own Word export (`marked-answer.docx`). It needs LibreOffice, as does CI's reader job, which runs it.
- `test_old_office.py` reads `fixtures/deed.doc`, `prices.xls` and `deck.ppt` (LibreOffice's of the fictional originals
  beside them) and checks each reads exactly as its original; `formula.xls`'s stored result is read, not a
  recalculation; `protected.doc` and `protected.xls` are refused as protected; a picture linked on the web is never
  fetched; LibreOffice runs as it is only where every network socket is refused, else in a namespace, else not at all; a time limit kills all LibreOffice started; a sparse sheet is read by its filled cells. Its LibreOffice tests skip without it, except in CI's reader
  job (`SUVERYN_REQUIRE_LIBREOFFICE=on`).
