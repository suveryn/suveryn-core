"""Numbers that carry their own check, and a cadastral reference's form (``identifiers``, suveryn-tracker#100): the cases
are data beside the test (identifier_cases.json)."""

import json
from pathlib import Path

import pytest

from suveryn_harness.identifiers import valid

CASES = json.loads((Path(__file__).parent / "identifier_cases.json").read_text(encoding="utf-8"))["cases"]


@pytest.mark.parametrize("case", CASES, ids=lambda c: f"{c['form']}: {c['value']}")
def test_a_value_in_its_form_can_be_right_or_not(case):
    assert valid(case["form"], case["value"]) is case["valid"]


def test_every_form_has_cases_and_an_unknown_form_is_an_error():
    assert {"be.ssn", "be.vat", "be.ssn be.vat", "iban", "cadastral"} <= {c["form"] for c in CASES}
    for unknown in ("passport", "be.passport", "os.path"):
        with pytest.raises(ValueError):
            valid(unknown, "12345")
