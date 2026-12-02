"""Shared by every package's tests: the fictional test pack is installed as an appliance installs a pack
(``suveryn_playbooks.packs``, ``SUVERYN_PACKS_DIR``), before any test imports ``suveryn_playbooks``."""

import os
from pathlib import Path

os.environ.setdefault("SUVERYN_PACKS_DIR", str(Path(__file__).parent / "packages" / "playbooks" / "tests" / "fixtures" / "packs"))

import pytest  # noqa: E402 - after the environment above, which must come before any package is imported


@pytest.fixture(autouse=True)
def references_handed_over_here(monkeypatch, tmp_path):
    """A failure nobody planned for hands its reference over as a file (``messages.hand_over``; suveryn-tracker#294):
    in a test, into the test's own folder, never this machine's."""
    monkeypatch.setenv("SUVERYN_REFERENCES_DIR", str(tmp_path / "references"))


@pytest.fixture
def handed_over(tmp_path):
    """The references handed over in this test, as ``{ref: part}`` (suveryn-tracker#294); ``whole=True``: as
    ``{ref: the file's entry}``, with its log line (#300)."""
    import json

    def read(whole: bool = False) -> dict:
        folder = tmp_path / "references"
        entries = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(folder.glob("*.json"))] if folder.is_dir() else []
        return {e["ref"]: e if whole else e["part"] for e in entries}
    return read
