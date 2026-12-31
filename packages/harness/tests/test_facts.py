"""Reading a playbook's facts from the model (suveryn_harness.facts, suveryn-tracker#51): deed intake's
JSON, each fact with its passages and the chat's checks; lists and numbers (format 3); asked once more
when the answer isn't the object asked for."""

import asyncio
import json
from pathlib import Path

import pytest
from suveryn_harness import ChatResponse, Citation, SourceRef
from suveryn_harness.facts import ALONE_CHARS, ALONE_FACTS, STRICTER, Unreadable, read_facts, read_playbook
from suveryn_playbooks import DEED_INTAKE, Wording, read_schema
from suveryn_playbooks.manifest import parse

DOC = "11111111-1111-1111-1111-111111111111"
CASE = "22222222-2222-2222-2222-222222222222"


def leaf(value, *sources):
    return {"value": value, "sources": list(sources)}


def party(name, *sources):
    return {"name": leaf(name, *sources), "address": leaf(None), "register": leaf(None)}


ANSWER = {
    "sellers": [party("Jan Peeters", 1), party("Marie Claes", 1)], "buyers": [party("Tom Janssens", 1)],
    "property": leaf("Woning, Kerkstraat 12, 9000 Gent", 1), "cadastral": leaf(None),
    "price": leaf("EUR 412.500,00", 1), "deposit": leaf("EUR 41.250,00 aan de notaris", 2),
    "agreement_date": leaf("3 oktober 2026", 1), "deed_deadline": leaf("15 januari 2027", 1),
    "conditions": [{"condition": leaf("Financiering", 1), "term": leaf("2 november 2026", 1)}], "title": leaf(None), "epc": leaf(""),
    "soil": leaf("niet gevonden"), "occupancy": leaf("Vrij van gebruik", 1),
}
PASSAGES = [
    Citation(text="Verkopers: Jan Peeters en Marie Claes. Koper: Tom Janssens. Woning, Kerkstraat 12, 9000 Gent. "
                  "De koopprijs bedraagt EUR 412.500,00. Getekend te Gent op 3 oktober 2026. De akte wordt verleden "
                  "uiterlijk op 15 januari 2027. Opschortende voorwaarde: financiering, tegen 2 november 2026. Vrij van gebruik.",
             source=SourceRef(document_id=DOC, page=1, location="p. 1")),
    Citation(text="Een voorschot van EUR 41.250,00 wordt betaald aan de notaris.", source=SourceRef(document_id=DOC, page=2, location="p. 2")),
]


def response(answer=None, citations=PASSAGES) -> ChatResponse:
    """As ``ChatService.answer`` returns it: with the chat's own checks run on the answer."""
    from suveryn_harness.support import unverified_figures
    from suveryn_harness.support import citation_issues
    if answer is None:
        answer = ANSWER
    if not isinstance(answer, str):
        answer = json.dumps(answer, ensure_ascii=False)
    source = "\n".join(c.text for c in citations)
    return ChatResponse(id="x", answer=answer, model="thinker", citations=citations,
                        unverified_figures=unverified_figures(answer, [], source), citation_issues=citation_issues(answer, citations, []))


def with_value(fact, value, *sources):
    return {**ANSWER, fact: leaf(value, *sources)}


def test_read_facts_keeps_each_facts_passages_and_runs_the_check():
    facts = read_facts(DEED_INTAKE, response(), {DOC: "compromis.pdf"})
    assert facts is not None and [f.id for f in facts] == [
        "sellers[1].name", "sellers[1].address", "sellers[1].register", "sellers[2].name", "sellers[2].address", "sellers[2].register",
        "buyers[1].name", "buyers[1].address", "buyers[1].register", "property", "cadastral", "price", "deposit", "agreement_date",
        "deed_deadline", "conditions[1].condition", "conditions[1].term", "title", "epc", "soil", "occupancy"]
    by = {f.id: f for f in facts}
    assert by["sellers[2].name"].value == "Marie Claes" and not by["sellers[2].register"].found
    assert by["conditions[1].term"].value == "2 november 2026" and by["conditions[1].term"].issues == []
    assert by["price"].value == "EUR 412.500,00" and by["price"].found and by["price"].issues == []
    assert [(c.n, c.page, c.filename) for c in by["price"].citations] == [(1, 1, "compromis.pdf")]
    assert by["deposit"].citations[0].n == 2 and "voorschot" in by["deposit"].citations[0].text
    assert not by["cadastral"].found and by["cadastral"].value == "" and by["cadastral"].citations == []
    assert not by["soil"].found and not by["epc"].found  # "niet gevonden" and "" are not values
    assert by["occupancy"].value == "Vrij van gebruik"


def test_read_facts_flags_a_figure_the_passage_doesnt_contain():
    wrong = with_value("price", "EUR 415.500,00", 1)
    wrong["deed_deadline"] = leaf("15 januari 2028", 1)
    facts = {f.id: f for f in read_facts(DEED_INTAKE, response(wrong), {DOC: "compromis.pdf"})}
    assert facts["price"].issues == ["415.500,00"]  # in no passage: the chat's unverified figure
    assert facts["deed_deadline"].issues and facts["agreement_date"].issues == []
    swapped = with_value("price", "EUR 41.250,00", 1)  # in a passage, not the cited one
    facts = {f.id: f for f in read_facts(DEED_INTAKE, response(swapped), {DOC: "compromis.pdf"})}
    assert facts["price"].issues == ["41.250,00"] and facts["deposit"].issues == []
    assert facts["sellers[1].name"].issues == []  # other values are untouched by a wrong figure elsewhere


def test_sources_the_model_names_wrongly_are_dropped_and_markers_in_the_value_count():
    facts = {f.id: f for f in read_facts(DEED_INTAKE, response(with_value("price", "EUR 412.500,00 [1]", 7)), {DOC: "a.pdf"})}
    assert [c.n for c in facts["price"].citations] == [1] and facts["price"].value == "EUR 412.500,00"
    facts = {f.id: f for f in read_facts(DEED_INTAKE, response({**ANSWER, "price": "EUR 412.500,00"}), {})}  # a bare value: tolerated, uncited
    assert facts["price"].value == "EUR 412.500,00" and facts["price"].citations == []


def test_an_answer_that_isnt_the_object_is_unreadable_but_a_fenced_or_wrapped_one_reads():
    assert read_facts(DEED_INTAKE, response("De koopprijs is EUR 412.500,00 [1]."), {}) is None
    assert read_facts(DEED_INTAKE, response('{"prijs": {"value": "EUR 1", "sources": [1]}}'), {}) is None  # not the keys asked for
    assert read_facts(DEED_INTAKE, response("| id | value | source |\n|---|---|---|\n| price | EUR 1 [1] | [1] |"), {}) is None
    fenced = "```json\n" + json.dumps(ANSWER) + "\n```"
    assert {f.id: f for f in read_facts(DEED_INTAKE, response(fenced), {})}["price"].value == "EUR 412.500,00"
    wrapped = "Here is the table:\n" + json.dumps(ANSWER) + "\nDone."
    assert {f.id: f for f in read_facts(DEED_INTAKE, response(wrapped), {})}["price"].value == "EUR 412.500,00"


def test_read_playbook_asks_with_the_schema_and_once_more_with_a_stricter_reminder_then_gives_up():
    asked: list[str] = []
    retries: list[tuple[int, dict]] = []

    def answering(*answers):
        async def answer(req):
            if req.excerpt_chars:  # a fact the read missed, asked for on its own (#394): not found there either
                return response({fid: leaf(None) for fid in req.json_schema["properties"]})
            asked.append(req.messages[-1].content)
            assert req.document_ids == [DOC] and req.case_id == CASE and req.max_tokens == 6144
            assert req.json_schema == read_schema(DEED_INTAKE.facts) and req.json_schema["required"][0] == "sellers"
            return response(answers[len(asked) - 1])
        return answer

    facts, got = asyncio.run(read_playbook(answering("Not JSON.", ANSWER), DEED_INTAKE, {DOC: "compromis.pdf"}, CASE, lambda n, shape: retries.append((n, shape))))
    assert [a.endswith(STRICTER) for a in asked] == [False, True] and [n for n, _ in retries] == [1]
    assert retries[0][1] == {"chars": 9, "lines": 1, "json": False, "keys": 0, "named_keys": 0, "finish": None, "reasoning_chars": 0}
    assert {f.id: f for f in facts}["price"].value == "EUR 412.500,00" and json.loads(got.answer) == ANSWER

    asked.clear()
    with pytest.raises(Unreadable):
        asyncio.run(read_playbook(answering("Not JSON.", "Still not."), DEED_INTAKE, {DOC: "compromis.pdf"}, CASE))
    assert len(asked) == 2  # never a third time


def test_a_read_step_over_some_facts_asks_for_those_only():
    asked = []

    async def answer(req):
        asked.append(sorted(req.json_schema["properties"]))
        assert "only these facts" in req.messages[-1].content
        return response({"price": leaf("EUR 412.500,00", 1), "deposit": leaf(None)} if len(asked) == 1 else {"deposit": leaf(None)})
    facts, _ = asyncio.run(read_playbook(answer, DEED_INTAKE, {DOC: "a.pdf"}, CASE, fact_ids={"price", "deposit"}))
    assert asked == [["deposit", "price"], ["deposit"]]  # the step's facts; then the one missed, alone (#394)
    assert [(f.id, f.found) for f in facts] == [("price", True), ("deposit", False)]  # not there: stays not found


def test_a_read_searches_the_documents_for_its_facts_in_every_language():
    """The GPU round of 10 November 2026: searched with the instructions, a long file's general clauses filled the
    reading. A read searches with its own facts' questions and labels (nl, fr, en), and only its own."""
    seen = []

    async def answer(req):
        seen.append(req.search)
        return response({"price": leaf("EUR 412.500,00", 1), "deposit": leaf(None)})
    asyncio.run(read_playbook(answer, DEED_INTAKE, {DOC: "a.pdf"}, CASE, fact_ids={"price", "deposit"}))
    assert seen[0][0] == "the sale price · Price · Prijs · Prix" and "Voorschot of waarborg" in seen[0][1]  # one search per fact
    assert len(seen[0]) == 2 and not any("Verkoper" in x or "never guess" in x for x in seen[0])


def test_a_read_in_part_looks_again_for_what_it_missed_one_document_at_a_time():
    """Documents longer than one reading takes: the facts not found are looked for again in each document alone, in the
    order the read names them, searched for those facts only. A fact found stays: the title deed of an earlier sale,
    read after today's agreement, never replaces today's sellers."""
    calls = []
    other = "22222222-2222-2222-2222-222222222222"

    async def answer(req):
        calls.append((req.document_ids, sorted(req.json_schema["properties"]), req.search))
        if len(calls) == 1:  # both documents, in part: the parties and the price not seen
            got = {**ANSWER, "sellers": [], "buyers": [], "price": leaf(None), "cadastral": leaf("sectie A, nummer 12", 1),
                   "title": leaf("akte van 1998", 1), "epc": leaf("label C", 1), "soil": leaf("geen gegevens", 1)}
            return response(got).model_copy(update={"complete": False})
        if req.document_ids == [DOC]:  # today's agreement: the price and the sellers, not the buyers
            return response({"sellers": [party("Jan Peeters", 1)], "buyers": [], "price": leaf("EUR 412.500,00", 1)})
        title = [Citation(text="Verkoper: Petrus Oud. Koper: Tom Janssens.", source=SourceRef(document_id=other, page=1, location="p. 1"))]
        return response({"sellers": [party("Petrus Oud", 1)], "buyers": [party("Tom Janssens", 1)], "price": leaf(None)}, title)

    facts, got = asyncio.run(read_playbook(answer, DEED_INTAKE, {DOC: "compromis.pdf", other: "titel.pdf"}, CASE))
    assert [c[0] for c in calls] == [[DOC, other], [DOC], [other]]
    assert calls[1][1] == ["buyers", "price", "sellers"] and calls[2][1] == ["buyers"]  # only what is still missing
    assert "the sale price · Price · Prijs · Prix" in calls[1][2] and not any("the sale price" in x for x in calls[2][2])
    by = {f.id: f for f in facts}
    assert by["sellers[1].name"].value == "Jan Peeters" and "sellers[2].name" not in by  # the earlier deed's never comes in
    assert by["buyers[1].name"].value == "Tom Janssens" and by["price"].value == "EUR 412.500,00"
    assert by["deposit"].value == "EUR 41.250,00 aan de notaris"  # what the first read found stays
    assert got.complete is False  # still read in part: the person is told
    assert [f.id.split("[")[0].split(".")[0] for f in facts] == sorted(
        [f.id.split("[")[0].split(".")[0] for f in facts], key=[x.id for x in DEED_INTAKE.facts].index)


def test_a_whole_read_asks_only_a_missing_fact_again_on_its_own():
    """suveryn-tracker#394: a read of whole documents is not read again document by document, but a fact it missed is
    asked for once more on its own; a read that found everything asks nothing more."""
    calls = []

    async def answer(req):
        calls.append((req.document_ids, sorted(req.json_schema["properties"]), req.excerpt_chars))
        if len(calls) == 1:
            return response({**ANSWER, "price": leaf(None)})  # complete is None from the fake: as a whole read
        return response({"price": leaf("EUR 412.500,00", 1)})
    facts, _ = asyncio.run(read_playbook(answer, DEED_INTAKE, {DOC: "compromis.pdf"}, CASE, fact_ids={"price", "property"}))
    assert calls[1:] == [([DOC], ["price"], ALONE_CHARS)]  # alone, over its best passages; no read per document
    assert {f.id: f for f in facts}["price"].value == "EUR 412.500,00"
    calls.clear()
    asyncio.run(read_playbook(answer, DEED_INTAKE, {DOC: "compromis.pdf"}, CASE, fact_ids={"sellers", "buyers"}))
    assert len(calls) == 1  # everything asked for was found


def test_an_unreadable_answers_shape_is_counts_only():
    """What the gateway logs when an answer isn't the object: never a word of it (VM check 2)."""
    from suveryn_harness.facts import answer_shape
    reshaped = '{"facts": [{"id": "Verkopers", "value": "Jan Peeters", "sources": [1]}, {"id": "prijs", "value": "EUR 1"}]}'
    shape = answer_shape(DEED_INTAKE, response(reshaped))
    assert shape["json"] and shape["keys"] == 1 and shape["named_keys"] == 0
    assert not any("Peeters" in str(v) or "EUR" in str(v) for v in shape.values())
    assert answer_shape(DEED_INTAKE, response())["named_keys"] == len(DEED_INTAKE.facts)  # a list is one key


@pytest.mark.parametrize("missing", [None, "", "-", "—", "niet gevonden"])
def test_a_deed_that_lacks_most_facts_is_read_with_them_not_found(missing):
    """A thin deed: most values null or "not found" in words; every one is read as not found, never as a value."""
    found = {"property": "Kerkstraat 1, Gent", "price": "EUR 412.500,00"}
    answer = {f.id: ([] if f.kind == "list" else leaf(found[f.id], 1) if f.id in found else leaf(missing)) for f in DEED_INTAKE.facts}
    answer["sellers"] = [party("Jan Peeters", 1)]
    facts = read_facts(DEED_INTAKE, response(answer), {})
    assert facts is not None
    assert sorted(f.id for f in facts if f.found) == sorted([*found, "sellers[1].name"])
    assert all(not f.value and not f.citations for f in facts if not f.found)
    assert {f.id for f in facts if f.id in ("buyers", "conditions")} == {"buyers", "conditions"}  # the empty lists: one not-found fact each


# ------------------------------------------------------------------ lists and numbers (format 3)

FORMATION = """
manifest: 3
id: playbook/be-notary/formation-test
pack: pack/be-notary
version: "1.0"
name: Formation test
case_types: [company-formation]
facts:
  - id: company_name
    ask: the name of the company
  - id: contribution
    ask: the total contribution in money
    kind: amount
  - id: shares
    ask: the number of shares issued
    kind: number
  - id: founders
    ask: the founders, one entry per founder
    kind: list
    of:
      - id: name
        ask: the founder's full name
      - id: shares
        ask: the number of shares this founder takes
        kind: number
      - id: contribution
        ask: this founder's contribution in money
        kind: amount
  - id: conditions
    ask: the conditions attached, one entry each
    kind: list
    of: text
instructions: Read the excerpts.
steps:
  - id: read
    kind: read
    facts: all
  - id: confirm
    kind: checkpoint
    by: anyone_in_case
"""
WORDS = {lang: Wording("Formation", "Reads it", {"company_name": "Name", "contribution": "Contribution", "shares": "Shares",
                                                 "founders": "Founder(s)", "founders.name": "Name", "founders.shares": "Shares",
                                                 "founders.contribution": "Contribution", "conditions": "Conditions"})
         for lang in ("en", "nl", "fr")}
FORMATION_PASSAGES = [
    Citation(text="Suveryn Labs BV. Inbreng in geld: 50.000 euro, verdeeld in 1000 aandelen. Oprichters: Bram Goossens, 600 aandelen, "
                  "30.000 euro; Anna Peeters, 400 aandelen, 20.000 euro.", source=SourceRef(document_id=DOC, page=1, location="p. 1")),
    Citation(text="Voorwaarde: de bankverklaring wordt voorgelegd bij het verlijden.", source=SourceRef(document_id=DOC, page=3, location="p. 3")),
]


@pytest.fixture
def formation():
    return parse(FORMATION, where="formation.yaml").to_playbook(WORDS)


def test_a_lists_entries_become_facts_by_path_in_the_documents_order(formation):
    answer = {"company_name": leaf("Suveryn Labs BV", 1), "contribution": leaf("50.000 euro", 1), "shares": leaf("1000 aandelen", 1),
              "founders": [{"name": leaf("Bram Goossens", 1), "shares": leaf("600 aandelen", 1), "contribution": leaf("30.000 euro", 1)},
                           {"name": leaf("Anna Peeters", 1), "shares": leaf("400", 1), "contribution": leaf(None)}],
              "conditions": [leaf("de bankverklaring wordt voorgelegd bij het verlijden", 2)]}
    facts = read_facts(formation, response(answer, FORMATION_PASSAGES), {DOC: "ontwerp.pdf"})
    assert [f.id for f in facts] == ["company_name", "contribution", "shares", "founders[1].name", "founders[1].shares",
                                     "founders[1].contribution", "founders[2].name", "founders[2].shares", "founders[2].contribution",
                                     "conditions[1]"]
    by = {f.id: f for f in facts}
    assert by["founders[2].name"].value == "Anna Peeters" and by["founders[2].name"].citations[0].page == 1
    assert not by["founders[2].contribution"].found
    assert by["conditions[1]"].citations[0].n == 2 and by["conditions[1]"].issues == []
    assert all(f.issues == [] and f.needs is None for f in facts if f.found)


def test_a_number_is_checked_by_meaning_against_its_passage(formation):
    answer = {"company_name": leaf(None), "contribution": leaf(None), "shares": leaf("1.000", 1),
              "founders": [{"name": leaf("Bram Goossens", 1), "shares": leaf("650 aandelen", 1), "contribution": leaf("dertigduizend euro", 1)},
                           {"name": leaf("Anna Peeters", 1), "shares": leaf("de rest", 1), "contribution": leaf("20.000 euro", 1)}],
              "conditions": []}
    by = {f.id: f for f in read_facts(formation, response(answer, FORMATION_PASSAGES), {})}
    assert by["shares"].issues == []                                   # "1.000" is "1000" in the passage, read in its decimal style
    assert by["founders[1].shares"].issues == ["650 aandelen"]        # 650 is in no passage
    assert by["founders[1].contribution"].issues == []                # thirty thousand in words agrees with 30.000
    assert by["founders[2].shares"].needs == "not_a_number"           # no number at all: a person works it out
    assert by["conditions"].found is False and by["conditions"].id == "conditions"  # an empty list: the list itself, not found


def test_a_list_the_documents_name_nothing_of_is_one_not_found_fact_and_too_many_entries_are_cut(formation):
    from suveryn_playbooks.paths import MAX_ENTRIES
    answer = {"company_name": leaf("X", 1), "contribution": leaf(None), "shares": leaf(None), "founders": [], "conditions": "not a list"}
    by = {f.id: f for f in read_facts(formation, response(answer, FORMATION_PASSAGES), {})}
    assert not by["founders"].found and not by["conditions"].found
    many = {**answer, "conditions": [leaf(f"voorwaarde {i}", 2) for i in range(MAX_ENTRIES + 5)]}
    facts = read_facts(formation, response(many, FORMATION_PASSAGES), {})
    assert sum(1 for f in facts if f.id.startswith("conditions[")) == MAX_ENTRIES
    broken = {**answer, "founders": ["Bram Goossens", {"name": leaf("Anna Peeters", 1)}]}  # entries that aren't records: their fields not found
    by = {f.id: f for f in read_facts(formation, response(broken, FORMATION_PASSAGES), {})}
    assert not by["founders[1].name"].found and by["founders[2].name"].value == "Anna Peeters" and not by["founders[2].shares"].found


def test_the_schema_the_server_enforces_has_the_facts_shape(formation):
    s = read_schema(formation.facts)
    assert list(s["properties"]) == ["company_name", "contribution", "shares", "founders", "conditions"] and s["additionalProperties"] is False
    founders = s["properties"]["founders"]
    assert founders["type"] == "array" and list(founders["items"]["properties"]) == ["name", "shares", "contribution"]
    assert s["properties"]["conditions"]["items"] == s["properties"]["company_name"]
    assert s["properties"]["company_name"]["properties"]["value"]["type"] == ["string", "null"]
    assert "founders" in formation.instructions and '"conditions": [' in formation.instructions


# ------------------------------------------------------------------ answers in words

def test_an_answer_in_words_is_mapped_only_to_the_facts_asked():
    from suveryn_harness.facts import map_prompt, read_mapping

    labels = {"epc": "Energieprestatiecertificaat", "soil": "Bodemattest", "deed_by": "Akte te verlijden tegen"}
    answer = json.dumps({"facts": [{"fact": "epc", "value": "20260915-0002, label C"}, {"fact": "deed_by", "value": " 15 februari 2027 "},
                                   {"fact": "price", "value": "1"}, {"fact": "soil", "value": "niet vermeld"}]})
    assert read_mapping(answer, labels) == {"epc": "20260915-0002, label C", "deed_by": "15 februari 2027"}
    assert read_mapping(f"```json\n{answer}\n```", labels) == read_mapping(answer, labels)
    for other in ('{"facts": []}', "[]", "NOTHING", "epc: 1", '{"epc": "1"}', '[{"fact": "epc", "value": "1"}]', '{"facts": [{"fact": "epc", "value": 1}]}',
                  '{"facts": [{"fact": "epc"', ""):
        assert read_mapping(other, labels) == {}, other  # another form, or a reply cut off, places nothing
    prompt = map_prompt(labels, {"deed_by": "12 februari 2027"}, "EPC 20260915-0002 >>> label C")
    assert "- deed_by: Akte te verlijden tegen (now: 12 februari 2027)" in prompt and "> > > label C" in prompt
    # asked for the form the server holds it to (``map_schema``), the empty reply too
    assert '{"facts": [...]}' in prompt and '{"facts": []}' in prompt and "array" not in prompt


def test_mapping_a_persons_words_is_told_no_language():
    """Review of #371, finding 2: the plain call that maps a person's words brings its own system message, so the
    question's language (the prompt is English, the words often Dutch) is never said; the words are copied as written."""
    import asyncio

    from suveryn_harness import ChatResponse
    from suveryn_harness.facts import map_answer
    from suveryn_harness.grounding import PLAIN_INSTRUCTIONS

    sent = []

    async def answer(req):
        sent.append(req)
        return ChatResponse(id="x", model="m", answer="NONE")

    asyncio.run(map_answer(answer, {"epc": "Energieprestatiecertificaat"}, {}, "Nog niet bekend."))
    assert sent[0].messages[0].role == "system" and sent[0].messages[0].content == PLAIN_INSTRUCTIONS


def test_a_choice_answered_in_words_is_mapped_to_its_option():
    """The GPU round's playbook runs (5 November 2026): "kosteloos" and "geen aparte vertrouwenspersoon" couldn't be
    placed on the care mandate's pay and trusted person: the prompt gave the label only, and the option ``none`` read
    as "nothing"."""
    from suveryn_harness.facts import map_prompt, read_mapping

    labels = {"remuneration": "Vergoeding lasthebbers", "trusted_person": "Vertrouwenspersoon", "reporting": "Verslag"}
    choices = {"remuneration": {"unpaid": "Kosteloos", "paid": "Bezoldigd"}, "trusted_person": {"none": "Geen", "named": "Aangeduid"}}
    prompt = map_prompt(labels, {}, "Kosteloos, geen aparte vertrouwenspersoon.", choices)
    assert "- remuneration: Vergoeding lasthebbers (a choice; options: unpaid = Kosteloos; paid = Bezoldigd)" in prompt
    assert "- reporting: Verslag\n" in prompt + "\n" and "the id of the option" in prompt
    said = {"facts": [{"fact": "remuneration", "value": "unpaid"}, {"fact": "trusted_person", "value": "none"}]}
    assert read_mapping(json.dumps(said), labels, choices) == {"remuneration": "unpaid", "trusted_person": "none"}
    assert read_mapping('{"facts": [{"fact": "reporting", "value": "none"}]}', labels, choices) == {}  # not a choice: "none" is still nothing
    assert '{"fact": "trusted_person", "value": "none"}' in prompt


def test_the_model_server_holds_a_mapping_to_its_form_and_only_what_the_person_wrote_is_kept():
    """Rule 4 of the decision on safe model use (suveryn-tracker#439): the reply has a declared form, and a value that
    isn't all in the person's words is given back as refused, never as theirs; also the one the fact has now."""
    from suveryn_harness.facts import map_answer

    sent = []

    async def answer(req):
        sent.append(req)
        return ChatResponse(id="x", model="m", answer=json.dumps({"facts":
            [{"fact": f, "value": v} for f, v in (("soil", "came in yesterday"), ("price", "EUR 200,000"), ("kind", "in_kind"), ("deed_by", "15 February"))]}))

    labels = {"soil": "Soil", "price": "Price", "kind": "Kind", "deed_by": "Deed by"}
    mapped, _ = asyncio.run(map_answer(answer, labels, {"price": "EUR 200,000"}, "The soil certificate came in yesterday, they bring in a van, "
                                       "the deed is on 15 February, the price is right.",
                                       {"kind": {"cash": "Cash", "in_kind": "In kind"}}, {"price": "amount", "kind": "choice", "deed_by": "date"}))
    assert mapped.values == {"soil": "came in yesterday", "kind": "in_kind"}  # an option is the model's reading: the thread names it
    assert mapped.refused == {"price": "EUR 200,000", "deed_by": "15 February"}
    # an object outermost: held to a bare list, a real model answered "nothing" to everything (31 December 2026)
    assert sent[0].json_schema["type"] == "object" and sent[0].json_schema["required"] == ["facts"]
    form = sent[0].json_schema["properties"]["facts"]
    assert form["type"] == "array" and form["maxItems"] == 4
    assert [i["properties"]["fact"]["enum"] for i in form["items"]["anyOf"]] == [["soil", "price", "deed_by"], ["kind"]]
    assert form["items"]["anyOf"][1]["properties"]["value"] == {"enum": ["cash", "in_kind"]}


def test_every_part_of_a_value_is_in_the_persons_words():
    from suveryn_harness.said import said

    cases = json.loads((Path(__file__).parent / "said_cases.json").read_text(encoding="utf-8"))
    for name, kept in (("kept", True), ("refused", False), ("not_caught", True)):
        assert [c for c in cases[name] if said(c["value"], c["text"], c["kind"]) != kept] == [], name
    # the set a real model is measured on (words_experiment.py) asks for nothing this refuses
    measured = json.loads((Path(__file__).parent / "words_cases.json").read_text(encoding="utf-8"))
    assert [(c["text"], f) for c in measured["cases"] for f, v in c["gives"].items()
            if measured["kinds"].get(f) != "choice" and not said(v, c["text"], measured["kinds"].get(f, "text"))] == []


# ------------------------------------------------------------------ by meaning (decision, 1 November 2026; VM regression 03c8f74)

def test_an_amount_or_a_date_is_compared_by_what_it_means():
    from suveryn_harness.facts import _by_meaning

    words = "Het voorschot bedraagt zesentwintigduizend achthonderd euro, te betalen bij ondertekening op twaalf mei tweeduizend veertien."
    assert _by_meaning("amount", "EUR 26.800,00", [words], "comma") == (None, None)            # the same amount, in figures
    assert _by_meaning("amount", "EUR 28.600,00", [words], "comma") == (None, "EUR 28.600,00")  # a different one: to check
    assert _by_meaning("date", "12/05/2014", [words], "comma") == (None, None)
    assert _by_meaning("date", "uiterlijk vier maanden na de ondertekening", [words], "comma") == ("not_a_date", None)
    assert _by_meaning("amount", "tien procent van de koopprijs", [words], "comma") == ("not_an_amount", None)
    assert _by_meaning("amount", "412.500,00 EUR", ["De prijs bedraagt 412 500,00 EUR."], "comma") == (None, None)  # a space between thousands


def test_the_check_reads_spaced_figures_and_dates_in_words():
    from suveryn_harness.support import unverified_figures
    from suveryn_harness.support import _dates

    assert unverified_figures("De hypotheek bedraagt 1.250.000 EUR.", [], "een hypotheek van 1 250 000,00 EUR") == []
    assert (12, 5, 2014) in _dates("verleden op twaalf mei tweeduizend veertien")
    assert (12, 5, 2014) in _dates("le douze mai deux mille quatorze")


def test_not_known_yet_in_words_names_the_facts():
    """VM regression 03c8f74, finding 8: "Bodemattest: nog niet bekend." at the checkpoint placed nothing."""
    from suveryn_harness.facts import said_unknown

    labels = {"soil": "Bodemattest", "epc": "EPC-certificaat", "price": "Prijs"}
    assert said_unknown("Bodemattest: nog niet bekend.", labels) == ["soil"]
    assert said_unknown("Het EPC-certificaat en het bodemattest volgen later.", labels) == ["soil", "epc"]
    assert said_unknown("Attestation du sol : pas encore connue.", {"soil": "Attestation du sol"}) == ["soil"]
    assert said_unknown("Soil certificate: to follow", {"soil": "Soil certificate"}) == ["soil"]
    assert said_unknown("Bodemattest: BA-2026-114, geen verontreiniging.", labels) == []  # a value, not unknown
    assert said_unknown("Dat is nog niet bekend.", labels) == []                           # names no fact


def test_a_choice_is_read_as_one_of_its_options_or_not_at_all():
    from suveryn_harness.facts import option_of
    manifest = FORMATION.replace("  - id: conditions\n", "  - id: contribution_kind\n    ask: how the contribution is made\n    kind: choice\n    options: [cash, in_kind, mixed]\n  - id: conditions\n")
    p = parse(manifest, where="formation.yaml").to_playbook({l: Wording("F", "f", {**WORDS["en"].labels, "contribution_kind": "Contribution"}) for l in ("en", "nl", "fr")})
    base = {"company_name": leaf(None), "contribution": leaf(None), "shares": leaf(None), "founders": [], "conditions": []}
    for given, expected in (("in_kind", "in_kind"), ("In kind", "in_kind"), ("cash", "cash"), ("gold bars", None), (None, None)):
        by = {f.id: f for f in read_facts(p, response({**base, "contribution_kind": leaf(given, 1)}, FORMATION_PASSAGES), {})}
        assert (by["contribution_kind"].value or None) == expected and by["contribution_kind"].found == (expected is not None), given
    assert read_schema(p.facts)["properties"]["contribution_kind"]["properties"]["value"] == {"enum": ["cash", "in_kind", "mixed", None]}
    assert "one of cash, in_kind, mixed, or null" in p.instructions
    labels = {"cash": "In geld", "in_kind": "In natura", "mixed": "Gemengd"}
    assert option_of("in natura", ("cash", "in_kind", "mixed"), labels) == "in_kind" and option_of("cash", ("cash",), labels) == "cash"
    assert option_of("goud", ("cash", "in_kind"), labels) is None


TERM = Citation(text="De authentieke akte wordt verleden uiterlijk binnen vier maanden na de ondertekening van deze overeenkomst. "
                     "Opschortende voorwaarde: financiering, binnen zes weken na de ondertekening.",
                source=SourceRef(document_id=DOC, page=4, location="p. 4"))


def test_a_term_is_worked_out_from_the_date_it_counts_from_and_says_how():
    """Board P01, deed intake 1.4: "binnen vier maanden na de ondertekening" counted from the agreement's date
    (12 October 2026) is 12 February 2027, worked out and to check; the term as written is kept with how."""
    answer = {**ANSWER, "agreement_date": leaf("12 oktober 2026", 1),
              "deed_deadline": leaf("uiterlijk binnen vier maanden na de ondertekening van deze overeenkomst", 3),
              "conditions": [{"condition": leaf("Financiering", 3), "term": leaf("binnen zes weken na de ondertekening", 3)}]}
    passages = [PASSAGES[0].model_copy(update={"text": PASSAGES[0].text.replace("3 oktober 2026", "12 oktober 2026")}), PASSAGES[1], TERM]
    facts = {f.id: f for f in read_facts(DEED_INTAKE, response(answer, passages), {DOC: "compromis.pdf"})}
    deadline = facts["deed_deadline"]
    assert (deadline.value, deadline.needs) == ("12 februari 2027", "computed")
    assert deadline.computed.model_dump() == {"written": "uiterlijk binnen vier maanden na de ondertekening van deze overeenkomst", "from": "agreement_date",
                                 "base": "2026-10-12", "amount": 4, "unit": "month", "direction": "after", "date": "2027-02-12",
                                 "kind": "term", "calendar": None}  # a term says it is one, and that it counts no working days
    assert deadline.citations[0].page == 4  # the passage with the term stays its source
    term = facts["conditions[1].term"]
    assert (term.value, term.needs, term.computed.unit) == ("23 november 2026", "computed", "week")
    assert facts["agreement_date"].needs is None and facts["agreement_date"].computed is None


def test_a_term_without_a_date_to_count_from_stays_as_written():
    passages = [*PASSAGES, TERM]
    no_base = {**ANSWER, "agreement_date": leaf(None), "deed_deadline": leaf("binnen vier maanden na de ondertekening", 3)}
    deadline = {f.id: f for f in read_facts(DEED_INTAKE, response(no_base, passages), {})}["deed_deadline"]
    assert (deadline.value, deadline.needs, deadline.computed) == ("binnen vier maanden na de ondertekening", "not_a_date", None)


def test_working_days_are_counted_on_the_packs_calendar_and_only_on_it():
    """Decision of 10 November 2026: working days differ per country, so they are the pack's (be-notary's
    calendar.yaml). 3 October 2026 (a Saturday) plus fifteen working days is Friday 23 October; the note names the
    calendar. A pack without one leaves the term to a person."""
    from dataclasses import replace
    passages = [*PASSAGES, TERM]
    working = {**ANSWER, "deed_deadline": leaf("binnen vijftien werkdagen na de ondertekening", 3)}
    deadline = {f.id: f for f in read_facts(DEED_INTAKE, response(working, passages), {})}["deed_deadline"]
    assert (deadline.value, deadline.needs) == ("23 oktober 2026", "computed")
    assert deadline.computed.unit == "workday" and deadline.computed.calendar["nl"] == "maandag tot vrijdag, Belgische feestdagen"
    elsewhere = replace(DEED_INTAKE, calendar=None)
    assert {f.id: f for f in read_facts(elsewhere, response(working, passages), {})}["deed_deadline"].needs == "not_a_date"


@pytest.mark.parametrize("base, days, expect", [
    ((23, 12, 2026), 10, "8 januari 2027"),    # Christmas and New Year are no working days
    ((25, 3, 2027), 3, "31 maart 2027"),        # nor Easter Monday (28 March 2027 is Easter)
    ((3, 5, 2027), 3, "7 mei 2027"),            # nor Ascension (Thursday 6 May 2027)
    ((10, 11, 2026), 1, "12 november 2026"),    # nor Armistice
    ((8, 1, 2027), -5, "31 december 2026"),    # and back ("vijf werkdagen voor"), over New Year
])
def test_working_days_skip_the_calendars_holidays(base, days, expect):
    from suveryn_harness.terms import work_out
    term = f"{abs(days)} werkdagen {'voor de akte' if days < 0 else 'na de ondertekening'}"
    assert work_out(term, base, DEED_INTAKE.calendar)[0] == expect


def test_an_amount_written_as_a_share_is_worked_out_from_the_amount_it_is_a_share_of():
    """Deed intake: "een voorschot van tien procent van de koopprijs" is 10% of the price, worked out, written as the
    price is written, and to check; an amount with more than a percentage in it is left to a person."""
    answer = {**ANSWER, "deposit": leaf("tien procent van de koopprijs", 2)}
    deposit = {f.id: f for f in read_facts(DEED_INTAKE, response(answer, PASSAGES), {})}["deposit"]
    assert (deposit.value, deposit.needs) == ("EUR 41.250,00", "computed")
    assert deposit.computed.model_dump() == {"written": "tien procent van de koopprijs", "from": "price", "kind": "share", "percent": "10",
                                "of": "412500.00", "amount": "41250.00"}
    vague = {**ANSWER, "deposit": leaf("10% of 5% naargelang de financiering", 2)}
    assert {f.id: f for f in read_facts(DEED_INTAKE, response(vague, PASSAGES), {})}["deposit"].needs == "not_an_amount"


def test_an_amount_over_two_lines_is_the_playbooks_price_and_its_share():
    """Only the whole amount passes, not the part on either line (suveryn-tracker#423)."""
    passages = [PASSAGES[0].model_copy(update={"text": PASSAGES[0].text.replace("EUR 412.500,00", "een miljoen\ntweehonderdduizend euro")}), PASSAGES[1]]
    def read_with(price):
        answer = {**ANSWER, "price": leaf(price, 1), "deposit": leaf("tien\nprocent van de koopprijs", 2)}
        return {f.id: f for f in read_facts(DEED_INTAKE, response(answer, passages), {})}
    right = read_with("EUR 1.200.000,00")
    assert right["price"].issues == [] and right["deposit"].value == "EUR 120.000,00"
    assert read_with("een miljoen\ntweehonderdduizend euro")["deposit"].value.startswith("120.000")
    for part in ("EUR 200.000,00", "EUR 1.000.000,00"):
        assert read_with(part)["price"].issues


def test_an_amount_the_document_gives_as_approximate_goes_under_check():
    from suveryn_harness.facts import _by_meaning
    assert _by_meaning("amount", "ongeveer € 450.000", ["Een prijs van ongeveer € 450.000."], "comma") == ("approximate", None)
    assert _by_meaning("amount", "€ 450.000", ["Een prijs van € 450.000."], "comma") == (None, None)


@pytest.mark.parametrize("written, base, expect", [
    ("binnen vier maanden na de ondertekening", (31, 10, 2026), "28 februari 2027"),        # no 31 February: the month's last day
    ("dans les deux mois de la signature", (12, 10, 2026), "12 décembre 2026"),
    ("quatre-vingt-dix jours à compter de la signature", (12, 10, 2026), "10 janvier 2027"),
    ("within 30 days after signing", (12, 10, 2026), "11 November 2026"),
    ("two weeks before the deed", (12, 10, 2026), "28 September 2026"),
    ("binnen een jaar na de ondertekening", (29, 2, 2028), "28 februari 2029"),
    ("drie (3) maanden na de ondertekening", (12, 10, 2026), "12 januari 2027"),
])
def test_terms_in_three_languages(written, base, expect):
    from suveryn_harness.terms import work_out
    assert work_out(written, base)[0] == expect


@pytest.mark.parametrize("written", ["binnen vier maanden", "binnen 15 werkdagen na de ondertekening", "12 februari 2027",
                                     "vier maanden of zes weken na de ondertekening", "tien procent van de prijs"])
def test_what_isnt_one_certain_term_is_not_worked_out(written):
    from suveryn_harness.terms import work_out
    assert work_out(written, (12, 10, 2026)) is None


def test_a_facts_passage_keeps_the_text_around_it_for_the_source_panel():
    """Board P02: a playbook's source opens the conversation's source panel, the passage in its context."""
    from suveryn_harness.schemas import PassageContext
    text = PASSAGES[1].text
    around = PASSAGES[1].model_copy(update={"context": PassageContext(text=f"Artikel 3. {text} Ontvangstbewijs volgt.", start=11, end=11 + len(text))})
    facts = {f.id: f for f in read_facts(DEED_INTAKE, response(citations=[PASSAGES[0], around]), {DOC: "compromis.pdf"})}
    ctx = facts["deposit"].citations[0].context
    assert ctx is not None and ctx.text[ctx.start:ctx.end] == text
    assert facts["price"].citations[0].context is None


def test_a_register_number_whose_check_digits_dont_match_goes_under_check():
    """Plan step 3.1: a number that carries its own check is checked by arithmetic, no model (deed intake 1.6: a
    party's register number, a person's or a company's). One that can't be right goes under Check; never a block."""
    from suveryn_harness.identifiers import valid
    good = "85.05.14-243." + f"{97 - 850514243 % 97:02d}"
    answer = {**ANSWER, "sellers": [{"name": leaf("Jan Peeters", 1), "address": leaf(None), "register": leaf(good, 1)},
                                    {"name": leaf("Marie Claes", 1), "address": leaf(None), "register": leaf("85.05.14-243.61", 1)}],
              "buyers": [{"name": leaf("Brugwachter BV", 1), "address": leaf(None), "register": leaf("0999.888.767", 1)}]}
    passages = [Citation(text=f"Verkopers: Jan Peeters ({good}) en Marie Claes (85.05.14-243.61). Koper: Brugwachter BV (0999.888.767).",
                         source=SourceRef(document_id=DOC, page=1))]
    by = {f.id: f for f in read_facts(DEED_INTAKE, response(answer, passages), {DOC: "compromis.pdf"})}
    assert by["sellers[1].register"].needs is None and by["buyers[1].register"].needs is None
    assert by["sellers[2].register"].needs == "invalid_number" and by["sellers[2].register"].value == "85.05.14-243.61"
    assert valid("iban", "BE71 0961 2345 6769") and valid("iban", "BE68 5390 0754 7035") is False
    assert valid("be.vat", "0999.777.614") and valid("be.vat", "0999 888 768") is False
    assert valid("be.ssn", "born in 1961") is None  # no number of that form: nothing to check


def test_a_scans_misreading_in_a_number_or_a_cadastral_reference_goes_under_check():
    """suveryn-tracker#100: an O read for a 0 in a register number, and a B read as an 8 in a cadastral section, can't be
    right. Each goes under Check as read; nothing is corrected, and the correct ones don't."""
    answer = {**ANSWER, "sellers": [{"name": leaf("Jan Peeters", 1), "address": leaf(None), "register": leaf("85.O5.14-243.90", 1)}],
              "buyers": [{"name": leaf("Marie Claes", 1), "address": leaf(None), "register": leaf("85.05.14-243.90", 1)}],
              "cadastral": leaf("Gent, 5e afdeling, sectie 8, nummer 123C", 1)}
    passages = [Citation(text="Verkoper: Jan Peeters (85.O5.14-243.90). Koper: Marie Claes (85.05.14-243.90). "
                              "Kadastraal bekend als Gent, 5e afdeling, sectie 8, nummer 123C.", source=SourceRef(document_id=DOC, page=1))]
    by = {f.id: f for f in read_facts(DEED_INTAKE, response(answer, passages), {DOC: "compromis.pdf"})}
    assert by["sellers[1].register"].needs == "invalid_number" and by["sellers[1].register"].value == "85.O5.14-243.90"
    assert by["buyers[1].register"].needs is None
    assert by["cadastral"].needs == "invalid_number" and by["cadastral"].value == "Gent, 5e afdeling, sectie 8, nummer 123C"


def test_a_facts_passages_are_marked_by_the_server():
    """What the source panel marks for a fact is worked out here, with the reader the checks use (the browser reads no
    numbers of its own): the fact's sentence, and the fact in it however the deed writes it. Offsets as the browser
    counts them (UTF-16)."""
    from suveryn_harness.facts import FactCitation, RunFact, marked

    text = "Opgemaakt te Gent \U0001f4c4. De koopprijs bedraagt eenhonderdduizend euro (€ 100.000,00). De koper betaalt de kosten."
    units = text.encode("utf-16-le")
    cut = lambda a, z: units[2 * a:2 * z].decode("utf-16-le")  # noqa: E731
    cite = FactCitation(n=1, document_id="d", filename="deed.pdf", text=text)

    c = marked(RunFact(id="price", value="€ 100.000", citations=[cite])).citations[0]
    assert [cut(a, z) for a, z in c.ranges] == ["De koopprijs bedraagt eenhonderdduizend euro (€ 100.000,00)."]
    assert [cut(a, z) for a, z in c.facts] == ["eenhonderdduizend", "100.000,00"]
    # what a person confirmed is what is marked; for a worked-out value, the term as the agreement writes it
    c = marked(RunFact(id="price", value="€ 100.000", confirmed="De koper betaalt de kosten", citations=[cite])).citations[0]
    assert [cut(a, z) for a, z in c.ranges] == ["De koper betaalt de kosten."]
    c = marked(RunFact(id="deadline", value="12 februari 2027", needs="computed", citations=[cite],
                       computed={"written": "de koopprijs bedraagt eenhonderdduizend euro", "from": "agreement_date", "base": "2026-10-12", "date": "2027-02-12",
                                 "amount": 4, "unit": "month", "direction": "after"})).citations[0]
    assert [cut(a, z) for a, z in c.ranges] == ["De koopprijs bedraagt eenhonderdduizend euro (€ 100.000,00)."]
    # nothing cited, nothing marked; a value in no sentence marks none
    assert marked(RunFact(id="epc", value="B", source="person")).citations == []
    assert marked(RunFact(id="x", value="Vrij van huur", citations=[cite])).citations[0].ranges == []




def test_a_term_read_in_one_call_is_worked_out_from_a_date_found_in_the_next():
    """suveryn-tracker#343: an agreement read in part. The first call finds the term but not the date it counts from
    (the signing, at the end of a long agreement); the follow-up finds the date. The term is then worked out from it,
    as it would be had both come in one call."""
    calls = []
    signed = [Citation(text="Opgemaakt te Gent op 12 oktober 2026.", source=SourceRef(document_id=DOC, page=9, location="p. 9"))]

    async def answer(req):
        calls.append(sorted(req.json_schema["properties"]))
        shown = req.messages[0].content
        # each read is shown the shape of the facts it asks for alone: the step's two, then the one missing (#348)
        assert '"price"' not in shown and ('"deed_deadline"' in shown) is (len(calls) == 1)
        if len(calls) == 1:
            got = {**ANSWER, "agreement_date": leaf(None),
                   "deed_deadline": leaf("uiterlijk binnen vier maanden na de ondertekening van deze overeenkomst", 3)}
            return response(got, [*PASSAGES, TERM]).model_copy(update={"complete": False})
        return response({"agreement_date": leaf("12 oktober 2026", 1)}, signed)

    facts, _ = asyncio.run(read_playbook(answer, DEED_INTAKE, {DOC: "compromis.pdf"}, CASE, fact_ids={"agreement_date", "deed_deadline"}))
    by = {f.id: f for f in facts}
    assert calls[1] == ["agreement_date"]
    assert by["agreement_date"].value == "12 oktober 2026"
    assert (by["deed_deadline"].value, by["deed_deadline"].needs) == ("12 februari 2027", "computed")
    assert by["deed_deadline"].computed.base == "2026-10-12"


def test_a_read_searches_once_per_fact_and_field_and_says_when_some_are_left_out(monkeypatch, caplog):
    """suveryn-tracker#343: deed intake's agreement step searches once per fact and per field of a list, well within a
    request's limits; a playbook beyond them is still read, and the log says how many searches were left out."""
    import logging
    from suveryn_harness import facts as facts_module
    from suveryn_harness.facts import search_for
    step = next(s for s in DEED_INTAKE.steps if s.id == "agreement_read")
    asked = tuple(f for f in DEED_INTAKE.facts if f.id in step.facts)
    searches = search_for(DEED_INTAKE, asked)
    assert len(searches) == len(asked) + sum(len(f.fields) for f in asked) == 18
    assert searches[0].startswith(asked[0].ask) and all(s.strip() for s in searches)
    monkeypatch.setattr(facts_module, "MAX_SEARCHES", 5)
    with caplog.at_level(logging.WARNING, logger="suveryn.harness"):
        assert search_for(DEED_INTAKE, asked) == searches[:5]
    assert "13 of 18 searches of a read left out" in caplog.text


def test_a_fact_a_read_in_part_missed_is_asked_for_once_more_on_its_own():
    """suveryn-tracker#348: a long agreement read in excerpts; neither the read nor the follow-up per document finds a
    fact. It is asked for once more, alone, over its best passages; then a term is worked out from it. A fact found
    stays as found."""
    calls = []
    signed = [Citation(text="Opgemaakt te Gent op 12 oktober 2026.", source=SourceRef(document_id=DOC, page=9, location="p. 9"))]

    async def answer(req):
        calls.append((sorted(req.json_schema["properties"]), req.excerpt_chars))
        if len(calls) == 1:
            got = {**ANSWER, "agreement_date": leaf(None),
                   "deed_deadline": leaf("uiterlijk binnen vier maanden na de ondertekening van deze overeenkomst", 3)}
            return response(got, [*PASSAGES, TERM]).model_copy(update={"complete": False})
        if len(calls) == 2:
            return response({"agreement_date": leaf(None)}, PASSAGES).model_copy(update={"complete": False})
        return response({"agreement_date": leaf("12 oktober 2026", 1)}, signed)

    facts, _ = asyncio.run(read_playbook(answer, DEED_INTAKE, {DOC: "compromis.pdf"}, CASE, fact_ids={"agreement_date", "deed_deadline"}))
    by = {f.id: f for f in facts}
    assert calls[1:] == [(["agreement_date"], None), (["agreement_date"], ALONE_CHARS)]  # alone: its best passages
    assert by["agreement_date"].value == "12 oktober 2026"
    assert (by["deed_deadline"].value, by["deed_deadline"].needs) == ("12 februari 2027", "computed")


def test_a_read_of_whole_documents_asks_a_missed_fact_alone_and_the_reads_alone_are_bounded(monkeypatch, caplog):
    """suveryn-tracker#348, #394: a read of whole documents (``complete``) isn't read again document by document; a
    fact it missed is asked for on its own (#394). Either read asks at most ``ALONE_FACTS`` facts on their own, and
    the log says how many it left."""
    import logging
    from suveryn_harness import facts as facts_module
    calls = []
    complete = True

    async def answer(req):
        calls.append(sorted(req.json_schema["properties"]))
        return response({**ANSWER, "agreement_date": leaf(None)}, PASSAGES).model_copy(update={"complete": complete})

    asyncio.run(read_playbook(answer, DEED_INTAKE, {DOC: "compromis.pdf"}, CASE, fact_ids={"agreement_date", "price"}))
    assert calls[1:] == [["agreement_date"]]  # the read, then the missed fact alone
    calls.clear()
    monkeypatch.setattr(facts_module, "ALONE_FACTS", 2)
    asyncio.run(read_playbook(answer, DEED_INTAKE, {DOC: "compromis.pdf"}, CASE))  # missed: cadastral, title, epc, soil, the date
    assert calls[1:] == [["cadastral"], ["agreement_date"]]  # bounded after a whole read too, in the playbook's order
    monkeypatch.setattr(facts_module, "ALONE_FACTS", ALONE_FACTS)
    calls.clear()
    complete = False
    monkeypatch.setattr(facts_module, "ALONE_FACTS", 0)
    with caplog.at_level(logging.INFO, logger="suveryn.harness"):
        asyncio.run(read_playbook(answer, DEED_INTAKE, {DOC: "compromis.pdf"}, CASE))
    assert len(calls) == 2 and "not asked for on their own (at most 0)" in caplog.text  # the read, the follow-up
    assert ALONE_FACTS == 6


def test_a_fact_asked_for_alone_that_cant_be_read_stays_not_found_and_the_rest_stands():
    """suveryn-tracker#348: asking once more for one fact is a second chance, not a new failure: when its answer can't
    be read even after the stricter reminder, the fact stays not found and every fact read before stands."""
    calls = []

    async def answer(req):
        calls.append(1)
        if len(calls) > 2:
            return response({}, PASSAGES).model_copy(update={"answer": "no json"})
        return response({**ANSWER, "agreement_date": leaf(None)}, PASSAGES).model_copy(update={"complete": False})

    facts, _ = asyncio.run(read_playbook(answer, DEED_INTAKE, {DOC: "compromis.pdf"}, CASE, fact_ids={"agreement_date", "price"}))
    by = {f.id: f for f in facts}
    assert not by["agreement_date"].found and by["price"].found
