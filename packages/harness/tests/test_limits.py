"""The limits register (``limits.py``, the founder's decision of 23 December 2026): every number that bounds something
is a typed field there, named for what it counts, with what it bounds and where its value comes from; code reads it
there and never types the number; the chat UI's copy is generated from it."""

import re
from pathlib import Path

import pytest
from pydantic import ValidationError
from suveryn_harness import limits as register
from suveryn_harness.limits import UNITS, limits

PACKAGES = Path(__file__).parents[2]
SOURCES = [p for p in PACKAGES.glob("*/src/**/*.py") if p.name != "limits.py"] + \
    [p for p in (PACKAGES / "chat-ui" / "src").rglob("*.ts*") if "generated" not in p.parts]
READ = re.compile(r"\blimits\.([a-z]+)\.([a-z][a-z0-9_]*)")
OWN_NUMBER = re.compile(r"^[A-Z][A-Z0-9_]* *= *[0-9]", re.MULTILINE)


def every_limit():
    for area, model in type(limits).model_fields.items():
        for name, field in model.annotation.model_fields.items():
            yield area, name, field


def test_every_limit_says_what_it_bounds_where_its_value_comes_from_and_what_it_counts():
    for area, name, field in every_limit():
        assert len(field.description or "") > 20, (area, name)
        assert len((field.json_schema_extra or {}).get("origin", "")) > 5, (area, name)
        assert any(name == u or name.endswith("_" + u) for u in UNITS), f"{area}.{name}: its name doesn't end in its unit"


def test_every_limit_is_read_somewhere_and_every_read_names_a_limit():
    read = {m for p in SOURCES for m in READ.findall(p.read_text(encoding="utf-8"))}
    assert read == {(area, name) for area, name, _ in every_limit()}


def test_a_limit_cant_be_changed_or_invented_while_the_server_runs():
    with pytest.raises(ValidationError):
        limits.pool.stop_hold_seconds = 0
    with pytest.raises(AttributeError):
        limits.pool.no_such_seconds


def test_the_file_for_the_chat_ui_is_what_the_register_holds():
    # a limit that changes changes packages/harness/limits.json in the same PR:
    #   uv run python -m suveryn_harness.limits        then, in packages/chat-ui: npm run generate
    assert register.main(["--check"]) == 0, "packages/harness/limits.json is out of date: run `uv run python -m suveryn_harness.limits`"


# Numbers a module still types itself, each with why it is no limit of the register.
NOT_LIMITS = {
    ("rag", "images.py", "ORIENTATION"): "the EXIF tag's number: a fact of the file format",
    ("rag", "formats.py", "HEAD_BYTES"): "where a file format writes its name: a fact of the formats",
    ("rag", "store.py", "RRF_K"): "the constant of Reciprocal Rank Fusion, as the method gives it",
    ("playbooks", "paths.py", "MAX_ENTRIES"): "the playbooks package is below the harness and can't read its register",
}


def test_no_module_types_a_number_that_bounds_something():
    """A module-level number is a limit of the register, or is listed above with why it isn't. (A number written
    inside a call, as a field's ``max_length``, isn't seen by this test: the reviewer's eye.)"""
    typed = set()
    for p in PACKAGES.glob("*/src/**/*.py"):
        if p.name == "limits.py":
            continue
        for name in re.findall(r"^([A-Z][A-Z0-9_]*) *(?:: *[a-z]+)? *= *[0-9]", p.read_text(encoding="utf-8"), re.MULTILINE):
            typed.add((p.relative_to(PACKAGES).parts[0], p.name, name))
    assert typed == set(NOT_LIMITS)
