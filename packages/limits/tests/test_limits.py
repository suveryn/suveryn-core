"""The limits register (the ``suveryn_limits`` package, the founder's decision of 23 December 2026): every number that bounds something
is a typed field there, named for what it counts, with what it bounds and where its value comes from; code reads it
there and never types the number; the chat UI's copy is generated from it."""

import inspect
import json
import re
from pathlib import Path

import pytest
from pydantic import ValidationError
import suveryn_limits as register
from suveryn_limits import UNITS, limits

PACKAGES = Path(__file__).parents[2]
PYTHON = [p for p in PACKAGES.glob("*/src/**/*.py") if p.relative_to(PACKAGES).parts[0] != "limits"]  # all but the register
SOURCES = PYTHON + \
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
    read |= set(READ.findall(inspect.getsource(register.setup_text)))  # the web setup reads its own through its file
    assert read == {(area, name) for area, name, _ in every_limit()}


def test_a_limit_cant_be_changed_or_invented_while_the_server_runs():
    with pytest.raises(ValidationError):
        limits.pool.stop_hold_seconds = 0
    with pytest.raises(AttributeError):
        limits.pool.no_such_seconds


def test_the_file_for_the_chat_ui_is_what_the_register_holds():
    # a limit that changes changes packages/limits/limits.json in the same PR:
    #   uv run python -m suveryn_limits        then, in packages/chat-ui: npm run generate
    assert register.main(["--check"]) == 0, "packages/limits/limits.json is out of date: run `uv run python -m suveryn_limits`"


# Numbers a module still types itself, each with why it is no limit of the register.
NOT_LIMITS = {
    ("documents", "images.py", "ORIENTATION"): "the EXIF tag's number: a fact of the file format",
    ("documents", "formats.py", "HEAD_BYTES"): "where a file format writes its name: a fact of the formats",
    ("rag", "store.py", "RRF_K"): "the constant of Reciprocal Rank Fusion, as the method gives it",
}


def test_no_module_types_a_number_that_bounds_something():
    """A module-level number is a limit of the register, or is listed above with why it isn't."""
    typed = set()
    for p in PYTHON:
        for name in re.findall(r"^(_?[A-Z][A-Z0-9_]*) *(?:: *[a-z]+)? *= *[0-9]", p.read_text(encoding="utf-8"), re.MULTILINE):
            typed.add((p.relative_to(PACKAGES).parts[0], p.name, name))
    assert typed == set(NOT_LIMITS)


# Numbers written inside a call that are no limit of the register, each with why.
NOT_LIMITS_IN_A_CALL = {
    ("harness", "schemas.py", "ge=0.0"): "a temperature's range is the model server's, not ours",
    ("harness", "schemas.py", "le=2.0"): "a temperature's range is the model server's, not ours",
    ("api-gateway", "backups.py", "le=23"): "the hours of a day",
    ("api-gateway", "settings.py", "le=65535"): "the highest port number there is",
}


def test_no_call_types_a_number_that_bounds_something():
    """A field's length or range, a wait or a cache time written as a number inside a call is a limit of the register
    too. Not seen: a number in a tuple or a ``timedelta``, and the chat UI, where a limit is read from
    ``generated/limits`` by the reviewer's eye."""
    typed = set()
    for p in PYTHON:
        for found in re.findall(r"\b((?:max_length|min_length|le|ge|lt|gt|timeout|tesseract_timeout|max-age)=[0-9][0-9_.]+)",
                                p.read_text(encoding="utf-8")):
            typed.add((p.relative_to(PACKAGES).parts[0], p.name, found))
    assert typed == set(NOT_LIMITS_IN_A_CALL)


# Numbers in a pattern, a length check or a schema that are no limit of the register, each with why.
NOT_LIMITS_IN_A_PATTERN = {
    ("harness", "messages.py"): "read by the appliance's services with the standard library only, so it can't read the "
                                "register: the shapes of a failure's type, places, route and version stay with it",
}


def test_no_pattern_or_length_check_types_a_number_that_bounds_something():
    """A count of two digits or more in a pattern (``{0,49}``), a length compared with a number of two digits or more,
    or such a bound in a schema written as a dict is a limit of the register too. Not seen: a number of one digit, a
    comparison that isn't of a length (``-60 <= n``), a cut written as a slice, and a constant whose name starts with
    an underscore: the reviewer's eye."""
    typed = set()
    for p in PYTHON:
        if re.search(r'\{\d+,\d{2,}\}|len\([a-z_.]+\) *[<>]=? *\d{2,}|"(?:maxLength|maxItems|maximum|minLength|minItems|minimum)": *\d{2,}',
                     p.read_text(encoding="utf-8")):
            typed.add((p.relative_to(PACKAGES).parts[0], p.name))
    assert typed == set(NOT_LIMITS_IN_A_PATTERN)


def test_the_two_copies_the_messages_module_makes_needed_are_the_same():
    # messages.py can't read the register (standard library only), so the gateway's copy of its bound is kept equal
    text = (PACKAGES / "harness" / "src" / "suveryn_harness" / "messages.py").read_text(encoding="utf-8")
    assert f"len(where) <= {limits.reader.crash_places_chars} " in text


def test_a_lists_entries_fit_the_two_digits_a_path_writes_them_in():
    assert limits.playbook.list_entries <= 99  # paths.py and facts.py read an entry's number as one or two digits


# Cuts that are no limit of the register, each with why.
NOT_LIMITS_IN_A_CUT = {
    ("harness", "messages.py"): "read by the appliance's services with the standard library only",
    ("api-gateway", "sessions.py"): "the twelve bytes an AES-GCM seal starts with: a fact of the method",
    ("api-gateway", "auth.py"): "the twelve bytes an AES-GCM seal starts with: a fact of the method",
    ("api-gateway", "avatars.py"): "the sixteen characters of a picture's version tag: a name's length, bounding nothing",
    ("documents", "formats.py"): "the 1,024 bytes HTML gives its character set in: a fact of the format",
}


def test_no_cut_types_a_number_that_bounds_something():
    """Text or a list shortened to a number of two digits or more (``name[:40]``) is a limit of the register too."""
    typed = set()
    for p in PYTHON:
        if re.search(r"\[:[0-9]{2,}\]|\[-[0-9]{2,}:\]", p.read_text(encoding="utf-8")):
            typed.add((p.relative_to(PACKAGES).parts[0], p.name))
    assert typed == set(NOT_LIMITS_IN_A_CUT)


def test_the_web_setups_file_is_what_the_register_holds():
    assert json.loads(register.SETUP_FILE.read_text(encoding="utf-8")) == json.loads(register.setup_text())
