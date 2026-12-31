import random
from fractions import Fraction

import pytest
from suveryn_harness import formula, spreadsheet
from suveryn_harness.calc import CalcError, Calculator, evaluate
from suveryn_harness.support import unverified_figures
from suveryn_harness.values import decimal_style
from suveryn_limits import limits


def calculated(expression: str, source: str, cited_sources: list[str] | None = None):
    """A calculation as the model is told it, and as the answer carries it, its figures checked."""
    c = Calculator(source)
    text = c.run(expression)
    return text, c.check_figures([source] if cited_sources is None else cited_sources)


SOURCE = "Nettobedrag: + 6.507,11 EUR\nNettobedrag: + 6.417,42 EUR\n3.000 stukken aan 2,15 EUR"


@pytest.mark.parametrize("expression, result", [
    ("6.507,11 + 6.417,42", "12.924,53"),          # Belgian style, grouping kept
    ("6,507.11 + 6,417.42", "12,924.53"),          # English style
    ("6 507,11 + 6 417,42", "12 924,53"),          # space grouping
    ("6507.11 - 6417.42", "89.69"),
    ("3.000 * 2,15", "6.450,00"),                  # "3.000" is read as thousands because 2,15 shows the style
    ("-(10,00 + 22,89)", "-32,89"),
    ("100 / 3", "33.33"),                          # division: at least 2 decimals, rounded half up
    ("0,25 * 0,25", "0,0625"),                     # products keep their exact decimals
    ("2,5 * 2,5", "6,25"),
    ("412.500,00 * 12%", "49.500,00"), ("412.500,00 * 12,5 %", "51.562,50"), ("10% + 5,5%", "15,5%"),
    ("412.500,00 + 412.500,00 * 12%", "462.000,00"), ("412.500,00 * (1 + 12%)", "462.000,00"), ("412.500,00 * (1 - 3%)", "400.125,00"),
    ("100,00 * (1 + 12% + 3%)", "115,00"), ("SUM(3%; 2,5%)", "5,5%"), ("412.500,00 * MAX(12%; 3%)", "49.500,00"),
    ("0.5 * 25,00 * 40,00", "500,00"), ("0,5 * 25.00 * 41.00", "512.50"), ("0,5 * 3", "1,5"),  # half, whichever way it is written
    ("48,6 miljoen - 31,2 miljoen", "17.400.000"), ("1,5 miljoen * 12%", "180.000"), ("1.250.000 / 40,3399", "30.986,69"),
    ("245.000 * 1,5%", "3.675"), ("245.100 * 1,5%", "3.676,50"),
    ("1.000,00 * 1,02 ^ 2", "1.040,40"), ("-2 ^ 2", "-4"), ("2 ^ 3 ^ 2", "512"),  # as in mathematics, not as Excel
    ("SUM(1.200,00; 1.350,00; 990,00)", "3.540,00"), ("average(1.200,00; 1.350,00; 990,00)", "1.180,00"),
    ("SUM(1.500, 2.250, 3,50)", "3.753,50"),       # a comma and a space separate too
    ("DAYS('15 februari 2027'; '30/12/2026')", "47"), ("15/02/2027 - 30/12/2026", "47"),  # a date's strokes are no divisions
    ("'12 maart 2026' + 30", "11/04/2026"),
    ("412.500,00 * 3% * DAYS('15/02/2027'; '30/12/2026') / 365", "1.593,49"),
    ("(99999999999,99 - 99999999999,98) * 1", "0,01"),
    ("6.507,11 EUR + 6.417,42 €", "12.924,53"),    # currencies are ignored
    ("1 + 2 × 3", "7"),
])
def test_evaluate(expression, result):
    assert evaluate(expression).text == result


@pytest.mark.parametrize("expression", [
    "1.250 + 3.000", "1 / 0", "2 +", "(1 + 2", "import os", "",
    "412.500,00 + 12%", "412.500,00 - 3%", "12% + 412.500,00", "(100,00 + 50,00) + 12%",  # no 412.500,12
    "SUM(412.500,00; 12%)", "412.500,00 - SUM(3%; 2%)", "412.500,00 + MAX(12%; 3%)", "MAX(412.500,00; 12%)", "1 + 5 + 12%",
    "SIN(30)", "SIN(30%)", "SIN()", "COS(30° * 2)", "30° + 5", "SQRT(30°)", "DEGREES(30)", "PI(3)", "SIN(30°15'20\")", "ASIN(30°)", "30°%", "'1/2/2026'°",
    "SUM(1500,2250)", "SUM(1,500)", "DAYS('1/2/2026')", "DAYS(5; 3)", "MAX('1/2/2026'; 3)", "'1/2/2026' + '1/3/2026'",
    "'1/2/2026' * 2", "3 - '1/2/2026'", "5%%", "WEBSERVICE('http://x')", "INFO('system')", "A1 + 1", "'x' + 1", "=1 + 1",
    "SUM(1; 2", "HYPERLINK(1; 2)", "1 + #REF!", "$s.A1 + 1", "1:2", "{1; 2} + 1", "1 & 2", "'30/02/2026' + 1", "YEARFRAC('1/1/2026'; '1/7/2026')",
    "1.5 + 2,25", "12.5 + 1.000,00", "1.250,50 + 2,500.00", "1.250,50 + 3,000,000",  # mixed styles
])
def test_refuses_rather_than_guesses(expression):
    with pytest.raises(CalcError):
        evaluate(expression)


def test_a_calculation_is_said_with_its_result_and_its_figures_are_checked_against_the_sources():
    text, calcs = calculated("6.507,11 + 6.417,42", SOURCE)
    assert text == "6.507,11 + 6.417,42 = 12.924,53"
    assert calcs[0].result == "12.924,53" and calcs[0].figures_not_in_sources == []
    _, calcs = calculated("6.507,11 + 999,99", SOURCE)
    assert calcs[0].figures_not_in_sources == ["999,99"]
    _, calcs = calculated("2.500,00 + 1", "Prijs: 12.500,00 EUR, 1 perceel")
    assert calcs[0].figures_not_in_sources == ["2.500,00"]  # part of a longer number is not a match
    _, calcs = calculated("6.507,11 + 6.417,42", SOURCE, cited_sources=["Nettobedrag: + 6.507,11 EUR"])
    assert calcs[0].figures_not_in_sources == ["6.417,42"]  # only the cited passages count


def test_share_as_percentage_is_exact_and_100_is_not_a_missing_figure():
    text, calcs = calculated("6.507,11 / (6.507,11 + 6.417,42) * 100", SOURCE)
    assert calcs[0].result == "50,35" and calcs[0].error is None
    assert calcs[0].figures_not_in_sources == []
    _, calcs = calculated("6.507,11 / 200", SOURCE)
    assert calcs[0].figures_not_in_sources == ["200"]  # only the percentage factor is exempt


def test_whole_number_division_uses_the_sources_decimal_separator():
    assert calculated("1250 / 3", SOURCE)[0].startswith("1250 / 3 = 416,67\n")


def test_failed_calculation_is_visible_not_silent():
    text, calcs = calculated("1.250 + 3.000", SOURCE)
    assert text.startswith("1.250 + 3.000 = ? (")  # and why, for the model; the note under the answer says it to the reader
    assert calcs[0].result is None and calcs[0].error and calcs[0].code == "calc.decimal_separator_unclear"


def test_why_a_calculation_fails_is_a_code_the_screen_words():
    codes = {e: calculated(f"{e}", SOURCE)[1][0].code for e in ("10 / 0", "abc", "6.507,11 + 1,250.5")}
    assert codes == {"10 / 0": "calc.division_by_zero", "abc": "calc.unreadable", "6.507,11 + 1,250.5": "calc.number_styles_mixed"}


def test_a_calculation_with_more_digits_than_a_spreadsheet_keeps_is_refused_never_rounded_without_a_word():
    assert evaluate("9.999.999.999.998,99 + 1,00").text == "9.999.999.999.999,99"  # 15 digits
    for expression in ("99.999.999.999.999,99 + 1,00", "9.999.999.999.999,99 + 1,00", "9999999999999999 + 1",
                       "999.999.999,99 * 999.999.999,99"):
        with pytest.raises(CalcError) as e:
            evaluate(expression)
        assert e.value.code == "calc.too_long", expression


def test_a_division_inside_a_calculation_loses_nothing_on_the_way():
    """A third stays a third until the result is written: only the result is rounded, once."""
    assert evaluate("(1 / 3 + 1 / 3 + 1 / 3) * 900").text == "900.00"
    assert evaluate("1 / 3 * 3").text == "1.00"
    assert evaluate("2 / 3").text == "0.67" and evaluate("1 / 3").text == "0.33"
    assert evaluate("1 / 7 * 7000000").text == "1000000.00"


def test_the_result_is_rounded_half_up_away_from_zero():
    assert evaluate("1 / 8").text == "0.13" and evaluate("0 - 1 / 8").text == "-0.13"  # 0.125
    assert evaluate("1 / 200").text == "0.01" and evaluate("1 / 201").text == "0.00"
    assert evaluate("0 - 1 / 201").text == "0.00"  # what rounds to zero has no sign
    assert evaluate("10 / 4").text == "2.50" and evaluate("0,5 * 0,5").text == "0,25"
    assert evaluate("1,5 * 1,5 * 1,5 * 1,5").text == "5,0625" and evaluate("0,001 * 0,001 * 0,5").text == "0,000001"  # at most 6: 0.0000005


def test_a_calculator_that_cant_run_says_so(monkeypatch):
    def gone(formulas):
        raise spreadsheet.NoCalculator("LibreOffice isn't installed here")
    monkeypatch.setattr(spreadsheet, "compute", gone)
    text, calcs = calculated("6.507,11 + 6.417,42", SOURCE)
    assert "= ?" in text and calcs[0].code == "calc.unavailable"


def test_the_formula_is_written_anew_from_what_was_read():
    asked = []
    def number(figure):
        asked.append(figure)
        return "7"
    made = formula.write(formula.tokens("412.500,00 EUR × 3 % × days(“15 februari 2027”, '1/1/2026') ÷ 365"), number)
    assert made.text == "7*(7)%*DAYS(DATE(2027;2;15);DATE(2026;1;1))/7" and asked == ["412.500,00", "3", "365"]
    assert formula.write(formula.tokens("edate('31/1/2027'; 1)"), str).text == "(DATE(1899;12;30)+EDATE(DATE(2027;1;31);1))"


DEED = "Kavel 1: 200.000,00 EUR. Kavel 2: 150.000,00 EUR. Verleden op 21.01.2026, artikel 3.2."


@pytest.mark.parametrize("answer, flagged", [
    ("Samen 350.000,00 EUR.", ["350.000,00"]),                       # worked out by the model itself
    ("Kavel 1 is 200.000 EUR [1].", []),                             # same value as the passage's 200.000,00
    ("Verleden op 21.01.2026, kavel 2, pagina 57, 3 kavels.", []),   # dates and small plain numbers aren't amounts
    ("Artikel 3.2 [1].", []),                                        # as written in the passage
    ("Ongeveer 12,5 % en 1.234.567 EUR.", ["12,5 %", "1.234.567"]),      # a percentage as written, with its sign
    ("Twee keer 350.000,00 en nog eens 350.000,00.", ["350.000,00"]),  # once each
    ("Referentie 4182957.", ["4182957"]),                            # five digits or more are checked
])
def test_unverified_figures_in_the_answer_text(answer, flagged):
    assert unverified_figures(answer, [], DEED) == flagged


def test_system_calculations_and_the_users_own_figures_are_not_flagged():
    r = Calculator(DEED)
    text = f"Samen {r.run('200.000,00 + 150.000,00')} EUR; dus 350.000,00 EUR in totaal."
    assert unverified_figures(text, r.calculations, DEED) == []
    assert unverified_figures("Nee, 410.000 staat niet in de akte.", [], DEED, asked="Is het 410.000?") == []


def test_deep_nesting_is_a_calculation_error_not_a_crash():
    for expression in ("(" * 3000 + "1" + ")" * 3000, "2 ^ " * 3000 + "1"):
        with pytest.raises(CalcError):
            evaluate(expression)


def test_a_document_says_once_how_it_writes_decimals():
    assert decimal_style("Ten belope van 398.512,60 EUR, 6,49%; zie punt 2.15 van 12.05.2014.") == "comma"
    assert decimal_style("Investors invest 398,512.60 EUR at 12.75 EUR per Share (clause 2.15).") == "point"
    assert decimal_style("Total 241.044 100,00% … EUR 764.35") == "mixed"  # an English agreement with a Dutch table
    assert decimal_style("Artikel 2.15, op 12.05.2014, 31.256 aandelen.") is None  # clause numbers and dates say nothing
    # An amount at the end of a clause, before a comma or a full stop, says the style too (suveryn-tracker#379)
    assert decimal_style("Larkspur subscribes for EUR 609,375.00, and Northgate for EUR 390,512.50.") == "point"
    assert decimal_style("De koopprijs bedraagt 412.500,00. Het voorschot is 41.250,00.") == "comma"
    assert decimal_style("Total 1,250.00.5 and 412.500,00,5") is None  # a separator and a digit: no amount ends there


def test_a_figure_that_reads_either_way_is_read_as_its_documents_write_it_and_only_then():
    """Decision of 10 November 2026: "31.256 + 52.418" across a Dutch deed was refused, and the model did the sum
    itself. A figure that reads either way is read in the style of the documents that write it: every such figure in
    a passage, the documents writing them agreeing on one style, a "mixed" one saying nothing; else refused."""
    deed = ("De inbreng in geld ten belope van 398.512,60 EUR, met uitgifte van 31.256 nieuwe aandelen. "
            "Als vergoeding werden 52.418 nieuwe aandelen uitgegeven, zodat het totaal op 259.371 werd gebracht.")
    table = "Total 175.697 83.674 259.371 100,00% … EUR 764.35"
    agreement = "The Cash Investors invest 398,512.60 EUR for 31,256 Shares; the others for 52,418 Shares."
    assert ((r := evaluate("31.256 + 52.418", ",", [(deed, "comma")])).text, r.read_as) == ("83.674", ["31.256", "52.418"])
    assert evaluate("31,256 + 52,418", ",", [(agreement, "point")]).text == "83,674"
    # a "mixed" document says nothing, and doesn't stop a document that settles it
    assert evaluate("259.371 - (31.256 + 52.418)", ",", [(table, "mixed"), (deed, "comma")]).text == "175.697"
    for written in ([], [(deed, None)], [(table, "mixed")], [(deed, "comma"), ("Total 31.256 at 1.25 EUR", "point")],
                    [("Er zijn 31.256 aandelen.", "comma")]):  # nothing, unknown, mixed only, two disagree, 52.418 not written
        with pytest.raises(CalcError):
            evaluate("31.256 + 52.418", ",", written)
    r = Calculator(deed, [(deed, "comma")])
    assert r.run("31.256 + 52.418") == "31.256 + 52.418 = 83.674"
    assert (r.calculations[0].read_as, r.calculations[0].read_with) == (["31.256", "52.418"], ",")


def test_a_calculations_figure_is_found_in_a_passage_that_writes_it_otherwise():
    """The calculator read figures by their text, so "412.500,00" was reported missing from a passage writing
    "412 500,00" (found with the planted-error benchmark, 10 November 2026). It now asks the harness's one reader."""
    src = "De prijs bedraagt 412 500,00 EUR en de kosten 10 000,00 EUR."
    text, calcs = calculated("412.500,00 + 10.000,00", src)
    assert "= 422.500,00" in text and calcs[0].figures_not_in_sources == []
    text, calcs = calculated("412.500,00 + 11.000,00", src)
    assert calcs[0].figures_not_in_sources == ["11.000,00"]  # a figure the passage doesn't hold still is


def test_a_part_of_a_whole_is_computed_when_either_reading_gives_the_same():
    """suveryn-tracker#112, from the GPU round of 11 November: "250.000 / 750.000 * 100" was refused, because no
    document said whether its figures are thousands or decimals, and the person got no percentage. Both readings
    give 33,33, so it is computed. A sum or a product still differs by the reading and is still refused."""
    assert evaluate("250.000 / 750.000 * 100", ",").text == "33,33"
    assert evaluate("83.674 / 259.371 * 100", ".").text == "32.26"
    assert evaluate("(750.000 - 250.000) / 750.000 * 100", ",").text == "66,67"
    r = Calculator("Er zijn 250.000 aandelen van de 750.000.", [])
    assert r.run("250.000 / 750.000 * 100").startswith("250.000 / 750.000 * 100 = 33,33\n")
    assert r.calculations[0].error is None and r.calculations[0].read_as == []
    for expression in ("250.000 + 750.000", "250.000 * 3", "250.000 / 750"):
        with pytest.raises(CalcError):
            evaluate(expression, ",")


def test_a_figure_written_in_words_money_is_still_a_figure():
    assert evaluate("1.500 euro + 2.250,00 euros").text == "3.750,00" and evaluate("1,500 dollars + 2,250.50").text == "3,750.50"


@pytest.mark.parametrize("asked, kept", [
    (["1.250 + 3.000", "1.250,00 + 3.000,00"], ["1.250,00 + 3.000,00"]),                    # refused, then asked another way
    (["6.507,11 + 6.417,42", "6.507,11  +  6.417,42"], ["6.507,11 + 6.417,42"]),            # asked for twice
    (["4.210 + 1.250", "10 + 5"], ["4.210 + 1.250", "10 + 5"]),                              # refused, and another made: both told
    (["10 + 5", "4.210 + 1.250"], ["10 + 5", "4.210 + 1.250"]),
    (["1 / 0"], ["1 / 0"]),
    (["4.210 - 1.250", "4.210,00 + 1.250,00"], ["4.210 - 1.250", "4.210,00 + 1.250,00"]),    # another calculation
])
def test_only_a_calculation_the_model_asked_another_way_is_left_out(asked, kept):
    c = Calculator("Er zijn 4.210 aandelen A en 1.250 aandelen B.")
    for expression in asked:
        c.run(expression)
    c.settle()
    assert [x.expression for x in c.calculations] == kept


def test_a_figure_that_is_an_earlier_result_is_the_servers_own():
    c = Calculator(SOURCE)
    for expression in ("6.507,11 + 6.417,42", "12.924,53 * 2", "12.924,54 * 2"):
        c.run(expression)
    assert [x.figures_not_in_sources for x in c.check_figures([SOURCE])] == [[], ["2"], ["12.924,54", "2"]]
    deed = "Er zijn 250.000 aandelen A en 150.000 aandelen B, aan 12,50 EUR."
    c = Calculator(deed, [(deed, "comma")])
    c.run("250.000 + 150.000")
    assert c.run("400.000 * 10 / 100").endswith("= 40.000,00")  # read as the server wrote it, though no document has it


def test_a_date_is_looked_for_in_the_sources_by_what_it_says():
    deed = "Verleden op 30 december 2026. De prijs van 412.500,00 EUR wordt betaald op vijftien februari tweeduizend zevenentwintig."
    c = Calculator(deed)
    c.run("DAYS('15/02/2027'; '30/12/2026')")
    c.run("DAYS('16/02/2027'; '30/12/2026')")
    c.run("'30/12/2026' + 47")
    assert [x.figures_not_in_sources for x in c.check_figures([deed])] == [[], ["16/02/2027"], []]


@pytest.mark.parametrize("expression, answer, stated", [
    ("'30/12/2026' + 47", "Dat is op 15 februari 2027 [1].", True), ("'30/12/2026' + 47", "Dat is op 16 februari 2027 [1].", False),
    ("10% + 5,5%", "Samen 15,5 % [1].", True), ("10% + 5,5%", "Samen 16,5 % [1].", False),
])
def test_a_date_or_a_percentage_is_given_however_the_answer_writes_it(expression, answer, stated):
    c = Calculator("Op 30 december 2026, 47 dagen, 10% en 5,5%.")
    c.run(expression)
    assert (c.write_into(answer, [c.source], {1}) == answer) is stated and c.calculations[0].stated is stated


LATE = "Saldo 412.500,00 EUR, interest 3% per jaar van 365 dagen, van 30 december 2026 tot 15 februari 2027."
DAYS = "DAYS('15 februari 2027'; '30 december 2026') / 365"


def ran(source: str, *asked: str) -> tuple[Calculator, list[str]]:
    c = Calculator(source)
    return c, [c.run(expression).split("\n")[0] for expression in asked]


def test_a_rounded_result_has_a_name_that_stands_for_its_calculation():
    """A review's find: 47 / 365 given as 0,13, and the interest over 0,13 of a year: 1.608,75 for 1.593,49."""
    c = Calculator(LATE)
    assert c.run(DAYS) == f"{DAYS} = 0,13\n(rounded; in a next calculation, write R1 for this result)"
    assert c.run("412.500,00 * 3% * r1").startswith(f"412.500,00 * 3% * ({DAYS}) = 1.593,49\n")
    assert c.run("R2 / 2").startswith(f"(412.500,00 * 3% * ({DAYS})) / 2 = 796,75")
    c.settle()
    assert c.write_into("De helft is 796,75 euro [1].", [LATE], {1}) == "De helft is 796,75 euro [1]."
    assert [(x.result, x.step, x.figures_not_in_sources) for x in c.check_figures([LATE])] == [
        ("0,13", True, []), ("1.593,49", True, []), ("796,75", False, ["2"])]


def test_a_rounded_result_written_as_a_figure_is_only_added():
    c, said = ran(LATE, f"412.500,00 * 3% * {DAYS}", "412.500,00 + 1.593,49", "414.093,49 / 2", "R2 / 2")
    assert said[1].endswith("= 414.093,49")  # as money is added
    # no more exact than its parts, so it has no name of its own: theirs
    assert said[2] == "414.093,49 / 2 = ? (414.093,49 is a rounded result: write (412.500,00 + R1) for it)"
    assert said[3] == "R2 / 2 = ? (R2 adds up rounded results: write (412.500,00 + R1) for it)"
    assert c.run("(412.500,00 + R1) / 2").split("\n")[0].endswith("= 207.046,75")
    c.settle()
    assert [x.result for x in c.calculations] == ["1.593,49", "414.093,49", None, "207.046,75"]  # the first refusal was made
    # two results that read the same: the model says which, the server never guesses
    c, said = ran(LATE, "47 / 365", "48 / 365", "412.500,00 * 3% * 0,13", "412.500,00 * 3% * R1")
    assert "write R1 or R2 for it" in said[2] and said[3].endswith("= 1.593,49")
    c.settle()
    assert [x.result for x in c.calculations] == ["0,13", "0,13", "1.593,49"]
    # written out by the model itself
    c, said = ran(LATE, DAYS, "412.500,00 * 3% * 0,13", f"412.500,00 * 3% * {DAYS}")
    c.settle()
    assert [x.result for x in c.calculations] == ["0,13", "1.593,49"]


def test_the_advice_on_a_rounded_result_can_be_followed_as_it_is_written():
    # over two periods, their parts of a year added up first: 2.598,75 with what was rounded
    c, said = ran(LATE, "47 / 365", "29 / 365", "0,13 + 0,08", "412.500,00 * 3% * 0,21", "412.500,00 * 3% * R3", "412.500,00 * 3% * (R1 + R2)")
    assert said[3].endswith("write (R1 + R2) for it)") and said[4].endswith("write (R1 + R2) for it)") and said[5].endswith("= 2.576,71")
    c.settle()
    assert c.write_into("De interest is 2.576,71 euro [1].", [LATE], {1}) == "De interest is 2.576,71 euro [1]."  # the sum is a step
    # a total isn't a step because something else was calculated with a part of it
    c, _ = ran(LATE, f"412.500,00 * 3% * {DAYS}", "412.500,00 + 1.593,49", "R1 / 2")
    c.settle()
    assert "= 414.093,49" in c.write_into("De halve interest is 796,75 euro; samen 412.500,00 euro [1].", [LATE], {1})
    assert [x.stated or x.step for x in c.calculations] == [True, False, True]
    # below zero, a percentage, and one written shorter than it was given
    assert ran("", "(100,00 - 200,00) / 3", "-33,33 * 3")[1][1].endswith("(-33,33 is a rounded result: write R1 for it)")
    assert ran("", "AVERAGE(3%; 4%; 4%)", "412.500,00 * 3,67%", "412.500,00 * R1")[1][1:] == [
        "412.500,00 * 3,67% = ? (3,67% is a rounded result: write R1 for it)", "412.500,00 * (AVERAGE(3%; 4%; 4%)) = 15.125,00"]
    assert "write R1 for it" in ran(LATE, "183 / 365", "412.500,00 * 3% * 0,5")[1][1]
    assert "write R1 for it" in ran(LATE, f"412.500,00 * 3% * {DAYS}", "1593,49 * 2")[1][1]
    assert ran(LATE, f"412.500,00 * 3% * {DAYS}", "R1 + 1.593,49")[1][1].endswith("= 3.186,98")


def test_no_figure_that_comes_from_rounding_is_ever_multiplied_or_divided():
    """The rule, over a thousand chains of calculations that go on from earlier results by name, as given, or written
    shorter: each is refused, or right to what adding up rounded amounts may lose."""
    r = random.Random(403)
    document = ["412.500,00", "1.250,75", "365", "47", "99,90"]
    held = {Fraction(f.replace(".", "").replace(",", ".")) for f in document}
    made = refused = 0
    for _ in range(1000):
        c = Calculator(" en ".join(document))
        exact: list[Fraction | None] = []
        for _ in range(5):
            sides = []
            for _ in range(2):
                i = r.randrange(len(exact)) if exact else 0
                if exact and exact[i] is not None and r.random() < 0.7:
                    given = c.calculations[i].result
                    how = r.choice(["name", "given", "shorter"])
                    written = f"R{i + 1}" if how == "name" else given.rstrip("0").rstrip(",") if how == "shorter" and "," in given else given
                    value = None if how == "name" else Fraction(written.replace(".", "").replace(",", "."))
                    sides.append((f"({written})", value if value is not None and abs(value) in held else exact[i]))  # one a document holds is the document's
                else:
                    figure = r.choice(document)
                    sides.append((figure, Fraction(figure.replace(".", "").replace(",", "."))))
            (a, x), (b, y) = sides
            sign = r.choice("+-*/")
            said = c.run(f"{a} {sign} {b}")
            result = c.calculations[-1].result
            if result is None:
                exact.append(None)
                refused += "rounded result" in said
                continue
            right = x + y if sign == "+" else x - y if sign == "-" else x * y if sign == "*" else x / y
            got = Fraction(result.replace(".", "").replace(",", "."))
            # a figure without decimals ("3" for 3,00) is one of its own: the reader is told it stands in no source
            told = c.check_figures([c.source])[-1].figures_not_in_sources
            assert told or abs(got - right) <= Fraction(8, 100), ([x.expression for x in c.calculations], result, right)
            exact.append(None if told else right)
            made += not told
    assert made > 2000 and refused > 200


@pytest.mark.parametrize("asked, answer, given", [
    ("50.000,00 * (1 + 3%) ^ 10", "Dat is 67.195,82 euro [1].", True), ("50.000,00 * (1 + 3%) ^ 10", "Dat is 67.195,83 euro [1].", False),
    ("47 / 365", "Dat is 0,1288 van een jaar [1].", True), ("47 / 365", "Dat is 0,1289 van een jaar [1].", False),
    ("47 / 365", "Dat is 0,1 van een jaar [1].", False),  # one decimal says too little to be taken for it
])
def test_a_result_may_be_given_with_more_or_fewer_decimals(asked, answer, given):
    c = Calculator("50.000,00 aan 3% over 10 jaar, 47 van 365 dagen")
    c.run(asked)
    assert (c.write_into(answer, [c.source], {1}) == answer) is given and c.calculations[0].stated is given
    assert (unverified_figures(answer, c.calculations, c.source) == []) is given or answer.count("0,1 ")


def test_an_answer_in_the_documents_millions_is_the_calculators():
    offer = "For EUR 4 million or more, each EUR 1 million earns EUR 2.348 million; the maximum is EUR 48.6 million, then EUR 31.2 million."
    for asked, answer, right in (("4 * 2.348", "It earns EUR 9.392 million [1].", True), ("48.6 - 31.2", "That is EUR 17.4 million more [1].", True),
                                 ("48.6 million - 31.2 million", "That is EUR 17.4 million more [1].", True), ("4 * 2.348", "It earns EUR 9.393 million [1].", False), ("4 * 2.348 million", "It earns EUR 9,392,000 [1].", True),
                                 # a share is not in millions
                                 ("31.2 / 48.6 * 10", "That is EUR 6.42 million [1].", False)):
        c = Calculator(offer, [(offer, "point")])
        c.run(asked)
        assert (c.write_into(answer, [offer], {1}) == answer) is right and (unverified_figures(answer, c.calculations, offer, style="point") == []) is right, asked


def test_the_two_of_a_square_and_the_one_of_a_rate_need_no_source():
    c = Calculator("30.00 m by 45.00 m")
    c.run("30.00^2 + 45.00^2")
    c.run("30.00^2 * 2")
    c.run("30.00^5")
    c.run("30.00 * (1 + 45.00%)")
    c.run("30.00 * 1")
    c.run("30.00 * (1 + 45.00%)^2")
    c.run("(30.00 + 45.00)^2")
    assert [x.figures_not_in_sources for x in c.check_figures([c.source])] == [[], ["2"], ["5"], [], ["1"], ["2"], []]


def test_the_reader_is_told_how_a_figure_was_read():
    """An English "2.348" was said to be read with a decimal comma, while it was read, rightly, with a point."""
    for figure, style, separator, result in (("2.348", "point", ".", "9.392"), ("2.348", "comma", ",", "9.392"), ("2,348", "point", ".", "9,392")):
        c = Calculator(f"It is {figure} here", [(f"It is {figure} here", style)])
        c.run(f"4 * {figure}")
        calc = c.calculations[0]
        assert (calc.read_as, calc.read_with, calc.result) == ([figure], separator, result), (figure, style)


def test_a_figure_of_the_persons_own_question_is_still_reported():
    c = Calculator("De prijs is 412.500,00 EUR.", asked="De prijs is toch 400.000,00 euro?")
    c.run("400.000,00 * 12%")
    assert "400.000,00" in c.check_figures([c.source])[0].figures_not_in_sources


def test_a_name_in_the_question_is_no_results_name():
    c = Calculator("De prijs is 1.500,00 EUR voor 7 percelen.", asked="Wat kost het in zone R1?")
    c.run("1.500,00 / 7")
    assert c.without_names("In zone R1 is dat 214,29.") == "In zone R1 is dat 214,29."


def test_a_rates_many_decimals_dont_decide_how_an_amount_is_read():
    """1.250 m2 at 40.3399, in a document that writes a decimal comma: never 1.25."""
    deed = "1.250 m2 aan 40.3399, dat is 12,50 per stuk"
    with pytest.raises(CalcError):
        evaluate("1.250 * 40.3399", ",", [(deed, "comma")])
    with pytest.raises(CalcError):
        evaluate("0.5 * 1.250", ",", [])
    assert evaluate("23000 * 0,000416", ",").text == "9,568000"


def test_a_part_copied_wrong_is_added_beside_the_whole():
    c = Calculator("1.500,00 en 2.250,75 en 4.210,00")
    c.run("1.500,00 + 2.250,75")
    c.run("1.500,00 + 2.250,75 + 4.210,00")
    said = c.write_into("De prijs is 2.250,75; met het voorschot 7.960,75 [1].", [c.source], {1})
    assert said.endswith("1.500,00 + 2.250,75 = 3.750,75") and c.calculations[0].part and not c.calculations[0].step


def test_a_part_of_the_calculation_the_answer_gives_is_no_result_of_its_own():
    c = Calculator("30 m, 45 m en 25 m")
    for expression in ("(30^2 + 45^2 - 25^2) / (2 * 30 * 45)", "30^2 + 45^2 - 25^2", "2 * 30 * 45"):
        c.run(expression)
    assert c.write_into("Dat is 0,85 [1].", [c.source], {1}).startswith("Dat is 0,85 [1].\n\n") and [x.part for x in c.calculations] == [False, True, True]
    # its sign stays with a figure whose source is added
    c = Calculator("30 m, 45 m en 25 m")
    c.run("30 / 45%")
    assert "[1]" in c.write_into("Dat is 66,67.", [c.source], set())


def test_the_reader_never_sees_a_results_name():
    c, _ = ran(LATE, DAYS, f"412.500,00 * 3% * {DAYS}")
    assert c.without_names("Dat is R1 van een jaar, dus R2 euro; zie R3 en R12.") == "Dat is 0,13 van een jaar, dus 1.593,49 euro; zie R3 en R12."
    assert c.without_names("Dat is 0,13 [1][calc00100] van een jaar.") == "Dat is 0,13 [1] van een jaar."
    c, _ = ran(LATE + " Zie bijlage R1.", DAYS)
    assert c.without_names("Zie bijlage R1.") == "Zie bijlage R1."


def test_a_refused_calculation_that_is_never_made_stays_though_another_was():
    c, _ = ran(LATE, DAYS, "412.500,00 * 3% * 0,13", "100,00 + 50,00")
    c.settle()
    assert [(x.code, x.step) for x in c.calculations] == [(None, False), ("calc.unreadable", False), (None, False)]


@pytest.mark.parametrize("asked", [
    ("3% / 12", "240 + 0 * 3"),                      # 0,00 is a result, 0 a figure
    ("47,99 / 4", "412.500,00 * 3% / 12"),           # 12,00 and 12
    ("100,00 / 4", "25,00 * 3"),                     # not rounded
    ("1 / 3", "0,33 * 100,00"),                      # the document holds it
])
def test_a_figure_that_only_looks_like_a_result_is_a_figure(asked):
    _, said = ran("0,33 deel van 100,00", *asked)
    assert "?" not in said[1] and said[1].startswith(f"{asked[1]} = ")


def test_names_stand_only_for_results_made_before_and_never_grow_without_end():
    for asked in (("R1 + 1",), ("1 / 0", "R1 + 1"), ("1 / 3", "R2 + 1"), ("1 / 3", "R0 + 1")):
        assert "= ? (there is no result of that name)" in ran("", *asked)[1][-1]
    _, said = ran("", "1 / 3", "MAX(R1; 0,10)", "R2 / 2", "0 - 0,33", "0,33 + 1")  # none goes back to itself
    assert said[2].endswith("= 0,17") and said[4].endswith("= 1,33")
    _, said = ran("", "1 / 3", *["MAX(0,33; 0,10)"] * 40, "0,33 * 2")  # nor does the advice
    assert max(map(len, said)) < 20 * limits.answer.written_out_chars and "the whole calculation" in said[-1]
    c, said = ran("", "1 / 3", *(f"R{i} + R{i}" for i in range(1, 30)))
    assert max(len(x.expression) for x in c.calculations) <= limits.answer.written_out_chars and any("too long" in x for x in said)


def test_the_twelve_months_of_a_years_rate_are_no_figure_to_check():
    c = Calculator("300.000,00 EUR aan 3% over 240 maanden")
    c.run("300.000,00 * 3% / 12")
    c.run("300.000,00 / 12")
    assert [x.figures_not_in_sources for x in c.check_figures([c.source])] == [[], ["12"]]


@pytest.mark.parametrize("answer, added", [
    ("Er is een overschot van 500,00 euro [1].", True), ("Er is een tekort van 500,00 euro [1].", True),  # no rule tells them apart
    ("Het saldo is -500,00 euro [1].", False), ("Het saldo is - EUR 500,00 [1].", False),
])
def test_a_result_below_zero_given_without_its_sign_is_added_with_it(answer, added):
    c = Calculator("1.000,00 ontvangen, 1.500,00 betaald")
    c.run("1.000,00 - 1.500,00")
    assert c.write_into(answer, [c.source], {1}) == answer + ("\n\n1.000,00 - 1.500,00 = -500,00" if added else "")
    assert c.calculations[0].stated  # not asked again for it


def test_a_calculator_that_cant_run_is_asked_once_in_an_answer(monkeypatch):
    asked = []
    def gone(formulas):
        asked.append(formulas)
        raise spreadsheet.NoCalculator("too slow")
    monkeypatch.setattr(spreadsheet, "compute", gone)
    c = Calculator(SOURCE)
    for expression in ("1 + 1", "2 + 2", "3 + 3"):
        c.run(expression)
    assert len(asked) == 1 and [x.code for x in c.calculations] == ["calc.unavailable"] * 3


def test_the_100_of_a_percentage_is_no_figure_to_check_but_any_other_is():
    c = Calculator(SOURCE)
    for expression in ("6.507,11 / 6.417,42 * 100", "100 * 100 * 100"):
        c.run(expression)
    assert [x.figures_not_in_sources for x in c.check_figures([SOURCE])] == [[], ["100"]]


MADE = "6.507,11 + 6.417,42 = 12.924,53"


@pytest.mark.parametrize("answer, written, stated", [
    ("Samen 6.507,11 + 6.417,42 = 12.924,53 EUR.", "Samen 6.507,11 + 6.417,42 = 12.924,53 [1] EUR.", True),
    ("Samen **12.924,53** EUR.", "Samen **12.924,53** [1] EUR.", True),  # only the result, in bold
    ("Samen 12 924,53 EUR.", "Samen 12 924,53 [1] EUR.", True),          # written another way
    # copied wrong, also as a figure of the passage, or left out: the calculation is added, and the model is asked again
    ("Samen 6.507,11 + 6.417,42 = 6.417,42 EUR.", f"Samen 6.507,11 + 6.417,42 = 6.417,42 EUR.\n\n{MADE} [1]", False),
    ("Samen 12.924,35 EUR.", f"Samen 12.924,35 EUR.\n\n{MADE} [1]", False),
    ("Dat is de som.", f"Dat is de som.\n\n{MADE} [1]", False),
    ("", f"{MADE} [1]", False),
])
def test_the_result_in_the_answer_is_the_servers_and_its_sources_are_cited(answer, written, stated):
    c = Calculator(SOURCE)
    c.run("6.507,11 + 6.417,42")
    assert c.write_into(answer, [SOURCE], set()) == written and c.calculations[0].stated is stated


def test_a_source_is_never_added_to_a_number_that_may_be_something_else():
    """The result 3, and an article 3: the sources go with the calculation, at the end."""
    c = Calculator("Er zijn 1 kavel A en 2 kavels B.")
    c.run("1 + 2")
    answer = c.write_into("Volgens artikel 3 van de akte zijn er drie kavels.", ["Er zijn 1 kavel A en 2 kavels B."], set())
    assert answer == "Volgens artikel 3 van de akte zijn er drie kavels.\n\n1 + 2 = 3 [1]"


def test_a_result_used_in_a_later_calculation_need_not_be_in_the_answer():
    c = Calculator(SOURCE)
    c.run("6.507,11 + 6.417,42")
    c.run("12.924,53 / 2")
    c.write_into("De helft is 6.462,27 EUR [1].", [SOURCE], {1})
    assert [(x.stated, x.step) for x in c.calculations] == [(False, True), (True, False)]


@pytest.mark.parametrize("answer", [
    "Alles samen: 500,00 + 1.500,00 + 2.250,75 = 4.250,75; zonder kosten 1.500,00 + 2.250,75 = 3.750,75 [1].",
    "Alles samen 4.250,75 euro, zonder kosten 3.750,75 euro [1].",
    "Dat is 1.500,00 / 2.250,75 = 66,64 % [1].", "Samen 3,75 miljoen euro [1].",
])
def test_the_models_own_words_are_never_changed(answer):
    """A review's find: a result put behind the model's "=" made a right total, a percentage or an amount in millions
    wrong. The server only adds."""
    c = Calculator("500,00 en 1.500,00 en 2.250,75")
    for expression in ("500,00 + 1.500,00 + 2.250,75", "1.500,00 + 2.250,75", "1.500,00 / 2.250,75"):
        c.run(expression)
    assert c.write_into(answer, [c.source], {1}).startswith(answer)
