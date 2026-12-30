"""How sūveryn reads amounts and dates (``values.read``), held to ``reading_cases.json``: each written form with
the one thing it means. The citation check, the source marking, a playbook's facts and its checks read through
this one reader, so they can't disagree about the same text."""
import json
import textwrap
import time
from decimal import Decimal
from pathlib import Path

import pytest

from suveryn_harness.values import read

CASES = json.loads((Path(__file__).parent / "reading_cases.json").read_text(encoding="utf-8"))["cases"]


def _shown(found) -> tuple[str, object]:
    if found.kind == "number":
        return "number", str(found.value.normalize()) if found.value != found.value.to_integral() else str(int(found.value))
    return found.kind, list(found.value)


@pytest.mark.parametrize("case", CASES, ids=[f"{c['written']}{' (' + c['style'] + ')' if c.get('style') else ''}" for c in CASES])
def test_a_written_form_reads_as_what_it_means(case):
    got = [_shown(f) for f in read(case["written"], case.get("style"))]
    if case.get("nothing"):
        assert got == []
    elif "numbers" in case:
        assert got == [("number", n) for n in case["numbers"]]
    elif case.get("no_date"):
        assert not any(k in ("date", "month") for k, _ in got)
    else:
        kind = next(k for k in ("number", "date", "month") if k in case)
        want = case[kind]
        assert got == [(kind, str(Decimal(want).normalize()) if kind == "number" and "." in want else want)]
        [found] = read(case["written"], case.get("style"))
        assert (found.percent, found.approximate) == (case.get("percent", False), case.get("approximate", False))
        if "measure" in case:
            assert found.measure == case["measure"]


def test_numbers_as_the_standard_spells_them_are_read():
    """The reader's number words come from the standard spelling rules (``tools/number_words.py``); here it reads a
    sample of numbers back as that standard writes them, per language: every number from 2 to 199 and three hundred
    up to two million. (10 November 2026: read by the hand-written tables, French "cent quatre-vingt" was 2 080.)"""
    cases = json.loads((Path(__file__).parent / "spelled_numbers.json").read_text(encoding="utf-8"))["cases"]
    wrong = []
    for c in cases:
        got = [int(f.value) for f in read(c["written"] + " euro") if f.kind == "number"]
        if got != [c["number"]]:
            wrong.append((c["language"], c["written"], got))
    assert len(cases) > 2000 and wrong == []


def test_positions_point_at_the_written_form():
    text = "De prijs is 1,2 miljoen euro, te betalen op 12 maart 2021."
    found = read(text)
    assert [text[f.start:f.end] for f in found] == ["1,2 miljoen", "12 maart 2021"]
    glued = "kick-off 12 March 2027Next step; twelve March two thousand and twenty-sevenNext"
    assert [glued[f.start:f.end] for f in read(glued) if f.kind == "date"] == ["12 March 2027", "twelve March two thousand and twenty-seven"]


def test_a_wrapped_text_reads_as_the_text_on_one_line():
    """Each number as the standard spells it, in a sentence wrapped at several widths as an e-mail program does, words
    cut at their hyphens included (suveryn-tracker#423)."""
    def values(text):
        return [(f.kind, f.value, f.percent, f.measure) for f in read(text)]
    cases = json.loads((Path(__file__).parent / "spelled_numbers.json").read_text(encoding="utf-8"))["cases"]
    wrong = []
    for c in cases:
        line = f"The price of the property described above is {c['written']} euro, to be paid within two weeks."
        wrong += [(width, c["written"]) for width in (25, 31, 40, 52, 65) if values(textwrap.fill(line, width, break_long_words=False)) != values(line)]
    assert wrong == []


ENDINGS = ["Apartments sold: 12", "Price: one million", "Rent: EUR 500", "Lots: one hundred", "Share: twenty", "Lots sold: Twenty", "Price: One Million", "Lots: ONE HUNDRED", "Kavels: honderd", "Prix : un million",
           "Shares: 1.200", "See article 3.2.", "The keys follow in 2027"]
OPENINGS = ["300 parking spaces are left", "Two hundred thousand euros on signing", "100 shares are sold", "Five buyers have signed", "30 days after signing",
            "Vijf kopers", "Cinq acheteurs", "200 000 euros a year", "Percent of the price: ten", "Million-euro homes: 3", "12/03/2027 is the date"]


@pytest.mark.parametrize("ending", ENDINGS)
def test_two_paragraphs_with_one_line_end_between_read_as_each_alone(ending):
    """As our readers join the paragraphs of a PDF or a slide (suveryn-tracker#423)."""
    def values(text):
        return [(f.kind, f.value, f.percent, f.measure) for f in read(text)]
    assert [o for o in OPENINGS if values(f"{ending}\n{o}") != values(ending) + values(o)] == []


@pytest.mark.parametrize("blank", ["\f", "\u2003", "\u00a0", "\u200b", "\v", ">", "> >", "\u2028", "\x1c", ".", "\ufeff", ""])
def test_a_line_that_only_looks_blank_is_read_over(blank):
    """A page break or a wide space alone on a line; the first version stopped the check on it (suveryn-tracker#423)."""
    for text in (f"{blank}\nThe price is 500,000 euros.", f"One lot.\n{blank}\nThe price is 500,000 euros.\n{blank}\n500 left", f"5\n{blank}\nTWO"):
        assert [f.value for f in read(text)][:1] == ([5] if text.startswith("5") else [500_000])


def test_a_line_end_inside_a_number_keeps_its_place_in_the_text():
    """Positions count in the text as it was given, line ends and cut words included (suveryn-tracker#423)."""
    text = "Paid:\ntwo hun-\ndred thousand euros, on 12/03/\n2027,\nthen one million\ntwo hundred thousand euros. 7 left."
    assert [text[f.start:f.end] for f in read(text)] == [
        "two hun-\ndred thousand", "12/03/\n2027", "one million\ntwo hundred thousand", "7"]


@pytest.mark.parametrize("text", ["a" * 200_000 + "\nb", " " * 200_000 + "x\ny", "\n" * 200_000, "1\n" * 50_000, "a-\n" * 50_000, "1 " + "," * 200_000 + "\n1"],
                         ids=["one word", "spaces", "line ends", "figures", "hyphens", "commas"])
def test_an_odd_text_doesnt_stall_the_reader(text):
    """Text a file may hold: one endless word, only spaces, only line ends (suveryn-tracker#423)."""
    from suveryn_harness.lines import unwrapped
    from suveryn_harness.values import number_and_word
    before = time.perf_counter()
    unwrapped(text, number_and_word)
    assert time.perf_counter() - before < 5
