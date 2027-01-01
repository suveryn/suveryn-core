"""Settings of reading a document, read from environment variables."""

import os
from pathlib import Path

from pydantic import Field
from suveryn_harness.settings import Settings, Switch, env
from suveryn_limits import limits


def _default_jobs() -> int:
    try:
        return len(os.sched_getaffinity(0))
    except AttributeError:  # macOS
        return os.cpu_count() or 4


class ReaderSettings(Settings):
    """All tunables of reading a document, and of the isolated reader process. Nothing here is a secret, and the
    database isn't here: the reader never gets either. Immutable; build with ``from_env()``."""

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
    isolate_extraction: Switch = env("SUVERYN_EXTRACT_ISOLATION", True)
    extract_timeout_s: int = env("SUVERYN_EXTRACT_TIMEOUT_S", limits.reader.document_seconds, ge=1)  # per document
    extract_wrapper: str = env("SUVERYN_EXTRACT_WRAPPER", "")      # command prefix for the reader process, e.g. a sandbox (appliance)
    # When the reader runs as its own user (suveryn-appliance's sandbox), it can't enter the gateway's
    # 0700 work_dir. Then uploads wait in ``extract_inbox`` (provisioned: owner the gateway, group the
    # reader, mode 2750; files 0640) and the reader works in its own ``extract_work_dir``.
    extract_inbox: Path | None = env("SUVERYN_EXTRACT_INBOX", None)
    extract_work_dir: Path | None = env("SUVERYN_EXTRACT_WORK_DIR", None)
    # Without a wrapper the reader runs as the gateway's own user, with network access: refused unless
    # this is on (SUVERYN_EXTRACT_UNSANDBOXED=on, development only; security review 2026-10-11).
    extract_unsandboxed: Switch = env("SUVERYN_EXTRACT_UNSANDBOXED", False)
    # start the next fresh reader while one works (suveryn-tracker#385); off: start readers only when needed
    extract_spare: Switch = env("SUVERYN_EXTRACT_SPARE", True)
    max_pages: int = env("SUVERYN_MAX_PAGES", limits.reader.document_pages, ge=1)  # a PDF with more pages is refused before OCR
    # Pages Docling's layout and table models take at once on the GPU: Docling's
    # defaults until measured (suveryn-tracker#58). Larger batches use more GPU
    # memory beside the language model; layout falls back to the CPU on out-of-memory.
    layout_batch_size: int = env("SUVERYN_LAYOUT_BATCH_SIZE", limits.reader.layout_batch_pages, ge=1)
    table_batch_size: int = env("SUVERYN_TABLE_BATCH_SIZE", limits.reader.table_batch_pages, ge=1)
