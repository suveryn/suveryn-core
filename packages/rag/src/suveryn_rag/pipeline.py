"""Ingestion and retrieval, wired together.

Retrieved chunks come back as the harness's ``Citation`` objects, so they can go straight
into ``ChatResponse.citations`` with ``source`` filled in (document, page, location).
"""

import hashlib
import re
import time
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path

from suveryn_harness import Citation, PassageContext, SourceRef
from suveryn_harness.audit import audit
from suveryn_limits import limits
from suveryn_harness.values import decimal_style
from suveryn_harness.guard import instruction_like

from .chunking import Chunk, Chunker, location_label
from .config import RagSettings
from .embed import Embedder
from .integrity import (
    IntegrityWarning,
    misdecoding,
    repair_characters,
)
from suveryn_documents.isolation import make_extractor
from suveryn_documents.marks import find_mark
from suveryn_documents.reading import Progress, Unreadable, Watch
from suveryn_documents.formats import content_type, kind_of
from .store import Original, Scope, Store


@dataclass
class IngestResult:
    """What happened to one document. ``warnings`` say where text was recovered or may be missing."""

    document_id: uuid.UUID
    filename: str
    pages: int
    ocr_pages: int
    chunks: int
    already_present: bool  # the same file (by SHA-256) was ingested before; nothing was redone
    timings: dict[str, float]
    status: str = "ok"  # "ok" or "needs_review"
    warnings: list[dict] = field(default_factory=list)
    mixed_pages: int = 0  # of the OCR'd pages: digital text plus large images (e.g. a pasted-in scan)
    noticed: dict | None = None  # sūveryn's own export mark found in the file (marks.py): not a source yet


# Uploading the same file again normally returns the stored copy. It is read again when that copy was
# read poorly: in review, or most of its text came from the text-layer recovery instead of the layout
# model (reported 2026-10-11: a document read while the GPU was full, uploaded again, stayed garbled).
REREAD_RECOVERED_SHARE = limits.reader.reread_recovered_share


def should_read_again(status: str, recovered_share: float) -> bool:
    """Whether an upload of a file already stored should read it again instead of returning the stored copy."""
    return status == "needs_review" or recovered_share > REREAD_RECOVERED_SHARE


@dataclass
class RetrievedChunk:
    """One search hit: the passage as a citation, its fused rank score and the document's file name."""

    citation: Citation
    score: float  # only meaningful for ordering within one query
    filename: str


# Whole-document grounding limits. ~48,000 characters is ~14k tokens of Dutch or French: about 15-20
# pages of a deed, leaving room in the shared 64k context for history, answer and parallel users.
# The chunk cap kept excerpt numbers within two digits; citation markers ([n]) take three since suveryn-tracker#187.
WHOLE_DOCUMENT_CHARS = limits.read.usual_chars
WHOLE_DOCUMENT_CHUNKS = limits.read.usual_passages
# A read given more room than that (``passages``' ``max_chars``: the request's share of the model server's cache when
# few people are at work, suveryn-tracker#187): the most it may ask for, and its chunk cap (three-digit markers).
LARGE_READ_CHARS = limits.read.largest_chars
LARGE_READ_CHUNKS = limits.read.largest_passages


def _hit(r, context: PassageContext | None = None) -> RetrievedChunk:
    """A stored chunk as a citation with its file name, and the text around it on its page."""
    return RetrievedChunk(
        citation=Citation(text=r.text, source=SourceRef(
            document_id=str(r.document_id), page=r.page_start,
            location=location_label(r.page_start, r.page_end, r.headings, r.place)), context=context),
        score=r.score, filename=r.filename)


# The text around a cited passage (board G11): at most this many sentences, and characters, on each side.
CONTEXT_SENTENCES = limits.read.context_sentences
CONTEXT_CHARS = limits.read.context_chars
_SENTENCES = re.compile(r"(?<=[.!?;:])\s+")


def passage_context(r, before: tuple | None, after: tuple | None) -> PassageContext | None:
    """The passage with up to ``CONTEXT_SENTENCES`` sentences of the chunks before and after it, when those are on
    the same page; None when there is nothing around it (a short page, a scan without text) or for a spreadsheet's
    cells, whose neighbours aren't text around them."""
    if r.place or r.page_start is None:
        return None

    def same_page(n: tuple | None) -> str:
        if n is None or n[3] or n[1] is None:
            return ""
        lo, hi = n[1], n[2] if n[2] is not None else n[1]
        return n[0].strip() if lo <= (r.page_end or r.page_start) and hi >= r.page_start else ""

    head = _SENTENCES.split(same_page(before))
    tail = _SENTENCES.split(same_page(after))
    pre = " ".join(head[-CONTEXT_SENTENCES:]).strip()[-CONTEXT_CHARS:] if head != [""] else ""
    post = " ".join(tail[:CONTEXT_SENTENCES]).strip()[:CONTEXT_CHARS] if tail != [""] else ""
    if not pre and not post:
        return None
    pre = f"{pre} " if pre else ""
    return PassageContext(text=f"{pre}{r.text}{' ' + post if post else ''}", start=len(pre), end=len(pre) + len(r.text))


def with_context(store, rows) -> list[RetrievedChunk]:
    """The rows as hits, each with the text around it on its page (``passage_context``)."""
    near = store.neighbours([(r.document_id, r.chunk_index) for r in rows]) if rows else {}
    return [_hit(r, passage_context(r, near.get((r.document_id, r.chunk_index - 1)), near.get((r.document_id, r.chunk_index + 1))))
            for r in rows]


def original_of(path: Path) -> Original:
    """The file as uploaded, to keep with its document (``store.originals``), typed by its extension (a text file
    with the character set it was read in)."""
    data = path.read_bytes()
    return Original(content_type(data, kind_of(path.name) or ""), data)


def sha256_of(path: Path) -> str:
    """Content hash used to recognise a document that was already ingested."""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


class Rag:
    """Entry point for ingestion and retrieval.

    Loads the embedding model (and, unless ``load_extractor=False``, Docling and the chunker
    tokenizer) on construction; that takes ~20-40 s, so create one instance per process and
    reuse it. Retrieval-only processes pass ``load_extractor=False`` to skip Docling.
    Not thread-safe for ingestion (see ``Extractor``).
    """

    def __init__(self, settings: RagSettings | None = None, *, load_extractor: bool = True,
                 embedder: Embedder | None = None):
        self.settings = settings or RagSettings.from_env()
        # Pass an existing embedder to share one model between instances (it is thread-safe).
        self.embedder = embedder or Embedder(self.settings.embedding_model, self.settings.device, self.settings.embed_batch_size)
        self.store = Store(self.settings.database_url, self.embedder.dim)
        # Uploaded PDFs are read in a separate process, away from secrets and other users' data (``isolation``).
        self._extractor = make_extractor(self.settings) if load_extractor else None
        self._chunker = Chunker(self.settings.embedding_model, self.settings.chunk_max_tokens) if load_extractor else None

    def close(self) -> None:
        """Close the database connection and stop the PDF reader process."""
        self.store.close()
        if hasattr(self._extractor, "close"):
            self._extractor.close()

    def ingest(self, pdf: Path, filename: str | None = None, owner: str | None = None,
               case_id: uuid.UUID | None = None, watch: Watch | None = None) -> IngestResult:
        """Extract, chunk, embed and store one file (a PDF, or another kind formats reads, by its
        extension: ``formats``); return its id, status and warnings.

        Idempotent per file content: a PDF whose SHA-256 is already stored is not processed
        again, unless the stored copy was read poorly (``should_read_again``): then it is read again
        and replaced in place, keeping its id. The document is stored in one transaction, so a failure leaves nothing behind.
        A ``needs_review`` status means text may be missing (see ``integrity``); the document is
        still stored and searchable. ``filename`` is the name to show for the document; it defaults
        to the file's own name (uploads are stored under a random name). ``owner`` is who uploads it;
        it goes into their personal space, or into the case ``case_id`` (docs/design/cases.md). ``watch``
        hears how far reading has got and may cancel it (``reading``): up to storing, never during it.
        """
        watch = watch or Watch()
        pdf = Path(pdf)
        name = filename or pdf.name
        digest = sha256_of(pdf)
        existing = self.store.find_by_sha256(digest, Scope(owner, case_id))  # this scope's own copy only
        if existing:
            status, warnings = self.store.document_status(existing)
            if not should_read_again(status, self.store.recovered_share(existing)):
                return IngestResult(existing, name, 0, 0, 0, True, {}, status, warnings)
            # The same file again, and the stored copy was read poorly: read it again, in place (same id).
        ex = self._extractor.extract(pdf, owner=owner, watch=watch)
        watch.check()
        watch.report(Progress("store", None, ex.pages or None))
        if ex.passages is not None:
            return self._store_passages(ex, existing, name, digest, owner, case_id, original_of(pdf))
        t = time.perf_counter()
        result = self._chunker.chunk(ex.document, ex.page_texts, ex.page_boxes)
        chunks = result.chunks
        # Characters read with the wrong encoding ("ŽŽn" for "één", "ÒwoordÓ"), and line-break hyphens: put right
        # for the whole document, the encoding only when it clearly shows (see integrity.misdecoding).
        how = misdecoding(" ".join(c.text + " " + " ".join(c.headings) for c in chunks))
        chunks = [replace(c, text=repair_characters(c.text, how), embed_text=repair_characters(c.embed_text, how),
                          headings=[repair_characters(h, how) for h in c.headings]) for c in chunks]
        # Text addressed to an AI ("ignore the instructions…"): a signal for the reader, not a block
        # (suveryn-tracker#21). It doesn't change the status: the text isn't missing.
        # Pages the layout model couldn't read (suveryn-tracker: GPU out of memory, 2026-10-11): their text
        # comes only from the text-layer recovery, without structure; the document needs review.
        result.warnings += [IntegrityWarning(page, "document.layout_failed", "the layout model couldn't read this page; "
                                             "its text was recovered from the PDF text layer") for page in ex.layout_failed_pages]
        suspicious = {page: kinds for page, text in enumerate(ex.page_texts, 1) if (kinds := instruction_like(text))}
        result.warnings += [IntegrityWarning(page, "document.instruction_like_text", "text addressed to an AI: " + ", ".join(kinds))
                            for page, kinds in suspicious.items()]
        ex.timings["chunk"] = time.perf_counter() - t
        t = time.perf_counter()
        vectors = self._embed_passages(chunks, ex.timings, t)
        t = time.perf_counter()
        noticed = None
        if existing:
            doc_id = self.store.replace_document(existing, name, ex.pages, ex.ocr_pages, chunks, vectors, result.warnings,
                                                 original=original_of(pdf))
        else:
            # sūveryn's own export coming back (docs/design/chat-ui.md §6): stored, but not a source
            # until a person says so. The text layer has the footers the chunks may leave out.
            noticed = find_mark([*ex.page_texts, *(c.text for c in chunks)])
            doc_id = self.store.add_document(name, digest, ex.pages, ex.ocr_pages, chunks, vectors, result.warnings,
                                             owner, case_id, provenance={"noticed": noticed} if noticed else None,
                                             original=original_of(pdf))
        if suspicious:
            audit("instruction_like_document", user=owner, document=str(doc_id), pages=sorted(suspicious),
                  kinds=sorted({k for kinds in suspicious.values() for k in kinds}))
        ex.timings["store"] = time.perf_counter() - t
        status, warnings = self.store.document_status(doc_id)
        return IngestResult(doc_id, name, ex.pages, ex.ocr_pages, len(chunks), False, ex.timings, status, warnings,
                            ex.mixed_pages, noticed)

    def _store_passages(self, ex, existing: uuid.UUID | None, name: str, digest: str, owner: str | None,
                        case_id: uuid.UUID | None, original: Original) -> IngestResult:
        """Store a file read by ``formats``: its passages are already placed
        and complete, so the PDF checks (page coverage, recovery, encoding) don't apply. Text addressed
        to an AI is flagged as in a PDF, and the mark is looked for in the body and outside it."""
        t = time.perf_counter()
        chunks = [Chunk(i, p.text, "\n".join([*p.headings, p.text]), p.page, p.page, list(p.headings), place=p.place)
                  for i, p in enumerate(ex.passages)]
        if not chunks:
            raise Unreadable("the file has no text", "document.no_text")
        kinds = sorted({k for c in chunks for k in instruction_like(c.text)})
        warnings = [IntegrityWarning(None, "document.instruction_like_text", "text addressed to an AI: " + ", ".join(kinds))] if kinds else []
        warnings += [IntegrityWarning(None, code, "noticed while the file was opened") for code in ex.warnings]
        vectors = self._embed_passages(chunks, ex.timings, t)
        t = time.perf_counter()
        noticed = None
        if existing:
            doc_id = self.store.replace_document(existing, name, ex.pages, 0, chunks, vectors, warnings, original=original)
        else:
            noticed = find_mark([*ex.furniture, *(c.text for c in chunks)])
            doc_id = self.store.add_document(name, digest, ex.pages, 0, chunks, vectors, warnings, owner, case_id,
                                             provenance={"noticed": noticed} if noticed else None, original=original)
        if kinds:
            audit("instruction_like_document", user=owner, document=str(doc_id), pages=[], kinds=kinds)
        ex.timings["store"] = time.perf_counter() - t
        status, stored_warnings = self.store.document_status(doc_id)
        return IngestResult(doc_id, name, ex.pages, 0, len(chunks), False, ex.timings, status, stored_warnings, 0, noticed)

    def store_text(self, filename: str, text: str, owner: str | None, case_id: uuid.UUID | None,
                   origin: str, provenance: dict | None = None, content: dict | None = None) -> uuid.UUID:
        """Store text sūveryn produced itself (a playbook's result, docs/design/playbooks.md) as a
        document with its ``origin``: listed and searchable in its scope, deleted with it, but never
        a source for answers (only ``uploaded`` documents are). Split into passages by paragraph,
        each within the chunker's budget in characters; no pages (``page: null``). Not idempotent:
        every result is its own document."""
        paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()]
        limit = self.settings.chunk_max_tokens * 3  # characters; well under the embedder's window
        chunks: list[Chunk] = []
        for para in paragraphs:
            pieces = [para[i:i + limit] for i in range(0, len(para), limit)] or [para]
            for piece in pieces:
                chunks.append(Chunk(len(chunks), piece, piece, None, None, [], "generated"))
        if not chunks:
            raise ValueError("nothing to store")
        vectors = self.embedder.embed([c.embed_text for c in chunks])
        digest = hashlib.sha256(f"{uuid.uuid4()}:{text}".encode()).hexdigest()  # unique: never de-duplicated
        return self.store.add_document(filename, digest, 0, 0, chunks, vectors, [], owner, case_id, origin, provenance, content)

    def _embed_passages(self, chunks: list[Chunk], timings: dict[str, float], started: float):
        """A document's passages as vectors, and in ``timings`` how long it took and whether the GPU was full
        (``embed_on_cpu``, in the reading log line)."""
        vectors = self.embedder.embed([c.embed_text for c in chunks])
        timings["embed"] = time.perf_counter() - started
        timings["embed_on_cpu"] = float(self.embedder.fell_back())
        return vectors

    def passages(self, question: str | list[str], document_ids: list[uuid.UUID], k: int,
                 max_chars: int | None = None) -> tuple[list[RetrievedChunk], bool]:
        """Passages to ground an answer on, and whether they are the documents' complete text.

        Documents that together fit ``WHOLE_DOCUMENT_CHARS`` are given whole, in reading order:
        a general question ("what is this deed about?") then sees everything instead of a few
        passages that happen to rank well. Larger documents get as much as the same budget allows:
        their best-matching passages (at least ``k``), in reading order (``Store.best_chunks``).
        Before, they got only the ``k`` best hits: a 58-page deed showed the model 6 passages,
        about 4% of its text, and broad questions found nothing. Several questions (a playbook's read, one per fact)
        give the passages best for any of them (``Store.best_chunks``). ``max_chars``: another budget than the
        whole-document one: smaller for a read asking once more for one fact (suveryn-tracker#348), or for a request
        that must fit its model; larger, up to ``LARGE_READ_CHARS``, when the request has the room (suveryn-tracker#187).
        """
        budget = min(max_chars or WHOLE_DOCUMENT_CHARS, LARGE_READ_CHARS)
        chunks = WHOLE_DOCUMENT_CHUNKS if budget <= WHOLE_DOCUMENT_CHARS else LARGE_READ_CHUNKS
        whole = self.store.document_chunks(document_ids, budget, chunks)
        if whole:
            return self._with_decimals(with_context(self.store, whole)), True
        if isinstance(question, list):
            query = list(self.embedder.embed(question))
        else:
            query = self.embedder.embed([question])[0]
        best = self.store.best_chunks(query, question, document_ids, budget, chunks, k)
        return self._with_decimals(with_context(self.store, best)), False

    def _with_decimals(self, hits: list[RetrievedChunk]) -> list[RetrievedChunk]:
        """Each passage's source says how its document writes decimals (``values.decimal_style``), read from the whole
        document, not from the passage: a calculation reads a figure that reads either way ("31.256") by it."""
        styles = {}
        for doc in dict.fromkeys(h.citation.source.document_id for h in hits):
            rows = self.store.document_chunks([uuid.UUID(doc)], 10**9, 10**6)
            styles[doc] = decimal_style("\n".join(r.text for r in rows or []))
        for h in hits:
            h.citation.source.decimals = styles[h.citation.source.document_id]
        return hits
