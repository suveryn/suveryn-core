"""How settings are read from the environment (``settings.py``: pydantic-settings, suveryn-tracker#187). The rules
here are what every package's settings rely on; what each variable means is tested beside its settings."""

import os
import re
import subprocess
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
    ("documents", "offline.py"): "a switch the fetch command sets for its own process, read before anything is loaded, by the switches' rule",
}


def test_no_other_module_reads_a_setting_by_hand():
    """Seen: the environment asked for a ``SUVERYN_`` variable, or for the packs' ``ENV``, with ``get``, ``getenv`` or
    square brackets, in either kind of quotes. Setting a variable (``os.environ[...] = ``) is no reading."""
    asked = re.compile(r"""environ\.get\(\s*(?:["']SUVERYN_|ENV\b)|getenv\(\s*["']SUVERYN_|environ\[\s*["']SUVERYN_[A-Z_]*["']\s*\](?!\s*=[^=])""")
    by_hand = {(p.relative_to(PACKAGES).parts[0], p.name) for p in PACKAGES.glob("*/src/**/*.py")
               if asked.search(p.read_text(encoding="utf-8"))}
    assert by_hand == set(READ_BY_HAND)


NOT_OUR_SWITCHES = {
    "MEANING",                    # the GPU round: a number (0, 1 or 2)
    "HF_HUB_DISABLE_TELEMETRY",   # Hugging Face's own variables, written their way
    "USE_HUB_KERNELS",
}


def _files(root, folders, shell):
    for folder in folders:
        for p in (root / folder).rglob("*"):
            if not p.is_file() or {"node_modules", ".venv", ".run", "generated"} & set(p.parts) or p == Path(__file__):
                continue
            text = p.read_text(encoding="utf-8", errors="ignore")
            first = text.split("\n", 1)[0]
            if (p.suffix == ".sh" or first.startswith("#!") and "sh" in first.rsplit("/", 1)[-1]) is shell and \
                    (shell or p.suffix == ".py" or first.startswith("#!") and "python" in first):
                yield p, text


def test_no_switch_is_read_by_comparing_it_with_a_yes_or_no_word():
    """One convention for switches (the handbook's decision of 25 December 2026). A search, not a proof: it finds an
    environment variable compared on the spot with ``1``, ``0``, ``true``, ``false``, ``yes`` or ``no`` in Python
    (``environ.get(…)``, ``environ[…]``, ``getenv(…)``), and a shell variable tested against ``1``, ``true`` or
    ``yes``; a script's own lower-case names are not settings. It doesn't see a value kept in a name first and compared later, ``in (…)``, ``int(…)``, a shell
    ``case``, a test against ``0`` or with the word first, the root ``conftest.py``, or a variable used only for whether it is set: those are for the reviewer. ruff and ShellCheck have no
    rule for it (ruff's are about a variable's name and default)."""
    root = PACKAGES.parent
    python = re.compile(r"""(?:environ\.get\(|getenv\(|environ\[)\s*["']([A-Z0-9_]+)["'][^)\]\n]*[)\]]\s*(?:\.strip\(\)|\.lower\(\))*\s*(?:==|!=)\s*["'](?:1|0|true|false|yes|no)["']""", re.I)
    shell = re.compile(r"""\[\[?\s+"?\$\{?([A-Z][A-Z0-9_]*)[^\]\n]*?\s(?:=|==|!=|-eq|-ne)\s+"?(?:1|true|yes)"?\s+\]""")
    found = {f"{p.relative_to(root)}: {m.group(1)}" for is_shell, pattern in ((False, python), (True, shell))
             for p, text in _files(root, ("packages", "e2e", "scripts"), shell=is_shell)
             for m in pattern.finditer(text) if m.group(1) not in NOT_OUR_SWITCHES}
    assert found == set()


@pytest.mark.parametrize("word", ["on", "ON", " On ", "off", "OFF", "off ", "o n", "1", "0", "true", "yes", "no", "onn"])
def test_the_gpu_round_reads_a_switch_as_the_settings_do(word, monkeypatch):
    """The rule is written twice, in Python and in the GPU round's shell script: one set of words tests both."""
    script = (PACKAGES.parent / "scripts" / "gpu-round.sh").read_text(encoding="utf-8")
    rule = "\n".join(re.findall(r"^(?:die\(\) \{.*|is_on\(\) \{\n(?:.*\n)*?\})$", script, re.M))
    assert "is_on()" in rule and "die()" in rule
    run = subprocess.run(["bash", "-c", rule + '\nif is_on SAMPLE; then echo on; else echo off; fi'],
                         env={"SAMPLE": word, "PATH": os.environ["PATH"]}, capture_output=True, text=True)
    monkeypatch.setenv("SAMPLE", word)
    try:
        expected = "on" if switch_is_on("SAMPLE") else "off"
    except ValueError:
        assert run.returncode == 1 and "SAMPLE" in run.stdout and "'on' or 'off'" in run.stdout
    else:
        assert run.returncode == 0 and run.stdout.strip() == expected
