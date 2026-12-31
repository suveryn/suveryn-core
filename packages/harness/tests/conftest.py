"""The tests' language models are fictional (fixtures/models.json): no test names a real model, so models/manifest.json
changes without a test changing (suveryn-tracker#335). A test of the real manifest reads it by its path.

Set for each of these tests only, never for the process: the rag package's GPU tests, run in the same ``pytest``,
ask the real model and must see the real manifest."""
from pathlib import Path

import pytest
from suveryn_harness import spreadsheet
from stand_in_spreadsheet import compute

FICTIONAL = str(Path(__file__).parent / "fixtures" / "models.json")


@pytest.fixture(autouse=True)
def fictional_models(monkeypatch):
    monkeypatch.setenv("SUVERYN_MODELS_MANIFEST", FICTIONAL)


@pytest.fixture(autouse=True)
def stand_in_calculator(request, monkeypatch):
    """The calculator without LibreOffice: a test about what is asked of it, or done with its results, needs neither the
    program nor its third of a second. ``test_spreadsheet.py`` asks LibreOffice, and holds the two to one another."""
    if request.module.__name__ != "test_spreadsheet":
        monkeypatch.setattr(spreadsheet, "compute", compute)
