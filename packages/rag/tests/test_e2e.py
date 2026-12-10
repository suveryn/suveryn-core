"""End-to-end regression test with planted traps (see trap_deed.py). Runs on every pull request on CI's CPU
(e2e.yml, the reader job), and on the GPU machine when a model changes: needs suveryn-rag installed
(uv sync --all-packages), a database (SUVERYN_TEST_DATABASE_URL) and Docling/bge-m3 fetched
(suveryn-fetch-models; SUVERYN_RAG_DEVICE=cpu without a GPU). The scanned variants also need poppler (pdf2image): a plain scan, a scan whose
pages carry a short digital label ("thin" text layer) that must not stop OCR, and a digitally
signed scan (OCRmyPDF refuses those unless told the signature may break in its own copy), and the scan as one
multi-page TIFF, as a copier sends it (read as a scanned PDF is: suveryn-tracker#285).

Quality bar:
- every page of a scan is OCR'd, also under a thin digital text layer; in the born-digital
  deed exactly the page with the pasted-in scan, and its text is read;
- no text lost: the closing heading and the footer-area content line are stored;
- real furniture dropped: the running header and page numbers are not in any chunk;
- the cadastral reference comes through intact;
- every question finds the right passage in the top 5 with the correct page, and the
  buried tenant arrears in the top 3;
- no leftover files in the work directory;
- the uploaded file is kept as it was (board G11);
- the document reaches status "ok", and forgetting it removes everything, its file too.
"""

import os
import re
import shutil

import pytest

pytest.importorskip("suveryn_rag")
pytest.importorskip("docling")
pytest.importorskip("reportlab")
URL = os.environ.get("SUVERYN_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="SUVERYN_TEST_DATABASE_URL not set")

import trap_deed
from suveryn_rag.config import RagSettings
from suveryn_rag.extract import text_layer
from suveryn_rag.integrity import norm


@pytest.fixture(scope="module")
def rag(tmp_path_factory):
    from dataclasses import replace

    from suveryn_rag.pipeline import Rag

    settings = replace(RagSettings.from_env(), database_url=URL, work_dir=tmp_path_factory.mktemp("work"))
    r = Rag(settings)
    yield r
    r.close()


def variants(tmp_path):
    born = trap_deed.build(tmp_path / "trap.pdf")
    out = [("born-digital", born)]
    if shutil.which("pdftoppm"):
        out.append(("scanned", trap_deed.scanned(born, tmp_path / "trap_scan.pdf")))
        out.append(("scanned-thin-text", trap_deed.scanned_with_label(born, tmp_path / "trap_thin.pdf")))
        out.append(("scanned-signed", trap_deed.signed(out[1][1], tmp_path / "trap_signed.pdf")))
        out.append(("scanned-tiff", trap_deed.as_tiff(born, tmp_path / "trap_scan.tif")))
    return out


@pytest.mark.parametrize("kind", ["born-digital", "scanned", "scanned-thin-text", "scanned-signed", "scanned-tiff"])
def test_trap_deed(rag, tmp_path, kind):
    found = dict(variants(tmp_path))
    if kind not in found:
        pytest.skip("pdftoppm not available for the scanned variants")
    pdf = found[kind]
    true_pages = text_layer(found["born-digital"])  # page truth from the generated text
    original = pdf.read_bytes()
    r = rag.ingest(pdf)
    assert pdf.read_bytes() == original, "the uploaded file was changed"  # e.g. a signature broken in place
    try:
        # Every page of a scan must be OCR'd, also when a thin digital label sits on top of it;
        # in the born-digital deed only the page with the pasted-in scan.
        assert r.ocr_pages == (1 if kind == "born-digital" else r.pages), f"{kind}: {r.ocr_pages}/{r.pages} pages OCR'd"
        rows = rag.store._conn.execute(
            "SELECT text, page_start, page_end, headings, origin FROM chunks WHERE document_id = %s", (r.document_id,)
        ).fetchall()
        stored = norm(" ".join(t + " " + " ".join(h) for t, _, _, h, _ in rows))

        assert norm(trap_deed.CLOSING_HEADING) in stored, "closing heading lost"
        assert norm("recht van opstal ten gunste van Stroomnet Oost") in stored, "footer-area content lost"
        assert norm("Kenmerk TST/2026/0042") not in stored, "running header not dropped"
        assert not any(re.fullmatch(r"\s*pagina \d+\s*", norm(t)) for t, *_ in rows), "page number stored as a chunk"
        assert re.search(r"sectie k, nummer 4182", stored), "cadastral reference garbled"
        assert "minerale olie" in stored, "text of the pasted-in scan not read"
        assert norm(trap_deed.PASTED_SCAN_HEADING) in stored, "digital text on the mixed page lost"
        assert all(ps is not None for _, ps, *_ in rows), "chunk without page number"
        assert r.status == "ok", f"document flagged: {r.warnings}"
        kept = rag.store._conn.execute("SELECT content_type, data FROM originals WHERE document_id = %s", (r.document_id,)).fetchone()
        kept_type = "image/tiff" if kind == "scanned-tiff" else "application/pdf"
        assert kept is not None and kept[0] == kept_type and bytes(kept[1]) == original, "the uploaded file isn't kept as it was"
        assert not any(rag.settings.work_dir.rglob("*")), "files left in the work directory"

        for item in trap_deed.QUESTIONS:
            expect = norm(item["expect"])
            anchor = norm(item.get("page_anchor", item["expect"]))
            pages = [p for p, text in enumerate(true_pages, 1) if anchor in norm(text)]
            # what an answer is grounded on (``Rag.passages``, as the document service gives it)
            hits, _ = rag.passages(item["q"], [r.document_id], 5)
            found = [h for h in hits if expect in norm(h.citation.text)]
            assert found, f"{kind}: no passage with {item['expect']!r} for {item['q']!r}"
            src = found[0].citation.source
            assert src.page in pages, f"{kind}: {item['q']!r} cited page {src.page}, text is on {pages}"
    finally:
        assert rag.store.delete_document(r.document_id)
        assert rag.store.document_status(r.document_id) is None
        assert rag.store._conn.execute("SELECT 1 FROM originals WHERE document_id = %s", (r.document_id,)).fetchone() is None


def test_a_paragraph_the_layout_glues_together_is_read_in_the_pdfs_order(rag, tmp_path):
    """suveryn-tracker#349: in a fictional agreement the layout model put the buyers' second line inside the sellers'
    paragraph, and Qwen4 read the buyers as sellers. The line is moved back to the buyers' paragraph, where the PDF
    has it, with a note; everything else stays as the layout read it."""
    import agreement_variants

    agreement = next(v for v in agreement_variants.variants() if v.name.startswith("fr-start-words-whole"))
    sellers, buyers = (" et ".join(agreement.expect[side]) for side in ("sellers", "buyers"))
    r = rag.ingest(agreement.build(tmp_path))
    try:
        rows = rag.store._conn.execute("SELECT text, page_start, page_end, origin FROM chunks WHERE document_id = %s "
                                       "ORDER BY chunk_index", (r.document_id,)).fetchall()
        hers = [t for t, *_ in rows if norm(sellers.split(" et ")[0]) in norm(t)]
        assert hers and norm("ci-après ensemble le vendeur") in norm(hers[0])
        theirs = [t for t, *_ in rows if norm(buyers.split(" et ")[0]) in norm(t)]
        assert theirs and re.search(norm(buyers.split(" et ")[0]) + r".*1965, domiciliés ensemble.*l'acquéreur", norm(theirs[0]))
        assert not re.search(r"le vendeur\. 1965", norm(" ".join(t for t, *_ in rows))), "a buyer's line inside the sellers'"
        assert [w["params"]["page"] for w in r.warnings if w["code"] == "document.reading_order_recovered"] == [1]
        assert {o for *_, o in rows} == {"chunker"} and r.status == "ok"  # the layout's own passages, nothing recovered
    finally:
        rag.store.delete_document(r.document_id)
