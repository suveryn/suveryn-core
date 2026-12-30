"""Whether a person wrote what is about to be stored as theirs (suveryn-tracker#439; rule 4 of the decision on safe
model use, docs/architecture.md §4, invariant 16).

A model places a person's words on a playbook's facts (``facts.map_answer``). It can add a value nobody gave, also one a
document planted, as it is shown what each fact says now. So a value is kept only when every part of it is in the
person's words, in the same order (``said``): its amounts, numbers and dates by what they mean (``values.read``), every
other word as written. What the fact says now plays no part. In doubt it says no, and the person is asked again.

It looks for words, not for what a sentence means: "the price is not EUR 415,000" still allows EUR 415,000, and two
names in one message can be mixed into a third. Nor does it know every way to write less than an amount, or another
currency. The thread shows what was taken, and a person confirms every fact.
"""

from __future__ import annotations

import json
import re
import unicodedata
from pathlib import Path
from typing import NamedTuple

from .language import NUMBER_WORDS, any_of, fold, table, together, words
from .values import Found, read
from suveryn_limits import limits

_SCALES = {**together(NUMBER_WORDS, "scales"), **table("figure_scales")}
_FILE = json.loads((Path(__file__).parent / "lang" / "currencies.json").read_text(encoding="utf-8"))
# Every currency a person may write, with its code: Unicode CLDR's (tools/currencies.py), and the harness's own words,
# signs and codes for the three it reads everywhere.
_MONEY = {**_FILE["currencies"], "eur": "EUR", "€": "EUR", "usd": "USD", "us$": "USD", "$": "USD", "gbp": "GBP", "£": "GBP", **table("currencies")}
_ANY_MONEY = rf"(?<![^\W_])(?i:{any_of(_MONEY)})(?![^\W_])"
# After a number, whatever is a currency counts as one; before it too, but for a name ("voor Bob 5.000"). Elsewhere in a message ("the price in dollars is") an ordinary
# word or a name doesn't: "ils", "Frank Peeters".
_MONEY_AFTER = re.compile(rf"\s*\(?({_ANY_MONEY})")
_PLAIN = {w for w in _MONEY if w not in _FILE["also_words"]}
_MONEY_BEFORE = re.compile(rf"((?<![^\W_])(?:(?i:{any_of(_PLAIN)})|{any_of([w for a in _FILE['also_words'] for w in (a, a.upper())])}))[\s:(]*$")
_MONEY_ELSEWHERE = re.compile(rf"(?<![^\W_])(?:{any_of([*_PLAIN, *(w.upper() for w in _PLAIN)])}|(?i:{any_of(w for w in _PLAIN if ' ' in w)}))(?![^\W_])")
_GLUED = re.compile(r"(?<=\d)(?=[^\W\d_])|(?<=[^\W\d_])(?=\d)")  # "415.000EUR", "EUR415.000"
# A part of a longer figure or code ("1.2M", "BE68") is no number of its own.
_PART_BEFORE, _PART_AFTER = re.compile(r"[^\W_]$|\d[.,]$"), re.compile(r"[^\W_]|[.,]\d")
# What makes an amount another one than its number reads: "400 k", "half of 415,000", "a few hundred thousand"; with a
# scale word ("million") any half in the same clause, and no count before it ("some million").
_SHORT = re.compile(rf"\s*{any_of(words('scales_short'))}(?![^\W_]|\.[^\W_])", re.IGNORECASE)  # not the Dutch "415.000 k.k."
_SCALE = re.compile(rf"(?<![^\W_]){any_of(k for k, n in _SCALES.items() if n >= 1000)}(?![^\W_])")
_COUNTED = re.compile(rf"(?:\d|(?<![^\W_]){any_of([*words('one'), *words('articles')])})[\s-]*$")
_PART_WORD = rf"(?:(?<![^\W_]){any_of(words('fractions'))}(?![^\W_])|[¼-¾⅐-⅞]|\d/\d)"
_PART_ANYWHERE = re.compile(_PART_WORD)
_PART_RIGHT_BEFORE = re.compile(rf"{_PART_WORD}(?:[\s-]+|[dl]['’])(?:{any_of([*words('part_of'), *words('one'), *words('articles')])}\s+){{0,2}}$|\d/$")
_PART_RIGHT_AFTER = re.compile(r"\s*(?:[¼-¾⅐-⅞]|\d/\d)")
_AND_A_HALF = re.compile(rf"\s+{any_of(words('joins'))}\s+(?:{any_of(words('one'))}\s+)?{any_of(words('fractions'))}(?![^\W_])")
_CLAUSE = re.compile(r"[,;:!?()\n]|\.(?=\s|$)")
# A minus sign: against its figure, or the sign made for it (U+2212), or in words. A dash with a space after it opens a
# list's item or joins two clauses.
_DASH = "[-\u2010-\u2015]"
_MINUS = re.compile(rf"(?:(?:^|(?<=[\s(])){_DASH}|\u2212\s?|(?<![^\W_]){any_of(words('minus'))}\s+)$")
_MINUS_AFTER_MONEY = re.compile(rf"{_DASH}$")
_TOKEN = re.compile(r"[^\W_]+|[%‰]|[^\w\s]")


_NEAR = limits.facts.beside_number_chars


class _Number(NamedTuple):
    """A number as it stands in a text. ``unit``: a currency's code, "percent", None when nothing is written, or
    "unclear" when it isn't the amount it reads as."""

    value: object
    unit: str | None
    minus: bool


class _Said(NamedTuple):
    parts: list    # numbers, dates (kind, value) and folded words, in order
    foreign: bool  # another currency than the euro is written somewhere, beside no number


def _folded(text: str) -> str:
    """The text without accents, its capitals kept, each letter in its place."""
    return "".join(b if len(b := "".join(c for c in unicodedata.normalize("NFKD", a) if not unicodedata.combining(c))) == 1 else a
                   for a in unicodedata.normalize("NFC", text))


def _code(money: str) -> str:
    return _MONEY.get(" ".join(money.lower().split()), "unclear")


def _apart(text: str) -> str:
    """A currency glued to its figure, set apart from it."""
    for m in reversed(list(_GLUED.finditer(text))):
        i = m.start()
        before = _MONEY_BEFORE.search(text[max(0, i - _NEAR):i])
        if _MONEY_AFTER.match(text[i:i + _NEAR]) or (before and before.end(1) == len(before.string)):
            text = text[:i] + " " + text[i:]
    return text


def _tokens(text: str) -> list[str]:
    """The words of a text, and the signs that change what a figure is: a percent mark, a currency's."""
    return [fold(t) for t in _TOKEN.findall(text) if t[0].isalnum() or t in "%‰" or _money_sign(t)]


def _money_sign(c: str) -> bool:
    return unicodedata.category(c[0]) == "Sc" and c != "€"


def _unclear(text: str, start: int, end: int) -> bool:
    """Whether the number at ``[start, end)`` is written as something else than it reads."""
    before, after = text[max(0, start - _NEAR):start].lower(), text[end:end + _NEAR].lower()
    small = len(re.findall(r"\d", text[start:end])) < 4  # "two and a half", not "415.000 and half is paid later"
    if small and _AND_A_HALF.match(after) or _SHORT.match(after) or _PART_RIGHT_BEFORE.search(before) or _PART_RIGHT_AFTER.match(after):
        return True
    scale = _SCALE.search(fold(text[start:end]))
    if not scale:
        return False
    if scale.start() == 0 and _SCALES[scale[0]] >= 10**6 and not _COUNTED.search(before):
        return True
    clause = _CLAUSE.split(before)[-1] + " | " + _CLAUSE.split(after)[0]
    return bool(_PART_ANYWHERE.search(clause))


def _number(text: str, f: Found, free: int) -> tuple[_Number, int, int]:
    """The number ``f`` with its sign and unit, and where all of it stands; before ``free`` is another number's."""
    start, end, minus = f.start, f.end, False
    unit = "percent" if f.percent else "unclear" if _unclear(text, start, end) else None
    for _ in range(2):  # "-€5,000" and "€-5,000"
        since = max(free, start - _NEAR)
        before = text[since:start]
        if unit is None and (m := _MONEY_BEFORE.search(before)):
            unit, start = _code(m[1]), since + m.start(1)
        elif not minus and (m := _MINUS.search(before.lower()) or (_MINUS_AFTER_MONEY.search(before) if _MONEY_BEFORE.search(before[:-1]) else None)):
            minus, start = True, since + m.start()
    if unit is None and (m := _MONEY_AFTER.match(text, end)):
        unit, end = _code(m[1]), m.end(1)
    return _Number(f.value, unit, minus), start, end


def _read(text: str, whole: bool = False) -> _Said:
    """``whole``: the person's words, of which a currency beside a number is also given as the word it is ("Kerkstraat 14
    Frank Peeters")."""
    text = _apart(_folded(text))
    parts: list = []
    at, foreign = 0, False

    def rest(until: int) -> None:
        nonlocal foreign
        between = text[at:until]
        parts.extend(_tokens(between))
        foreign |= any(_code(m[0]) != "EUR" for m in _MONEY_ELSEWHERE.finditer(between)) or any(map(_money_sign, between))

    for f in read(text):
        if f.start < at:
            continue
        if f.kind != "number":
            rest(f.start)
            parts.append((f.kind, f.value))
            at = f.end
            continue
        if not f.words and _PART_BEFORE.search(text[max(0, f.start - 2):f.start]) or _PART_AFTER.match(text, f.end):
            continue  # its characters are a word of the rest, as written
        part, start, end = _number(text, f, at)
        rest(max(at, start))
        parts += [*_tokens(text[start:f.start]), part, *_tokens(text[f.end:end])] if whole else [part]
        at = end
    rest(len(text))
    return _Said(parts, foreign)


def _same(part: object, written: object, kind: str, foreign: bool) -> bool:
    """Whether a part of the value is that part of the person's words. A currency the value names is the one written, and
    none written is the euro; for an amount the value has to name another currency when it is another."""
    if not (isinstance(part, _Number) and isinstance(written, _Number)):
        return type(part) is type(written) and part == written
    if (part.value, part.minus) != (written.value, written.minus) or "unclear" in (part.unit, written.unit) and kind in ("amount", "number"):
        return False
    elsewhere = written.unit is None and foreign  # "the price in dollars is 415,000"
    if part.unit is None:
        return written.unit in (None, "EUR") and not elsewhere if kind == "amount" else written.unit != "percent"
    return part.unit == (written.unit or ("unclear" if elsewhere else "EUR"))


def theirs(values: dict[str, str], text: str, kinds: dict[str, str]) -> dict[str, str]:
    """Of the values placed on facts (by id), those that are the person's: every part of each is in their words ``text``,
    in the same order. A date (``kinds``: a fact's kind) has to be whole ("15 February" is none), and an amount has to
    give an amount ("400k", "5%" and "half a million" don't)."""
    written = _read(text, whole=True)
    return {fact: value for fact, value in values.items() if _said(value, written, kinds.get(fact, "text"))}


def said(value: str, text: str, kind: str = "text") -> bool:
    """``theirs`` for one value."""
    return bool(theirs({"": value}, text, {"": kind}))


def _said(value: str, written: _Said, kind: str) -> bool:
    given = _read(value)
    if not given.parts:
        return False
    at = iter(written.parts)
    if not all(any(_same(p, w, kind, written.foreign) for w in at) for p in given.parts):
        return False
    if kind == "date":
        return any(isinstance(p, tuple) and p[0] == "date" for p in given.parts)
    if kind == "amount":
        return any(isinstance(p, _Number) and p.unit not in ("percent", "unclear") for p in given.parts)
    return True
