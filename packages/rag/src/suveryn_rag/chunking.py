"""Split a Docling document into chunks that keep their page numbers and section headings,
without silently losing text (see ``integrity``)."""

from dataclasses import dataclass, field

from .integrity import (
    MIN_MISSING_WORDS,
    IntegrityWarning,
    misplaced_lines,
    move_lines,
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

    def chunk(self, document, page_texts: list[str], page_boxes: list | None = None) -> ChunkResult:
        """Chunk a Docling document; guarantee that no body text or real content is silently lost.

        ``page_texts`` is the PDF text layer per page (``Extraction.page_texts``), used as the
        independent reference for the page coverage check. Recovered text is made as extra chunks
        after the regular ones; at the end every chunk is numbered again in reading order (by first page,
        then as made), so a chunk's index is its place in the document (``in_reading_order``; VM regression
        9c97d76, finding 10: page 1's recovered text had the highest index).

        Before chunking, lines the layout put in the wrong paragraph are moved back to the paragraph the PDF has them
        in, where the page's geometry agrees (``misplaced_lines``, with ``page_boxes``, where each text-layer line is
        drawn; suveryn-tracker#349: a buyers' line inside the sellers' paragraph), with the note
        ``document.reading_order_recovered``. Everything else stays as the layout read it.
        """
        from docling_core.types.doc import ContentLayer

        warnings: list[IntegrityWarning] = []
        for page, moved in self._put_back(document, page_texts, page_boxes or []).items():
            warnings.append(IntegrityWarning(page, "document.reading_order_recovered",
                                             f"{moved} line(s) the layout put in another paragraph moved back to where the PDF has them"))
        raw = list(self._chunker.chunk(dl_doc=document))
        chunks: list[Chunk] = []
        for c in raw:
            start, end = chunk_pages(c)
            chunks.append(Chunk(index=len(chunks), text=c.text, embed_text=self._chunker.contextualize(c),
                                page_start=start, page_end=end, headings=list(getattr(c.meta, "headings", None) or [])))

        # 1. Completeness: body text the chunker left out (e.g. a heading with nothing after it).
        covered = {it.self_ref for c in raw for it in c.meta.doc_items}
        used_headings = {norm(h) for c in chunks for h in c.headings}
        leftovers: list[tuple[int | None, str, str, str]] = []  # page, text, chunk origin, the note's code
        for item, _ in document.iterate_items(included_content_layers={ContentLayer.BODY}):
            label = item.label.value
            if item.self_ref in covered or label == "picture":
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

    @staticmethod
    def _put_back(document, page_texts: list[str], page_boxes: list) -> dict[int, int]:
        """Move lines the layout put in the wrong paragraph back to the paragraph the PDF has them in (``misplaced_lines``,
        ``move_lines``), in the document's own items; per page, how many lines were moved. A paragraph that runs across
        a page break holds its lines on each page, but nothing is moved into or out of it."""
        from docling_core.types.doc import ContentLayer

        items: dict[int, list] = {}
        running_on: dict[int, list[str]] = {}
        for item, _ in document.iterate_items(included_content_layers={ContentLayer.BODY}):
            pages = {prov.page_no for prov in (getattr(item, "prov", None) or [])}
            if item.label.value in ("table", "picture") or not getattr(item, "text", None):
                continue
            for page in pages:
                if len(pages) == 1:
                    items.setdefault(page, []).append(item)
                else:
                    running_on.setdefault(page, []).append(item.text)
        moved: dict[int, int] = {}
        for page, own in items.items():
            if not 0 < page <= min(len(page_texts), len(page_boxes)):
                continue
            lines = page_texts[page - 1].splitlines()
            for m in misplaced_lines(page_texts[page - 1], page_boxes[page - 1], [it.text for it in own], running_on.get(page, [])):
                texts = move_lines(own[m.source].text, own[m.target].text, [lines[i] for i in m.lines], lines[m.anchor], m.before)
                if texts is not None:
                    own[m.source].text, own[m.target].text = texts
                    moved[page] = moved.get(page, 0) + len(m.lines)
        return moved
