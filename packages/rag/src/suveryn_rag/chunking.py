"""Split a Docling document into chunks that keep their page numbers and section headings,
without silently losing text (see ``integrity``)."""

from dataclasses import dataclass, field

from .integrity import (
    MIN_MISSING_WORDS,
    IntegrityWarning,
    as_passages,
    glued_lines,
    lines_with,
    missing_words,
    norm,
    ocr_noise,
    page_coverage,
    split_furniture,
    words,
)


@dataclass
class Chunk:
    """A passage as stored: its text, the pages it comes from and its section headings."""

    index: int
    text: str            # the chunk's own text, returned as the cited passage
    embed_text: str      # text with section headings prepended, used for the embedding
    page_start: int | None
    page_end: int | None
    headings: list[str]
    origin: str = "chunker"  # "chunker", or "text_recovered" / "header_footer_recovered" / "text_layer_recovered" (see integrity)
    place: str | None = None  # a spreadsheet passage's cells ("Prices!A2:D31"), a JSON Pointer or an XPath (formats)


def in_reading_order(chunks: list[Chunk]) -> list[Chunk]:
    """The chunks by first page (pageless ones last), in the order they were made within a page, numbered again."""
    ordered = sorted(chunks, key=lambda c: (c.page_start is None, c.page_start or 0, c.index))
    for i, c in enumerate(ordered):
        c.index = i
    return ordered


@dataclass
class ChunkResult:
    """Chunks plus the integrity warnings raised while making them."""

    chunks: list[Chunk]
    warnings: list[IntegrityWarning] = field(default_factory=list)


def chunk_pages(chunk) -> tuple[int | None, int | None]:
    """First and last page (1-based) of the document items a Docling chunk was built from."""
    pages = sorted({prov.page_no for item in chunk.meta.doc_items for prov in (getattr(item, "prov", None) or [])})
    return (pages[0], pages[-1]) if pages else (None, None)


def location_label(page_start: int | None, page_end: int | None, headings: list[str],
                   place: str | None = None) -> str | None:
    """Human-readable position, e.g. 'p. 3-4 · Article 2 - Price', 'Article 2 › Price' (a Word or Markdown
    file has no pages) or 'Prices!A2:D31' (cells in a spreadsheet)."""
    parts = [place] if place else []
    if page_start is not None:
        parts.append(f"p. {page_start}" if page_end in (None, page_start) else f"p. {page_start}-{page_end}")
    if headings:
        parts.append(" › ".join(headings))
    return " · ".join(parts) or None


def _page(item) -> int | None:
    prov = getattr(item, "prov", None)
    return prov[0].page_no if prov else None


class Chunker:
    """Docling's HybridChunker, sized with the embedding model's own tokenizer, plus the integrity checks."""

    def __init__(self, embedding_model: str, max_tokens: int):
        from docling.chunking import HybridChunker
        from docling_core.transforms.chunker.tokenizer.huggingface import (
            HuggingFaceTokenizer,
        )
        from transformers import AutoTokenizer

        tok = HuggingFaceTokenizer(tokenizer=AutoTokenizer.from_pretrained(embedding_model), max_tokens=max_tokens)
        self._chunker = HybridChunker(tokenizer=tok)
        self._max_chars = max_tokens * 3  # a passage read from the text layer, about as long as a chunk (formats does the same)

    def chunk(self, document, page_texts: list[str]) -> ChunkResult:
        """Chunk a Docling document; guarantee that no body text or real content is silently lost.

        ``page_texts`` is the PDF text layer per page (``Extraction.page_texts``), used as the
        independent reference for the page coverage check. Recovered text is made as extra chunks
        after the regular ones; at the end every chunk is numbered again in reading order (by first page,
        then as made), so a chunk's index is its place in the document (``in_reading_order``; VM regression
        9c97d76, finding 10: page 1's recovered text had the highest index).

        A page whose layout glued lines from elsewhere into a paragraph (``glued_lines``; suveryn-tracker#349: a
        buyer's line inside the sellers' paragraph) is read from its text layer instead: its chunks are replaced by
        the text layer's passages, in the PDF's own order, with the note ``document.text_layer_recovered``. A chunk
        that runs on from another page is kept as the layout made it.
        """
        from docling_core.types.doc import ContentLayer

        raw = list(self._chunker.chunk(dl_doc=document))
        chunks: list[Chunk] = []
        for c in raw:
            start, end = chunk_pages(c)
            chunks.append(Chunk(index=len(chunks), text=c.text, embed_text=self._chunker.contextualize(c),
                                page_start=start, page_end=end, headings=list(getattr(c.meta, "headings", None) or [])))

        # 0. Reading order: a page whose layout glued lines from elsewhere into a paragraph is read from its text layer.
        #    What the layout took for a header or footer on that page stays out of it, as the furniture rule has it.
        paragraphs: dict[int, list[str]] = {}
        running_on: dict[int, list[str]] = {}  # paragraphs that run across a page break, on each of their pages
        for item, _ in document.iterate_items(included_content_layers={ContentLayer.BODY}):
            pages = {prov.page_no for prov in (getattr(item, "prov", None) or [])}
            if item.label.value in ("table", "picture") or not getattr(item, "text", None):
                continue
            for page in pages:
                (paragraphs if len(pages) == 1 else running_on).setdefault(page, []).append(item.text)
        margins = {}
        for item, _ in document.iterate_items(included_content_layers={ContentLayer.FURNITURE}):
            if getattr(item, "text", None) and _page(item) is not None:
                margins.setdefault(_page(item), set()).add(norm(item.text))
        warnings: list[IntegrityWarning] = []
        reread = sorted(p for p in paragraphs if 0 < p <= len(page_texts)
                        and glued_lines(page_texts[p - 1], paragraphs[p], running_on.get(p, [])))
        for page in reread:
            body = "\n".join(line for line in page_texts[page - 1].splitlines() if norm(line) not in margins.get(page, set()))
            chunks = [c for c in chunks if not (c.page_start == c.page_end == page)]
            chunks += [Chunk(index=len(chunks) + i, text=t, embed_text=t, page_start=page, page_end=page, headings=[],
                             origin="text_layer_recovered") for i, t in enumerate(as_passages(body, self._max_chars))]
            warnings.append(IntegrityWarning(page, "document.text_layer_recovered",
                                             "the layout glued lines from elsewhere into a paragraph; the page is read from its text layer"))

        # 1. Completeness: body text the chunker left out (e.g. a heading with nothing after it).
        covered = {it.self_ref for c in raw for it in c.meta.doc_items}
        used_headings = {norm(h) for c in chunks for h in c.headings}
        leftovers: list[tuple[int | None, str, str, str]] = []  # page, text, chunk origin, the note's code
        for item, _ in document.iterate_items(included_content_layers={ContentLayer.BODY}):
            label = item.label.value
            if item.self_ref in covered or label == "picture" or _page(item) in reread:  # a re-read page has it all
                continue
            text = item.export_to_markdown(doc=document) if label == "table" else (getattr(item, "text", "") or "")
            if not text.strip() or (label in ("section_header", "title") and norm(text) in used_headings):
                continue
            leftovers.append((_page(item), text, "text_recovered", "document.text_recovered"))

        # 2. Furniture rule: keep header/footer text unless it really repeats.
        furniture = [(_page(it), it.text) for it, _ in document.iterate_items(included_content_layers={ContentLayer.FURNITURE})
                     if getattr(it, "text", None) and _page(it) is not None]
        dropped, restored = split_furniture(furniture, max(len(page_texts), 1))
        leftovers += [(p, t, "header_footer_recovered", "document.header_footer_recovered") for p, t in restored]

        for page, text, kind, note in leftovers:
            chunks.append(Chunk(index=len(chunks), text=text, embed_text=text, page_start=page, page_end=page,
                                headings=[], origin=kind))
            warnings.append(IntegrityWarning(page, note, f"{len(text)} characters kept as a separate chunk"))

        # 3. Recover from the PDF text layer: lines with words that no stored text contains (e.g. table
        #    cells the table model couldn't place) are kept as a chunk for that page. OCR noise (text in an
        #    upside-down figure) is not text that went missing: it is left out like dropped furniture.
        stored = lambda: [(c.page_start, c.page_end, c.text + " " + " ".join(c.headings)) for c in chunks]
        vocabulary = words(" ".join(t for _, _, t in stored()))
        dropped = dropped + [(page, line) for page, text in enumerate(page_texts, 1)
                             for line in text.splitlines() if ocr_noise(line, vocabulary)]
        for page, (_, missing) in missing_words(page_texts, stored(), dropped).items():
            if len(missing) < MIN_MISSING_WORDS:
                continue  # hyphenation or punctuation differences, not lost text
            text = lines_with(page_texts[page - 1], missing)
            if text:
                chunks.append(Chunk(index=len(chunks), text=text, embed_text=text, page_start=page, page_end=page,
                                    headings=[], origin="text_layer_recovered"))
                warnings.append(IntegrityWarning(page, "document.text_layer_recovered",
                                                 f"{len(missing)} words recovered from the PDF text layer"))

        # 4. Page coverage: anything still missing after recovery means the document needs review.
        warnings += page_coverage(page_texts, stored(), dropped)
        return ChunkResult(in_reading_order(chunks), warnings)
