import pytest
from suveryn_harness.calc import CalcError, CalcRewriter, evaluate
from suveryn_harness.support import unverified_figures
from suveryn_harness.values import decimal_style


def rewrite(answer: str, source: str, cited_sources: list[str] | None = None):
    """Every calculation marker in a complete answer replaced, as the service does while streaming."""
    r = CalcRewriter(source)
    text = r.feed(answer) + r.flush()
    return text, r.check_figures([source] if cited_sources is None else cited_sources)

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
    ("99999999999999.99 * 99999999999999.99", "9999999999999998000000000000.0001"),
    ("6.507,11 EUR + 6.417,42 €", "12.924,53"),    # currencies are ignored
    ("1 + 2 × 3", "7"),
])
def test_evaluate(expression, result):
    assert evaluate(expression)[0] == result


@pytest.mark.parametrize("expression", [
    "1.250 + 3.000", "1 / 0", "2 +", "(1 + 2", "import os", "",
    "1.5 + 2,25", "12.5 + 1.000,00", "1.250,50 + 2,500.00", "1.250,50 + 3,000,000",  # mixed styles
])
def test_refuses_rather_than_guesses(expression):
    with pytest.raises(CalcError):
        evaluate(expression)


def test_rewrite_replaces_marker_and_checks_figures_against_sources():
    text, calcs = rewrite("Totaal: [[calc: 6.507,11 + 6.417,42]] EUR [1][2].", SOURCE)
    assert text == "Totaal: 6.507,11 + 6.417,42 = 12.924,53 EUR [1][2]."
    assert calcs[0].result == "12.924,53" and calcs[0].figures_not_in_sources == []
    _, calcs = rewrite("[[calc: 6.507,11 + 999,99]]", SOURCE)
    assert calcs[0].figures_not_in_sources == ["999,99"]
    _, calcs = rewrite("[[calc: 2.500,00 + 1]]", "Prijs: 12.500,00 EUR, 1 perceel")
    assert calcs[0].figures_not_in_sources == ["2.500,00"]  # part of a longer number is not a match
    _, calcs = rewrite("[[calc: 6.507,11 + 6.417,42]]", SOURCE, cited_sources=["Nettobedrag: + 6.507,11 EUR"])
    assert calcs[0].figures_not_in_sources == ["6.417,42"]  # only the cited passages count


def test_share_as_percentage_is_exact_and_100_is_not_a_missing_figure():
    text, calcs = rewrite("Aandeel: [[calc: 6.507,11 / (6.507,11 + 6.417,42) * 100]] % [1][2].", SOURCE)
    assert calcs[0].result == "50,35" and calcs[0].error is None
    assert calcs[0].figures_not_in_sources == []
    _, calcs = rewrite("[[calc: 6.507,11 / 200]]", SOURCE)
    assert calcs[0].figures_not_in_sources == ["200"]  # only the percentage factor is exempt


def test_whole_number_division_uses_the_sources_decimal_separator():
    assert rewrite("[[calc: 1250 / 3]]", SOURCE)[0] == "1250 / 3 = 416,67"


def test_failed_calculation_is_visible_not_silent():
    text, calcs = rewrite("[[calc: 1.250 + 3.000]]", SOURCE)
    assert text == "1.250 + 3.000 = ?"  # no words: the same in every language; the note under the answer says why
    assert calcs[0].result is None and calcs[0].error and calcs[0].code == "calc.decimal_separator_unclear"


def test_why_a_calculation_fails_is_a_code_the_screen_words():
    codes = {e: rewrite(f"[[calc: {e}]]", SOURCE)[1][0].code for e in ("10 / 0", "abc", "6.507,11 + 1,250.5")}
    assert codes == {"10 / 0": "calc.division_by_zero", "abc": "calc.unreadable", "6.507,11 + 1,250.5": "calc.number_styles_mixed"}


def digits(result: str) -> int:
    return int("".join(c for c in result if c.isdigit()))


def test_figures_of_any_length_are_computed_exactly():
    """No limit on the digits (the founder, 21 November 2026): the calculator kept 60 and rounded longer sums and
    products without a word. Checked against Python's own whole numbers, which have no limit either."""
    a, b = "7" * 140, "3" * 140
    assert digits(evaluate(f"{a} * {b}")[0]) == int(a) * int(b)
    assert digits(evaluate("1" * 70 + " + 1")[0]) == int("1" * 70) + 1
    assert digits(evaluate("9" * 59 + " * 99")[0]) == int("9" * 59) * 99
    assert digits(evaluate(f"{a} - {b}")[0]) == int(a) - int(b)
    long = "1" * 80 + ",25"
    assert evaluate(f"{long} + 0,75")[0] == "1" * 79 + "2,00"  # decimals too, in the figures' style
    assert evaluate("1 / 3 * " + "9" * 100)[0] == "3" * 100 + ".00"  # refused before: now it is just computed


def test_a_division_inside_a_calculation_loses_nothing_on_the_way():
    """A third stays a third until the result is written: only the result is rounded, once."""
    assert evaluate("(1 / 3 + 1 / 3 + 1 / 3) * 900")[0] == "900.00"
    assert evaluate("1 / 3 * 3")[0] == "1.00"
    assert evaluate("2 / 3")[0] == "0.67" and evaluate("1 / 3")[0] == "0.33"
    assert evaluate("1 / 7 * 7000000")[0] == "1000000.00"


def test_the_result_is_rounded_half_up_away_from_zero():
    assert evaluate("1 / 8")[0] == "0.13" and evaluate("0 - 1 / 8")[0] == "-0.13"  # 0.125
    assert evaluate("1 / 200")[0] == "0.01" and evaluate("1 / 201")[0] == "0.00"
    assert evaluate("0 - 1 / 201")[0] == "0.00"  # what rounds to zero has no sign
    assert evaluate("10 / 4")[0] == "2.50" and evaluate("0,5 * 0,5")[0] == "0,25"
    assert evaluate("1,5 * 1,5 * 1,5 * 1,5")[0] == "5,0625" and evaluate("0,001 * 0,001 * 0,5")[0] == "0,000001"  # at most 6: 0.0000005


def test_a_result_too_long_to_write_out_is_refused_never_a_crash():
    """Beyond anything a marker can hold (300 characters): Python writes whole numbers of up to 4300 digits."""
    with pytest.raises(CalcError):
        evaluate("9" * 3000 + " * " + "9" * 3000)


def test_streaming_marker_split_across_chunks_and_citations_untouched():
    r = CalcRewriter(SOURCE)
    pieces = ["Totaal [1", "] is [", "[cal", "c: 6.507,11 + 6.", "417,42]", "] EUR [2]."]
    out = "".join(r.feed(p) for p in pieces) + r.flush()
    assert out == "Totaal [1] is 6.507,11 + 6.417,42 = 12.924,53 EUR [2]."


def test_brackets_closed_far_away_are_not_a_marker():
    text = "a [[ " + "x" * 400 + " ]] b"
    assert rewrite(text, SOURCE)[0] == text


def test_unclosed_brackets_are_released():
    r = CalcRewriter(SOURCE)
    out = r.feed("a [[ b " + "x" * 400) + r.flush()
    assert out == "a [[ b " + "x" * 400 and r.calculations == []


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
    r = CalcRewriter(DEED)
    text = r.feed("Samen [[calc: 200.000,00 + 150.000,00]] EUR; dus 350.000,00 EUR in totaal.") + r.flush()
    assert unverified_figures(text, r.calculations, DEED) == []
    assert unverified_figures("Nee, 410.000 staat niet in de akte.", [], DEED, asked="Is het 410.000?") == []


def test_deep_nesting_is_a_calculation_error_not_a_crash():
    from suveryn_harness.calc import CalcError, evaluate

    for expression in ("(" * 400 + "1" + ")" * 400, "1 " + "- " * 3000 + "1"):
        with pytest.raises(CalcError):
            evaluate(expression)


def test_a_document_says_once_how_it_writes_decimals():
    assert decimal_style("Ten belope van 414.834,24 EUR, 6,49%; zie punt 2.15 van 12.05.2014.") == "comma"
    assert decimal_style("Investors invest 414,834.24 EUR at 11.50 EUR per Share (clause 2.15).") == "point"
    assert decimal_style("Total 241.044 100,00% … EUR 822.15") == "mixed"  # an English agreement with a Dutch table
    assert decimal_style("Artikel 2.15, op 12.05.2014, 28.848 aandelen.") is None  # clause numbers and dates say nothing
    # An amount at the end of a clause, before a comma or a full stop, says the style too (suveryn-tracker#379)
    assert decimal_style("Larkspur subscribes for EUR 609,375.00, and Northgate for EUR 390,512.50.") == "point"
    assert decimal_style("De koopprijs bedraagt 412.500,00. Het voorschot is 41.250,00.") == "comma"
    assert decimal_style("Total 1,250.00.5 and 412.500,00,5") is None  # a separator and a digit: no amount ends there


def test_a_figure_that_reads_either_way_is_read_as_its_documents_write_it_and_only_then():
    """Decision of 10 November 2026: "28.848 + 48.197" across a Dutch deed was refused, and the model did the sum
    itself. A figure that reads either way is read in the style of the documents that write it: every such figure in
    a passage, the documents writing them agreeing on one style, a "mixed" one saying nothing; else refused."""
    deed = ("De inbreng in geld ten belope van 414.834,24 EUR, met uitgifte van 28.848 nieuwe aandelen. "
            "Als vergoeding werden 48.197 nieuwe aandelen uitgegeven, zodat het totaal op 241.044 werd gebracht.")
    table = "Total 180.716 77.045 241.044 100,00% … EUR 822.15"
    agreement = "The Cash Investors invest 414,834.24 EUR for 28,848 Shares; the others for 48,197 Shares."
    assert evaluate("28.848 + 48.197", ",", [(deed, "comma")])[:3:2] == ("77.045", ["28.848", "48.197"])
    assert evaluate("28,848 + 48,197", ",", [(agreement, "point")])[0] == "77,045"
    # a "mixed" document says nothing, and doesn't stop a document that settles it
    assert evaluate("241.044 - (28.848 + 48.197)", ",", [(table, "mixed"), (deed, "comma")])[0] == "163.999"
    for written in ([], [(deed, None)], [(table, "mixed")], [(deed, "comma"), ("Total 28.848 at 1.25 EUR", "point")],
                    [("Er zijn 28.848 aandelen.", "comma")]):  # nothing, unknown, mixed only, two disagree, 48.197 not written
        with pytest.raises(CalcError):
            evaluate("28.848 + 48.197", ",", written)
    r = CalcRewriter(deed, [(deed, "comma")])
    assert r.feed("[[calc: 28.848 + 48.197]]") + r.flush() == "28.848 + 48.197 = 77.045"
    assert (r.calculations[0].read_as, r.calculations[0].read_with) == (["28.848", "48.197"], ",")


def test_a_calculations_figure_is_found_in_a_passage_that_writes_it_otherwise():
    """The calculator read figures by their text, so "412.500,00" was reported missing from a passage writing
    "412 500,00" (found with the planted-error benchmark, 10 November 2026). It now asks the harness's one reader."""
    src = "De prijs bedraagt 412 500,00 EUR en de kosten 10 000,00 EUR."
    text, calcs = rewrite("Samen [[calc: 412.500,00 + 10.000,00]].", src)
    assert "= 422.500,00" in text and calcs[0].figures_not_in_sources == []
    text, calcs = rewrite("Samen [[calc: 412.500,00 + 11.000,00]].", src)
    assert calcs[0].figures_not_in_sources == ["11.000,00"]  # a figure the passage doesn't hold still is


def test_a_part_of_a_whole_is_computed_when_either_reading_gives_the_same():
    """suveryn-tracker#112, from the GPU round of 11 November: "250.000 / 750.000 * 100" was refused, because no
    document said whether its figures are thousands or decimals, and the person got no percentage. Both readings
    give 33,33, so it is computed. A sum or a product still differs by the reading and is still refused."""
    assert evaluate("250.000 / 750.000 * 100", ",")[0] == "33,33"
    assert evaluate("77.045 / 241.044 * 100", ".")[0] == "31.96"
    assert evaluate("(750.000 - 250.000) / 750.000 * 100", ",")[0] == "66,67"
    r = CalcRewriter("Er zijn 250.000 aandelen van de 750.000.", [])
    assert r.feed("[[calc: 250.000 / 750.000 * 100]]") + r.flush() == "250.000 / 750.000 * 100 = 33,33"
    assert r.calculations[0].error is None and r.calculations[0].read_as == []
    for expression in ("250.000 + 750.000", "250.000 * 3", "250.000 / 750"):
        with pytest.raises(CalcError):
            evaluate(expression, ",")
