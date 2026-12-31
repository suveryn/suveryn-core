"""Arithmetic in grounded answers: the model chooses the figures, the server computes.

Language models make arithmetic mistakes, and a wrong total in a notarial answer is worse than none. So the model
never calculates itself: it calls the calculator (``tools.CALCULATE``, suveryn-tracker#403) with a calculation such
as ``6.507,11 + 6.417,42``, every figure copied exactly as the excerpts write it. The server reads it (``formula``), has
LibreOffice Calc compute it (``spreadsheet``) and gives back ``6.507,11 + 6.417,42 = 12.924,53``, in the number style of
the figures. The model writes its answer from that, and the server sees to it that the result the reader gets is its own
(``Calculator.write_into``). Each figure and date of a calculation is checked against the excerpts; one that doesn't
appear there is reported, so the reader knows to check it.

This module is what a spreadsheet doesn't do: read a figure as a document writes it, refuse one that could mean two
things, write the result the same way, and find each figure's source.

Number styles: "6.507,11" (comma decimal, as in Belgian documents), "6,507.11" (point decimal),
"6 507,11" (space grouping) and plain "6507.11". Every figure must be well formed in the one style
the calculation uses; mixed styles ("1.5 + 2,25") and figures that could be read either way (only
"1.250" and "3.000") are refused rather than guessed. Whole-number calculations take the decimal
separator the sources mostly use.

Digits: a spreadsheet keeps 15 of a number, enough for 9.999.999.999.999,99. A calculation whose figures or result need
more is refused. The steps in between aren't seen: two nearly equal amounts subtracted, or a percentage of an amount above a
billion, can end a cent off when the exact result lies right between two cents, and more when a tiny difference is then multiplied,
as in any spreadsheet. Sums and differences keep the decimals of the most precise figure;
products, powers and percentages keep the decimals the result has, up to 6; divisions, averages and loans are rounded
half up to at least 2, a root, a sine or a logarithm under 10 to at most 4. Only the result is rounded, once: a rounded result is added to another amount as money is,
but multiplied or divided only by its name (R1), which stands for the calculation it came from (``Calculator.run``).
Figures are checked against the passages the answer cites, as whole numbers: "2.500,00" is not
"found" inside "12.500,00".
"""

import re
from dataclasses import dataclass, field, replace
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction

from . import formula, spreadsheet
from .formula import GROUPING_SPACES, NUMBER, Formula
from .lines import apart
from .messages import message as msg
from .schemas import Calculation
from .values import Found, Style, figure_value, read
from suveryn_limits import limits

FINE_PLACES = limits.answer.fine_decimal_places
ADDING = {"SUM", "MIN", "MAX"}  # the functions that neither multiply nor divide
CONSTANTS = {"100"}  # the factor of a percentage ("a / (a + b) * 100"), not a figure from a document
MAX_PRODUCT_PLACES = limits.answer.product_decimal_places
SPREADSHEET_DIGITS = limits.answer.calculator_figure_chars  # what a spreadsheet keeps of a number
SAME = Decimal("1e-12")  # two results of one calculation that differ by no more than their last digits


class CalcError(ValueError):
    """The calculation can't be done: syntax, ambiguous number style, or division by zero. ``code`` is its code in
    the registry of messages (``messages.json``, ``calc.*``), which the screen words in its reader's language; the
    message is English, for developers."""

    def __init__(self, message: str, code: str = "calc.unreadable"):
        super().__init__(message)
        self.code = msg(code)["code"]  # a listed code, or a programming error


_FRACTION = re.compile(r"0[.,]\d+")  # "0.5": no thousands begin with a zero, so it reads one way in either style


def _decimal_separator(figures: list[str]) -> str | None:
    """"," or "." as the decimal separator these figures use, or None if they have no decimals at all.

    Raises ``CalcError`` when a figure such as "1.250" could be read either way.
    """
    others = [f for f in figures if not _FRACTION.fullmatch(f)]
    if len(others) < len(figures) and (sep := _decimal_separator(others)):
        return sep  # "0.5 * 25,00": the amounts say how amounts are written
    for f in figures:
        if "." in f and "," in f:
            return "," if f.rfind(",") > f.rfind(".") else "."
    for sep, other in ((",", "."), (".", ",")):
        if any(re.search(rf"\{sep}\d{{1,2}}$", f) or f.count(other) > 1 for f in figures):
            return sep
    if any(re.search(r"[.,]\d{3}$", f) for f in figures):
        raise AmbiguousSeparator("the figures don't show which separator is the decimal one", "calc.decimal_separator_unclear")
    # a rate's four or more decimals ("40,3399") settle it only when no other figure reads either way ("1.250")
    return next((f[-len(m[0])] for f in figures if (m := re.search(r"[.,]\d{4,}$", f))), None)


def failed_marker(expression: str) -> str:
    """How a calculation that couldn't be done is written: the calculation and a question mark, no words, so it reads
    the same in every language; the note under the answer says why in the reader's (the calculation's ``code``)."""
    return f"{expression} = ?"


class AmbiguousSeparator(CalcError):
    """A figure such as "31.256" reads either way, and the other figures don't say which."""


def _check_style(figure: str, sep: str | None) -> None:
    """Raise ``CalcError`` unless the figure is well formed in the chosen style.

    Allowed: plain digits with an optional decimal part, or groups of three digits separated by
    the style's grouping character (or a space) with an optional decimal part.
    """
    group = re.escape(("." if sep == "," else ",") if sep else "") + GROUPING_SPACES
    decimals = rf"(?:{re.escape(sep)}\d+)?" if sep else ""
    if not re.fullmatch(rf"\d+{decimals}|\d{{1,3}}(?:[{group}]\d{{3}})+{decimals}", figure):
        raise CalcError(f"{figure} doesn't match the number style of the other figures", "calc.number_styles_mixed")


def _to_number(figure: str, sep: str | None) -> str:
    """The figure as the calculator takes it, "412500.00". Raises ``CalcError`` when it isn't well formed in the style, or
    has more digits than a spreadsheet keeps."""
    if _FRACTION.fullmatch(figure):
        sep = figure[1]
    _check_style(figure, sep)
    s = re.sub(f"[{GROUPING_SPACES}]", "", figure)
    if sep:
        s = s.replace("." if sep == "," else ",", "").replace(sep, ".")
    if len(s.replace(".", "").lstrip("0")) > SPREADSHEET_DIGITS:
        raise CalcError("the figures are too long for the calculator", "calc.too_long")
    return s


def _format(value: Decimal, sep: str | None, grouping: str | None) -> str:
    """A rounded result in the figures' own style: same decimal separator and grouping."""
    whole, _, decimals = f"{abs(value):{',' if grouping else ''}f}".partition(".")
    sign = "-" if value < 0 else ""  # what rounds to zero has no sign
    return sign + whole.replace(",", grouping or "") + ((sep or ".") + decimals if decimals else "")


@dataclass(frozen=True)
class Result:
    """A calculation's result in the figures' own style, its value (a date as day, month and year), the figures it used
    as written, and those that read either way and were read as their documents write them."""

    text: str
    value: "Value"
    figures: list[str]
    read_as: list[str] = field(default_factory=list)
    read_with: str | None = None  # the decimal separator those were read with
    rounded: bool = False  # the value has more decimals than the text
    exact: Decimal | None = None  # the value as computed; a percentage's, the number before its sign


Value = Fraction | tuple[int, ...] | None


def evaluate(expression: str, default_sep: str | None = None, written: list[tuple[str, str | None]] | None = None) -> Result:
    """Have an expression computed. ``default_sep`` is the decimal separator to use for the result when no figure has
    decimals (``Calculator`` takes it from the sources). Raises ``CalcError`` for anything that can't be done
    unambiguously; no other exception escapes.

    A figure that reads either way ("31.256") is read in the style of the documents that write it
    (``written``: each passage's text with its document's ``decimal_style``): every such figure must be in a
    passage, the documents writing them must agree on one style, and a "mixed" document says nothing either
    way. Where no document settles it, the calculation is still made when both readings give the same result: a part
    of a whole ("250.000 / 750.000 * 100") is the same percentage whether its figures are thousands or decimals
    (suveryn-tracker#112). Otherwise it is refused.
    """
    try:
        return _evaluate(expression, default_sep, written or [])
    except CalcError:
        raise
    except formula.Unreadable as e:
        raise CalcError(str(e)) from None
    except spreadsheet.NoCalculator:
        raise CalcError("the calculator can't be reached; don't calculate it yourself, say that it can't be calculated now", "calc.unavailable") from None
    except spreadsheet.CantCompute as e:
        if "#DIV/0!" in str(e):
            raise CalcError("division by zero", "calc.division_by_zero") from None
        raise CalcError("the calculation has no result", "calc.no_result") from None
    except RecursionError:  # brackets nested deep (text in a document could ask for it)
        raise CalcError("the calculation is nested too deeply") from None


def _evaluate(expression: str, default_sep: str | None, written: list[tuple[str, str | None]]) -> Result:
    parts = formula.tokens(expression)
    figures = [p.text for p in parts if p.kind == "figure"]
    if all(p.kind == "sign" for p in parts):
        raise CalcError("the calculation has no figures", "calc.no_figures")
    read_as: list[str] = []
    try:
        sep = _decimal_separator(figures)
    except AmbiguousSeparator as unclear:
        read_as, sep = _as_the_documents_write(figures, written)
        if sep is None:
            return _the_same_either_way(parts, figures, default_sep, unclear)
    made = formula.write(parts, lambda f: _to_number(f, sep))
    result = _result(made, _value(made), parts, figures, sep, default_sep, read_as)
    return replace(result, read_with=sep) if read_as else result


def _value(made: Formula) -> Decimal | date:
    [value] = spreadsheet.compute([made.text])
    if isinstance(value, spreadsheet.CantCompute):
        raise value
    return value


def _the_same_either_way(parts: list[formula.Token], figures: list[str], default_sep: str | None, unclear: CalcError) -> Result:
    """The result when reading the figures with a decimal comma and with a decimal point gives one value; else
    ``unclear`` is raised. It is written as for whole numbers (the figures read as thousands), with the sources'
    decimal separator."""
    whole = "," if any("." in f for f in figures) else "."  # the reading in which the figures are whole numbers
    try:
        readings = [formula.write(parts, lambda f, sep=sep: _to_number(f, sep)) for sep in (whole, "." if whole == "," else ",")]
    except CalcError:
        raise unclear from None  # one of the readings is no figure
    value, other = spreadsheet.compute([r.text for r in readings])
    if not (isinstance(value, Decimal) and isinstance(other, Decimal)) or abs(value - other) > abs(value) * SAME:
        raise unclear
    result = _result(readings[0], value, parts, figures, whole, default_sep, [])
    if default_sep in (",", ".") and default_sep != whole:
        return replace(result, text=result.text.translate(str.maketrans(",.", ".,")))
    return result


def _as_the_documents_write(figures: list[str], written: list[tuple[str, str | None]]) -> tuple[list[str], str | None]:
    """The figures that read either way, and the decimal separator of the documents that write them: every such figure
    must be in a passage and the documents writing them must agree on one style. None when that doesn't settle it."""
    ambiguous = [f for f in figures if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", f)]
    styles: set[str] = set()
    for f in ambiguous:
        where = [style for text, style in written if found_in(f, text)]
        if not where:
            return [], None  # not written in the excerpts: the model's figure, not a document's
        styles |= {style for style in where if style in ("comma", "point")}
    if len(styles) != 1:  # no document settles it, or two disagree
        return [], None
    return ambiguous, "," if styles == {"comma"} else "."


def _result(made: Formula, value: Decimal | date, parts: list[formula.Token], figures: list[str], sep: str | None,
            default_sep: str | None, read_as: list[str]) -> Result:
    """The value as the reader gets it: rounded once, here, in the figures' style. A sum keeps the decimals of its most
    precise figure, a division has at least two, a product as many as it has (at most ``MAX_PRODUCT_PLACES``)."""
    used = [p.text for p in parts if p.kind in ("figure", "date")]
    if (made.kind == "date") != isinstance(value, date):
        raise CalcError("the calculation has no result", "calc.no_result")
    if isinstance(value, date):
        return Result(value.strftime("%d/%m/%Y"), (value.day, value.month, value.year), used, read_as)
    if made.kind == "percent":
        value *= 100
    amounts = [p.text for i, p in enumerate(parts) if p.kind == "figure" and not (made.kind == "number" and formula.of_a_percentage(parts, i)) and not formula.scaled(parts, i)]
    least = max((len(f.rsplit(sep, 1)[1]) if sep and sep in f else 0 for f in amounts), default=0)
    whole_digits = max(len(re.sub(r"\D", "", f.rsplit(sep, 1)[0] if sep else f)) for f in figures) if figures else 0
    if made.divides:  # a rate's decimals ("40,3399") say nothing of an amount's
        least = 2 if value.adjusted() >= 1 else max(least, 2)
    # what 15 digits leave for decimals beside the longest whole part, of a figure or of the result
    room = SPREADSHEET_DIGITS - max(whole_digits, value.adjusted() + 1 if value else 1)
    if room < least:
        raise CalcError("the figures are too long for the calculator", "calc.too_long")
    places = least
    if made.fine and value.adjusted() < 1:  # a sine or a root under 10: 0,5736 says more than 0,57
        most = value.quantize(Decimal(1).scaleb(-min(FINE_PLACES, room)), ROUND_HALF_UP)
        places = max(least, -most.normalize().as_tuple().exponent)
    if made.multiplies and not made.divides:
        most = value.quantize(Decimal(1).scaleb(-min(MAX_PRODUCT_PLACES, room)), ROUND_HALF_UP)
        places = max(least, -most.normalize().as_tuple().exponent)
        if places == 1 and len(amounts) < len(figures) and made.kind == "number":
            places = 2  # a percentage of an amount is an amount: 3.675,50
    thousands = ("." if sep == "," else ",") if sep else None
    grouping = next((g for g in (thousands, *GROUPING_SPACES) if g and any(g in f for f in figures)), None)
    if grouping is None and any(formula.scaled(parts, i) for i in range(len(parts))):
        grouping = thousands or ("." if default_sep == "," else ",")  # millions, written out
    rounded = value.quantize(Decimal(1).scaleb(-places), ROUND_HALF_UP)
    text = _format(rounded, sep or default_sep, grouping) + {"percent": "%", "angle": "°"}.get(made.kind, "")
    return Result(text, Fraction(rounded), used, read_as, rounded=value != rounded, exact=value)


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
    value = _amount(figure, style)
    return value is not None and any(_is(f, value) for f in read(source, style))


def _sources_separator(source: str) -> str:
    """The decimal separator the sources mostly use ("," for most Belgian documents): a whole-number calculation's
    result is written with it."""
    return "," if len(re.findall(r"\d,\d{2}\b", source)) >= len(re.findall(r"\d\.\d{2}\b", source)) else "."


def _normalise(text: str) -> str:
    return re.sub(rf"[{GROUPING_SPACES}]+", " ", text)


@dataclass
class Calculator:
    """The calculator behind the model's tool, for one answer: what it was asked, and what it found.

    ``run`` makes one calculation. When the answer is written: ``settle``, then ``write_into`` and ``check_figures``
    with the passages the answer cites. ``source`` (all passages given) sets the decimal separator for whole-number
    results; ``written`` (each passage with its document's ``decimal_style``) reads a figure that reads either way as
    its documents write it.
    """

    source: str
    written: list[tuple[str, str | None]] = field(default_factory=list)
    asked: str = ""  # the person's own words: "zone R1" in them is no result's name
    calculations: list[Calculation] = field(default_factory=list)
    _figures: list[list[str]] = field(default_factory=list)
    _styles: list[Style] = field(default_factory=list)  # per calculation: how its figures write decimals
    _rounded: list[bool] = field(default_factory=list)  # per calculation: whether its result was rounded
    _refused: list[dict[str, list[int]]] = field(default_factory=list)  # per calculation: the rounded figures it was refused for
    _summed: list[dict[str, list[int]]] = field(default_factory=list)  # per calculation: the rounded figures it added up
    _names: list[str] = field(default_factory=list)  # per calculation: what a next one writes for it
    _full: list[str] = field(default_factory=list)  # per calculation: itself, with the rounded figures it added up written out
    _gone: CalcError | None = None  # the calculator can't run: not asked again in this answer

    def run(self, expression: str) -> str:
        """Make the calculation, and say it with its result, or with why it can't be made, for the model to go on from.

        A rounded result gets a name ("R1"), as a cell has in a spreadsheet: a next calculation that writes R1 goes on from
        the calculation itself, not from what was rounded. The rule this keeps: no figure that comes from rounding is
        ever multiplied or divided, however it is written or named. One exception: a figure that a document holds too is
        taken for the document's, since the server can't know which is meant."""
        expression = " ".join(expression.split())
        refused: dict[str, list[int]] = {}
        try:
            if self._gone:
                raise self._gone
            asked, expression = expression, self._written_out(expression)
            rounded = self._rounded_figures(asked)
            if rounded and not _only_adds(asked):
                refused = rounded
                raise CalcError("; ".join(f"{self.calculations[steps[0]].result} is a rounded result: write {' or '.join(self._names[i] for i in steps)} for it"
                                          for steps in rounded.values()))
            made = evaluate(expression, _sources_separator(self.source), [*self.written, *self._made()])
        except CalcError as e:
            if e.code == "calc.unavailable":
                self._gone = e
            self._add(Calculation(expression=expression, result=None, error=str(e), code=e.code), refused=refused)
            return f"{failed_marker(expression)} ({e})"
        named, close = _named(asked), "".join(asked.split()).upper()
        for i, summed in enumerate(self._summed):  # a sum of rounded figures is gone on from by what stands for it
            if i in named or summed and "".join(self._names[i].split()).upper() in close:
                self.calculations[i].step = True
        calculation = Calculation(expression=expression, result=made.text, exact=made.exact, read_as=made.read_as,
                                  read_with=made.read_with)
        try:
            sep = _decimal_separator([f for f in made.figures if NUMBER.fullmatch(f)])
        except AmbiguousSeparator:
            sep = calculation.read_with
        style: Style = "comma" if sep == "," else "point" if sep == "." else None
        calculation.scales = self._scales(expression, style)
        self._add(calculation, made.figures, style, made.rounded or bool(rounded), summed=rounded)
        said = f"{expression} = {made.text}"
        return f"{said}\n(rounded; in a next calculation, write {self._names[-1]} for this result)" if self._rounded[-1] else said

    def _add(self, calculation: Calculation, figures: list[str] = (), style: Style = None, rounded: bool = False,
             refused: dict[str, list[int]] | None = None, summed: dict[str, list[int]] | None = None) -> None:
        self.calculations.append(calculation)
        self._figures.append(list(dict.fromkeys(figures)))
        self._styles.append(style)
        self._rounded.append(rounded)
        self._refused.append(refused or {})
        summed = summed or {}
        self._summed.append(summed)
        # what stands for it in a next one: its name, or, for a sum of rounded figures, the sum of their names (the figures
        # have lost what was rounded off), when that isn't too long to write
        name = f"({_with(calculation.expression, {f: ' or '.join(self._names[i] for i in steps) for f, steps in summed.items()})})" if summed else f"R{len(self.calculations)}"
        self._names.append(name if len(name) <= limits.answer.calculation_chars else "the whole calculation")
        full = f"({_with(calculation.expression, {f: self._full[steps[0]] for f, steps in summed.items() if len(steps) == 1})})"
        self._full.append(full if len(full) <= limits.answer.written_out_chars else f"({calculation.expression})")


    def _written_out(self, expression: str) -> str:
        """A calculation with each result's name replaced by the calculation it names, which is written out already."""
        named = _named(expression)
        if any(i < 0 or i >= len(self.calculations) or self.calculations[i].result is None for i in named):
            raise CalcError("there is no result of that name")
        if summed := [i for i in named if self._summed[i]]:
            raise CalcError("; ".join(f"R{i + 1} adds up rounded results: write {self._names[i]} for it" for i in summed))
        out = _NAME.sub(lambda m: f"({self.calculations[int(m.group(1)) - 1].expression})", expression)
        if named and len(out) > limits.answer.written_out_chars:
            raise CalcError("the calculation is too long with its steps written out")
        return out

    def _rounded_figures(self, expression: str) -> dict[str, list[int]]:
        """The figures of a calculation that are an earlier one's rounded result, and which that may be: interest over
        "0,13" of a year is not the interest over 47 days of 365. A figure without decimals ("12", for 12,00) is a figure of
        its own, and one a document holds is the document's."""
        out: dict[str, list[int]] = {}
        for p in formula.tokens(expression):
            if p.kind == "figure" and _has_decimals(p.text) and not held_by(p.text, self.source):
                steps = [i for i, c in enumerate(self.calculations) if self._rounded[i]
                         and _amount(p.text, self._styles[i]) == _size(_amount(c.result, self._styles[i]))]
                if steps:
                    out[p.text] = steps
        return out

    def _scales(self, expression: str, style: Style) -> list[int]:
        """The sizes ("million") a result has too, because the figures it was made from have them in the documents and
        the calculation left them out. Only where the size carries over to the result: figures of one size added up, or
        an amount multiplied or divided by others. A document may write "4 million" too when 4 is only how many times:
        the size counts once, as no amount is multiplied by an amount."""
        said = {f.value for text, how in self.written or [(self.source, None)] for f in read(text, how) if f.kind == "number"}
        parts = formula.tokens(expression)
        signs = {p.text for p in parts if p.kind not in ("figure", "name")} - {"(", ")", "%"}
        figures = [(i, _amount(p.text, style)) for i, p in enumerate(parts) if p.kind == "figure"]
        out = []
        for scale in sorted({int(s) for s in formula.SCALES.values()}):
            sized = [i for i, value in figures if isinstance(value, Fraction) and value * scale in said and value not in said]
            adds = signs <= {"+", "-"} and len(sized) == len(figures)
            multiplies = signs <= {"*", "/"} and bool(sized) and all(p.text != "/" for p in parts[:sized[-1]])
            if sized and all(p.kind != "name" for p in parts) and (adds or multiplies):
                out.append(scale)
        return out

    def _made(self) -> list[tuple[str, str | None]]:
        """The results so far, each with how it writes decimals: a figure of a later calculation may be one."""
        return [(c.result, style) for c, style in zip(self.calculations, self._styles, strict=True) if c.result]

    def without_names(self, answer: str) -> str:
        """The answer with a result where the model wrote its name ("R2 of a year"), which only the model was told, and without
        a call's id cited as if it were an excerpt ("[calc00100]"). Not where a document writes the same. Before ``settle``, which moves the calculations' places."""
        def result(m: re.Match) -> str:
            i = int(m.group(1)) - 1
            known = 0 <= i < len(self.calculations) and self._rounded[i] and not re.search(rf"\b{m.group(0)}\b", f"{self.source}\n{self.asked}")
            return self.calculations[i].result if known else m.group(0)
        return re.sub(r"\bR(\d+)\b", result, re.sub(r" ?\[calc\d{5}\]", "", answer))

    def settle(self) -> None:
        """Leave out a calculation asked for twice, and one that couldn't be made when the model then asked for it
        another way (the same calculation, its figures written otherwise, or a rounded one by its name or written out).
        Any other that couldn't be made stays: the reader is told."""
        keep: list[int] = []
        for i, c in enumerate(self.calculations):
            ways = self._ways(i) if c.result is None else []
            made_later = any(later.result and _shape(later.expression) in ways for later in self.calculations[i + 1:])
            if not made_later and c.expression not in {self.calculations[k].expression for k in keep}:
                keep.append(i)
        self.calculations = [self.calculations[i] for i in keep]
        self._figures = [self._figures[i] for i in keep]
        self._styles = [self._styles[i] for i in keep]
        self._rounded = [self._rounded[i] for i in keep]
        self._refused = [{} for _ in keep]
        self._summed = [{} for _ in keep]
        self._names = [self._names[i] for i in keep]
        self._full = [self._full[i] for i in keep]

    def _ways(self, i: int) -> list[list]:
        """What the ``i``-th calculation may be asked for as: itself, or, refused for a rounded figure, with that figure's
        calculation in its place (any of them, when it may be several's; more such figures than one aren't followed)."""
        refused, expression = self._refused[i], self.calculations[i].expression
        certain = {f: self._full[steps[0]] for f, steps in refused.items() if len(steps) == 1}
        unsure = [(f, steps) for f, steps in refused.items() if len(steps) > 1]
        ways = [expression, *([_with(expression, certain)] if not unsure else [])]
        if len(unsure) == 1:
            ways += [_with(expression, {**certain, unsure[0][0]: self._full[step]}) for step in unsure[0][1]]
        return [_shape(way) for way in ways]

    def for_another_try(self) -> "Calculator":
        """The calculator for a second answer that made no calculation itself: it is held to what was made for the first."""
        return Calculator(self.source, self.written, self.asked, [c.model_copy(update={"stated": True}) for c in self.calculations],
                          list(self._figures), list(self._styles), list(self._rounded), list(self._refused), list(self._summed),
                          list(self._names), list(self._full))

    def _missing(self, i: int, text: str) -> list[str]:
        """The ``i``-th calculation's figures that ``text`` doesn't hold, by value, but for the server's own: an earlier
        result, the 100 of a percentage, and the 12 months of a year's rate. A figure without decimals isn't an earlier result
        that was rounded ("1" for 1,00, which is 365 / 366)."""
        style, expression = self._styles[i], self.calculations[i].expression
        earlier = {(_amount(c.result, was), rounded) for c, was, rounded in zip(self.calculations[:i], self._styles, self._rounded, strict=False) if c.result}
        def made(f: str) -> bool:
            exactly, rounded = (_amount(f, style), False) in earlier, (_amount(f, style), True) in earlier
            return exactly or rounded if _has_decimals(f) else exactly and not rounded

        parts = [p.text for p in formula.tokens(expression)]
        own = CONSTANTS if "/" in parts and len(self._figures[i]) > 1 else set()
        if parts.count("12") == sum(parts[k:k + 3] == ["%", "/", "12"] for k in range(len(parts))):
            own = own | {"12"}  # a year's rate by the month: 3% / 12
        if parts.count("1") == sum(parts[k] == "1" and parts[k + 1] in ("+", "-") and parts[k + 3] == "%" for k in range(len(parts) - 3)):
            own = own | {"1"}  # an amount grown by a rate: (1 + 3%)^10
        if squares := {b for a, b in zip(parts, parts[1:], strict=False) if a == "^" and b in ("2", "3")}:  # a surface, a volume
            own = own | {f for f in squares if parts.count(f) == sum(parts[k:k + 2] == ["^", f] and not _grown(parts[:k]) for k in range(1, len(parts)))}  # (1 + 3%)^2 is two years
        return [f for f in self._figures[i] if f not in own and not made(f) and not held_by(f, text, style)]

    def write_into(self, answer: str, passages: list[str], cited: set[int]) -> str:
        """The answer with every result the server made in it, and with the sources of its figures cited.

        The model's own words are never changed. A result they don't give (``Calculation.stated`` is then False), or
        whose sources can't be cited where they give it, or one below zero given without its sign ("a surplus of 500,00"
        for -500,00; "a shortage of 500,00" is right, and no rule can tell them apart), is added at the end with its calculation; one that a later
        calculation used is a step on the way, and needn't be given.

        ``passages`` are all passages the model was given (``[n]`` is ``passages[n-1]``), ``cited`` the numbers the
        answer already cites. For each figure missing from the cited passages, the fewest passages that hold them are
        added after the result, so every figure of a calculation can be checked at its source. A figure in none of the
        passages gets no marker and stays reported by ``check_figures``, which runs after this.
        """
        said = answer  # the model's words: a result added here isn't one it gave
        for i, calc in enumerate(self.calculations):
            if calc.result is None:
                continue
            style, value = self._styles[i], _amount(calc.result, self._styles[i])
            calc.stated = self._gives(i, said)
            calc.step = calc.step or value is not None and any(_amount(f, was) == value for figures, was in zip(self._figures[i + 1:], self._styles[i + 1:], strict=True) for f in figures)
            # part of a calculation whose result the answer gives: not asked for again, but added under the answer
            calc.part = calc.part or not calc.stated and any(self._gives(j, said) and _within(calc.expression, other.expression)
                                                for j, other in enumerate(self.calculations) if j != i and other.result)
            at = _where_given(answer, calc, value, style)
            missing = self._missing(i, apart(passages[n - 1] for n in cited))
            holders = {n: {f for f in missing if held_by(f, p, style)} for n, p in enumerate(passages, 1)}
            added: list[int] = []
            while missing:
                n = max(holders, key=lambda k: (len(holders[k] & set(missing)), -k), default=None)
                if n is None or not holders[n] & set(missing):
                    break  # the rest is in no passage
                added.append(n)
                missing = [f for f in missing if f not in holders[n]]
            unsigned = isinstance(value, Fraction) and value < 0 and calc.stated and not _with_its_sign(said, calc, value, style)
            if (at is None and added) or unsigned or not (calc.stated or calc.step):
                answer = f"{answer.rstrip()}\n\n{calc.expression} = {calc.result}".lstrip()
                at = len(answer)
            if added:
                answer = answer[:at] + " " + "".join(f"[{n}]" for n in sorted(added)) + answer[at:]
                cited = cited | set(added)
        return answer

    def keep_from(self, earlier: "Calculator") -> None:
        """Take over the results an earlier try's answer gave and this one didn't calculate: they are the server's still,
        so an answer that gives one isn't told it is unknown, and one that leaves it out has it added."""
        made = [x for c in self.calculations if c.result for x in (_shape(c.expression), c.result)]
        for i, c in enumerate(earlier.calculations):
            if c.result and c.stated and _shape(c.expression) not in made and c.result not in made:
                self._add(c.model_copy(update={"part": True}), earlier._figures[i], earlier._styles[i], earlier._rounded[i])

    def _gives(self, i: int, answer: str) -> bool:
        """Whether an answer gives the ``i``-th calculation's result."""
        value = _amount(self.calculations[i].result, self._styles[i])
        return value is not None and any(_is(f, value) or gives(f, self.calculations[i]) for f in read(answer, self._styles[i]))

    def check_figures(self, cited_sources: list[str]) -> list[Calculation]:
        """Fill in ``figures_not_in_sources`` against the passages the answer cites; return the calculations."""
        text = apart(cited_sources)
        for i, calc in enumerate(self.calculations):
            calc.figures_not_in_sources = self._missing(i, text)
        return self.calculations


def _amount(figure: str, style: Style) -> Value:
    """What a figure, a date or a result says: a number (of a percentage, the number before its sign) or day, month, year."""
    value = figure_value(figure.lstrip("-").rstrip("%°"), style)
    if value is not None:
        return Fraction(value) * (-1 if figure.startswith("-") else 1)
    return next((f.value for f in read(figure) if f.kind == "date" and (f.start, f.end) == (0, len(figure))), None)


def _is(found: Found, value: Fraction | tuple[int, ...]) -> bool:
    """Whether what a text says is this value, whatever a number's sign."""
    if isinstance(value, tuple) or found.kind != "number":
        return found.kind == "date" and found.value == value
    return found.value == abs(value)


def gives(found: Found, calc: Calculation) -> bool:
    """Whether a number in an answer is a calculation's result, rounded to the two or more decimals it has: "67.195,82"
    for 67.195,818967, "0,1288" for 0,13 that is 0,12876..."""
    if found.kind != "number" or calc.exact is None:
        return False
    for scale in calc.scales:  # calculated in the documents' millions: "9.392 million" for 4 * 2.348
        said = found.value / scale
        if said == abs(calc.exact) or -said.as_tuple().exponent >= 2 and said == abs(calc.exact).quantize(said, ROUND_HALF_UP):
            return True
    places = -found.value.as_tuple().exponent
    return places >= 2 and found.value == abs(calc.exact).quantize(Decimal(1).scaleb(-places), ROUND_HALF_UP)


_NAME = re.compile(r"(?<!\w)R(\d+)(?!\w)", re.IGNORECASE)  # an earlier result: R1 is the first calculation's


def _named(expression: str) -> set[int]:
    """The places of the earlier calculations a calculation names."""
    return {int(n) - 1 for n in _NAME.findall(expression)}


def _with(expression: str, instead: dict[str, str]) -> str:
    """A calculation with figures replaced, all at once."""
    if not instead:
        return expression
    return re.sub(rf"(?<![\d.,])({'|'.join(map(re.escape, instead))})(?!\d|[.,]\d)", lambda m: instead[m.group(1)], expression)


def _has_decimals(figure: str) -> bool:
    return re.search(r"[.,](?:\d{1,2}|\d{4,})$|^0[.,]", figure) is not None


def _size(value: Value) -> Value:
    return abs(value) if isinstance(value, Fraction) else value


def _only_adds(expression: str) -> bool:
    """Whether a calculation neither multiplies nor divides: rounded amounts may be added up, as money is."""
    parts = formula.tokens(_NAME.sub("1", expression))
    return all(p.text in "+-();,%°" for p in parts if p.kind == "sign") and {p.text.upper() for p in parts if p.kind == "name"} <= ADDING


def _with_its_sign(answer: str, calc: Calculation, value: Fraction, style: Style) -> bool:
    return any((_is(f, value) or gives(f, calc)) and re.search(r"[-−–]\s?(?:€|EUR)?\s?$", answer[:f.start]) for f in read(answer, style))


def _shape(expression: str) -> list:
    """A calculation without its brackets and how its figures are written: "1.250 + 3.000" and "(1.250,00 + 3.000,00)"."""
    return [re.sub(r"\D", "", p.text).rstrip("0") or "0" if p.kind == "figure" else p.date or p.text.upper() for p in formula.tokens(expression)
            if p.text not in "()"]


def _grown(parts: list[str]) -> bool:
    """Whether what stands before a power is an amount grown by a rate, "(1 + 3%)": its power counts years."""
    if parts[-1:] != [")"]:
        return False
    depth = 0
    for k in range(len(parts) - 1, -1, -1):
        depth += (parts[k] == ")") - (parts[k] == "(")
        if depth == 0:
            return "%" in parts[k:] or "/" in parts[k:]
    return False


def _within(part: str, whole: str) -> bool:
    """Whether a calculation is a part of another, as it is written."""
    a, b = _shape(part), _shape(whole)
    return len(a) < len(b) and any(b[k:k + len(a)] == a for k in range(len(b) - len(a) + 1))


def telling(figure: str) -> bool:
    """Whether a number in an answer has enough digits to be taken for a result, rather than an article or a count."""
    return sum(c.isdigit() for c in figure) >= limits.answer.telling_figure_chars


def _where_given(answer: str, calc: Calculation, value: Fraction | None, style: Style) -> int | None:
    """Where the answer has given the result, the bold around it included: after the calculation as the server gave it,
    else after the one figure that is it (``telling``); else None."""
    shown = f"{calc.expression} = {calc.result}"
    if (at := answer.find(shown)) != -1:
        end = at + len(shown)
    else:
        given = [f for f in read(answer, style) if value is not None and (_is(f, value) or gives(f, calc))]
        if len(given) != 1 or not telling(answer[given[0].start:given[0].end]):
            return None
        end = given[0].end
        end += len(re.match(r"\s?[°%]|", answer[end:]).group(0))  # its sign goes with it
    return end + (2 if answer.startswith("**", end) else 0)
