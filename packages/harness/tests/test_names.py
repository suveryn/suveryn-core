"""The names the citation check reads (suveryn-tracker#402): spaCy's pipelines with declared patterns, held to four
sets of fictional cases (``name_cases.json``) through the check itself."""
import json
from pathlib import Path

import pytest
from suveryn_harness import names as names_module
from suveryn_harness.language import WORDS
from suveryn_harness.names import LEGAL_FORMS, MODELS, names
from suveryn_harness.schemas import Citation
from suveryn_harness.support import citation_issues
from suveryn_playbooks import LANGUAGES

SETS = json.loads((Path(__file__).parent / "name_cases.json").read_text(encoding="utf-8"))["sets"]
# The planted mistakes the check may miss, by set. held_out: a document also writes a company's name after an article
# ("la Novalys"), so the defined-terms filter takes it for a term. second: a name and a misspelled town the pipeline
# doesn't take for names; a misspelling by an accent alone, which the check ignores on purpose (it folds accents, as
# a passage and an answer may write them differently); and three words the pipeline reads as a place, which is
# checked only where another passage holds it as written (a place in none may be translated: "Ghent" for "Gent"). One
# of them is a person's surname ("Op de Beek") that the pipeline takes for a place: not a decision, a miss.
MAY_MISS = {"held_out": 1, "first": 0, "second": 6, "translated": 0}
# The correct answers the check may flag, by set. translated: "Malines" (Mechelen), which one reading takes for a person.
MAY_FLAG = {"held_out": 0, "first": 0, "second": 0, "translated": 1}


def test_every_language_has_its_pipeline_its_titles_and_the_legal_forms():
    """A language added to the platform gets its name pipeline, its titles and its countries' legal forms
    (docs/translations.md, *Adding a language*): without them its answers' names would go unchecked."""
    assert set(MODELS) == set(LANGUAGES)
    for language in LANGUAGES:
        assert WORDS[language]["titles"], language
        assert "name_openers" in WORDS[language], language
    assert {"BV", "NV", "SRL", "SA", "Ltd", "GmbH", "SARL", "VZW", "ASBL"} <= set(LEGAL_FORMS) and len(LEGAL_FORMS) > 500


def test_a_name_is_a_person_an_organisation_or_a_place_and_no_title_or_legal_form():
    assert names("De verkoper is mevrouw Els Maes, wonende te Brugge.", "nl") == ["Els", "Maes", "Brugge"]
    assert names("Lindenhof BV beschikt over een startvermogen.", "nl") == ["Lindenhof"]   # the pattern: a legal form
    assert names("La SRL Ourthebois est constituée par Maître Leroy.", "fr") == ["Ourthebois", "Leroy"]
    assert names("Mr John Smith signed for Northquay Ltd.", "en") == ["John", "Smith", "Northquay"]
    assert names("Van de Pllas is eigenaar sinds 1998.", "nl") == ["Van", "Pllas"]          # a surname opening with a particle
    assert names("Volgens het plan is het perceel 500 m² groot.", "nl") == []
    assert names("De verkoper is Jan De Ridder.", "nl") == ["Jan", "Ridder"]                # a title inside a name is part of it


@pytest.mark.parametrize("name", sorted(SETS))
def test_the_check_flags_no_correct_answer_and_catches_the_planted_names(name):
    passages, false_alarms, missed = SETS[name]["passages"], [], []
    for case in SETS[name]["cases"]:
        cited = [Citation(text=p) for p in passages[case["passages"]]]
        flagged = {i.item for i in citation_issues(case["answer"], cited, [])}
        flagged |= {part for word in flagged for part in word.replace("'", "-").split("-")}  # "Knokke-Heist" is "Knokke" and "Heist"
        if not case["flag"] and flagged:
            false_alarms.append((case["answer"], sorted(flagged)))
        elif not set(case["flag"]) <= flagged:
            missed.append((case["answer"], case["flag"], sorted(flagged)))
    assert len(false_alarms) <= MAY_FLAG[name], false_alarms
    assert len(missed) <= MAY_MISS[name], missed


def test_a_pipeline_is_loaded_once():
    assert names_module.pipeline("nl") is names_module.pipeline("nl")
