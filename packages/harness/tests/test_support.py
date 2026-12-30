"""suveryn-tracker#11: each citation is checked against its own passage (suveryn_harness.support)."""

import json

import pytest
from suveryn_harness import Calculation, Citation, SourceRef
from suveryn_harness.lines import apart
from suveryn_harness.support import citation_issues, unverified_figures


def passage(text: str) -> Citation:
    return Citation(text=text, source=SourceRef(document_id="doc", page=1))


SOURCES = [passage("De verkoper, de heer Jan Peeters, wonende te Oostmeer."),
           passage("De koopprijs bedraagt vierhonderdtienduizend euro (410.000,00 EUR), te betalen op 12 maart 2021."),
           passage("Het goed is gelegen te Oostmeer, Lindedreef 29, kadastraal gekend sectie A nummer 123B.")]


def issues(answer, calculations=()):
    return [(i.marker, i.n, i.item, i.found_in, i.written_as) for i in citation_issues(answer, SOURCES, list(calculations))]


@pytest.mark.parametrize("answer", [
    "De verkoper is Jan Peeters [1]. De koopprijs is 410.000 euro [2], te betalen op 12/03/2021 [2].",
    "De verkoper Jan Peeters verkoopt voor 410.000 euro [1][2].",  # several sources: their union counts
    "The seller is Jan Peeters [1].",  # an English answer about a Dutch deed: translated words aren't names
    "Dat is in Maart besproken [1].",  # month names are never names
    "De akte vermeldt geen datum.",  # nothing cited: nothing to check (the UI says so already)
    # The model's bold label names a topic from another passage: a label, not a claim (seen with Qwen on the pod).
    "1. **Ligging en Lindedreef**: de verkoper is Jan Peeters [1].",
])
def test_supported_claims_are_not_flagged(answer):
    assert issues(answer) == []


def test_a_figure_from_another_source_is_flagged_with_where_it_is():
    assert issues("De koopprijs is 410.000 euro [1].") == [(0, 1, "410.000", [2], None)]


def test_a_misspelled_name_is_flagged_with_the_sources_spelling():
    assert issues("De verkoper is Jan Peters [1].") == [(0, 1, "Peters", [1], "Peeters")]


def test_names_and_dates_from_another_source():
    assert issues("Het goed ligt in de Lindedreef [1].") == [(0, 1, "Lindedreef", [3], None)]
    assert issues("Betaling op 12 maart 2021 [3].") == [(0, 3, "12 maart 2021", [2], None)]
    assert issues("Betaling op 12/03/2021 [2].") == []  # written and numeric dates compare as dates


def test_each_claim_is_the_text_before_its_own_markers():
    """Facts before an earlier marker group belong to that group, not to the next one."""
    assert issues("Jan Peeters [1] verkoopt voor 410.000 euro [2].") == []
    # every word of a name its passage doesn't hold: the first name too (suveryn-tracker#402)
    assert issues("Jan Peeters [2] verkoopt voor 410.000 euro [1].") == [(0, 2, "Jan", [1], None), (0, 2, "Peeters", [1], None),
                                                                         (1, 1, "410.000", [2], None)]


def test_markers_are_counted_as_the_chat_ui_counts_them():
    """Only markers that refer to an existing citation count; markers in bold and list items count too."""
    assert issues("- **Verkoper**: Jan Peeters [1]\n- **Prijs** [9]: 410.000,00 EUR [3]") == [(1, 3, "410.000,00", [2], None)]


def test_calculation_results_and_unknown_figures_are_left_to_the_other_checks():
    calc = Calculation(expression="410.000,00 * 2", result="820.000,00", figures_not_in_sources=[])
    assert issues("Twee keer de prijs is 410.000,00 * 2 = 820.000,00 [2].", [calc]) == []
    assert issues("De prijs is 999.999 euro [1].") == []  # in no passage: unverified_figures reports it


def test_figures_in_bold_are_still_checked():
    assert issues("- **Prijs: 410.000 euro** [1]") == [(0, 1, "410.000", [2], None)]


def test_years_are_checked_against_the_cited_passage():
    """Seen on the pod: years asked for and summed; they were in their source, but years weren't checked at all."""
    sources = [passage("Opgericht in 1989 te Gent."), passage("Statuten gewijzigd op 12 maart 1996.")]
    check = lambda a: [(i.n, i.item, i.found_in) for i in citation_issues(a, sources, [])]  # noqa: E731
    assert check("Opgericht in 1989 [1], gewijzigd in 1996 [2].") == []  # also a year inside a written date
    assert check("Gewijzigd in 1996 [1].") == [(1, "1996", [2])]
    assert check("Opgericht in 1990 [1].") == [(1, "1990", [])]  # in no passage: nothing else reports years
    assert check("Zie artikel 2021 [1].") == [(1, "2021", [])]  # four digits in the year range are taken as years
    assert check("Op 12/03/1996 [2].") == []  # a full date is checked as a date, not again as a year


def test_a_date_in_the_older_notarial_form_is_read_as_a_date():
    """VM regression 9c97d76, finding 3: a passage writing the date as older deeds do ("drie en twintig maart
    negentienhonderd zes en negentig") flagged the right answer in figures."""
    sources = [passage("Verleden te Gent, op drie en twintig maart negentienhonderd zes en negentig."),
               passage("Fait à Bruxelles, le vingt-trois mars mil neuf cent nonante-six."),
               passage("Gedaan op de vijf en twintigste juni tweeduizend en drie.")]
    check = lambda a: [(i.n, i.item) for i in citation_issues(a, sources, [])]  # noqa: E731
    assert check("De akte werd verleden op 23/03/1996 [1].") == []
    assert check("L'acte date du 23 mars 1996 [2].") == []
    assert check("Ondertekend op 25 juni 2003 [3].") == []
    assert check("De akte werd verleden op 24/03/1996 [1].") != []  # a wrong day is still flagged


def test_a_date_glued_to_the_next_word_is_still_in_its_passage():
    """suveryn-tracker#384, from the GPU round of 17 December 2026: text taken from a PDF's table glued the next word
    onto a date's year, so a right answer citing it was flagged. Other languages: reading_cases.json."""
    sources = [passage("kick-off 12 March 2027Next step 2 April 2027")]
    check = lambda a: [(i.n, i.item) for i in citation_issues(a, sources, [])]  # noqa: E731
    assert check("The kick-off is on 12 March 2027 [1].") == []
    assert check("The kick-off is on 13 March 2027 [1].") != []  # a wrong day is still flagged


def test_a_contracts_defined_term_is_no_name():
    """suveryn-tracker#108, from real contracts: a capitalised defined term ("de Koper") was checked as a name, and a
    translated or inflected word as a misspelled one ("Partij" for the French "Partie", "Aandeelhouder" for
    "Aandeelhouders"). A person's name is still checked: in the wrong passage, or misspelled."""
    from suveryn_harness.support import _terms

    passages = ["Tussen de heer Jan Peeters, hierna de Koper, en mevrouw Els Maes, hierna de Verkoper. De Verkoper verkoopt aan de Koper het Goed.",
                "De Prijs bedraagt 250.000 euro, betaalbaar bij de Akte.",
                "De heer De Smet en de heer Jan de Smet tekenen. Notaris De Smet bevestigt.",
                "La Partie qui cède ses Actions en informe le Mandataire. De Aandeelhouders beslissen."]
    cited = [Citation(text=t) for t in passages]
    terms = _terms("\n".join(passages))
    assert {"koper", "verkoper", "goed", "prijs", "akte", "partie", "mandataire", "aandeelhouders"} <= terms
    assert not {"peeters", "maes", "smet"} & terms  # a name after "de heer", or with "de" inside it, is no term

    def flagged(answer):
        return [i.item for i in citation_issues(answer, cited, [])]

    assert flagged("De Koper betaalt de Prijs van 250.000 euro bij de Akte [2].") == []
    assert flagged("De Partij brengt de Mandataris op de hoogte [4]. Een Aandeelhouder beslist mee [4].") == []
    assert flagged("De Verkoper is Els Maes [2].") == ["Els", "Maes"]             # the name is in passage 1
    assert flagged("Jan Peters is de Koper [1].") == ["Peters"]                   # a name misspelled
    assert flagged("Notaris De Smet bevestigt de verkoop [2].") == ["Smet"]


def test_what_the_checks_found_is_sent_as_warnings_of_the_registry_and_nothing_else():
    """suveryn-tracker#157: an answer says what to check as ``{kind, code, params}`` warnings, made in one place
    (``support.answer_warnings``), in the order a reader meets them; the findings' own fields stay in the harness."""
    from suveryn_harness.schemas import ChatResponse, CitationIssue
    from suveryn_harness.support import answer_warnings

    calcs = [Calculation(expression="1 / 0", result=None, error="division by zero", code="calc.division_by_zero"),
             Calculation(expression="100 + 7", result="107", figures_not_in_sources=["7"])]
    issues = [CitationIssue(marker=0, n=1, item="2027", found_in=[2, 3]),
              CitationIssue(marker=1, n=2, item="Peters", written_as="Peeters")]
    got = [(w.code, w.params) for w in answer_warnings(calcs, ["451.000,00"], issues, [2, 0])]
    assert got == [
        ("calc.division_by_zero", {"calculation": 0}),
        ("calc.figure_unverified", {"calculation": 1, "figure": "7"}),
        ("answer.figure_unverified", {"figure": "451.000,00"}),
        ("answer.citation_mismatch", {"marker": 0, "source": 1, "item": "2027", "found_in": 2}),
        ("answer.citation_mismatch", {"marker": 0, "source": 1, "item": "2027", "found_in": 3}),
        ("answer.citation_mismatch", {"marker": 1, "source": 2, "item": "Peters", "written_as": "Peeters"}),
        ("answer.source_instruction_like", {"source": 2}),
        ("answer.source_instruction_like", {}),  # a later reading's passage: no number to point to
    ]
    assert {w.kind for w in answer_warnings(calcs, ["9"], issues, [2])} == {"warning"}

    done = ChatResponse(id="x", model="m", answer="a", calculations=calcs, unverified_figures=["9"],
                        citation_issues=issues, instruction_like_sources=[2],
                        warnings=answer_warnings(calcs, ["9"], issues, [2]))
    sent = done.model_dump(mode="json")
    assert not {"unverified_figures", "citation_issues", "instruction_like_sources"} & set(sent)
    assert not {"code", "figures_not_in_sources"} & set(sent["calculations"][0])
    assert len(sent["warnings"]) == 7
    described = ChatResponse.model_json_schema(mode="serialization")
    properties = set(described["properties"]) | set(described["$defs"]["Calculation"]["properties"])
    assert not {"unverified_figures", "citation_issues", "instruction_like_sources", "code", "figures_not_in_sources"} & properties


def test_a_sentences_first_word_and_a_date_in_words_are_no_false_failure():
    """suveryn-tracker#373, from the regression round of 14 December 2026: an English answer opening "Based on the
    documents" failed because another passage opens a sentence with "Based", and a date written in words didn't match
    the same date in figures. Both now pass; a name or a date truly missing from the cited passage still fails."""

    def flagged(answer, *passages):
        return [i.item for i in citation_issues(answer, [Citation(text=p) for p in passages], [])]

    # A capitalised first word that the passages capitalise only where a sentence opens is no name.
    assert flagged("Based on the documents, the buyer is Jan Peeters [1].",
                   "The buyer is Jan Peeters.", "Based on the survey, the plot is 500 m².") == []
    assert flagged("Volgens de akte is de koper Jan Peeters [1].",
                   "De koper is Jan Peeters.", "Volgens het plan is het perceel groot.") == []
    # A name the passages write inside a sentence is still checked, also where it opens the answer's sentence: after
    # a title's abbreviation, after a colon, at the start of a line (the source marking's sentences).
    assert flagged("Peeters signed the deed [1].", "The seller signed.", "Witnessed by Mr Peeters.") == ["Peeters"]
    assert flagged("Dupont vend le bien [2].", "Comparaît M. Dupont, né à Liège.", "Le bien est vendu.") == ["Dupont"]
    assert flagged("Peeters verkoopt het goed [2].", "Verkoper: Dhr. Peeters, wonende te Gent.", "Het goed wordt verkocht.") == ["Peeters"]
    assert flagged("Peeters verkoopt het goed [2].", "VERKOPER\nPeeters Jan, wonende te Gent.", "Het goed wordt verkocht.") == ["Peeters"]
    # First in a list item, a table's cell or a paragraph, a name is still known by the capitalised word beside it.
    for passage in ("Verkopers:\n- Peeters Jan, wonende te Gent.", "Verkopers:\n1. Peeters Jan, wonende te Gent.",
                    "| Peeters | Jan | Gent |", "De comparanten zijn:\n\nPeeters Jan, wonende te Gent."):
        assert flagged("Peeters verkoopt het goed [2].", passage, "Het goed wordt verkocht.") == ["Peeters"], passage
    # A first word that a lower-case word follows, in a list item or a table, is a sentence's first word.
    assert flagged("Volgens de akte is de koper Jan Peeters [1].", "De koper is Jan Peeters.", "- Volgens het plan is het perceel groot.") == []
    assert flagged("Based on the deed, the buyer is Jan Peeters [1].", "The buyer is Jan Peeters.", "| Based on | the survey |") == []

    # A date in words matches the same date in figures, either way round, in each language.
    assert flagged("The deed was signed on 12 March 2021 [1].",
                   "Signed on the twelfth day of March two thousand and twenty-one.") == []
    assert flagged("The deed was signed on the twelfth of March 2021 [1].", "Signed on 12/03/2021.") == []
    assert flagged("De akte werd verleden op twaalf maart tweeduizend eenentwintig [1].", "Verleden op 12/03/2021.") == []
    assert flagged("L'acte a été passé le 21 mai 2020 [1].", "Fait le vingt et unième mai deux mille vingt.") == []
    # A year on its own matches a year in words.
    assert flagged("De akte dateert van 2021 [1].", "Verleden op twaalf maart tweeduizend eenentwintig.") == []
    assert flagged("The plan dates from 2021 [1].", "In the year two thousand and twenty-one.") == []
    # The year joined to its month, as a Dutch or French deed writes it.
    assert flagged("Verleden op 12 maart 2021 [1].", "Op twaalf maart van het jaar tweeduizend eenentwintig.") == []
    assert flagged("Passé le 12 mars 2021 [1].", "Le douze mars de l'an deux mille vingt et un.") == []
    # An amount in words is no year.
    assert flagged("De akte dateert van 1950 [1].", "De prijs bedraagt duizend negenhonderd vijftig euro.") == ["1950"]
    # Another day, or another year, still fails.
    assert flagged("The deed was signed on 12 March 2021 [1].",
                   "Signed on the eleventh day of March two thousand and twenty-one.") == ["12 March 2021"]
    assert flagged("De akte dateert van 2020 [1].", "Verleden op twaalf maart tweeduizend eenentwintig.") == ["2020"]


@pytest.mark.parametrize("source, right, wrong", [
    ("The purchase price is one million\ntwo hundred thousand euros.", "The price is 1,200,000 euros", ["The price is 200,000 euros", "The price is 1,000,000 euros"]),
    ("De koopprijs bedraagt een miljoen\ntweehonderdduizend euro.", "De prijs is 1.200.000 euro", ["De prijs is 200.000 euro", "De prijs is 1.000.000 euro"]),
    ("Le prix est d'un million\ndeux cent mille euros.", "Le prix est de 1.200.000 euros", ["Le prix est de 200.000 euros", "Le prix est de 1.000.000 euros"]),
])
def test_an_amount_over_two_lines_is_held_as_one(source, right, wrong):
    """The check once turned round: it flagged the right price and passed a part of it (suveryn-tracker#423)."""
    assert citation_issues(right + " [1].", [passage(source)], []) == [] and unverified_figures(right + ".", [], source) == []
    for answer in wrong:
        assert len(unverified_figures(answer + ".", [], source)) == 1


def test_the_end_of_one_passage_never_runs_on_into_the_next():
    assert unverified_figures("The rent is 100,000 euros.", [], apart(["The rent is one hundred thousand", "five hundred euros is the deposit."])) == []
    assert unverified_figures("The rent is 100,500 euros.", [], apart(["The rent is one hundred thousand", "five hundred euros is the deposit."])) == ["100,500"]


def test_every_check_reads_the_passages_apart():
    """The chat's source, a calculation's cited passages and a playbook's (suveryn-tracker#423)."""
    from suveryn_harness.calc import CalcRewriter
    from suveryn_harness.facts import read_facts
    from suveryn_harness.schemas import ChatResponse
    from suveryn_harness.service import _source
    from suveryn_playbooks import DEED_INTAKE
    two = [passage("The rent is one hundred thousand"), passage("five hundred euros is the deposit.")]
    assert unverified_figures("The rent is 100,500 euros.", [], _source(two)) == ["100,500"]

    calc = CalcRewriter(_source(two), [(c.text, None) for c in two])
    calc.feed("[[calc: 100500 * 2]]")
    calc.flush()
    [checked] = calc.check_figures([c.text for c in two])
    assert "100500" in checked.figures_not_in_sources

    answer = {f.id: [] if f.kind == "list" else {"value": None, "sources": []} for f in DEED_INTAKE.facts} | {"price": {"value": "100,500 euros", "sources": []}}
    facts = {f.id: f for f in read_facts(DEED_INTAKE, ChatResponse(id="x", answer=json.dumps(answer), model="m", citations=two), {})}
    assert facts["price"].issues == ["100,500"]


def test_calculations_and_questions_are_read_apart_too():
    """A figure is held by one passage or one message, never by the end of one and the start of the next (suveryn-tracker#423)."""
    from suveryn_harness.calc import CalcRewriter
    from suveryn_harness.service import _asked
    from suveryn_harness.schemas import ChatMessage, ChatRequest
    texts = ["The rent is one hundred thousand", "five hundred euros is the deposit.", "In all 100,500 euros is due."]
    calc = CalcRewriter(apart(texts), [(t, None) for t in texts])
    answer = calc.feed("[[calc: 100500 * 2]]") + calc.flush()
    assert "[3]" in calc.cite_figures(answer, texts, {1, 2})  # the first two hold it together only when they run on

    asked = _asked(ChatRequest(messages=[ChatMessage(role="user", content=t) for t in texts[:2]]))
    assert unverified_figures("That is 100,500 euros.", [], "", asked) == ["100,500"]
