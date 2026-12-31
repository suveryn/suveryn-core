"""The calculator's LibreOffice (``spreadsheet``, ``libreoffice``): the values it gives, held to exact fractions
(``stand_in_spreadsheet``) and to values worked out by hand, and what it can't be made to do.

Skipped without LibreOffice's Calc, except where SUVERYN_REQUIRE_LIBREOFFICE is on, where a missing one fails."""
import os
import random
import shutil
import time
from datetime import date
from decimal import Decimal

import pytest
from suveryn_harness import libreoffice, spreadsheet
from suveryn_harness.calc import CalcError, evaluate
from suveryn_harness.formula import FUNCTIONS
from suveryn_harness.settings import switch_is_on
from suveryn_harness.spreadsheet import CantCompute, NoCalculator, compute
from suveryn_limits import limits
import stand_in_spreadsheet as stand_in

REQUIRED = switch_is_on("SUVERYN_REQUIRE_LIBREOFFICE")
needs_libreoffice = pytest.mark.skipif(shutil.which(os.environ.get("SUVERYN_SOFFICE", "soffice")) is None and not REQUIRED,
                                       reason="LibreOffice (soffice) not installed")


@needs_libreoffice
@pytest.mark.parametrize("expression, result", [
    ("6.507,11 + 6.417,42", "12.924,53"), ("412.500,00 * 12%", "49.500,00"), ("10% + 5,5%", "15,5%"), ("-2 ^ 2", "-4"), ("2 ^ 3 ^ 2", "512"),
    ("412.500,00 * 3% * DAYS('15/02/2027'; '30/12/2026') / 365", "1.593,49"),
    ("15 februari 2027 - 30 december 2026", "47"), ("'12 maart 2026' + 30", "11/04/2026"),
    ("EDATE('31 januari 2027'; 1)", "28/02/2027"), ("EDATE('29/02/2024'; 12) + 1", "01/03/2025"),   # the month's last day
    ("YEARFRAC('1/1/2026'; '1/7/2026'; 4)", "0,50"),
    ("SUM(1.200,00; 1.350,00; 990,00)", "3.540,00"), ("AVERAGE(1.200,00; 1.350,00; 990,00)", "1.180,00"),
    ("MIN(1.200,00; 990,00)", "990,00"), ("MAX(1.200,00; 990,00)", "1.200,00"),
    # 300,000 over 240 months at 3%/12: P * i / (1 - (1 + i)^-n) = 1,663.79; 1,000 for ten years at 3%: 1,343.92;
    # ten yearly payments of 100 at 3%: 853.02
    ("PMT(3%/12; 240; -300.000,00)", "1.663,79"), ("FV(3%; 10; 0; -1.000,00)", "1.343,92"),
    # the first payment of that loan: 300,000 * 3%/12 = 750.00 interest, the rest capital; and the loan worked back
    ("IPMT(3%/12; 1; 240; -300.000,00)", "750,00"), ("PPMT(3%/12; 1; 240; -300.000,00)", "913,79"),
    ("NPER(3%/12; -1.663,79; 300.000,00)", "240,00"), ("RATE(240; -1.663,79; 300.000,00)", "0,25%"), ("MEDIAN(5; 1; 3)", "3,00"),
    # a triangle of 25 by 40 m at 30 degrees: 250 m2; 3-4-5; a circle of 5 m; 45 degrees and back
    ("25,00 * 40,00 * SIN(30°) / 2", "250,00"), ("SQRT(3,00 ^ 2 + 4,00 ^ 2)", "5,00"), ("PI() * 5,00 ^ 2", "78,54"), ("π * 5,00 ^ 2", "78,54"),
    ("SIN(35°)", "0,5736"), ("COS(RADIANS(60))", "0,50"), ("TAN(45 °)", "1,00"), ("ATAN(1)", "45,00°"), ("DEGREES(ASIN(0,5))", "30,00"),
    ("COS(90° - 30°)", "0,50"), ("ACOS(0,5) + 30°", "90,00°"), ("SIN(30°) ^ 2 + COS(30°) ^ 2", "1,00"),
    ("LN(10)", "2,3026"), ("LOG(1000)", "3,00"), ("LOG(8; 2)", "3,00"), ("EXP(1)", "2,7183"), ("SQRT(200,00)", "14,14"), ("PV(3%; 10; -100,00)", "853,02"),
])
def test_libreoffice_computes_each_kind_of_calculation(expression, result):
    assert evaluate(expression, ",").text == result


@needs_libreoffice
@pytest.mark.parametrize("expression, code", [("10 / (5 - 5)", "calc.division_by_zero"), ("PMT(3%/12; 0; -1,00)", "calc.no_result"),
                                              ("YEARFRAC('1/1/2026'; '1/7/2026'; 9)", "calc.no_result"), ("9^9^9^9", "calc.no_result"), ("SQRT(-1)", "calc.no_result"), ("LN(0)", "calc.no_result"), ("ACOS(2)", "calc.no_result"), ("TAN(90°)", "calc.too_long"), ("'12/03/2026' + 3000000", "calc.no_result")])
def test_what_has_no_result_says_why(expression, code):
    with pytest.raises(CalcError) as e:
        evaluate(expression)
    assert e.value.code == code


def _amount(r: random.Random) -> str:
    return f"{r.randrange(1, 10 ** r.randrange(3, 12)) / 100:,.2f}"


@needs_libreoffice
def test_its_results_are_those_of_exact_fractions(monkeypatch):
    """A thousand calculations with amounts up to a billion, as the reader gets them: the same from LibreOffice's 15
    digits and from exact fractions, to the last decimal. All in one sheet, so it takes a second."""
    r = random.Random(403)
    made = []
    for _ in range(1000):
        a, b, c = _amount(r), _amount(r), _amount(r)
        made.append(r.choice([f"{a} + {b} - {c}", f"SUM({a}; {b}; {c})", f"{a} * {r.randrange(1, 100) / 4}%", f"{a} / ({a} + {b}) * 100",
                              f"({a} + {b}) / 3", f"{a} * {r.randrange(1, 40)}", f"{a} * 3.5% * {r.randrange(1, 366)} / 365",
                              f"({a} - {b}) * 6%", f"AVERAGE({a}; {b}; {c})"]))
    asked: list[str] = []
    monkeypatch.setattr(spreadsheet, "compute", lambda formulas: [asked.append(f) or v for f, v in zip(formulas, stand_in.compute(formulas), strict=True)])
    exact = [evaluate(e).text for e in made]
    values = dict(zip(asked, compute(asked), strict=True))
    monkeypatch.setattr(spreadsheet, "compute", lambda formulas: [values[f] for f in formulas])
    assert [(e, evaluate(e).text) for e in made] == list(zip(made, exact, strict=True))


@needs_libreoffice
def test_a_value_an_error_and_a_date_come_back_each_as_what_it_is():
    value, error, day = compute(["1/8", "1/0", "DATE(2026;12;30)+1"])
    assert value == Decimal("0.125") and isinstance(error, CantCompute) and str(error) == "#DIV/0!" and day == date(2026, 12, 31)


@needs_libreoffice
def test_a_calculation_of_brackets_as_long_as_the_model_may_ask_neither_crashes_nor_hangs():
    deep = (limits.answer.calculation_chars - 1) // 2
    assert evaluate("(" * 20 + "1" + ")" * 20).text == "1"
    with pytest.raises(CalcError) as e:  # LibreOffice refuses brackets that deep
        evaluate("(" * deep + "1" + ")" * deep)
    assert e.value.code == "calc.no_result"


def test_libreoffice_starts_in_its_own_folder(tmp_path, monkeypatch):
    """Its start script goes back to the folder it was started from, and stops when its user can't: the sandbox's user
    can't open every folder the gateway can. Found with the appliance's sandbox."""
    (tmp_path / "soffice").write_text(f"#!/bin/sh\npwd > {tmp_path}/started-in\n")
    (tmp_path / "soffice").chmod(0o700)
    monkeypatch.setattr(libreoffice, "no_network_prefix", lambda seconds: [])
    (tmp_path / "work").mkdir()
    with pytest.raises(libreoffice.Unavailable):
        libreoffice.calculate(["1+1"], tmp_path / "work", program=str(tmp_path / "soffice"), seconds=5, check_seconds=5)
    assert (tmp_path / "started-in").read_text().strip() == str(tmp_path / "work")


@pytest.mark.parametrize("program", ["no-such-libreoffice", "/bin/true"])  # not there; there and gives nothing
def test_without_a_working_libreoffice_there_is_no_calculator(program, monkeypatch):
    monkeypatch.setenv("SUVERYN_SOFFICE", program)
    with pytest.raises(NoCalculator):
        compute(["1+1"])


def test_it_never_runs_with_a_network(tmp_path, monkeypatch):
    monkeypatch.setattr(libreoffice, "network_refused", lambda: False)
    monkeypatch.setattr(libreoffice, "without_network", lambda seconds: [])
    with pytest.raises(libreoffice.Unavailable):
        libreoffice.calculate(["1+1"], tmp_path, program="/bin/true", seconds=5, check_seconds=5)
    assert not (tmp_path / "libreoffice").exists()  # refused before anything runs


def test_its_process_gets_the_wrapper_and_none_of_the_gateways_secrets(tmp_path, monkeypatch):
    seen = tmp_path / "seen"
    wrapper = tmp_path / "wrapper"
    wrapper.write_text(f"#!/bin/sh\nenv > {seen}\necho \"$@\" >> {seen}\nprintf '{{\"values\": [{{\"value\": \"2\"}}]}}'\n")
    wrapper.chmod(0o700)
    monkeypatch.setenv("SUVERYN_CALCULATOR_WRAPPER", f"{wrapper} --as calculator")
    monkeypatch.setenv("SUVERYN_DATABASE_URL", "postgresql://fictional")
    assert compute(["1+1"]) == [2]
    text = seen.read_text()
    assert "fictional" not in text and "--as calculator" in text and "libreoffice.py" in text and "1+1" not in text


@pytest.mark.parametrize("answer", ["", "[]", "{}", '{"values": []}', '{"values": [{"value": "x"}]}', '{"values": [{}]}'])
def test_an_answer_that_isnt_one_is_no_result(answer, tmp_path, monkeypatch):
    (tmp_path / "wrapper").write_text(f"#!/bin/sh\nprintf '%s' '{answer}'\n")
    (tmp_path / "wrapper").chmod(0o700)
    monkeypatch.setenv("SUVERYN_CALCULATOR_WRAPPER", str(tmp_path / "wrapper"))
    with pytest.raises(NoCalculator):
        compute(["1+1"])


def test_libreoffice_is_stopped_at_its_time_limit(tmp_path):
    (tmp_path / "soffice").write_text("#!/bin/sh\nsleep 600 &\nwait\n")
    (tmp_path / "soffice").chmod(0o700)
    began = time.monotonic()
    with pytest.MonkeyPatch.context() as m, pytest.raises(libreoffice.TooSlow):
        m.setattr(libreoffice, "no_network_prefix", lambda seconds: [])
        libreoffice.calculate(["1+1"], tmp_path, program=str(tmp_path / "soffice"), seconds=0.5, check_seconds=5)
    assert time.monotonic() - began < 10


def test_every_function_the_model_may_use_only_computes():
    """The list, held here too: a function that reads the machine, a file or the web (INFO, CELL, WEBSERVICE) is no
    calculation. A change that adds one is decided, not slipped in."""
    assert set(FUNCTIONS) == {"SUM", "MIN", "MAX", "AVERAGE", "MEDIAN", "DAYS", "EDATE", "YEARFRAC", "PMT", "IPMT", "PPMT", "PV", "FV", "NPER", "RATE",
                              "SQRT", "EXP", "LN", "LOG", "PI", "SIN", "COS", "TAN", "ASIN", "ACOS", "ATAN", "RADIANS", "DEGREES"}
