"""Sūveryn documents: reading an uploaded file into passages, in a separate process (``isolation``).

Nothing here knows the database, the search or the gateway; ``suveryn_rag`` builds on it. Heavy dependencies (Docling,
PyTorch) are imported lazily, so ``import suveryn_documents`` is cheap. Importing it also switches the model libraries
to offline mode (see ``offline``), before any of them can be imported.
"""

from . import offline

offline.enforce()

from .config import ReaderSettings

__all__ = ["ReaderSettings"]
