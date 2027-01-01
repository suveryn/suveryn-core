"""Text extraction with the `ocr_fast` approach from the October 2026 benchmark.

Which pages get OCR'd (``plan_ocr``):
- **scans**: fewer than MIN_TEXT_CHARS characters of text, including "thin" scans that carry a
  few words of digital text such as a copier label or a digital stamp. OCRmyPDF's own
  ``skip_text`` would skip those because they have *some* text, and the scan would be lost;
- **mixed pages**: a usable digital text layer *and* raster images covering at least
  MIN_IMAGE_SHARE of the page, typically a born-digital page with a pasted-in scan;
- every other page (born-digital text, small logos/signatures/stamps) is passed through.

How: one OCRmyPDF run in ``redo_ocr`` mode, limited to the selected pages and spread over CPU
cores (one Tesseract process per page). ``redo_ocr`` keeps visible digital text exactly as it
is and OCRs only what is drawn as images: OCRmyPDF hides the existing text before rendering
the page for Tesseract, so nothing is read twice. Docling then reads the resulting text layer
(do_ocr=False) and runs only its GPU layout/table models.

This was 3.7-8x faster than letting Docling call Tesseract page by page (38-page scanned
report: 90 s -> 25 s on 8 cores).
"""

import contextlib
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c

from .config import ReaderSettings
from . import gpu
from .reading import Progress, Unreadable, Watch
from .workspace import private_workdir
from suveryn_limits import limits

log = logging.getLogger("suveryn.documents")

MIN_TEXT_CHARS = limits.scan.fewest_text_chars
# Raster images covering at least this share of a page that has digital text: OCR the images.
# Logos, signatures and stamps typically cover 1-5% of an A4 page; a pasted-in scanned
# paragraph or annex covers far more. A full-page background image also triggers OCR, which
# costs a few seconds but is harmless (it yields no text if the image has none).
MIN_IMAGE_SHARE = limits.scan.image_share


@dataclass(frozen=True)
class PageProfile:
    """What a page is made of, as far as the OCR decision is concerned."""

    chars: int          # characters in the page's own text layer
    image_share: float  # share of the page area covered by raster images (0-1, capped at 1)

    @property
    def is_scan(self) -> bool:
        return self.chars < MIN_TEXT_CHARS

    @property
    def is_mixed(self) -> bool:
        return not self.is_scan and self.image_share >= MIN_IMAGE_SHARE


@dataclass
class Extraction:
    """Output of ``Extractor.extract``. Holds document text in memory; nothing here is on disk."""

    document: object  # docling_core DoclingDocument
    pages: int
    ocr_pages: int    # scans + mixed pages that went through OCR
    mixed_pages: int  # of which: pages with digital text plus large images
    # Per-page text of the PDF text layer Docling read (OCR output included), kept in memory
    # only, for the page coverage check.
    page_texts: list[str] = field(default_factory=list)
    # Where each of those lines is drawn (``line_boxes``), for the reading-order check (suveryn-tracker#349).
    page_boxes: list[list[tuple[float, float, float, float] | None]] = field(default_factory=list)
    timings: dict[str, float] = field(default_factory=dict)
    # Pages with text that Docling still couldn't lay out (after the CPU retry, see ``Extractor``): their
    # text is recovered from the text layer, without structure, and the document needs review.
    layout_failed_pages: list[int] = field(default_factory=list)
    # Any other kind of file (``formats``): its passages, already placed (section, cell range, path, or a slide
    # numbered as a page), and the text outside its body; ``document`` is None, and ``pages`` a deck's slides.
    passages: list | None = None
    furniture: list[str] = field(default_factory=list)
    # What of it couldn't be read right: codes of the registry's document area (``word``).
    warnings: list[str] = field(default_factory=list)


def page_count(pdf: Path) -> int:
    """The PDF's pages. A file PDFium can't open is ``Unreadable``: protected with a password, or damaged."""
    try:
        doc = pdfium.PdfDocument(str(pdf))
    except pdfium.PdfiumError as e:
        if "password" in str(e).lower():
            raise Unreadable("the PDF is protected with a password", "document.password_protected") from None
        raise Unreadable("the file is damaged or not a valid PDF", "document.damaged") from None
    try:
        return len(doc)
    finally:
        doc.close()


def text_layer(pdf: Path) -> list[str]:
    """The PDF's own text per page (empty strings for pure scans)."""
    doc = pdfium.PdfDocument(str(pdf))
    try:
        return [doc[i].get_textpage().get_text_range() for i in range(len(doc))]
    finally:
        doc.close()


def line_boxes(pdf: Path) -> list[list[tuple[float, float, float, float] | None]]:
    """Where each line of the PDF's own text is drawn: per page, one box (left, bottom, right, top, in points) per
    line of its ``text_layer`` text as ``splitlines`` cuts it, None for a line without a placed character, and no
    boxes for a page whose characters and text don't line up (the reading-order check then leaves it alone)."""
    doc = pdfium.PdfDocument(str(pdf))
    out: list[list[tuple[float, float, float, float] | None]] = []
    try:
        for i in range(len(doc)):
            page = doc[i].get_textpage()
            text = page.get_text_range()
            if len(text) != page.count_chars():
                out.append([])
                continue
            boxes, at = [], 0
            for line in text.splitlines(keepends=True):
                body = (line.splitlines() or [""])[0]
                placed = [page.get_charbox(at + k) for k, ch in enumerate(body) if not ch.isspace()]
                boxes.append((min(b[0] for b in placed), min(b[1] for b in placed), max(b[2] for b in placed),
                              max(b[3] for b in placed)) if placed else None)
                at += len(line)
            out.append(boxes)
    finally:
        doc.close()
    return out


def without_form(pdf: Path, dst: Path) -> Path:
    """``pdf`` itself if it has no form (AcroForm); otherwise a copy at ``dst`` with the form flattened.

    Flattening draws each field's visible appearance (a filled-in name, a signature's visible
    stamp) into the page content, so what the page shows is kept and can be OCR'd; the form,
    including any digital signature, is gone from the copy. ``dst`` must be in a private work
    directory: it is a full copy of the document.
    """
    import pikepdf

    with pikepdf.open(pdf) as doc:
        if "/AcroForm" not in doc.Root:
            return pdf
        doc.flatten_annotations(mode="all")
        if "/AcroForm" in doc.Root:  # qpdf removes it when flattening, but not always
            del doc.Root.AcroForm
        doc.save(dst)
    return dst


def page_profiles(pdf: Path) -> list[PageProfile]:
    """Text length and image coverage per page (images inside form XObjects included)."""
    doc = pdfium.PdfDocument(str(pdf))
    try:
        out = []
        for i in range(len(doc)):
            page = doc[i]
            width, height = page.get_size()
            area = 0.0
            for obj in page.get_objects(filter=(pdfium_c.FPDF_PAGEOBJ_IMAGE,), max_depth=4):
                left, bottom, right, top = obj.get_bounds()
                # clip to the page; overlapping images may double-count, hence the cap below
                w = max(0.0, min(right, width) - max(left, 0.0))
                h = max(0.0, min(top, height) - max(bottom, 0.0))
                area += w * h
            share = min(1.0, area / (width * height)) if width and height else 0.0
            out.append(PageProfile(chars=len(page.get_textpage().get_text_range().strip()), image_share=share))
        return out
    finally:
        doc.close()


def plan_ocr(profiles: list[PageProfile]) -> list[int]:
    """1-based numbers of the pages to OCR (scans and mixed pages), as OCRmyPDF expects."""
    return [i + 1 for i, p in enumerate(profiles) if p.is_scan or p.is_mixed]


def _gpu_out_of_memory(errors) -> bool:
    return any(gpu.out_of_memory(getattr(e, "error_message", "")) for e in errors)


def unread_pages(document, page_texts: list[str]) -> list[int]:
    """1-based pages that have a text layer but no text in the Docling document."""
    read = {prov.page_no for item, _ in document.iterate_items(included_content_layers=None)
            for prov in (getattr(item, "prov", None) or []) if getattr(item, "text", None)}
    return [n for n, text in enumerate(page_texts, 1) if len(text.strip()) >= MIN_TEXT_CHARS and n not in read]


def convert_with_fallback(source: Path, primary, cpu_converter, on_gpu: bool):
    """(document, device used, errors left) for ``source``.

    Docling doesn't raise when a page fails: it returns a partial result with those pages empty.
    When the GPU is full (on a 24 GB card the chat model and the gateway leave too little when a
    larger model is loaded), every page can fail with "CUDA out of memory", and only the text-layer
    recovery saved the text, without structure (seen on the pod, 2026-10-11). So the result's status
    is checked, and a GPU out-of-memory failure is retried on the CPU: slower, but complete.
    """
    from docling.datamodel.base_models import ConversionStatus

    res = primary.convert(source, raises_on_error=False)
    if res.status == ConversionStatus.SUCCESS:
        return res.document, "cuda" if on_gpu else "cpu", []
    if on_gpu and _gpu_out_of_memory(res.errors):
        with contextlib.suppress(Exception):  # only frees GPU memory; the CPU retry doesn't depend on it
            import torch

            torch.cuda.empty_cache()
        log.warning("layout on the GPU ran out of memory (%d errors); reading this document on the CPU", len(res.errors))
        retry = cpu_converter().convert(source, raises_on_error=False)
        return retry.document, "cpu", list(retry.errors)
    return res.document, "cuda" if on_gpu else "cpu", list(res.errors)


class Extractor:
    """Loads Docling's layout and table models once (on the GPU by default) and extracts PDFs.

    Not safe to use from several threads at once: ``extract`` redirects the process-wide
    TMPDIR while it runs (see ``workspace.private_workdir``). Ingest one document at a time
    per process; this also matches the benchmark advice to queue heavy work.
    """

    def __init__(self, settings: ReaderSettings):
        from docling.datamodel.accelerator_options import (
            AcceleratorDevice,
            AcceleratorOptions,
        )
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import PdfPipelineOptions
        from docling.document_converter import DocumentConverter, PdfFormatOption

        self.settings = settings

        def converter(device):
            opts = PdfPipelineOptions(do_ocr=False, do_table_structure=True,
                                      layout_batch_size=settings.layout_batch_size, table_batch_size=settings.table_batch_size,
                                      accelerator_options=AcceleratorOptions(device=device, num_threads=settings.ocr_jobs))
            conv = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=opts)})
            conv.initialize_pipeline(InputFormat.PDF)
            return conv

        self._on_gpu = settings.device == "cuda"
        self._converter = converter(AcceleratorDevice.CUDA if self._on_gpu else AcceleratorDevice.CPU)
        self._cpu = None  # made on the first GPU out-of-memory failure, then kept

        def cpu_converter():
            if self._cpu is None:
                self._cpu = converter(AcceleratorDevice.CPU)
            return self._cpu
        self._cpu_converter = cpu_converter

    def extract(self, pdf: Path, owner: str | None = None, watch: Watch | None = None) -> Extraction:
        """Extract one file: a PDF here, a photo or scan made into a PDF first (``images``), an old Office file
        opened by LibreOffice first (Word: ``word``; old PowerPoint: ``old_office``), any other kind sūveryn reads (by its
        extension) in ``formats``. The original file is only read; every intermediate
        file lives in a private work directory that is deleted before this returns, also on errors. ``owner``
        is for ``IsolatedExtractor``'s interface; in-process there is no reader to replace. ``watch`` hears how
        far it has got (``reading``) and is asked between steps whether to stop."""
        from . import formats

        watch = watch or Watch()
        kind = formats.kind_of(pdf.name)
        if kind in formats.IMAGE_KINDS:
            from . import images

            watch.report(Progress("read"))
            t0 = time.perf_counter()
            with private_workdir(self.settings.work_dir) as work:
                converted = images.to_pdf(pdf, kind, work / "image.pdf", self.settings.max_pages)
                seconds = time.perf_counter() - t0
                extraction = self._extract_pdf(converted, watch, work)
            extraction.timings["image"] = seconds
            return extraction
        if kind in formats.WORD_KINDS or kind == "ppt":
            from . import old_office, word

            watch.report(Progress("read"))
            t0 = time.perf_counter()
            with private_workdir(self.settings.work_dir) as work:
                limit = self.settings.chunk_max_tokens * 3
                reading = (word.read(pdf, kind, work, limit) if kind in formats.WORD_KINDS
                           else formats.read(old_office.convert(pdf, work), "pptx", limit))
            return Extraction(document=None, pages=reading.pages, ocr_pages=0, mixed_pages=0, passages=reading.passages,
                              furniture=reading.furniture, warnings=reading.warnings,
                              timings={"read": time.perf_counter() - t0})
        if kind not in (None, "pdf"):
            watch.report(Progress("read"))
            t0 = time.perf_counter()
            reading = formats.read(pdf, kind, self.settings.chunk_max_tokens * 3)
            return Extraction(document=None, pages=reading.pages, ocr_pages=0, mixed_pages=0, passages=reading.passages,
                              furniture=reading.furniture, timings={"read": time.perf_counter() - t0})
        return self._extract_pdf(pdf, watch)

    def _extract_pdf(self, pdf: Path, watch: Watch, work: Path | None = None) -> Extraction:
        """Extract one PDF: OCR where a page needs it, then the layout model (the module docstring). Its work files
        go in ``work`` when the caller already has a private work directory (one per process at a time), else in
        one of its own."""
        import ocrmypdf

        from . import ocr_progress

        pages = page_count(pdf)
        if pages > self.settings.max_pages:  # before OCR: one huge PDF would hold up everyone's documents
            raise Unreadable(f"the document has {pages} pages; at most {self.settings.max_pages} can be read",
                             "document.pages_too_many", pages=pages, max=self.settings.max_pages)
        t0 = time.perf_counter()
        profiles = page_profiles(pdf)
        to_ocr = plan_ocr(profiles)
        timings = {"classify": time.perf_counter() - t0}
        with contextlib.nullcontext(work) if work else private_workdir(self.settings.work_dir) as work:
            source = pdf
            if to_ocr:
                watch.check()
                watch.report(Progress("ocr", 0, pages))
                t = time.perf_counter()
                source = work / "searchable.pdf"
                # redo_ocr + pages: OCR the image content of exactly the selected pages, keep their
                # visible digital text, and pass all other pages through untouched (see the module
                # docstring). output_type="pdf" and optimize=0 skip slow PDF/A conversion and
                # image recompression, which the pipeline doesn't need.
                # Signed PDFs and PDFs with form fields: OCRmyPDF refuses both (a text layer breaks
                # the signature; redo_ocr can't handle forms). Signed deeds are common, so OCR runs
                # on a private copy with the form flattened (``without_form``), and
                # invalidate_digital_signatures lets OCRmyPDF go ahead. Only the private copies are
                # affected, which are read for their text and deleted; the uploaded original is
                # never changed, and sūveryn doesn't check signatures.
                # Page by page: ``ocr_progress`` passes OCRmyPDF's page count on to the watch.
                with ocr_progress.reporting(lambda done, total: watch.report(Progress("ocr", done, total))):
                    try:
                        ocrmypdf.ocr(without_form(pdf, work / "flattened.pdf"), source, language=self.settings.ocr_languages.split("+"),
                                     jobs=self.settings.ocr_jobs, pages=",".join(map(str, to_ocr)), redo_ocr=True, output_type="pdf",
                                     optimize=0, progress_bar=True, plugins=["suveryn_documents.ocr_progress"], tesseract_timeout=limits.reader.ocr_page_seconds,
                                     invalidate_digital_signatures=True)
                    except ocrmypdf.exceptions.EncryptedPdfError:
                        raise Unreadable("the PDF is protected with a password", "document.password_protected") from None
                timings["ocr"] = time.perf_counter() - t
            watch.check()
            watch.report(Progress("layout", None, pages))
            t = time.perf_counter()
            document, device, errors = convert_with_fallback(source, self._converter, self._cpu_converter, self._on_gpu)
            timings["layout"] = time.perf_counter() - t
            timings["layout_on_cpu"] = float(self._on_gpu and device == "cpu")
            page_texts, page_boxes = text_layer(source), line_boxes(source)
        failed = unread_pages(document, page_texts) if errors else []
        if errors:
            log.warning("layout failed on %d pages (%d errors)", len(failed), len(errors))
        return Extraction(document=document, pages=len(profiles), ocr_pages=len(to_ocr),
                          mixed_pages=sum(p.is_mixed for p in profiles), page_texts=page_texts, page_boxes=page_boxes, timings=timings,
                          layout_failed_pages=failed)
