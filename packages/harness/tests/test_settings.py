"""How settings are read from the environment (``settings.py``: pydantic-settings, suveryn-tracker#187). The rules
here are what every package's settings rely on; what each variable means is tested beside its settings."""

import re
from pathlib import Path

import pytest
from pydantic import ValidationError
from suveryn_harness.settings import Settings, Switch, SwitchedOff, WithoutEndSlash, choice, env, switch_is_on
from typing import Annotated, Literal

PACKAGES = Path(__file__).parents[2]


class Sample(Settings):
    pages: int = env("SUVERYN_SAMPLE_PAGES", 2000, ge=1)
    address: WithoutEndSlash = env("SUVERYN_SAMPLE_ADDRESS", "")
    secret: str = env("SUVERYN_SAMPLE_SECRET", "", repr=False)
    disabled: SwitchedOff = env("SUVERYN_SAMPLE", False)       # off unless the variable says off
    extra: Switch = env("SUVERYN_SAMPLE_EXTRA", False)         # off unless the variable says on
    guarded: Switch = env("SUVERYN_SAMPLE_GUARDED", True)      # on unless the variable says off
    keep: Annotated[Literal["6m", "manual"], choice("manual")] = env("SUVERYN_SAMPLE_KEEP", "manual")
    algorithms: tuple[str, ...] = ("RS256",)  # no variable sets it


def test_built_in_code_it_reads_nothing_from_the_environment(monkeypatch):
    monkeypatch.setenv("SUVERYN_SAMPLE_PAGES", "7")
    assert Sample().pages == 2000 and Sample(pages=5).pages == 5
    assert Sample.from_env().pages == 7


def test_a_misspelt_field_is_refused_and_nothing_changes_once_made():
    with pytest.raises(ValidationError):
        Sample(pagse=5)
    with pytest.raises(ValidationError):
        Sample().pages = 5
    assert Sample().model_copy(update={"pages": 5}).pages == 5


def test_only_the_variables_its_fields_name_are_read_in_exactly_that_spelling(monkeypatch):
    for name, value in (("algorithms", '["none"]'), ("ALGORITHMS", '["none"]'), ("SUVERYN_ALGORITHMS", '["none"]'),
                        ("suveryn_sample_pages", "7"), ("pages", "7"), ("SUVERYN_SAMPLE_UNKNOWN", "x")):
        monkeypatch.setenv(name, value)
    made = Sample.from_env()
    assert made.algorithms == ("RS256",) and made.pages == 2000


def test_an_empty_variable_counts_as_not_set(monkeypatch):
    for name in ("SUVERYN_SAMPLE_PAGES", "SUVERYN_SAMPLE_ADDRESS", "SUVERYN_SAMPLE", "SUVERYN_SAMPLE_GUARDED", "SUVERYN_SAMPLE_KEEP"):
        monkeypatch.setenv(name, "")
    assert Sample.from_env() == Sample()


@pytest.mark.parametrize("value", ["many", "0", "-3", "2.5", "  "])
def test_a_value_that_doesnt_fit_stops_with_the_variables_name_and_never_the_value(monkeypatch, value):
    monkeypatch.setenv("SUVERYN_SAMPLE_PAGES", value)
    monkeypatch.setenv("SUVERYN_SAMPLE_SECRET", "hunter2")
    with pytest.raises(ValueError) as stopped:
        Sample.from_env()
    assert "SUVERYN_SAMPLE_PAGES" in str(stopped.value) and "hunter2" not in str(stopped.value)
    assert value.strip() == "" or value not in str(stopped.value).replace("SUVERYN_SAMPLE_PAGES", "")


def test_a_secret_isnt_printed(monkeypatch):
    monkeypatch.setenv("SUVERYN_SAMPLE_SECRET", "hunter2")
    assert "hunter2" not in repr(Sample.from_env()) and Sample.from_env().secret == "hunter2"


def test_a_switch_has_two_words_on_and_off_in_any_case(monkeypatch):
    for word, disabled, extra, guarded in (("on", False, True, True), ("off", True, False, False),
                                           ("ON", False, True, True), (" Off ", True, False, False)):
        for name in ("SUVERYN_SAMPLE", "SUVERYN_SAMPLE_EXTRA", "SUVERYN_SAMPLE_GUARDED"):
            monkeypatch.setenv(name, word)
        made = Sample.from_env()
        assert (made.disabled, made.extra, made.guarded) == (disabled, extra, guarded), word


@pytest.mark.parametrize("word", ["1", "0", "true", "false", "yes", "no", "y", "n", "t", "f", "of", "enabled", "disabled"])
def test_any_other_word_for_a_switch_stops_the_service_and_names_the_variable(monkeypatch, word):
    # pydantic's own yes and no among them: none may turn sign-in or the reader's sandbox on or off by accident
    for name in ("SUVERYN_SAMPLE", "SUVERYN_SAMPLE_EXTRA", "SUVERYN_SAMPLE_GUARDED"):
        monkeypatch.setenv(name, word)
        with pytest.raises(ValueError, match=name):
            Sample.from_env()
        monkeypatch.delenv(name)


def test_a_switch_set_in_code_is_true_or_false():
    made = Sample(disabled=True, extra=True, guarded=False)
    assert (made.disabled, made.extra, made.guarded) == (True, True, False)


def test_a_switch_of_no_settings_class_is_read_by_the_same_rule(monkeypatch):
    monkeypatch.delenv("SUVERYN_SAMPLE_ALONE", raising=False)
    assert switch_is_on("SUVERYN_SAMPLE_ALONE") is False and switch_is_on("SUVERYN_SAMPLE_ALONE", default=True) is True
    for word, on in (("on", True), (" ON ", True), ("off", False), ("", False)):
        monkeypatch.setenv("SUVERYN_SAMPLE_ALONE", word)
        assert switch_is_on("SUVERYN_SAMPLE_ALONE") is on, word
    for word in ("1", "true", "yes"):
        monkeypatch.setenv("SUVERYN_SAMPLE_ALONE", word)
        with pytest.raises(ValueError, match="SUVERYN_SAMPLE_ALONE"):
            switch_is_on("SUVERYN_SAMPLE_ALONE")


def test_an_address_loses_its_last_slash_and_a_choice_its_case_and_spaces(monkeypatch):
    monkeypatch.setenv("SUVERYN_SAMPLE_ADDRESS", "http://k/realms/s/")
    monkeypatch.setenv("SUVERYN_SAMPLE_KEEP", " 6M ")
    made = Sample.from_env()
    assert made.address == "http://k/realms/s" and made.keep == "6m"
    monkeypatch.setenv("SUVERYN_SAMPLE_KEEP", " ")
    assert Sample.from_env().keep == "manual"
    monkeypatch.setenv("SUVERYN_SAMPLE_KEEP", "2y")
    with pytest.raises(ValueError, match="SUVERYN_SAMPLE_KEEP"):
        Sample.from_env()


# Modules that read a SUVERYN_ variable themselves, each with why its reading isn't a field of a Settings class.
READ_BY_HAND = {
    ("harness", "messages.py"): "read by the appliance's services with the standard library only",
    ("playbooks", "packs.py"): "the playbooks package is below the harness, where the settings' base is",
    ("rag", "offline.py"): "a switch the fetch command sets for its own process, read before anything is loaded, by the switches' rule",
}


def test_no_other_module_reads_a_setting_by_hand():
    """Seen: the environment asked for a ``SUVERYN_`` variable, or for the packs' ``ENV``, with ``get``, ``getenv`` or
    square brackets, in either kind of quotes. Setting a variable (``os.environ[...] = ``) is no reading."""
    asked = re.compile(r"""environ\.get\(\s*(?:["']SUVERYN_|ENV\b)|getenv\(\s*["']SUVERYN_|environ\[\s*["']SUVERYN_[A-Z_]*["']\s*\](?!\s*=[^=])""")
    by_hand = {(p.relative_to(PACKAGES).parts[0], p.name) for p in PACKAGES.glob("*/src/**/*.py")
               if asked.search(p.read_text(encoding="utf-8"))}
    assert by_hand == set(READ_BY_HAND)
