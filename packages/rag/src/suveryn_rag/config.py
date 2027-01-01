"""Settings of storing and finding documents, read from environment variables; reading's own are ``ReaderSettings``."""

from suveryn_documents.config import ReaderSettings
from suveryn_harness.settings import env
from suveryn_limits import limits


class RagSettings(ReaderSettings):
    """All tunables of the ingestion and retrieval pipeline: reading's, and the database, the embeddings and the
    marking. Immutable; build with ``from_env()``."""

    database_url: str = env("SUVERYN_DATABASE_URL", "", repr=False)  # it holds a password: never printed
    # Multilingual (Dutch/French/English) embedding model used in the October 2026 benchmark.
    # Changing the model after documents were stored needs re-ingestion: stored vectors from
    # another model aren't comparable, and a different dimension won't fit the vector column.
    embedding_model: str = env("SUVERYN_EMBEDDING_MODEL", "BAAI/bge-m3")
    embedding_dim: int = 1024  # the model's own; no variable sets it
    # Passages the embedder takes at once: as the reader's batches, our default until measured (suveryn-tracker#58).
    embed_batch_size: int = env("SUVERYN_EMBED_BATCH_SIZE", limits.reader.embed_batch_passages, ge=1)
    # Marking by meaning (suveryn-tracker#25, step 3): the least cosine similarity, by the embedding model, for the
    # source card to mark a sentence that shares too few words with its claim (a paraphrase, another language).
    # On at 0.6 (suveryn-tracker#123), measured on 11 November 2026 with bge-m3 on real contracts and deeds, 106
    # questions: 254 of 1 158 markers had no sentence by their words; at 0.6 a sentence was marked for 130 of them, and
    # a read sample of 16 was 16 right, each a Dutch answer on an English or French source. A wrong mark costs the
    # reader a line: it is no check. Before changing the number or the embedding model, measure again
    # (scripts/meaning-benchmark, and the real-deed round, suveryn-tracker#50). 0: off.
    mark_by_meaning: float = env("SUVERYN_MARK_BY_MEANING", limits.reader.mark_by_meaning_share, ge=0, le=1)
