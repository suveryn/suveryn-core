"""Where a line ends in a text, and whether that says anything (suveryn-tracker#423).

A text file, an e-mail or a line break in Word cuts a sentence wherever the line is full: inside an amount, a date or
a word. As in Markdown, a paragraph runs over its line ends: such a line end is only a space. It is a break at a
blank line, before an item of a list, around a row of a table or a heading, where an e-mail's quoting changes, and
where the next line opens a sentence of its own. ``values`` reads a text ``unwrapped``; ``marking`` finds blank lines,
items and rows with the same patterns. Uses nothing of the harness.
"""
from __future__ import annotations

import re
from collections.abc import Callable

_SPACE = r"[ \t\u00a0\u202f]*+"
_QUOTE = r"(?:>[ \t]?)*+"     # an e-mail's quoted lines, as deep as they go: "> > two hundred"
_END = rf"\r?\n{_QUOTE}"
_SIGN = "[-*•▪–—]"            # what opens an item of a list; a dash may also open the rest of a sentence, so not in ITEM
BLANK = re.compile(r"\n\s*\n")
ITEM = re.compile(r"\n(?=\s*(?:[-*•▪]|\d+[.)])\s)")
BEFORE_ROW = re.compile(r"\n(?=[^\n]*[|\t])")

# A word cut by a hyphen: "two hun-" / "dred thousand". Not before a capital: "Jan-" / "Mar" is no word.
_HYPHEN = re.compile(rf"(?<![^\W\d_])([^\W\d_]++)([-‐\u00ad]{_SPACE}{_END}{_SPACE})(?=([^\W\d_]+))")
# A date in figures cut after its hyphen or slash: "12/03/" / "2027". Not after a point: "article 3.2." / "30 days".
_CUT = rf"(?:{_SPACE}{_END}{_SPACE})?"
_DATE = re.compile(rf"(?<![\d.,/-])\d{{1,4}}([/-]){_CUT}\d{{1,2}}\1{_CUT}\d{{2,4}}(?!\d)")
_WRAP = re.compile(rf"(?<![ \t\u00a0\u202f]){_SPACE}{_END}{_SPACE}")
_NOT_WRAPPED = re.compile(rf"\s*(?:\n|\Z|#|[|>]|(?:{_SIGN}|\d{{1,2}}[.)])\s)")   # what the next line opens with; "000." is no item
_NUMBERED = re.compile(rf"[ \u00a0]*+(?:(?:{_SIGN}|(?:\d+\.)+\d*|(?:\d+|[^\W\d_])\))[ ]*+)?\t")  # "1.", then a tab: no row of a table
# A figure written in groups of three, so one more may follow: "EUR 1 200" / "500".
_GROUPED = re.compile(r"\d[ \u00a0\u202f]\d{3}\Z")
# A line that holds one figure and nothing else, its currency or percent sign aside: a cell of a column.
_CELL = re.compile(r"\W*+(?:[A-Z]{3}\s*+)?\d[\d.,\s]*+(?:%|[^\w\s]|[A-Z]{3})?\W*+")


def apart(texts) -> str:
    """Several texts as one, with a blank line between: the end of one never runs on into the next."""
    return "\n\n".join(texts)


def join_hyphens(text: str, two_words: Callable[[str, str], bool]) -> str:
    """``text`` with the words a line end cut in two put together again (``two_words``: see ``unwrapped``)."""
    return unwrapped(text, two_words, hyphens_only=True)[0]


def _line(text: str, at: int) -> str:
    """The line of ``text`` that holds ``at``."""
    end = text.find("\n", at)
    return text[text.rfind("\n", 0, at) + 1:len(text) if end < 0 else end]


def _quoted(line: str) -> int:
    """How deep a line of an e-mail is quoted."""
    return re.match(_QUOTE, line)[0].count(">")


def _row(line: str) -> bool:
    """Whether a line is a row of a table: a | or a tab in it, but for the tab after a clause's number."""
    numbered = _NUMBERED.match(line)
    return "|" in line or "\t" in line[numbered.end() if numbered else 0:]


def _is_wrap(text: str, a: int, z: int) -> bool:
    """Whether the line end at ``[a, z)`` is only where the line was full. Our own readers put one line end between the
    paragraphs of a PDF and of a slide, so what stands around it has to say so: a sentence goes on in lower case, or in
    capitals throughout, and a figure only when it is written in groups."""
    before, after = _line(text, a), _line(text, z)
    if not before.replace(">", " ").split() or _quoted(before) != _quoted(after) or _NOT_WRAPPED.match(text, z) or before.lstrip().startswith("#"):
        return False
    if _row(before) or _row(after):
        return False
    head, next_ = text[max(0, a - 12):a], text[z:z + 1]
    if next_.isupper():
        return text[z:z + 2].isupper() and (head[-1:].isdigit() or before.split()[-1].isupper())  # "ONE MILLION" / "TWO HUNDRED"
    if head[-1:].isdigit() and next_.isdigit():
        if text.startswith("000", z):  # written alone nowhere
            return True
        if not _GROUPED.search(head):
            return False
        following = text.find("\n", z)
        cells = [bool(_CELL.fullmatch(line)) for line in (before, after, _line(text, following + 1) if following >= 0 else "")]
        return not (cells[1] and (cells[0] or cells[2]))
    return True


def unwrapped(text: str, two_words: Callable[[str, str], bool], hyphens_only: bool = False) -> tuple[str, list[int] | None]:
    """``text`` as it reads when no line was ever full, and where each of its characters stood (None: nothing changed).
    ``two_words``: whether the halves around a hyphen are words of their own, so that the hyphen stays ("three-year")."""
    if "\n" not in text:
        return text, None
    edits: dict[int, tuple[int, str]] = {}
    for m in _HYPHEN.finditer(text):
        if m[3][0].islower() or m[1][-1].isupper():
            edits[m.start(2)] = m.end(2), "-" if two_words(m[1], m[3]) else ""
    if not hyphens_only:
        for m in _DATE.finditer(text):
            edits.update((m.start() + w.start(), (m.start() + w.end(), "")) for w in _WRAP.finditer(m[0]))
        for m in _WRAP.finditer(text):
            if _is_wrap(text, m.start(), m.end()):
                edits.setdefault(m.start(), (m.end(), " "))
    if not edits:
        return text, None
    out: list[str] = []
    at: list[int] = []
    p = 0
    for a in sorted(edits):
        if a < p:
            continue  # the line end of a hyphen already taken out
        z, put = edits[a]
        out += [text[p:a], put]
        at += [*range(p, a), *[a] * len(put)]
        p = z
    out.append(text[p:])
    at += range(p, len(text))
    return "".join(out), at
