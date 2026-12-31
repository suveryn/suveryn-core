"""The tools a model is offered: the fixed list a decision names (handbook, 26 December 2026; docs/architecture.md §4,
invariant 16, rule 1). Today one: a calculator (suveryn-tracker#403).

The server runs it, on input it has checked, and it only computes: it reads nothing and sends nothing. A call to
anything not on the list is never read. Nothing a model reads can add a tool or change what one does.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from suveryn_limits import limits

MAX_EXPRESSION = limits.answer.calculation_chars

CALCULATE = {"type": "function", "function": {
    "name": "calculate",
    "description": "Calculates, as a spreadsheet does. Use it for everything that has to be worked out: sums, differences, "
                   "products, percentages, shares, averages, interest, loans, days between dates, "
                   "roots, angles and surfaces. One call per result you "
                   "need, with the whole calculation in it.",
    "parameters": {"type": "object", "additionalProperties": False, "required": ["expression"], "properties": {
        "expression": {"type": "string", "description": (
            "The calculation, with + - * / ^ % and brackets. Write every figure exactly as the excerpt writes it, character for "
            "character, with its own thousands separators and decimal sign; never convert or reformat it. For example "
            "6.507,11 + 6.417,42, from an English document 6,507.11 + 6,417.42, or 412.500,00 * 3%, or for a share as a percentage 6.507,11 / (6.507,11 + 6.417,42) * 100. "
            "A size stays with its figure: 48,6 million - 31,2 million. An amount with its percentage added is a + a * 12%. Write a date between single quotes, as the excerpt writes it. Functions, their values separated by ; : "
            "SUM, MIN, MAX, AVERAGE; DAYS(end; start), for example 412.500,00 * 3% * DAYS('15/02/2027'; '30/12/2026') / 365; "
            "a date so many days later is '30/12/2026' + 30, and EDATE(date; months) is the date so many months later; YEARFRAC(start; end; basis), basis 1 for actual days, 3 for "
            "365, 4 for European 30/360; PMT(rate per period; periods; -loan), a loan's payment per period; "
            "IPMT and PPMT(rate per period; period; periods; -loan), the interest and the capital in one payment; "
            "NPER(rate per period; -payment; loan), the number of payments; RATE(periods; -payment; loan), the rate per period; "
            "PV(rate; periods; -payment); FV(rate; periods; -payment; -start); MEDIAN, SQRT, EXP, LN, LOG(number; base), PI(); "
            "SIN, COS and TAN of an angle in degrees, written with its sign: 25,00 * 40,00 * SIN(30°) / 2; "
            "ASIN, ACOS and ATAN give an angle in degrees")}}}}}
TOOLS = [CALCULATE]


@dataclass
class ToolCall:
    """A call as the model server gives it: its id, the tool's name and its arguments, still as text."""

    id: str = ""
    name: str = ""
    arguments: str = ""


class _Calculate(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    expression: str = Field(min_length=1, max_length=MAX_EXPRESSION)


def listed(call: ToolCall) -> bool:
    """Whether the call is to a tool on the list."""
    return call.name in {t["function"]["name"] for t in TOOLS}


def expression_of(call: ToolCall) -> str | None:
    """The calculation a call asks for, or None when its arguments aren't what the tool declares."""
    try:
        return _Calculate.model_validate(json.loads(call.arguments)).expression
    except (ValueError, ValidationError):
        return None


def turns_of(text: str, reasoning: str, calls: list[ToolCall], results: list[str]) -> list[dict]:
    """A turn in which the model called tools, and what each gave, as an OpenAI-compatible server takes them. The
    arguments are written anew from what was read of them, never as the model sent them: a call cut off halfway is no
    JSON, and the server refuses a request that holds one."""
    said = {"role": "assistant", "content": text, **({"reasoning_content": reasoning} if reasoning else {}),
            "tool_calls": [{"id": c.id, "type": "function", "function": {"name": c.name, "arguments": json.dumps({"expression": expression_of(c) or ""}, ensure_ascii=False)}} for c in calls]}
    return [said, *({"role": "tool", "tool_call_id": c.id, "name": c.name, "content": result}
                    for c, result in zip(calls, results, strict=True))]
