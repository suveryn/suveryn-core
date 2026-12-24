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


@pytest.mark.parametrize("module", ["pool.py", "history.py"])
def test_a_module_moved_to_the_register_types_no_number_of_its_own(module):
    """The modules whose limits are all in the register. The others are moved package by package; each joins this
    list when it is."""
    text = (PACKAGES / "harness" / "src" / "suveryn_harness" / module).read_text(encoding="utf-8")
    assert not OWN_NUMBER.search(text), OWN_NUMBER.findall(text)
