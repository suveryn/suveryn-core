"""A question that names one document reads only that one (VM regression 03c8f74, question 2; decision, 1 November 2026)."""

from suveryn_harness.language import document_language
from suveryn_rag.naming import kinds_in, named_document

DOCS = {
    "poa-fr": ("46. Power of Attorney (FR) - final execution version.pdf", ["Le soussigné donne procuration à la société pour"]),
    "poa-nl": ("Volmacht Algemene Vergadering.pdf", ["De ondergetekende geeft volmacht aan de voorzitter van de vergadering om"]),
    "issue": ("Uitgifte_2150512.pdf", ["Het jaar tweeduizend en de vennootschap van de"]),
    "care": ("zvlm Van der Linden.docx", ["De zorgvolmacht van de lastgever voor het beheer van zijn goederen"]),
    "sha": ("Company - SHA - Final.pdf", ["This agreement shall be governed by the laws of Belgium and any"]),
    "warrant": ("Warrantovereenkomst 24032017.pdf", ["De warranthouder heeft het recht om aandelen te verwerven van de"]),
}


def test_a_named_kind_and_language_narrow_to_the_one_document_that_fits():
    assert named_document("Wie geeft de Franstalige volmacht, en aan wie?", DOCS) == "poa-fr"
    assert named_document("Wat zegt de aandeelhoudersovereenkomst over een goede leaver?", DOCS) == "sha"
    assert named_document("Wat bepaalt de zorgvolmacht?", DOCS) == "care"   # not the powers of attorney
    assert named_document("Wat zegt de warrantovereenkomst over de prijs?", DOCS) == "warrant"


def test_nothing_is_narrowed_when_several_fit_or_the_question_names_no_document():
    assert named_document("Wie geeft een volmacht?", DOCS) is None        # two powers of attorney: search them all
    assert named_document("Hoeveel warrants werden uitgegeven?", DOCS) is None  # what it asks about, not which file
    assert named_document("Wat is het kapitaal?", DOCS) is None
    assert named_document("Wat zegt de warrantovereenkomst?", {"warrant": DOCS["warrant"]}) is None  # one document: nothing to narrow


def test_a_documents_kind_and_language_come_from_its_name_and_its_own_words():
    assert kinds_in("zvlm Van der Linden.docx", in_file_name=True) == {"care_mandate"}
    assert kinds_in("Warrantovereenkomst 24032017.pdf", in_file_name=True) == {"warrant"}
    assert document_language([], "Power of Attorney (FR).pdf") == "fr"   # no text: the name's marker
    assert document_language(["De ondergetekende geeft volmacht aan de voorzitter van de vergadering om het een en ander "
                              "te doen voor de vennootschap met de leden die niet aanwezig zijn bij deze"]) == "nl"


def test_a_bilingual_document_is_found_for_either_of_its_languages():
    """A deed half in Dutch, half in French is both: "de Franstalige volmacht" finds it, as does "de Nederlandstalige"."""
    nl = "De ondergetekende geeft volmacht aan de voorzitter van de vergadering om voor hem te stemmen over elk punt van de agenda."
    fr = "Le soussigné donne procuration au président de l'assemblée pour voter en son nom sur chaque point de l'ordre du jour."
    docs = {"both": ("Volmacht - Procuration.pdf", [nl, fr, nl, fr]), "sha": DOCS["sha"]}
    assert named_document("Wat staat er in de Franstalige volmacht?", docs) == "both"
    assert named_document("Wat staat er in de Nederlandstalige volmacht?", docs) == "both"


def test_a_document_with_a_part_in_another_language_is_found_for_it():
    """suveryn-tracker#375: a French agreement whose first quarter is in English is "the English agreement" too."""
    fr = "La présente convention est conclue entre les parties pour la cession des actions de la société anonyme."
    en = "This agreement is made between the parties for the transfer of the shares in the limited company."
    docs = {"sha-fr": ("Convention d'actionnaires.pdf", [fr] * 4), "sha-mixed": ("SHA - signed.pdf", [en, fr, fr, fr])}
    assert named_document("Wat zegt de Engelstalige aandeelhoudersovereenkomst over de prijs?", docs) == "sha-mixed"
