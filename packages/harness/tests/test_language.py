"""Each language sūveryn speaks has its files of words the harness reads in documents (docs/translations.md:
one list of languages, one file per language per place, a test that fails when one is missing)."""
import json
from pathlib import Path

import pytest
from suveryn_playbooks import LANGUAGES

from suveryn_harness import language


def test_every_language_has_its_number_words():
    assert set(language.NUMBER_WORDS) == set(LANGUAGES)
    for lang, table in language.NUMBER_WORDS.items():
        assert {"numbers", "parts", "scales", "months"} <= set(table), lang
        assert len(table["numbers"]) >= 1000 and len(set(table["months"].values())) == 12, lang
        assert {100, 1000, 10**6, 10**9} <= set(table["scales"].values()), lang


def test_a_word_that_means_two_numbers_stops_the_load():
    import pytest
    with pytest.raises(ValueError):
        language.together({"a": {"n": {"elf": 11}}, "b": {"n": {"elf": 12}}}, "n")


def test_every_language_has_the_same_lists():
    """The words by hand: every language's file has every list, so a new language's file can't miss one."""
    assert set(language.WORDS) == set(LANGUAGES)
    keys = {lang: set(t) for lang, t in language.WORDS.items()}
    assert all(k == keys["en"] for k in keys.values()), keys
    for name in ("joins", "one", "percent", "approximately", "time_units", "term_before", "term_after", "stop_words",
                 "abbreviations", "not_found", "not_known_yet", "ai_ignore", "ai_previous", "ai_instructions"):
        assert all(t[name] for t in language.WORDS.values()), name


def _tokens(text: str) -> set[str]:
    import re

    from suveryn_harness.values import fold
    return {fold(w) for w in re.findall(r"[^\W\d_]{3,}", text)}


# Every package that holds words of a language keeps them in ``lang/<lang>.json`` of its own (docs/translations.md):
# the harness, the rag, the gateway. The chat UI's words are its tables (src/i18n), checked by its own tests.
PACKAGES = Path(__file__).resolve().parents[2]
LANG_DIRS = sorted(PACKAGES.glob("*/src/*/lang"))
# Lists that are not a language's words: an English instruction quoting them, a file name's language codes.
NOT_WORDS = {"formal_address", "file_markers"}


def test_every_package_has_every_language_with_the_same_lists():
    """A package's word files: one per language, each with the lists of the others, so a new language can't miss
    one."""
    assert {d.parent.name for d in LANG_DIRS} >= {"suveryn_harness", "suveryn_rag", "suveryn_api_gateway"}
    for directory in LANG_DIRS:
        tables = language.load(directory)
        keys = {lang: set(t) for lang, t in tables.items()}
        assert all(k == keys["en"] for k in keys.values()), (directory, keys)


def _words_of(lang: str) -> set[str]:
    out: set[str] = set()

    def take(value):
        if isinstance(value, str):
            out.update(_tokens(value))
        elif isinstance(value, dict):
            for k, v in value.items():
                take(k)
                take(v)
        elif isinstance(value, list):
            for v in value:
                take(v)
    for directory in LANG_DIRS:
        table = language.load(directory)[lang]
        take({k: v for k, v in table.items() if not k.startswith("_") and k not in NOT_WORDS})
    numbers = language.NUMBER_WORDS[lang]
    take([numbers["months_written"], list(numbers["months"]), list(numbers["scales"]), list(numbers["parts"])])
    out.update(w for w in numbers["numbers"] if len(w) >= 3)
    return out


# Words of Dutch or French that are also English, or the code's own: what a word list can't tell apart.
ALSO_CODE = {"day", "week", "month", "year", "workday", "eur", "usd", "gbp", "later", "exact"}


def test_no_word_of_a_language_is_in_the_code():
    """Code is English; a language's words are in its files only (docs/translations.md, principles 5 and 6). Every
    text the code of every Python package holds (not its comments or docstrings, which may quote an example) is read
    for a Dutch or French word of the languages' files that isn't English too. The chat UI has the same test
    (src/i18n/words-in-code.test.ts)."""
    import ast

    foreign = (_words_of("nl") | _words_of("fr")) - _words_of("en") - ALSO_CODE
    found = {}
    for path in sorted(PACKAGES.glob("*/src/**/*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        docstrings = {id(n.body[0].value) for n in ast.walk(tree)
                      if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and n.body
                      and isinstance(n.body[0], ast.Expr) and isinstance(n.body[0].value, ast.Constant)}
        hits = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
                hits |= _tokens(node.value) & foreign
        if hits:
            found[str(path.relative_to(PACKAGES))] = sorted(hits)
    assert found == {}


CASES = json.loads((Path(__file__).parent / "written_in_cases.json").read_text(encoding="utf-8"))["cases"]


@pytest.mark.parametrize(("text", "expected"), CASES)
def test_the_language_a_text_is_written_in(text, expected):
    """Lingua's choice where the text's own short words don't point elsewhere; a mixed or too short text is in no
    language, and the model is asked as before (suveryn-tracker#371)."""
    assert language.written_in(text) == expected


def test_a_language_is_named_as_unicode_cldr_names_it():
    assert [language.english_name(c) for c in ("en", "nl", "fr")] == ["English", "Dutch", "French"]


def test_the_short_words_that_tell_a_language_belong_to_one_language_only():
    """A word in two languages' ``common_words`` would count for both and tell nothing."""
    seen: dict[str, str] = {}
    for lang, table in language.WORDS.items():
        for w in table["common_words"]:
            assert seen.setdefault(w, lang) == lang, (w, seen[w], lang)


_ALL = json.loads((Path(__file__).parent / "written_in_cases.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize(("name", "expected"), _ALL["file_names"])
def test_the_language_a_file_name_speaks_of(name, expected):
    assert language.file_name_language(name) == expected


@pytest.mark.parametrize("case", _ALL["documents"], ids=lambda c: c["file"])
def test_a_documents_language_is_its_contents_and_the_file_name_only_breaks_silence(case):
    """The content decides; mixed is none (a person chooses); the file name only when the content says little."""
    assert language.document_language(case["passages"], case["file"]) == case["expected"]


def test_a_bilingual_document_is_both_and_a_profile_weighs_by_length():
    nl, fr = _ALL["documents"][2]["passages"][:2]
    assert language.document_languages([nl, fr], "x.pdf") == {"nl", "fr"}
    shares = language.profile([nl, fr, "—"])
    assert set(shares) == {"nl", "fr", "und"} and abs(sum(shares.values()) - 1) < 1e-9


def test_a_name_that_disagrees_with_the_content_is_logged_by_codes_only(caplog):
    with caplog.at_level("INFO", logger="suveryn.harness"):
        assert language.document_language(_ALL["documents"][1]["passages"], "Volmacht (NL).pdf") == "fr"
    assert "the content's fr, the file name's nl" in caplog.text and "soussign" not in caplog.text


# Fictional passages of about the same length: a French agreement with an English part (suveryn-tracker#375).
_FR = "La présente convention est conclue entre les parties pour la cession des actions de la société anonyme."
_EN = "This agreement is made between the parties for the transfer of the shares in the limited company."


def test_a_second_language_counts_from_a_part_of_the_text_not_from_a_trace():
    assert language.profile([_EN, _FR, _FR, _FR])["en"] < language.MAIN  # about a quarter English: French is the main
    assert language.document_language([_EN, _FR, _FR, _FR]) == "fr"
    assert language.document_languages([_EN, _FR, _FR, _FR]) == {"en", "fr"}   # about 25% English: both
    assert language.document_languages([_EN] + [_FR] * 9) == {"fr"}            # about 10% English: French only
