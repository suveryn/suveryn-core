"""Exact arithmetic in grounded answers: the model chooses the figures, the server computes.

Language models make arithmetic mistakes, and a wrong total in a notarial answer is worse than
none. So the model never calculates itself: it writes a calculation as a marker,
``[[calc: 6.507,11 + 6.417,42]]``, with every figure copied exactly as the excerpts write it. The
server computes it exactly, with fractions of whole numbers of any length (no floating-point error, no
limit on the digits; only the result is rounded, once) and replaces the marker with
``6.507,11 + 6.417,42 = 12.924,53``, in the number style of the figures. Each figure is checked
against the excerpts; one that doesn't appear there is reported, so the reader knows to check it.

Supported: + - * / (also × and ÷), parentheses and signs. The expression is parsed by a small
recursive-descent parser; nothing is ever passed to ``eval``.

Number styles: "6.507,11" (comma decimal, as in Belgian documents), "6,507.11" (point decimal),
"6 507,11" (space grouping) and plain "6507.11". Every figure must be well formed in the one style
the calculation uses; mixed styles ("1.5 + 2,25") and figures that could be read either way (only
"1.250" and "3.000") are refused rather than guessed. Whole-number calculations take the decimal
separator the sources mostly use.

Rounding: sums and differences keep the decimals of the most precise figure (exact). Products keep
every decimal of the exact result, up to 6. Divisions are rounded half up to at least 2 decimals; a
division inside a longer calculation stays a fraction until then, so nothing is lost on the way.
Figures are checked against the passages the answer cites, as whole numbers: "2.500,00" is not
"found" inside "12.500,00".
"""

import re
from dataclasses import dataclass, field
from fractions import Fraction

from .lines import apart
from .messages import message as msg
from .schemas import Calculation
from .values import Style, figure_value, read
from suveryn_limits import limits

CALC = re.compile(r"\[\[\s*calc\s*:\s*(.*?)\s*\]\]", re.DOTALL | re.IGNORECASE)
NUMBER = re.compile(r"\d+(?:[.,   ]\d+)*")
GROUPING_SPACES = "   "
CONSTANTS = {"100"}  # the factor of a percentage ("a / (a + b) * 100"), not a figure from a document
MAX_MARKER = limits.answer.calculation_marker_chars
MAX_PRODUCT_PLACES = limits.answer.product_decimal_places


class CalcError(ValueError):
    """The calculation can't be done: syntax, ambiguous number style, or division by zero. ``code`` is its code in
    the registry of messages (``messages.json``, ``calc.*``), which the screen words in its reader's language; the
    message is English, for developers."""

    def __init__(self, message: str, code: str = "calc.unreadable"):
        super().__init__(message)
        self.code = msg(code)["code"]  # a listed code, or a programming error


def _decimal_separator(figures: list[str]) -> str | None:
    """"," or "." as the decimal separator these figures use, or None if they have no decimals at all.

    Raises ``CalcError`` when a figure such as "1.250" could be read either way.
    """
    for f in figures:
        if "." in f and "," in f:
            return "," if f.rfind(",") > f.rfind(".") else "."
    for sep, other in ((",", "."), (".", ",")):
        if any(re.search(rf"\{sep}\d{{1,2}}$", f) or f.count(other) > 1 for f in figures):
            return sep
    if any(re.search(r"[.,]\d{3}$", f) or re.search(r"[.,]\d{4,}$", f) for f in figures):
        raise AmbiguousSeparator("the figures don't show which separator is the decimal one", "calc.decimal_separator_unclear")
    return None


def failed_marker(expression: str) -> str:
    """What the answer shows where a calculation couldn't be done: the calculation and a question mark, no words, so
    it reads the same in every language; the note under the answer says why in the reader's (the calculation's ``code``)."""
    return f"{expression} = ?"


class AmbiguousSeparator(CalcError):
    """A figure such as "28.848" reads either way, and the other figures don't say which."""


def _check_style(figure: str, sep: str | None) -> None:
    """Raise ``CalcError`` unless the figure is well formed in the chosen style.

    Allowed: plain digits with an optional decimal part, or groups of three digits separated by
    the style's grouping character (or a space) with an optional decimal part.
    """
    group = re.escape(("." if sep == "," else ",") if sep else "") + GROUPING_SPACES
    decimals = rf"(?:{re.escape(sep)}\d+)?" if sep else ""
    if not re.fullmatch(rf"\d+{decimals}|\d{{1,3}}(?:[{group}]\d{{3}})+{decimals}", figure):
        raise CalcError(f"{figure} doesn't match the number style of the other figures", "calc.number_styles_mixed")


def _to_number(figure: str, sep: str | None) -> Fraction:
    """The figure's exact value: a fraction of two whole numbers, whatever its length."""
    s = re.sub(f"[{GROUPING_SPACES}]", "", figure)
    if sep:
        s = s.replace("." if sep == "," else ",", "").replace(sep, ".")
    return Fraction(s)


def _format(value: Fraction, places: int, sep: str | None, grouping: str | None) -> str:
    """The result in the figures' own style: same decimal separator, grouping and number of decimals. Rounded
    half up (away from zero) to ``places`` decimals, in whole numbers: the one rounding of a calculation."""
    scaled = abs(value) * 10 ** places
    units = (2 * scaled.numerator + scaled.denominator) // (2 * scaled.denominator)
    whole, frac = divmod(units, 10 ** places)
    sign = "-" if value < 0 and units else ""  # what rounds to zero has no sign
    digits = f"{whole:,}".replace(",", grouping) if grouping else str(whole)
    return sign + digits + ((sep or ".") + f"{frac:0{places}d}" if places else "")


def _exact_decimals(value: Fraction) -> int:
    """How many decimals a product of decimal figures has, written out in full (its denominator is 2s and 5s only)."""
    twos = fives = 0
    d = value.denominator
    while d % 2 == 0:
        d, twos = d // 2, twos + 1
    while d % 5 == 0:
        d, fives = d // 5, fives + 1
    return max(twos, fives)


class _Parser:
    """expr := term (('+'|'-') term)* ; term := factor (('*'|'/') factor)* ; factor := ('+'|'-') factor | NUMBER | '(' expr ')'."""

    def __init__(self, tokens: list[tuple[str, Fraction | str]]):
        self.tokens, self.i = tokens, 0

    def parse(self) -> Fraction:
        value = self.expr()
        if self.i != len(self.tokens):
            raise CalcError("unexpected text in the calculation")
        return value

    def _peek(self):
        return self.tokens[self.i][1] if self.i < len(self.tokens) else None

    def expr(self) -> Fraction:
        value = self.term()
        while self._peek() in ("+", "-"):
            op = self.tokens[self.i][1]
            self.i += 1
            value = value + self.term() if op == "+" else value - self.term()
        return value

    def term(self) -> Fraction:
        value = self.factor()
        while self._peek() in ("*", "/"):
            op = self.tokens[self.i][1]
            self.i += 1
            right = self.factor()
            if op == "/" and right == 0:
                raise CalcError("division by zero", "calc.division_by_zero")
            value = value * right if op == "*" else value / right
        return value

    def factor(self) -> Fraction:
        if self.i >= len(self.tokens):
            raise CalcError("the calculation is incomplete")
        kind, tok = self.tokens[self.i]
        self.i += 1
        if kind == "num":
            return tok
        if tok in ("+", "-"):
            value = self.factor()
            return value if tok == "+" else -value
        if tok == "(":
            value = self.expr()
            if self._peek() != ")":
                raise CalcError("a bracket is not closed")
            self.i += 1
            return value
        raise CalcError("unexpected text in the calculation")


def evaluate(expression: str, default_sep: str | None = None,
             written: list[tuple[str, str | None]] | None = None) -> tuple[str, list[str], list[str]]:
    """Compute an expression; return the formatted result and the figures it used, as written.

    ``default_sep`` is the decimal separator to use for the result when no figure has decimals
    (``CalcRewriter`` takes it from the sources). Raises ``CalcError`` for anything it can't do
    unambiguously; no other exception escapes.

    A figure that reads either way ("28.848") is read in the style of the documents that write it
    (``written``: each passage's text with its document's ``decimal_style``): every such figure must be in a
    passage, the documents writing them must agree on one style, and a "mixed" document says nothing either
    way. The figures read that way are returned as ``read_as``. Where no document settles it, the calculation is
    still made when both readings give the same result: a part of a whole ("250.000 / 750.000 * 100") is the same
    percentage whether its figures are thousands or decimals (suveryn-tracker#112). Otherwise it is refused.
    """
    try:
        try:
            return (*_evaluate(expression, default_sep), [])
        except AmbiguousSeparator:
            return _as_the_documents_write(expression, default_sep, written or [])
    except AmbiguousSeparator:
        same = _the_same_either_way(expression, default_sep)
        if same is None:
            raise
        return (*same, [])
    except CalcError:
        raise
    except (ArithmeticError, ValueError) as e:  # a safety net: a figure Python can't read, a result it can't write out
        raise CalcError("the calculation can't be done") from e
    except RecursionError:  # brackets or signs nested hundreds deep (text in a document could ask for it)
        raise CalcError("the calculation is nested too deeply") from None


def _the_same_either_way(expression: str, default_sep: str | None) -> tuple[str, list[str]] | None:
    """The result when reading the figures with a decimal comma and with a decimal point gives one value; else None.
    It is written as for whole numbers (the figures read as thousands), with the sources' decimal separator."""
    try:
        if _value(expression, ",") != _value(expression, "."):
            return None
        figures = re.findall(NUMBER.pattern, _plain(expression))
        grouped_by = "." if any("." in f for f in figures) else ","
        whole = "," if grouped_by == "." else "."          # the reading in which the figures are whole numbers
        result, used = _evaluate(expression, default_sep, forced=whole)
        if default_sep in (",", ".") and default_sep != whole:
            result = result.translate(str.maketrans(",.", ".,"))
        return result, used
    except (CalcError, ArithmeticError, ValueError, RecursionError):
        return None


def _value(expression: str, forced: str) -> Fraction:
    """The expression's value with ``forced`` as the decimal separator of every figure."""
    expression = _plain(expression)
    tokens = []
    for m in re.finditer(rf"{NUMBER.pattern}|[-+*/()]|\S", expression):
        tok = m.group(0).strip()
        if NUMBER.fullmatch(tok):
            _check_style(tok, forced)
            tokens.append(("num", _to_number(tok, forced)))
        elif tok in "+-*/()":
            tokens.append(("op", tok))
        else:
            raise CalcError(f"unexpected text in the calculation: {tok!r}")
    return _Parser(tokens).parse()


def _plain(expression: str) -> str:
    expression = expression.replace("×", "*").replace("÷", "/").replace("−", "-")
    return re.sub(r"\b(EUR|USD|GBP)\b|[€$£]", " ", expression)  # a currency next to a figure is fine


def _as_the_documents_write(expression: str, default_sep: str | None,
                            written: list[tuple[str, str | None]]) -> tuple[str, list[str], list[str]]:
    """A figure that reads either way, read in the style of the documents that write it: every such figure must be
    in a passage and the documents writing them must agree on one style. Raises when that doesn't settle it."""
    unsettled = AmbiguousSeparator("the figures don't show which separator is the decimal one", "calc.decimal_separator_unclear")
    ambiguous = [f for f in re.findall(NUMBER.pattern, expression) if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+|\d+[.,]\d{4,}", f)]
    styles: set[str] = set()
    for f in ambiguous:
        where = [style for text, style in written if found_in(f, text)]
        if not where:
            raise unsettled  # not written in the excerpts: the model's figure, not a document's
        styles |= {style for style in where if style in ("comma", "point")}
    if len(styles) != 1:  # no document settles it, or two disagree
        raise unsettled
    return (*_evaluate(expression, default_sep, forced="," if styles == {"comma"} else "."), ambiguous)


def _evaluate(expression: str, default_sep: str | None, forced: str | None = None) -> tuple[str, list[str]]:
    expression = _plain(expression)
    figures: list[str] = []
    raw: list[tuple[str, str]] = []
    for m in re.finditer(rf"{NUMBER.pattern}|[-+*/()]|\S", expression):
        tok = m.group(0).strip()
        if NUMBER.fullmatch(tok):
            figures.append(tok)
            raw.append(("num", tok))
        elif tok in "+-*/()":
            raw.append(("op", tok))
        else:
            raise CalcError(f"unexpected text in the calculation: {tok!r}")
    if not figures:
        raise CalcError("the calculation has no figures", "calc.no_figures")
    sep = forced or _decimal_separator(figures)
    for f in figures:
        _check_style(f, sep)
    tokens = [(k, _to_number(v, sep)) if k == "num" else (k, v) for k, v in raw]
    value = _Parser(tokens).parse()
    decimals = [len(f.rsplit(sep, 1)[1]) if sep and sep in f else 0 for f in figures]
    places = max(decimals)
    if "*" in expression and "/" not in expression:  # after a division the result is rounded anyway
        places = max(places, min(_exact_decimals(value), MAX_PRODUCT_PLACES))
    if "/" in expression:
        places = max(places, 2)
    thousands = ("." if sep == "," else ",") if sep else None
    grouping = next((g for g in (thousands, *GROUPING_SPACES) if g and any(g in f for f in figures)), None)
    return _format(value, places, sep or default_sep, grouping), figures


def found_in(figure: str, source: str) -> bool:
    """True if the figure occurs in the source as a whole number, not as part of a longer one."""
    fig = re.escape(_normalise(figure))
    return re.search(rf"(?<![\d.,]){fig}(?!\d|[.,]\d)", _normalise(source)) is not None


def held_by(figure: str, source: str, style: Style = None) -> bool:
    """True if the source holds the figure: as written, or by value in another notation ("412.500,00" for a
    passage's "412 500,00", read by ``values``, the harness's one reader). ``style``: how the calculation's figures
    write decimals."""
    if found_in(figure, source):
        return True
    value = figure_value(figure, style)
    return value is not None and any(f.kind == "number" and f.value == value for f in read(source, style))


def _sources_separator(source: str) -> str:
    """The decimal separator the sources mostly use ("," for most Belgian documents): a whole-number calculation's
    result is written with it."""
    return "," if len(re.findall(r"\d,\d{2}\b", source)) >= len(re.findall(r"\d\.\d{2}\b", source)) else "."


def _normalise(text: str) -> str:
    return re.sub(rf"[{GROUPING_SPACES}]+", " ", text)


@dataclass
class CalcRewriter:
    """Replaces ``[[calc: …]]`` markers in streamed answer text with their computed result.

    ``feed`` returns the text that is safe to show now; text from an unfinished "[[" is held
    back until its "]]" arrives (or ``MAX_MARKER`` characters pass). Call ``flush`` at the end,
    then ``check_figures`` with the passages the answer cites. ``source`` (all passages given)
    sets the decimal separator for whole-number results; ``written`` (each passage with its document's
    ``decimal_style``) reads a figure that reads either way as its documents write it.
    """

    source: str
    written: list[tuple[str, str | None]] = field(default_factory=list)
    calculations: list[Calculation] = field(default_factory=list)
    _pending: str = ""
    _figures: list[list[str]] = field(default_factory=list)
    _styles: list[Style] = field(default_factory=list)  # per calculation: how its figures write decimals

    def feed(self, text: str) -> str:
        self._pending += text
        out = []
        while True:
            start = self._pending.find("[[")
            if start == -1:
                keep = 1 if self._pending.endswith("[") else 0  # may become "[["
                out.append(self._pending[:len(self._pending) - keep])
                self._pending = self._pending[len(self._pending) - keep:]
                break
            out.append(self._pending[:start])
            self._pending = self._pending[start:]
            end = self._pending.find("]]")
            if end == -1 or end > MAX_MARKER:
                if len(self._pending) > MAX_MARKER:
                    out.append(self._pending[:2])
                    self._pending = self._pending[2:]
                    continue
                break
            marker, self._pending = self._pending[:end + 2], self._pending[end + 2:]
            out.append(self._replace(marker))
        return "".join(out)

    def flush(self) -> str:
        rest, self._pending = self._pending, ""
        return rest

    def _replace(self, marker: str) -> str:
        m = CALC.fullmatch(marker)
        if not m:
            return marker
        expression = " ".join(m.group(1).split())
        try:
            result, figures, read_as = evaluate(expression, _sources_separator(self.source), self.written)
        except CalcError as e:
            self.calculations.append(Calculation(expression=expression, result=None, error=str(e), code=e.code))
            self._figures.append([])
            self._styles.append(None)
            return failed_marker(expression)
        self.calculations.append(Calculation(expression=expression, result=result, read_as=read_as,
                                             read_with=("," if "." in read_as[0] else ".") if read_as else None))
        self._figures.append(list(dict.fromkeys(figures)))
        try:
            sep = _decimal_separator(figures)
        except AmbiguousSeparator:
            sep = self.calculations[-1].read_with
        self._styles.append("comma" if sep == "," else "point" if sep == "." else None)
        return f"{expression} = {result}"

    def cite_figures(self, answer: str, passages: list[str], cited: set[int]) -> str:
        """Add ``[n]`` markers after each calculation result for figures no cited passage holds.

        ``passages`` are all passages the model was given (``[n]`` is ``passages[n-1]``), ``cited``
        the numbers the answer already cites. For each figure missing from the cited passages, the
        fewest passages that hold them are added, so every figure of a calculation can be checked
        at its source. A figure in none of the passages gets no marker and stays reported by
        ``check_figures``. Run on the complete answer, before ``check_figures``.
        """
        pos = 0
        for calc, figures, style in zip(self.calculations, self._figures, self._styles, strict=True):
            if calc.result is None:
                continue
            shown = f"{calc.expression} = {calc.result}"
            at = answer.find(shown, pos)
            if at == -1:
                continue
            pos = at + len(shown)
            covered = apart(passages[n - 1] for n in cited)
            missing = [f for f in figures if f not in CONSTANTS and not held_by(f, covered, style)]
            holders = {n: {f for f in missing if held_by(f, p, style)} for n, p in enumerate(passages, 1)}
            added: list[int] = []
            while missing:
                n = max(holders, key=lambda k: (len(holders[k] & set(missing)), -k), default=None)
                if n is None or not holders[n] & set(missing):
                    break  # the rest is in no passage
                added.append(n)
                missing = [f for f in missing if f not in holders[n]]
            if added:
                markers = "".join(f"[{n}]" for n in sorted(added))
                answer = answer[:pos] + " " + markers + answer[pos:]
                pos += len(markers) + 1
                cited = cited | set(added)
        return answer

    def check_figures(self, cited_sources: list[str]) -> list[Calculation]:
        """Fill in ``figures_not_in_sources`` against the passages the answer cites; return the calculations."""
        text = apart(cited_sources)
        for calc, figures, style in zip(self.calculations, self._figures, self._styles, strict=True):
            calc.figures_not_in_sources = [f for f in figures if f not in CONSTANTS and not held_by(f, text, style)]
        return self.calculations
