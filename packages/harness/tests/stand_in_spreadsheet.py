"""A stand-in for the calculator's LibreOffice (``suveryn_harness.spreadsheet.compute``) in tests: the four operations,
powers, percentages, sums and days, over exact fractions."""
import re
from datetime import date, timedelta
from decimal import Context, Decimal
from fractions import Fraction

from suveryn_harness.spreadsheet import CantCompute

DAY_NOUGHT = date(1899, 12, 30)


class Day(date):
    def __add__(self, days):
        moved = date.__add__(self, timedelta(int(days)))
        return Day(moved.year, moved.month, moved.day)
    __radd__ = __add__

    def __sub__(self, other):
        return Fraction(self.toordinal() - other.toordinal()) if isinstance(other, date) else self + -other


NAMES = {"DATE": lambda y, m, d: Day(int(y), int(m), int(d)), "F": Fraction, "SUM": lambda *v: sum(v), "MIN": min, "MAX": max,
         "AVERAGE": lambda *v: sum(v) / len(v), "DAYS": lambda end, start: end - start}


def exact(formula: str):
    """The formula's exact value: a fraction or a day."""
    text = formula.replace(";", ",").replace("^", "**").replace("%", "/F(100)")
    return eval(re.sub(r"(?<![A-Z(\d.])(\d+(?:\.\d+)?)|(?<=\()(\d+(?:\.\d+)?)", lambda m: f"F('{m.group(0)}')", text), {"__builtins__": {}}, NAMES)


def compute(formulas: list[str]) -> list:
    out = []
    for formula in formulas:
        try:
            value = exact(formula)
        except ZeroDivisionError:
            out.append(CantCompute("#DIV/0!"))
            continue
        out.append(date(value.year, value.month, value.day) if isinstance(value, date)
                   else Context(prec=15).divide(Decimal(value.numerator), Decimal(value.denominator)))
    return out
