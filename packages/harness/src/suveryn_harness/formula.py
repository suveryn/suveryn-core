"""A calculation as the model writes it, made into a formula the calculator computes (``spreadsheet``).

The model writes ``412.500,00 * 3% * DAYS("15 februari 2027"; "30 december 2026") / 365``. The formula given to LibreOffice is written anew
from what was read: ``412500.00*3%*DAYS(DATE(2027;2;15);DATE(2026;12;30))/365``. Only what is listed here can be in it:
figures, dates, ``+ - * / ^ %``, brackets and the functions of ``FUNCTIONS``. No text, no cell, no name, no other
function: text in a document can't make the calculator do anything but calculate.

It is checked as it is written, since LibreOffice doesn't: a bracket left open (it closes it), a date where an amount
belongs (it takes a date for its number of days since 1899), a number where an angle belongs (it takes 30 for 30 radians), two dates added up, a percentage added to an amount (it
takes 12% for 0.12). Powers and signs are written with
brackets, so ``-2 ^ 2`` and ``2 ^ 3 ^ 2`` mean what they do in mathematics.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from .language import any_of, table
from .values import read

GROUPING_SPACES = "\u00a0\u202f "
NUMBER = re.compile(rf"\d+(?:[.,{GROUPING_SPACES}]\d+)*")
_MONEY = re.compile(r"(?<![^\W_])" + any_of(["EUR", "USD", "GBP", *table("currencies")]) + r"(?![^\W_])|[€$£]", re.IGNORECASE)
_TOKEN = re.compile(rf"{NUMBER.pattern}|[A-Za-z]+|\S")
SCALES = table("figure_scales")  # "48,6 miljoen"
_QUOTES = "\"'“”‘’«»"

Kind = Literal["number", "percent", "date", "angle"]
ANGLE = "an angle is written in degrees with its sign, SIN(30°); angles can only be added up, or given to SIN, COS, TAN or DEGREES"
MIXED = "a percentage isn't added to or compared with an amount: write the amount a percentage is of, a + a * 12%"


@dataclass(frozen=True)
class Function:
    """A function the model may use: what each argument is, how many there must be at least, what it gives, and
    whether its result is rounded as a division's is. ``many``: the last argument may be repeated."""

    arguments: tuple[Kind, ...]
    least: int
    gives: Kind = "number"
    divides: bool = False
    many: bool = False
    fine: bool = False  # its result may have to be written with more decimals than an amount's: a sine, a root


FUNCTIONS = {
    "SUM": Function(("number",), 2, many=True),
    "MIN": Function(("number",), 2, many=True),
    "MAX": Function(("number",), 2, many=True),
    "AVERAGE": Function(("number",), 2, divides=True, many=True),
    "DAYS": Function(("date", "date"), 2),
    "EDATE": Function(("date", "number"), 2, gives="date"),
    "YEARFRAC": Function(("date", "date", "number"), 3, divides=True),  # its day count must be said, never the default
    "PMT": Function(("number",) * 5, 3, divides=True),
    "PV": Function(("number",) * 5, 3, divides=True),
    "FV": Function(("number",) * 5, 3, divides=True),
    "IPMT": Function(("number",) * 6, 4, divides=True),
    "PPMT": Function(("number",) * 6, 4, divides=True),
    "NPER": Function(("number",) * 5, 3, divides=True),
    "RATE": Function(("number",) * 5, 3, gives="percent", divides=True, fine=True),
    "MEDIAN": Function(("number",), 2, divides=True, many=True),
    "SQRT": Function(("number",), 1, divides=True, fine=True),
    "EXP": Function(("number",), 1, divides=True, fine=True),
    "LN": Function(("number",), 1, divides=True, fine=True),
    "LOG": Function(("number", "number"), 1, divides=True, fine=True),
    "PI": Function((), 0, divides=True, fine=True),
    "RADIANS": Function(("number",), 1, gives="angle", divides=True),  # degrees in, an angle out: what "30°" is too
    "DEGREES": Function(("angle",), 1, divides=True),
    "SIN": Function(("angle",), 1, divides=True, fine=True),
    "COS": Function(("angle",), 1, divides=True, fine=True),
    "TAN": Function(("angle",), 1, divides=True, fine=True),
    "ASIN": Function(("number",), 1, gives="angle", divides=True),
    "ACOS": Function(("number",), 1, gives="angle", divides=True),
    "ATAN": Function(("number",), 1, gives="angle", divides=True),
}


class Unreadable(ValueError):
    """The calculation isn't one: said in English, for the model to write it another way."""


@dataclass(frozen=True)
class Token:
    kind: Literal["figure", "date", "name", "sign"]
    text: str                                 # as the calculation writes it
    date: tuple[int, int, int] | None = None  # day, month, year


@dataclass(frozen=True)
class Formula:
    text: str
    kind: Kind
    divides: bool     # has a division, or a function rounded as one
    multiplies: bool  # has a product, a power or a percentage
    fine: bool        # has a function whose result may need more decimals than an amount


def of_a_percentage(parts: list[Token], i: int) -> bool:
    """Whether the figure at ``i`` is a percentage's (the 12 of "12%")."""
    return i + 1 < len(parts) and parts[i + 1].text == "%"


def scaled(parts: list[Token], i: int) -> bool:
    """Whether the figure at ``i`` has a word for its size ("48,6 miljoen")."""
    return i + 1 < len(parts) and parts[i + 1].kind == "name" and parts[i + 1].text.lower() in SCALES


def tokens(expression: str) -> list[Token]:
    """The parts of a calculation: its dates first, as the harness reads them ("15 februari 2027", "15/02/2027"), so
    the strokes of a date are no divisions."""
    expression = expression.replace("×", "*").replace("÷", "/").replace("−", "-").replace("π", "PI()").replace("º", "°")
    out: list[Token] = []
    at = 0
    for d in [f for f in read(expression) if f.kind == "date"]:
        out += _between(expression[at:d.start].rstrip(_QUOTES))
        out.append(Token("date", expression[d.start:d.end], d.value))
        at = d.end + (expression[d.end:d.end + 1] in _QUOTES)
    return out + _between(expression[at:])


def _between(text: str) -> list[Token]:
    out = []
    for m in _TOKEN.finditer(_MONEY.sub(" ", text)):  # a currency next to a figure is fine
        t = m.group(0)
        out.append(Token("figure" if t[0].isdigit() else "name" if t.isalpha() and t.isascii() else "sign", t))
    return out


class _Writer:
    """sum := product (('+'|'-') product)* ; product := signed (('*'|'/') signed)* ; signed := ('+'|'-')* power ;
    power := percentage ('^' signed)? ; percentage := part ('%' | '°' | SCALE)? ;
    part := FIGURE | DATE | '(' sum ')' | NAME '(' sum ((';'|',') sum)* ')'. Each gives its text and its kind."""

    def __init__(self, parts: list[Token], number: Callable[[str], str]):
        self.parts, self.number, self.i = parts, number, 0
        self.divides = self.multiplies = self.fine = False

    def write(self) -> Formula:
        text, kind = self.sum()
        if self.i != len(self.parts):
            raise Unreadable(f"unexpected text in the calculation: {self.parts[self.i].text!r}")
        if kind == "angle":  # given in degrees
            text = f"DEGREES({text})"
        return Formula(text, kind, self.divides, self.multiplies, self.fine)

    def _sign(self, *any_of_these: str) -> str | None:
        """The next part when it is one of these signs, which is then passed."""
        if self.i < len(self.parts) and self.parts[self.i].kind == "sign" and self.parts[self.i].text in any_of_these:
            self.i += 1
            return self.parts[self.i - 1].text
        return None

    def sum(self) -> tuple[str, Kind]:
        text, kind = self.product()
        factor = text == "1"  # 1 + 12% is a factor; 412.500 + 12% is not 412.500,12
        while sign := self._sign("+", "-"):
            right, other = self.product()
            if kind == other == "date" and sign == "-":
                kind = "number"  # days between
            elif kind != other and "angle" in (kind, other):
                raise Unreadable(ANGLE)
            elif "date" in (kind, other):
                if kind == other or (other == "date" and sign == "-"):
                    raise Unreadable("dates can't be added up; DAYS(end; start) gives the days between two dates")
                kind = "date"
            elif kind != other:
                factor = factor and other == "percent" or right == "1"
                if not factor:
                    raise Unreadable(MIXED)
                kind = "number"
            else:
                factor = False
            text += sign + right
        return text, kind

    def product(self) -> tuple[str, Kind]:
        text, kind = self.signed()
        while sign := self._sign("*", "/"):
            right, other = self.signed()
            self._no_date(kind, other)
            text, kind = text + sign + right, "number"
            self.divides |= sign == "/"
            self.multiplies |= sign == "*"
        return text, kind

    def signed(self) -> tuple[str, Kind]:
        minus = False
        signed = False
        while sign := self._sign("+", "-"):
            minus, signed = minus != (sign == "-"), True
        text, kind = self.power()
        if signed:
            self._no_date(kind)
        return (f"(-{text})" if minus else text), kind

    def power(self) -> tuple[str, Kind]:
        text, kind = self.percentage()
        if self._sign("^"):
            right, other = self.signed()
            self._no_date(kind, other)
            self.multiplies = True
            return f"(({text})^({right}))", "number"
        return text, kind

    def percentage(self) -> tuple[str, Kind]:
        text, kind = self.part()
        if kind == "number" and scaled(self.parts, self.i - 1):
            text = f"({text}*{SCALES[self.parts[self.i].text.lower()]})"
            self.i += 1
            self.multiplies = True
        if self._sign("°"):
            if kind != "number":
                raise Unreadable(ANGLE)
            self.divides = True
            return f"RADIANS({text})", "angle"
        if self._sign("%"):
            if kind != "number":
                raise Unreadable("a percentage is written once, after a number")
            self.multiplies = True
            return f"({text})%", "percent"
        return text, kind

    def part(self) -> tuple[str, Kind]:
        if self.i >= len(self.parts):
            raise Unreadable("the calculation is incomplete")
        part = self.parts[self.i]
        self.i += 1
        if part.kind == "figure":
            return self.number(part.text), "number"
        if part.kind == "date":
            day, month, year = part.date
            return f"DATE({year};{month};{day})", "date"
        if part.kind == "name":
            return self.function(part.text)
        if part.text == "(":
            text, kind = self.sum()
            self._close()
            return f"({text})", kind
        raise Unreadable(f"unexpected text in the calculation: {part.text!r}")

    def function(self, written: str) -> tuple[str, Kind]:
        name = written.upper()
        f = FUNCTIONS.get(name)
        if f is None or not self._sign("("):
            raise Unreadable(f"{written!r} is no function of the calculator; it has {', '.join(FUNCTIONS)}")
        arguments = [] if self.i < len(self.parts) and self.parts[self.i].text == ")" else [self.sum()]
        while arguments and self._sign(";", ","):
            arguments.append(self.sum())
        self._close()
        if len(arguments) < f.least or (len(arguments) > len(f.arguments) and not f.many):
            raise Unreadable(f"{name} has another number of values; they are separated by ;")
        for (_, kind), wanted in zip(arguments, f.arguments * (len(arguments) if f.many else 1), strict=False):
            if wanted == "angle" and kind == "number":
                raise Unreadable(ANGLE)
            if (kind if kind in ("date", "angle") else "number") != wanted:
                raise Unreadable(f"{name} needs {wanted if wanted != 'angle' else 'an angle'} where it has {kind}")
        gives = f.gives
        if f.many and len(kinds := {kind for _, kind in arguments}) > 1:
            raise Unreadable(MIXED)
        elif f.many:
            [gives] = kinds
        self.divides |= f.divides
        self.fine |= f.fine
        text = f"{name}({';'.join(a for a, _ in arguments)})"
        # EDATE gives a number of days since 30 December 1899: added to that day, LibreOffice gives it as a date
        return (f"(DATE(1899;12;30)+{text})" if gives == "date" else text), gives

    def _close(self) -> None:
        if not self._sign(")"):
            raise Unreadable("a bracket is not closed")

    @staticmethod
    def _no_date(*kinds: Kind) -> None:
        if "date" in kinds:
            raise Unreadable("a date can't be multiplied, divided or given a sign")
        if "angle" in kinds:
            raise Unreadable(ANGLE)


def write(parts: list[Token], number: Callable[[str], str]) -> Formula:
    """The formula of a calculation, each figure as ``number`` reads it. Raises ``Unreadable``."""
    return _Writer(parts, number).write()
