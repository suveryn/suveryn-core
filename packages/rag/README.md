# rag

Storing documents and finding them again: the upload queue, chunking, embeddings, the vector store and retrieval. Reading a file is [`documents`](../documents/README.md)'s.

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

1. **Reading** is the `documents` package's: a PDF, photo or scan comes back as a Docling document with its page texts, any other file as passages that keep their place. Both go on below.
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

- A file is read in a separate process without secrets, and its intermediate files are deleted at once ([`documents`](../documents/README.md#confidential-data)).
- Uploads and work folders left behind by a crash are deleted when the document service starts.
- Extracted text and file names are stored in PostgreSQL. Retention is decided (suveryn-tracker#31, the [data lifecycle](https://github.com/suveryn/suveryn-docs/blob/main/administration/data-lifecycle.md)): a document is kept until it is deleted, or with its case, which the office's keep period deletes after closing. Encryption at rest is the appliance's: the LUKS-encrypted data partition (which images have it: [where confidential data lives](../../docs/architecture.md#3-where-confidential-data-lives)). What deleting guarantees, and what it doesn't, is in the [known limitations](../../docs/architecture.md#6-known-limitations).

## Models stay offline

Importing `suveryn_rag` switches the Hugging Face libraries (and so sentence-transformers and Docling) to offline mode, turns their telemetry off and keeps them from fetching compiled kernels from the Hub (`USE_HUB_KERNELS=NO`, also while models are fetched) ([`offline.py`](../documents/src/suveryn_documents/offline.py)). Models load only from the local cache in `HF_HOME`; nothing is downloaded and huggingface.co is never contacted at runtime. Put the models in the cache once, when the machine is set up and has internet access:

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

Settings come from environment variables, read by `RagSettings` (`config.py`), which has [reading's own](../documents/README.md#settings) and these: an empty variable counts as not set, and a value that doesn't fit (a word for a number, zero pages) stops the reader with the variable's name.

| Variable | Default |
|---|---|
| `SUVERYN_DATABASE_URL` | none (required) |
| `SUVERYN_EMBEDDING_MODEL` | `BAAI/bge-m3` |
| `SUVERYN_EMBED_BATCH_SIZE` | `16`: passages the embedding model takes at once |
| `SUVERYN_MARK_BY_MEANING` | `0.6`: the least similarity, by the embedding model, for the source card to mark a sentence that says a claim in other words or another language (suveryn-tracker#25, #123). `0` turns it off. The default is set in `config.py` with its measurement; it is no setting for an office |
| `HF_HOME` | `~/.cache/huggingface` (the local model cache) |
| `SUVERYN_ALLOW_DOWNLOADS` | unset; `on` only for `suveryn-fetch-models` |

## Tests

```bash
SUVERYN_TEST_DATABASE_URL=$SUVERYN_DATABASE_URL uv run pytest packages/rag
```

- `test_integrity.py` and `test_units.py` are fast unit tests (`test_units.py` also checks the offline guard).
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

The database and end-to-end tests are skipped without `SUVERYN_TEST_DATABASE_URL`. They need this package installed (`uv sync --all-packages`; plain `uv sync` installs only the gateway).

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
