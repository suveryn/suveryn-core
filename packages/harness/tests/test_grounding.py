from suveryn_harness import (
    ChatMessage,
    Citation,
    SourceRef,
    cited_numbers,
    grounded_messages,
)
from suveryn_harness.grounding import without_earlier_markers


def cit(text, page):
    return Citation(text=text, source=SourceRef(document_id="d1", page=page, location=f"p. {page} · Artikel {page}"))


def test_excerpts_first_question_last_history_kept():
    history = [ChatMessage(role="user", content="Eerdere vraag"), ChatMessage(role="assistant", content="Eerder antwoord")]
    msgs = grounded_messages(history, "Wat is de koopprijs?", [cit("De koopprijs bedraagt EUR 412.500,00.", 2)], ["akte.pdf"])
    assert [m.role for m in msgs] == ["system", "user", "assistant", "user"]
    last = msgs[-1].content
    assert last.startswith("EXCERPTS (the passages of the documents that best match the question, in reading order; "
                           "not the whole text):\n"
                           "[1] (akte.pdf, p. 2 · Artikel 2)\nDe koopprijs bedraagt EUR 412.500,00.")
    assert last.endswith("QUESTION: Wat is de koopprijs?")


def test_earlier_answers_keep_their_citations_as_neutral_markers():
    """Their numbers point at earlier excerpts, so they become [*]; stripped, the model took the uncited
    answers for the style to follow and from the second question on cited nothing."""
    history = [ChatMessage(role="user", content="Wat is de prijs [1]?"),
               ChatMessage(role="assistant", content="De koopprijs is EUR 412.500,00 [1][2].")]
    msgs = grounded_messages(history, "En de waarborg?", [cit("Waarborg EUR 41.250,00.", 3)], ["akte.pdf"])
    assert msgs[2].content == "De koopprijs is EUR 412.500,00 [*][*]."
    assert msgs[1].content == "Wat is de prijs [1]?"  # a question is the user's own text


def test_a_copied_earlier_marker_is_taken_out_of_the_answer():
    """The model sometimes writes [*] itself, copied from the history; it points at nothing."""
    assert without_earlier_markers("De hypotheek wordt gevestigd in vierde rang [*].") == "De hypotheek wordt gevestigd in vierde rang."
    assert without_earlier_markers("Prijs [1] en waarborg [*][2].") == "Prijs [1] en waarborg [2]."
    assert without_earlier_markers("| Prijs | EUR 10 [*] |\n| Datum | 1 mei [*]") == "| Prijs | EUR 10 |\n| Datum | 1 mei"
    assert without_earlier_markers("Geen markering.") == "Geen markering."


def test_the_last_words_before_the_question_ask_for_citations():
    last = grounded_messages([], "Wat is de koopprijs?", [cit("De koopprijs bedraagt EUR 412.500,00.", 2)], ["akte.pdf"])[-1].content
    before_question = last.rsplit("QUESTION:", 1)[0]
    assert "Cite the excerpts above as [1], [2] after every statement in this answer too" in before_question.splitlines()[-2]


def test_complete_documents_are_announced_as_such():
    last = grounded_messages([], "Waarover gaat deze akte?", [cit("Verkoop van een woning.", 1)], ["akte.pdf"], complete=True)[-1].content
    assert last.startswith("EXCERPTS (the complete text of the documents, in reading order):\n[1] (akte.pdf")


def test_no_passages_is_explicit():
    assert "(no matching passages were found)" in grounded_messages([], "Vraag?", [], [])[-1].content


def test_cited_numbers_in_order_of_first_use_and_in_range():
    assert cited_numbers("Prijs [2], waarborg [1][2], datum [7] en [3].", available=3) == [2, 1, 3]
    assert cited_numbers("Geen bronnen.", available=3) == []


def test_the_questions_language_is_said_by_name_and_code_before_the_citation_line():
    """Told by name and ISO 639-1 code (suveryn-tracker#371), and the citation line stays the last before the question."""
    last = grounded_messages([], "How many directors can the Board have at most?", [cit("Up to five Directors.", 2)],
                             ["sha.pdf"])[-1].content
    before = last.rsplit("QUESTION:", 1)[0].splitlines()
    assert before[-3] == "(The question is written in English (en): write the whole answer in English.)"
    assert before[-2].startswith("(Cite the excerpts above")


def test_a_question_whose_language_isnt_clear_takes_the_last_clear_one_or_none():
    history = [ChatMessage(role="user", content="Wat is de koopprijs?"), ChatMessage(role="assistant", content="EUR 10 [1].")]
    follow_up = grounded_messages(history, "SHA?", [cit("Waarborg EUR 41.250,00.", 3)], ["akte.pdf"])[-1].content
    assert "(The question is written in Dutch (nl): write the whole answer in Dutch.)" in follow_up
    mixed = grounded_messages([], "Wie is de chairman of the board?", [cit("Chair: Iris Calloway.", 3)], ["sha.pdf"])[-1].content
    assert "The question is written in" not in mixed


def test_a_mixed_question_never_takes_an_earlier_questions_language():
    """Review of #371, finding 5: after an English question, a Dutch one with English terms was told English."""
    history = [ChatMessage(role="user", content="Who are the parties to the agreement?"),
               ChatMessage(role="assistant", content="Ada Pemberton and Hugo Marlowe [1].")]
    for question in ("Wie is de chairman of the board?", "Is er een non-compete clause in de SHA?", "En de lock-up?"):
        last = grounded_messages(history, question, [cit("Chair: Iris Calloway.", 3)], ["sha.pdf"])[-1].content
        assert "The question is written in" not in last, question


def test_a_question_that_names_a_language_is_told_none():
    """Review of #371, finding 3: "in het Engels" asks for English; the question's own words would have said Dutch."""
    for question in ("Vat in het Engels samen wie de koper is.", "Translate into Dutch: who is the buyer?",
                     "Résumez l'acte en néerlandais."):
        last = grounded_messages([], question, [cit("The buyer is Anna Peeters.", 2)], ["deed.pdf"])[-1].content
        assert "The question is written in" not in last, question


def test_a_playbooks_read_is_told_no_language():
    """Review of #371, finding 2: a read's "question" is the playbook's English instructions; values are copied as written."""
    last = grounded_messages([], "Read the price and the parties from the agreement.", [cit("De koopprijs is EUR 10.", 2)],
                             ["akte.pdf"], say_language=False)[-1].content
    assert "The question is written in" not in last


def test_the_formal_address_is_said_as_a_condition():
    """The Dutch and French forms of address were the only Dutch and French in an English prompt (#371)."""
    from suveryn_harness.grounding import REGISTER
    assert REGISTER.startswith("Answer concisely, in the language of the question. Where that language has a formal form")


def test_a_plain_answer_is_told_the_questions_language_too():
    from suveryn_harness.service import _with_register
    from suveryn_harness import ChatRequest
    req = _with_register(ChatRequest(messages=[ChatMessage(role="user", content="Quel est le prix ?")]))
    assert req.messages[0].role == "system" and req.messages[0].content.endswith(
        "(The question is written in French (fr): write the whole answer in French.)")


def test_spotlighting_marks_the_excerpts_only_and_is_off_unless_asked(monkeypatch):
    """A measurement aid for the GPU round (suveryn-tracker#415), never on by itself: the same messages as before
    without it; with it, the spaces of the excerpts and of a file's name are marked, the rules and the question not."""
    from suveryn_harness.config import LLMSettings
    from suveryn_harness.grounding import SPOTLIGHT_MARK, SPOTLIGHT_NOTE, spotlighted

    citation = Citation(text="The price is 412,500 euro.\nSecond line", source=None)
    plain = grounded_messages([], "What is the price?", [citation], ["sale agreement.pdf"])
    assert plain == grounded_messages([], "What is the price?", [citation], ["sale agreement.pdf"], spotlight=False)
    assert SPOTLIGHT_MARK not in plain[0].content + plain[-1].content
    marked = grounded_messages([], "What is the price?", [citation], ["sale agreement.pdf"], spotlight=True)
    assert marked[0].content == plain[0].content + SPOTLIGHT_NOTE
    m = SPOTLIGHT_MARK
    assert f"(sale{m}agreement.pdf, position unknown)\nThe{m}price{m}is{m}412,500{m}euro.\nSecond{m}line" in marked[-1].content
    assert marked[-1].content.endswith("QUESTION: What is the price?") and "EXCERPTS (the" in marked[-1].content
    assert spotlighted(f"a{m}b  c") == f"ab{m}c"  # a mark a document brings is taken out: it can't pose as ours
    monkeypatch.delenv("SUVERYN_SPOTLIGHT", raising=False)
    assert LLMSettings.from_env().spotlight is False
    monkeypatch.setenv("SUVERYN_SPOTLIGHT", "on")
    assert LLMSettings.from_env().spotlight is True
