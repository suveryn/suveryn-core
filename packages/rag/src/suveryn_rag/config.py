"""RAG settings, read from environment variables."""

import os
from pathlib import Path

from pydantic import Field
from suveryn_harness.settings import OnlyWhen1, Settings, UnlessOff, env
from suveryn_limits import limits


def _default_jobs() -> int:
    try:
        return len(os.sched_getaffinity(0))
    except AttributeError:  # macOS
        return os.cpu_count() or 4


class RagSettings(Settings):
    """All tunables of the ingestion and retrieval pipeline. Immutable; build with ``from_env()``."""

    database_url: str = env("SUVERYN_DATABASE_URL", "", repr=False)  # it holds a password: never printed
    # Multilingual (Dutch/French/English) embedding model used in the October 2026 benchmark.
    # Changing the model after documents were stored needs re-ingestion: stored vectors from
    # another model aren't comparable, and a different dimension won't fit the vector column.
    embedding_model: str = env("SUVERYN_EMBEDDING_MODEL", "BAAI/bge-m3")
    embedding_dim: int = 1024  # the model's own; no variable sets it
    device: str = env("SUVERYN_RAG_DEVICE", "cuda")
    ocr_languages: str = env("SUVERYN_OCR_LANGUAGES", "nld+fra+eng")
    # Defaults to every core this process may use. The benchmark found 8 cores the sweet spot
    # (16 cores only gave 1.3x more); appliances should set SUVERYN_OCR_JOBS explicitly.
    ocr_jobs: int = Field(default_factory=_default_jobs, validation_alias="SUVERYN_OCR_JOBS", ge=1)
    # 384 tokens: big enough to hold a full article of a deed, small enough that a citation
    # points at a specific passage.
    chunk_max_tokens: int = env("SUVERYN_CHUNK_MAX_TOKENS", limits.reader.passage_tokens, ge=1)
    # Private scratch space for intermediate files (searchable PDFs, OCR work files).
    # Never /tmp: a searchable copy of a document is the full confidential document.
    work_dir: Path = env("SUVERYN_WORK_DIR", Path.home() / ".local" / "state" / "suveryn" / "work")
    # Uploaded PDFs are read in a separate process without the gateway's secrets (see ``isolation``).
    isolate_extraction: UnlessOff = env("SUVERYN_EXTRACT_ISOLATION", True)
    extract_timeout_s: int = env("SUVERYN_EXTRACT_TIMEOUT_S", limits.reader.document_seconds, ge=1)  # per document
    extract_wrapper: str = env("SUVERYN_EXTRACT_WRAPPER", "")      # command prefix for the reader process, e.g. a sandbox (appliance)
    # When the reader runs as its own user (suveryn-appliance's sandbox), it can't enter the gateway's
    # 0700 work_dir. Then uploads wait in ``extract_inbox`` (provisioned: owner the gateway, group the
    # reader, mode 2750; files 0640) and the reader works in its own ``extract_work_dir``.
    extract_inbox: Path | None = env("SUVERYN_EXTRACT_INBOX", None)
    extract_work_dir: Path | None = env("SUVERYN_EXTRACT_WORK_DIR", None)
    # Without a wrapper the reader runs as the gateway's own user, with network access: refused unless
    # this is set (SUVERYN_EXTRACT_UNSANDBOXED=1, development only; security review 2026-10-11).
    extract_unsandboxed: OnlyWhen1 = env("SUVERYN_EXTRACT_UNSANDBOXED", False)
    # start the next fresh reader while one works (suveryn-tracker#385); off: start readers only when needed
    extract_spare: UnlessOff = env("SUVERYN_EXTRACT_SPARE", True)
    max_pages: int = env("SUVERYN_MAX_PAGES", limits.reader.document_pages, ge=1)  # a PDF with more pages is refused before OCR
    # Pages Docling's layout and table models take at once on the GPU, and passages the embedder takes at
    # once: Docling's and our defaults until measured (suveryn-tracker#58). Larger batches use more GPU
    # memory beside the language model; layout falls back to the CPU on out-of-memory.
    layout_batch_size: int = env("SUVERYN_LAYOUT_BATCH_SIZE", limits.reader.layout_batch_pages, ge=1)
    table_batch_size: int = env("SUVERYN_TABLE_BATCH_SIZE", limits.reader.table_batch_pages, ge=1)
    embed_batch_size: int = env("SUVERYN_EMBED_BATCH_SIZE", limits.reader.embed_batch_passages, ge=1)
    # Marking by meaning (suveryn-tracker#25, step 3): the least cosine similarity, by the embedding model, for the
    # source card to mark a sentence that shares too few words with its claim (a paraphrase, another language).
    # On at 0.6 (suveryn-tracker#123), measured on 11 November 2026 with bge-m3 on real contracts and deeds, 106
    # questions: 254 of 1 158 markers had no sentence by their words; at 0.6 a sentence was marked for 130 of them, and
    # a read sample of 16 was 16 right, each a Dutch answer on an English or French source. A wrong mark costs the
    # reader a line: it is no check. Before changing the number or the embedding model, measure again
    # (scripts/meaning-benchmark, and the real-deed round, suveryn-tracker#50). 0: off.
    mark_by_meaning: float = env("SUVERYN_MARK_BY_MEANING", limits.reader.mark_by_meaning_share, ge=0, le=1)


class ConverterSettings(Settings):
    """The old-Office converter (``old_office.py``)."""

    program: str = env("SUVERYN_SOFFICE", "soffice")  # LibreOffice's program, by name or by path
