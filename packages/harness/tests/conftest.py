"""The tests' language models are fictional (fixtures/models.json): no test names a real model, so models/manifest.json
changes without a test changing (suveryn-tracker#335). A test of the real manifest reads it by its path."""
import os
from pathlib import Path

os.environ.setdefault("SUVERYN_MODELS_MANIFEST", str(Path(__file__).parent / "fixtures" / "models.json"))
