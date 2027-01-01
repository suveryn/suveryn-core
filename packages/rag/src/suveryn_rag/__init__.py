"""Sūveryn RAG: the upload queue, chunking, embeddings, pgvector store and retrieval. Files are read by
``suveryn_documents``.

Heavy dependencies (Docling, PyTorch) are imported lazily, so ``import suveryn_rag`` is cheap.
Importing it also switches the model libraries to offline mode (see ``suveryn_documents.offline``), before any of
them can be imported.
"""

from suveryn_documents import offline

offline.enforce()

from .config import RagSettings

__all__ = ["RagSettings"]
