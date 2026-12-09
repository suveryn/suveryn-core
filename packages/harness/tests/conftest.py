"""The tests' language models are fictional (fixtures/models.json): no test names a real model, so models/manifest.json
changes without a test changing (suveryn-tracker#335). A test of the real manifest reads it by its path.

Set for each of these tests only, never for the process: the rag package's GPU tests, run in the same ``pytest``,
ask the real model and must see the real manifest."""
from pathlib import Path

import pytest

FICTIONAL = str(Path(__file__).parent / "fixtures" / "models.json")


@pytest.fixture(autouse=True)
def fictional_models(monkeypatch):
    monkeypatch.setenv("SUVERYN_MODELS_MANIFEST", FICTIONAL)
