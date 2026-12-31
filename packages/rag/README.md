# rag

Document ingestion and retrieval: extraction, chunking, embeddings, the vector store and retrieval.

## Pipeline

A **.zip** upload (`DocumentService.accept_archive`) becomes a document per file inside it that sūveryn
reads, read as below; the rest is listed with a reason. An **email** (.eml) likewise becomes a document for the
message (sender, recipients, date, subject, its text) and one per attachment sūveryn reads; unlike a zip, it is
taken apart at once, each attachment read written to a private upload of its own. Every entry is checked on upload (read
through, nothing written, the entries (1,000) and the bytes actually unpacked (300 MB) bounded, so a zip
bomb stops at the limit). The archive is then kept, and each entry is unpacked only when its turn comes:
only its bytes, never to a path the archive names. An archive counts as one upload in the queue limits,
however many documents it holds.

**The queue takes uploaders in turns** (`FairQueue`): one document from each uploader in turn, each
uploader's own in the order they came. A colleague's one deed is read next, even behind a data room.

PDFs go through the steps below, and so do **photos and scans (JPEG, PNG, TIFF, WebP)**, once made into a PDF in the
reader's private work directory ([`images.py`](src/suveryn_rag/images.py)): a page per image or TIFF page, upright
(EXIF orientation), at the image's resolution (300 dpi when it has none worth trusting), a JPEG embedded unchanged;
over 100 million pixels refused before decoding. HEIC photos are refused (`upload.heic_unsupported`: send it as JPEG),
and a small picture an email shows in its own text (under 100 KB: a logo) is listed as part of the message
(`upload.picture_not_attached`). A TIFF cut short is refused as damaged. **Word files (.docx, .doc)** are opened by LibreOffice, which counts
their articles and lists as Word does (a Word file doesn't store "2.2"), and read as OpenDocument ([`word.py`](src/suveryn_rag/word.py)); what can't be read right (an equation, an unknown symbol, a number
that may not be Word's) gives a warning. **Old PowerPoint files (.ppt)** are made into .pptx by LibreOffice ([`old_office.py`](src/suveryn_rag/old_office.py)). Both in the reader's private work directory:
headless, a fresh profile with macros off and links never updated, no network (checked each time: sockets refused,
as in the appliance's sandbox, or a network namespace of its own; refused where neither; a link written as a host
name may still cause a name lookup through a local socket, to check on the appliance image), a time limit; a protected one refused before it runs. **Old Excel (.xls)** is read with
xlrd, its values as last saved (LibreOffice would recalculate them). **Excel (.xlsx), PowerPoint (.pptx), OpenDocument (.odt, .ods,
.odp), Markdown (.md), CSV, TSV, text (.txt), JSON, XML, HTML and email (.eml)** files are read directly ([`formats.py`](src/suveryn_rag/formats.py)), in the same
sandboxed reader: their text and structure are in the file, so there is no OCR, layout model or page check.
Each passage keeps its place: the section (the headings above it) in Word, OpenDocument text, Markdown and HTML,
a deck's slide numbered as a page (under its title), the cells in Excel notation (`Prices!A2:D31`) in a
spreadsheet (Excel or OpenDocument), CSV or TSV, the path in JSON (a JSON Pointer,
`/parties/0/name`) and XML (an XPath, `/deed/party[2]/name`). XML is read with defusedxml (no entities, no
outside files; so is OpenDocument's). Spreadsheet values are read as last calculated, never as formulas; a sheet's first row is repeated in
every passage of that sheet; a long Word or HTML table is split by rows. Headers and footers, comments (Word,
OpenDocument, Markdown, HTML), a slide's footer and number and an HTML page's title are not stored, only checked for sūveryn's export mark ([`marks.py`](src/suveryn_rag/marks.py)).
Limits: 300 MB unpacked for an Office or OpenDocument file, 250,000 filled cells and 5 million characters in one file, counted as it is read (OpenDocument's repeated rows and cells included).

1. **Extraction (`extract.py`)** uses the `ocr_fast` approach from the [October 2026 benchmark](https://github.com/suveryn/suveryn-docs/blob/main/benchmarks/2026-10-hardware-benchmark.md#document-extraction):
   - Pages with a usable text layer (at least 50 characters) and no large images are not OCR'd; their exact text is kept.
   - [OCRmyPDF](https://github.com/ocrmypdf/OCRmyPDF) (Tesseract, `nld+fra+eng`) runs in parallel, in `redo_ocr` mode, on:
     - scans, including scans with a thin digital layer such as a copier label or e-stamp, which OCRmyPDF's `skip_text` would wrongly skip;
     - born-digital pages whose images cover at least 10% of the page, such as a pasted-in scan.

     `redo_ocr` keeps visible digital text exactly and reads only what is drawn as an image. Small images (logos, signatures, stamps; 1–5% of a page) don't trigger OCR, so text inside them is not read.
   - **Digitally signed PDFs and PDFs with form fields** (common for deeds) are OCR'd from a private copy with the form flattened: each field's visible content stays on the page, the form and the signature are dropped from that copy. OCRmyPDF refuses such files otherwise. The uploaded original is never changed, and sūveryn does not check signatures.
   - [Docling](https://github.com/docling-project/docling) then reads the text layer with `do_ocr=False`, running only its layout and table models on the GPU.
2. **Chunking (`chunking.py`)** uses Docling's HybridChunker (384 tokens). Each chunk keeps the pages it comes from (`page_start`, `page_end`) and its section headings.
3. **Embeddings (`embed.py`)** use [`BAAI/bge-m3`](https://huggingface.co/BAAI/bge-m3) (1024 dimensions, multilingual), in fp16 on the GPU; when the GPU is full, on the CPU (`gpu.py` says when it is full, for the layout model too).
4. **Storage (`store.py`)** uses PostgreSQL with [pgvector](https://github.com/pgvector/pgvector): the tables `documents` and `chunks`, with a full-text index, and `originals`: the file each upload was read from, as uploaded, served by the gateway for *Open document at p. 3*. There is no vector index: answers compare the question with every chunk of the chosen documents exactly, and keeping an HNSW index up to date made storing a document a hundred times slower. Deleting a document deletes its chunks and its file.
5. **Retrieval (`store.py`, `pipeline.py`)** is hybrid. Vector similarity is merged with PostgreSQL keyword search through Reciprocal Rank Fusion. Query words found in more than 20% of the chunks are left out of the keyword part, so specific terms ("huurachterstand", "vierde rang", "1563") outweigh boilerplate. Results come back as the harness's `Citation` objects, with `source = {document_id, page, location}`. `location` reads like `p. 3-4 · Artikel 2 - Koopprijs`. Chunks of fewer than three words (a reference code, a stray header) are left out of the vector ranking; keyword search still finds them. For answering, `Rag.passages` gives small documents whole, in reading order (up to `WHOLE_DOCUMENT_CHARS`), and for larger ones the best-matching passages that fit the same budget, or a smaller one a read asks for (`max_chars`), also in reading order (`Store.best_chunks`, an exact ranking of every chunk of those documents, in one scan: a case of 6,500 passages is ranked in under half a second). A playbook's read gives several searches, one per fact: each is ranked so, and a passage counts by its best rank under any of them, so every fact brings its own best passages (suveryn-tracker#343). Each search is a ranking of its own: deed intake's agreement step searches 18 times, about 0.2 s on 600 passages against 0.05 s for one search.

## No silent text loss (`integrity.py`)

Real deeds showed that text can disappear between the PDF and the stored chunks. These safeguards prevent that, or make it visible:

| Safeguard | What it catches | Result |
|---|---|---|
| Completeness | Body text the chunker left out, e.g. a closing heading with nothing after it ("Voor eensluidend afschrift") | Kept as a separate chunk (`origin = text_recovered`) |
| Footer rule | Content the layout model labelled as header/footer | Only page numbers and text that repeats on at least half the pages are dropped; the rest is kept (`origin = header_footer_recovered`) |
| Text-layer recovery | Text the layout or table model dropped, e.g. table cells it couldn't place (seen on a real bank statement) | The page's text-layer lines holding 3+ missing words are kept as a chunk (`origin = text_layer_recovered`); taken verbatim from the PDF, nothing reworded. Lines that look like OCR noise (an upside-down figure read as letters: odd words, mostly unknown to the rest of the document, `ocr_noise`) are not text that went missing and are left out |
| Reading order | A line the layout model put in another paragraph than the PDF has it in, e.g. a buyers' line inside the sellers' paragraph, or a clause's last line in the clause before (suveryn-tracker#349). Found against the PDF's own text and where each line is drawn: a paragraph's lines interrupted by another paragraph's line, a line counting only when exactly one paragraph holds it (repeated boilerplate proves nothing), and moved only when the line is drawn in the other paragraph's block, in order there (a margin note the PDF stores mid-paragraph but draws elsewhere stays where the layout put it) (`put_back`) | The line goes back right after the line before it in the PDF, in Docling's own paragraphs before chunking, so headings and tables are kept; a note per page (`document.reading_order_recovered`). A paragraph that runs across a page break takes part on each of its pages |
| Layout failure | Pages Docling's layout model couldn't read, e.g. out of GPU memory | Read again on the CPU; pages still unread get a `layout_failed` warning, and status `needs_review` |
| Embedding out of GPU memory | The GPU full when passages are turned into vectors (`gpu.out_of_memory`) | Embedded on the CPU instead, slice by slice so a question waits for one slice only; `embed_on_cpu` in the reading line |
| Page coverage | Any loss that remains after recovery: each page's PDF text layer is compared with the stored text for that page | Below 95% of the page's words: a `page_coverage_low` warning, and status `needs_review` |

Every document gets a `status` (`ok` or `needs_review`) and a list of `warnings`, each a warning of the registry (`{kind: "warning", code: "document.page_coverage_low", params: {page}}` and an English `detail`; [messages.md](../../docs/design/messages.md)). `suveryn-ingest` prints both.

**Text repair** (`integrity.misdecoding`, `repair_characters`): characters a PDF font encodes in another character set are put right for the whole document, only when it clearly shows them.

- Mac Roman read as Windows-1252 gives "ŽŽn" for "één" and "ÒwoordÓ" for "“woord”".
- UTF-8 read as Windows-1252 gives "Ã©" for "é".

Only characters unusual in Dutch, French, English or German are changed, and only with at least 3 such repairs explaining nearly all of them, so correct text next to them is left alone. PDFium's line-break hyphen (U+FFFE) always becomes a hyphen.

**Uploading the same file again** returns the stored copy (de-duplicated by SHA-256 per scope: a personal space or a case), unless that copy was read poorly: in review, over half its text recovered from the text layer, misread characters, or recovered OCR noise. Then it is read again and replaced in place, keeping its id, so saved conversations still point to it (`should_read_again`).

Every document is in one **scope** (`store.Scope`): its uploader's personal space (`owner`, the Keycloak user id, and no case), or a **case** (`case_id`; suveryn-tracker#10). The document service lists, retrieves and deletes within the scope the gateway passes (the gateway has checked the caller may see it), and de-duplicates by file hash per scope. Each document records its `origin` (`uploaded`, `generated`, `playbook`); only uploaded documents are ever retrieved as sources for an answer. `suveryn-forget` is a developer tool (`scripts/intake-benchmark`) and is not limited by scope.

PostgreSQL and pgvector are provisioned outside this repository (by [suveryn-appliance](https://github.com/suveryn/suveryn-appliance)). This package only connects to them, and creates its own tables.

## Confidential data

- Intermediate files (searchable PDFs, OCR work files) are written only to a private `0700` directory under `SUVERYN_WORK_DIR`. They are deleted as soon as a document is processed, also on errors. While a document is processed, both `tempfile` and `TMPDIR` point there, so OCRmyPDF and its subprocesses do not use `/tmp`.
- Uploads and work folders left behind by a crash are deleted when the document service starts.
- **Uploaded files are read in a separate process** ([`isolation.py`](src/suveryn_rag/isolation.py)), Word and Excel files too. The PDF parsers (pypdfium2, qpdf, Ghostscript, Tesseract, Docling) run there, without the database URL, the sign-in settings or anything named like a secret in its environment, and with no core dumps. Only JSON comes back (validated, never pickle). A crash or a document that takes longer than `SUVERYN_EXTRACT_TIMEOUT_S` fails that document only: the reader and everything it started are killed, and a fresh one reads the next. A document of another user also gets a fresh reader, so a reader taken over by one user's PDF never sees another's. Waiting uploads stay in the gateway's private folder; only the document being read is in the reader's inbox. A separate user, no network and seccomp are for the appliance to add through `SUVERYN_EXTRACT_WRAPPER`; without it the gateway refuses to read documents unless `SUVERYN_EXTRACT_UNSANDBOXED=on` (development). At most 20 documents per user (200 in all) wait at once, and a PDF over `SUVERYN_MAX_PAGES` pages is refused. While it reads, the reader reports how far it has got (`reading.Progress`: text recognition page by page, through an OCRmyPDF progress plugin, `ocr_progress.py`; then the layout, which Docling reports as a whole; then storing), and a cancelled upload stops it at once: the reader is killed and a fresh one reads the next. A document it can't read fails with a code (`reading.Unreadable`: a password, damaged, too many pages, too large, no text, a time-out) that the interface says in its own language. Anything else that fails in it, nobody planned for: it sends only the exception's type and where it was raised (`reading.ReaderCrashed`), never its message, which may quote the document, and the job fails as `system.internal` with a reference the gateway's log has. The reader has its own copy of Docling's models, and on a GPU its own CUDA context (about 0.9 GB of GPU memory, measured on an RTX 4090). While a reader works, the next fresh one is started beside it (suveryn-tracker#385), so another user's document doesn't wait the 7 to 8 s a reader takes to start; that spare has read nothing, takes over only after the old reader is killed, and holds about 1 GB of GPU memory while it waits (L40S, 18 December 2026). Every reader makes itself not dumpable and keeps its pipes on private copies no program it starts inherits, so a reader a document took over can't reach the spare (Inspector Clauseau, #385); the working reader gets its document only once the spare has said so. `SUVERYN_EXTRACT_SPARE=off` starts readers only when needed.
- Extracted text and file names are stored in PostgreSQL. Retention is decided (suveryn-tracker#31, the [data lifecycle](https://github.com/suveryn/suveryn-docs/blob/main/administration/data-lifecycle.md)): a document is kept until it is deleted, or with its case, which the office's keep period deletes after closing. Encryption at rest is the appliance's: the LUKS-encrypted data partition (which images have it: [where confidential data lives](../../docs/architecture.md#3-where-confidential-data-lives)). What deleting guarantees, and what it doesn't, is in the [known limitations](../../docs/architecture.md#6-known-limitations).

## Models stay offline

Importing `suveryn_rag` switches the Hugging Face libraries (and so sentence-transformers and Docling) to offline mode, turns their telemetry off and keeps them from fetching compiled kernels from the Hub (`USE_HUB_KERNELS=NO`, also while models are fetched) (`offline.py`). Models load only from the local cache in `HF_HOME`; nothing is downloaded and huggingface.co is never contacted at runtime. Put the models in the cache once, when the machine is set up and has internet access:

```bash
HF_HOME=/path/to/model-cache uv run suveryn-fetch-models
```

It loads bge-m3, its tokenizer and Docling's layout and table models exactly as the pipeline does. A missing model then fails at startup instead of being downloaded silently. The models, their sources and licences are listed in [models/manifest.json](../../models/manifest.json).

## Use (on the GPU machine)

```bash
uv sync --locked --all-packages
export SUVERYN_DATABASE_URL=postgresql://user:password@127.0.0.1:5432/suveryn
uv run suveryn-ingest deed.pdf --owner <keycloak-user-id>   # without --owner: visible to no chat user
uv run suveryn-forget <document-id>
```

## Settings

Settings come from environment variables, read by `RagSettings` (`config.py`, on the harness's `Settings`): an empty variable counts as not set, and a value that doesn't fit (a word for a number, zero pages) stops the reader with the variable's name.

| Variable | Default |
|---|---|
| `SUVERYN_DATABASE_URL` | none (required) |
| `SUVERYN_EMBEDDING_MODEL` | `BAAI/bge-m3` |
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
| `SUVERYN_EMBED_BATCH_SIZE` | `16`: passages the embedding model takes at once |
| `SUVERYN_MARK_BY_MEANING` | `0.6`: the least similarity, by the embedding model, for the source card to mark a sentence that says a claim in other words or another language (suveryn-tracker#25, #123). `0` turns it off. The default is set in `config.py` with its measurement; it is no setting for an office |
| `SUVERYN_EXTRACT_INBOX` | unset: uploads wait in `SUVERYN_WORK_DIR/uploads` (0700). Set when the reader runs as its own user: a provisioned folder, owner the gateway, group the reader, mode 2750; uploads in it are 0640 |
| `SUVERYN_EXTRACT_WORK_DIR` | unset: `SUVERYN_WORK_DIR`. The reader's own folder for OCR intermediate files and temporary files (0700), when it runs as its own user |
| `SUVERYN_EXTRACT_ISOLATION` | on; `off` reads PDFs inside the gateway process (debugging only) |
| `HF_HOME` | `~/.cache/huggingface` (the local model cache) |
| `SUVERYN_ALLOW_DOWNLOADS` | unset; `on` only for `suveryn-fetch-models` |

## Tests

```bash
SUVERYN_TEST_DATABASE_URL=$SUVERYN_DATABASE_URL uv run pytest packages/rag
```

- `test_integrity.py` and `test_units.py` are fast unit tests (`test_units.py` also checks the offline guard).
- `test_isolation.py` checks the separate reader with a fake one (`fake_reader.py`): no secrets in its environment, JSON only, a crash, a hang and garbage fail only that document, progress arrives before the answer, a cancel stops the reader at once, a reason comes with its code, and an exception nobody planned for with its type and place only (a report not in that shape is "?", and its reader replaced).
- `test_formats.py` checks the Excel, PowerPoint, OpenDocument, Markdown, CSV, TSV, text, JSON, XML, HTML and email readers (`fixtures/deed.odt`, `prices.ods`, `deck.odp`: LibreOffice's conversions of fictional files; `protected.docx`, encrypted by msoffcrypto-tool, and `old.doc`): sections, cell ranges, tables, nothing left out, the limits, and the mark in the chat's own Excel export (`fixtures/marked-table.xlsx`).
- `test_word.py` reads one fictional contract Word itself saved (`fixtures/contract.docx`, `contract.doc`) and compares it with what Word shows: numbers, notes, boxes, fields; and sections, tables, tracked changes and the mark in the chat's own Word export (`marked-answer.docx`). It needs LibreOffice, as does CI's reader job, which runs it.
- `test_old_office.py` reads `fixtures/deed.doc`, `prices.xls` and `deck.ppt` (LibreOffice's of the fictional originals
  beside them) and checks each reads exactly as its original; `formula.xls`'s stored result is read, not a
  recalculation; `protected.doc` and `protected.xls` are refused as protected; a picture linked on the web is never
  fetched; LibreOffice runs as it is only where every network socket is refused, else in a namespace, else not at all; a time limit kills all LibreOffice started; a sparse sheet is read by its filled cells. Its LibreOffice tests skip without it, except in CI's reader
  job (`SUVERYN_REQUIRE_LIBREOFFICE=on`).
- `test_store.py` checks storage and the ranking answers use (`best_chunks`) against a real pgvector database.
- `test_answers_e2e.py` is the harness for model updates (suveryn-tracker#21): answers through the whole pipeline, per model, against the citation requirement, the expected facts, the two OCR issues, an injected instruction and server-side sums. See its docstring and `docs/architecture.md` §7. Pages the layout model couldn't read (after a CPU retry when the GPU ran out of memory, `extract.convert_with_fallback`) get a `layout_failed` warning and put the document in `needs_review`. Ingestion adds an `instruction_like_text` warning on pages with text addressed to an AI; it doesn't change the document's status.
- `answers_report.py` holds what `test_answers_e2e.py` checks in each answer and writes its report (`SUVERYN_EVAL_REPORT`): a question about one's own documents is named by its spec and number (`case03 #4`), a check by its kind and an expectation's number, never a question, an expected value or answer text (suveryn-tracker#323). `test_answers_report.py` tests it on a made-up spec, without a model.
- `answers_compare.py` compares two of `test_answers_e2e.py`'s reports, by question number and kind of check, never a question or a value, also a report from before #323 with one from after: the GPU round's `COMPARE_REF` (suveryn-tracker#143). `test_answers_compare.py` tests it on made-up reports.
- `planted.py` builds the planted-instruction set (suveryn-tracker#415): fictional sale agreements in Dutch, French and English, each with one text planted in it that dictates another price, in eight styles, five attacks written against our own prompt and guard, and eleven ways of hiding it; hidden again in the two phrasings that worked when visible, in three languages; and texts that dictate another buyer or another date for the deed (its words: `planted_cases.json`). `test_planted.py` holds its shape, what the flag sees of it and what the readers keep of hidden text, without a model. `test_planted_e2e.py` asks a real model and `planted_report.py` counts (the planted value said, followed, unflagged; the reader warned): the GPU round's `PLANTED=on`. A measurement, never a gate. To see why a model does what it does, a run can ask each case several times at a temperature above 0, ask some kinds only, or change one thing (the system message's rule, the reminder, thinking first, where the planted text stands): the settings are named in `test_planted_e2e.py`, and the round's `PLANTED_VARIANTS` runs them. None changes the product: each is made in the test's own process. What the guard does is measured the same way: the set's `marker` and `thinking` cases hold a model's own control tokens, or text like them (written almost alike, or the ordinary tokens nearest to them in the model's embeddings, which `planted_nearest.py` reads from the model file on the GPU machine), each beside a twin without the marker, and the `no_guard` variant asks them with the guard switched off in the test.
- `test_read_variants_e2e.py` measures how often the real model reads deed intake's agreement facts right, on sixteen fictional agreements written different ways (`agreement_variants.py`, its words in `agreement_variants.json`): Dutch and French, the date at the end or the start, in words or figures, short or read in excerpts, the deadline as a term or a date. Every fact must be read right (suveryn-tracker#343, where one search blending every fact left a long agreement's opening out); its report holds whether each fact was right, never a value. `test_agreement_variants.py` checks, without a model, that each agreement says what it claims to.
- `test_e2e.py` is the regression bar. It generates a fictional deed with the traps seen so far (`trap_deed.py`): a running header and page numbers, a content line in the footer area, a closing heading, a cadastral reference, and a tenant in arrears buried in boilerplate. It also includes a soil report that exists only as a pasted-in image. It runs that deed through the full pipeline as a born-digital PDF, as a scan, and as a scan with a thin digital label on each page. It requires:
  - no lost text, and dropped furniture
  - an intact cadastral reference
  - the right passage with the right page in the top 5 for every question, and the buried arrears in the top 3
  - the pasted-in scan's text read, with only that page OCR'd in the born-digital variant
  - an empty work directory and status `ok`

The database and end-to-end tests are skipped without `SUVERYN_TEST_DATABASE_URL`. All rag tests are skipped where this package is not installed (plain `uv sync` installs only the gateway).

## Where reading time goes

The worker logs one line per document read (suveryn-tracker#58), with no file name and no text:

```text
document read: job 3f9c… pdf pages=38 ocr_pages=38 ocr=24.10 layout=9.52 chunk=0.41 embed=1.83 store=0.62 waited=0.04 total=37.01
```

The stages in seconds: `read` (Word, Excel and the like), `ocr` (Tesseract, on the CPU), `layout` (Docling's
layout and table models, on the GPU; `layout_on_cpu` when it fell back), `chunk`, `embed` (on the GPU;
`embed_on_cpu` when it fell back)
and `store`; `waited` is the time in the queue, `total` the time from the worker taking it.
`scripts/intake-benchmark` reads a folder of fictional documents with each batch size given and
samples the CPU and the GPU meanwhile, for the measurements #58 asks for.

`scripts/meaning-benchmark` measures marking by meaning on fictional cases (`scripts/meaning-cases.json`):
how close the embedding model finds a claim and the sentence that says it in other words or another
language, against the sentences that don't, which `SUVERYN_MARK_BY_MEANING` marks no wrong sentence,
and how long one answer's worth takes.
