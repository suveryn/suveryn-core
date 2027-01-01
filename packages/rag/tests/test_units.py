"""Fast tests without GPU or database. Skipped where suveryn-rag isn't installed (uv sync --all-packages)."""

import os
import stat
import tempfile
from pathlib import Path
from types import SimpleNamespace as NS

import numpy as np
import pytest

pytest.importorskip("suveryn_rag")
from suveryn_rag.chunking import Chunk, chunk_pages, in_reading_order, location_label
from suveryn_documents.workspace import private_workdir


def fake_chunk(*page_lists):
    return NS(meta=NS(doc_items=[NS(prov=[NS(page_no=p) for p in pages]) for pages in page_lists]))


def test_chunk_pages_spans_all_items():
    assert chunk_pages(fake_chunk([3], [3, 4], [5])) == (3, 5)


def test_chunk_pages_without_provenance():
    assert chunk_pages(NS(meta=NS(doc_items=[NS(prov=None)]))) == (None, None)


def test_location_label():
    assert location_label(3, 3, []) == "p. 3"
    assert location_label(3, 4, ["Article 2 — Price"]) == "p. 3-4 · Article 2 — Price"
    assert location_label(None, None, []) is None
    # a Word or Markdown file has sections, no pages; a spreadsheet has cells
    assert location_label(None, None, ["Article 2", "Price"]) == "Article 2 › Price"
    assert location_label(None, None, [], "Prices!A2:D31") == "Prices!A2:D31"


def test_private_workdir_is_private_redirects_temp_and_is_removed(tmp_path):
    base = tmp_path / "work"
    before_env = os.environ.get("TMPDIR")
    with private_workdir(base) as d:
        assert stat.S_IMODE(d.stat().st_mode) == 0o700
        assert os.environ["TMPDIR"] == str(d) and tempfile.gettempdir() == str(d)
        with tempfile.NamedTemporaryFile(delete=False) as f:  # e.g. what OCRmyPDF does
            f.write(b"searchable copy")
        assert f.name.startswith(str(d))
    assert not d.exists()
    assert os.environ.get("TMPDIR") == before_env
    assert stat.S_IMODE(base.stat().st_mode) == 0o700


def test_private_workdir_removed_on_error(tmp_path):
    with pytest.raises(RuntimeError), private_workdir(tmp_path / "w") as d:
        (d / "partial.pdf").write_bytes(b"x")
        raise RuntimeError("OCR failed")
    assert not d.exists()


def test_plan_ocr_scans_thin_and_mixed_pages():
    pytest.importorskip("pypdfium2")
    from suveryn_documents.extract import PageProfile, plan_ocr

    profiles = [PageProfile(chars=2400, image_share=0.02),  # born-digital with a logo: keep
                PageProfile(chars=0, image_share=1.0),       # plain scan: OCR
                PageProfile(chars=15, image_share=1.0),      # scan with a copier label: OCR
                PageProfile(chars=1800, image_share=0.18),   # digital text + pasted-in scan: OCR images
                PageProfile(chars=1900, image_share=0.0)]    # pure text: keep
    assert plan_ocr(profiles) == [2, 3, 4]
    assert [p.is_mixed for p in profiles] == [False, False, False, True, False]


def test_job_status_maps_document_status():
    from suveryn_rag.service import job_status

    assert job_status("ok") == "ready"
    assert job_status("needs_review") == "needs_review"


def test_offline_by_default_and_only_fetch_may_download(monkeypatch):
    from suveryn_documents import offline

    for name in offline.OFFLINE:
        monkeypatch.setenv(name, "0")  # also makes monkeypatch restore them afterwards
    monkeypatch.delenv("SUVERYN_ALLOW_DOWNLOADS", raising=False)
    offline.enforce()
    assert all(os.environ[k] == v for k, v in offline.OFFLINE.items())  # overrides a contrary setting
    monkeypatch.setenv("SUVERYN_ALLOW_DOWNLOADS", "on")
    monkeypatch.setenv("USE_HUB_KERNELS", "YES")  # so only the downloads branch can switch them off
    offline.enforce()
    assert "HF_HUB_OFFLINE" not in os.environ and os.environ["HF_HUB_DISABLE_TELEMETRY"] == "1"
    assert os.environ["USE_HUB_KERNELS"] == "NO"  # even while models are fetched, no kernel code is (suveryn-tracker#410)


# ---------------------------------------------------------------- the layout model running out of GPU memory
# Seen on the pod, 2026-10-11: with a larger chat model loaded the GPU was full, Docling returned a
# "partial success" with 11 pages failed on "CUDA out of memory", and only the text-layer recovery kept
# the text (without structure, page headers included). The status is now checked, and retried on the CPU.

class _Item:
    def __init__(self, page, text="tekst"):
        self.text, self.prov = text, [type("P", (), {"page_no": page})()]


class _Doc:
    def __init__(self, pages):
        self.items = [_Item(p) for p in pages]

    def iterate_items(self, included_content_layers=None):
        return [(i, 0) for i in self.items]


class _Result:
    def __init__(self, status, pages, errors=()):
        self.status, self.document = status, _Doc(pages)
        self.errors = [type("E", (), {"error_message": e})() for e in errors]


class _Converter:
    def __init__(self, result):
        self.result, self.calls = result, 0

    def convert(self, source, raises_on_error=True):
        assert raises_on_error is False  # a failed page must not raise: it's checked instead
        self.calls += 1
        return self.result


def test_a_gpu_out_of_memory_layout_is_read_again_on_the_cpu():
    pytest.importorskip("docling")
    from docling.datamodel.base_models import ConversionStatus
    from suveryn_documents.extract import convert_with_fallback

    oom = ["CUDA out of memory. Tried to allocate 100.00 MiB."] * 11
    gpu = _Converter(_Result(ConversionStatus.PARTIAL_SUCCESS, [4], oom))
    cpu = _Converter(_Result(ConversionStatus.SUCCESS, range(1, 13)))
    doc, device, errors = convert_with_fallback("x.pdf", gpu, lambda: cpu, on_gpu=True)
    assert (device, errors, cpu.calls) == ("cpu", [], 1)
    assert {i.prov[0].page_no for i in doc.items} == set(range(1, 13))

    ok = _Converter(_Result(ConversionStatus.SUCCESS, [1, 2]))
    never = _Converter(None)
    assert convert_with_fallback("x.pdf", ok, lambda: never, on_gpu=True)[1:] == ("cuda", []) and never.calls == 0

    other = _Converter(_Result(ConversionStatus.PARTIAL_SUCCESS, [1], ["unsupported image"]))
    _, device, errors = convert_with_fallback("x.pdf", other, lambda: never, on_gpu=True)
    assert device == "cuda" and len(errors) == 1 and never.calls == 0  # only out-of-memory is retried


def test_pages_with_text_the_layout_model_missed_are_found():
    from suveryn_documents.extract import unread_pages

    texts = ["Een pagina met genoeg tekst om als tekstpagina te gelden, zeker." * 2] * 4 + ["5"]
    assert unread_pages(_Doc([2]), texts) == [1, 3, 4]  # page 5 has (almost) no text layer: nothing to miss


def test_layout_failures_put_the_document_in_review():
    from suveryn_rag.integrity import IntegrityWarning

    assert IntegrityWarning(3, "document.layout_failed", "x").needs_review
    assert not IntegrityWarning(3, "document.instruction_like_text", "x").needs_review


def test_an_identical_upload_reads_again_only_a_poorly_read_copy():
    from suveryn_rag.pipeline import should_read_again

    assert not should_read_again("ok", 0.0)  # read well: the stored copy is returned
    assert not should_read_again("ok", 0.4)  # some recovered text is normal
    assert should_read_again("ok", 0.92)  # reported: 92% recovered from the text layer, read while the GPU was full
    assert should_read_again("needs_review", 0.0)


def test_characters_read_with_the_wrong_encoding_are_put_right():
    from suveryn_rag.integrity import misdecoding, repair_characters
    # reported 2026-10-11 (made-up sentence): Mac Roman read as Windows-1252, next to correct text in another font
    reported = "de ÒopdrachtenreglementeringÓ van 2019 Ð ŽŽn map, ÔwelzijnÕ, dÕHondt, Ÿber; café en “correct”"
    assert misdecoding(reported) == "mac_roman"
    assert repair_characters(reported, "mac_roman") == \
        "de “opdrachtenreglementering” van 2019 – één map, ‘welzijn’, d’Hondt, über; café en “correct”"
    # UTF-8 read as Windows-1252
    assert misdecoding("Ã©Ã©n caf\u00c3\u00a9 \u00c3\u00a8re") == "utf-8"
    assert repair_characters("Ã©Ã©n caf\u00c3\u00a9 \u00c3\u00a8re", "utf-8") == "één café ère"
    # correct text, a single odd character, or another script: nothing to repair
    assert misdecoding("Dara Ó Briain, Óscar, één café, CÔTE, cœur, Straße") is None
    assert misdecoding("ŽŽ α β γ δ ε ζ η θ") is None
    assert repair_characters("Werkher\ufffe\nvatting", None) == "Werkher-\nvatting"  # PDFium's line-break hyphen


def test_chunks_are_numbered_in_reading_order():
    """VM regression 9c97d76, finding 10: text recovered on page 1 was stored last, with the highest index."""
    made = [Chunk(0, "p2", "p2", 2, 2, []), Chunk(1, "p3", "p3", 3, 3, []), Chunk(2, "sheet", "sheet", None, None, []),
            Chunk(3, "p1 recovered", "p1 recovered", 1, 1, [], "text_layer_recovered"),
            Chunk(4, "p2 recovered", "p2 recovered", 2, 2, [], "text_recovered")]
    ordered = in_reading_order(made)
    assert [(c.index, c.text) for c in ordered] == [(0, "p1 recovered"), (1, "p2"), (2, "p2 recovered"), (3, "p3"), (4, "sheet")]



def test_a_passage_comes_with_the_sentences_around_it_on_its_page():
    """Board G11: up to two sentences of the chunks before and after, on the same page; none for a spreadsheet, or
    when the neighbours are on another page."""
    from suveryn_rag.pipeline import passage_context
    hit = NS(text="De prijs bedraagt EUR 300.000.", page_start=3, page_end=3, place=None)
    before = ("Artikel 1. Het goed. Een woning te Gent. Artikel 2. Prijs.", 3, 3, None)
    after = ("Betaalbaar bij de akte. Het voorschot is tien procent. Artikel 3.", 3, 3, None)
    ctx = passage_context(hit, before, after)
    assert ctx.text[ctx.start:ctx.end] == hit.text
    assert ctx.text == "Artikel 2. Prijs. De prijs bedraagt EUR 300.000. Betaalbaar bij de akte. Het voorschot is tien procent."  # two sentences each side
    assert passage_context(hit, ("Op een andere pagina.", 2, 2, None), ("Ook elders.", 4, 4, None)) is None
    assert passage_context(NS(text="A2:D3", page_start=None, page_end=None, place="Blad1!A2:D3"), before, after) is None
    only_after = passage_context(hit, None, after)
    assert only_after.start == 0 and only_after.text.startswith(hit.text)
    long = passage_context(hit, ("x" * 2000, 3, 3, None), None)
    assert long.start <= 401  # at most CONTEXT_CHARS before it


# ---------------------------------------------------------------- the embedding model running out of GPU memory
# suveryn-tracker#133, 17 November: on a card held to 24 GB the layout model fell back to the CPU over and over,
# and then a document failed to read. Turning its passages into vectors on the GPU had no fallback; it now has.

class _FakeModel:
    def __init__(self, device, fails=None):
        self.device, self.fails, self.calls = device, fails, 0

    def half(self):
        return self

    def get_sentence_embedding_dimension(self):
        return 2

    def encode(self, texts, **kwargs):
        self.calls += 1
        if self.fails:
            raise self.fails
        return np.array([[1.0, 0.0]] * len(texts), dtype=np.float32)


def _embedder(monkeypatch, gpu_fails):
    import sys
    import types

    from suveryn_rag.embed import Embedder

    made = []

    def sentence_transformer(model, device):
        made.append(_FakeModel(device, gpu_fails if device == "cuda" else None))
        return made[-1]
    monkeypatch.setitem(sys.modules, "sentence_transformers", types.SimpleNamespace(SentenceTransformer=sentence_transformer))
    return Embedder("bge-m3", "cuda"), made


@pytest.mark.parametrize("full", ["CUDA out of memory. Tried to allocate 100.00 MiB.",
                                  "CUDA error: out of memory",
                                  "CUDA error: CUBLAS_STATUS_ALLOC_FAILED when calling `cublasCreate(handle)`"])
def test_a_full_gpu_embeds_on_the_cpu(monkeypatch, full):
    embedder, made = _embedder(monkeypatch, RuntimeError(full))
    vectors = embedder.embed(["first passage", "second passage"])
    assert vectors.shape == (2, 2) and vectors.dtype == np.float32
    assert [m.device for m in made] == ["cuda", "cpu"] and embedder.fell_back()
    embedder.embed(["third passage"])
    assert len(made) == 2 and made[1].calls == 2  # the CPU's copy is loaded once, then kept


def test_another_gpu_failure_is_not_hidden(monkeypatch):
    embedder, made = _embedder(monkeypatch, ValueError("the input is not text"))
    with pytest.raises(ValueError):
        embedder.embed(["passage"])
    assert [m.device for m in made] == ["cuda"]


def test_the_layout_fallback_knows_a_full_gpu_by_each_of_its_messages():
    from suveryn_documents import gpu

    for full in ("CUDA out of memory.", "CUDA error: out of memory", "CUBLAS_STATUS_ALLOC_FAILED", "CUDNN_STATUS_ALLOC_FAILED"):
        assert gpu.out_of_memory(full)
    assert not gpu.out_of_memory("unsupported image") and not gpu.out_of_memory(None)


def test_on_the_cpu_a_full_memory_is_not_hidden(monkeypatch):
    import sys
    import types

    from suveryn_rag.embed import Embedder

    model = _FakeModel("cpu", RuntimeError("out of memory"))
    monkeypatch.setitem(sys.modules, "sentence_transformers", types.SimpleNamespace(SentenceTransformer=lambda m, device: model))
    with pytest.raises(RuntimeError):
        Embedder("bge-m3", "cpu").embed(["passage"])


def test_a_long_document_is_embedded_in_slices_and_a_question_waits_for_one_slice(monkeypatch):
    embedder, made = _embedder(monkeypatch, None)
    vectors = embedder.embed([f"passage {i}" for i in range(150)])
    assert vectors.shape == (150, 2) and made[0].calls == 3 and not embedder.fell_back()  # 64, 64, 22


def test_the_layout_is_read_again_on_the_cpu_when_cublas_cant_get_memory():
    pytest.importorskip("docling")
    from docling.datamodel.base_models import ConversionStatus
    from suveryn_documents.extract import convert_with_fallback

    gpu = _Converter(_Result(ConversionStatus.PARTIAL_SUCCESS, [], ["CUDA error: CUBLAS_STATUS_ALLOC_FAILED when calling `cublasCreate(handle)`"]))
    cpu = _Converter(_Result(ConversionStatus.SUCCESS, [1, 2]))
    assert convert_with_fallback("x.pdf", gpu, lambda: cpu, on_gpu=True)[1:] == ("cpu", []) and cpu.calls == 1


def test_a_documents_reading_line_says_when_its_passages_were_embedded_on_the_cpu(monkeypatch):
    import time

    from suveryn_rag.pipeline import Rag

    embedder, _ = _embedder(monkeypatch, RuntimeError("CUDA out of memory."))
    rag = Rag.__new__(Rag)
    rag.embedder = embedder
    timings: dict[str, float] = {}
    vectors = rag._embed_passages([NS(embed_text="first"), NS(embed_text="second")], timings, time.perf_counter())
    assert vectors.shape == (2, 2) and timings["embed_on_cpu"] == 1.0 and timings["embed"] >= 0


def test_the_download_switch_is_on_or_off_like_every_switch(monkeypatch):
    from suveryn_documents import offline

    for word, allowed in (("on", True), (" On ", True), ("off", False), ("", False)):
        monkeypatch.setenv("SUVERYN_ALLOW_DOWNLOADS", word)
        assert offline.downloads_allowed() is allowed, word
    for word in ("1", "true", "yes"):
        monkeypatch.setenv("SUVERYN_ALLOW_DOWNLOADS", word)
        with pytest.raises(ValueError, match="SUVERYN_ALLOW_DOWNLOADS"):
            offline.downloads_allowed()


FIXTURES = Path(__file__).parents[2] / "documents" / "tests" / "fixtures"


def test_a_decks_slides_are_stored_as_its_chunks_pages():
    from suveryn_documents.extract import Extraction
    from suveryn_documents import formats
    from suveryn_rag.pipeline import Rag
    from suveryn_rag.store import Original

    class Store:
        def add_document(self, name, digest, pages, ocr_pages, chunks, vectors, warnings, owner, case_id, **kw):
            self.stored = (pages, [(c.page_start, c.page_end, c.headings) for c in chunks])
            return "doc"

        def document_status(self, doc_id):
            return "ok", []

    rag = Rag.__new__(Rag)
    rag.store = Store()
    rag._embed_passages = lambda chunks, timings, t: [[0.0]] * len(chunks)
    reading = formats.read(FIXTURES / "deck.pptx", "pptx", 1500)
    ex = Extraction(document=None, pages=reading.pages, ocr_pages=0, mixed_pages=0, passages=reading.passages, furniture=[])
    result = rag._store_passages(ex, None, "deck.pptx", "digest", "user-a", None, Original("x", b""))
    assert result.pages == 3
    assert rag.store.stored == (3, [(1, 1, ["Deed intake"]), (2, 2, ["Parties"]), (2, 2, ["Parties"])])


def test_what_a_reading_noticed_is_stored_with_the_document():
    from types import SimpleNamespace

    from suveryn_documents import word
    from suveryn_documents.extract import Extraction
    from suveryn_documents.formats import Passage
    from suveryn_rag import pipeline

    extraction = Extraction(document=None, pages=0, ocr_pages=0, mixed_pages=0, passages=[Passage("x")], warnings=list(word.WARNINGS))
    stored = []
    store = SimpleNamespace(add_document=lambda *args, **kwargs: stored.extend(args[6]) or "id", document_status=lambda doc: ("ready", []))
    self = SimpleNamespace(store=store, _embed_passages=lambda chunks, timings, t: [])
    pipeline.Rag._store_passages(self, extraction, None, "x.docx", "0" * 64, "owner", None, None)
    assert [w.code for w in stored][:len(word.WARNINGS)] == list(word.WARNINGS)
