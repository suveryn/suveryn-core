"""The names in a text: persons, organisations and places, found by a standard name recogniser (suveryn-tracker#402).

spaCy's trained pipelines find them (one per language, ``MODELS``), and spaCy's own ``EntityRuler`` adds what no
trained pipeline can know, as declared patterns (``PATTERNS``): a capitalised word beside a legal form is an
organisation ("Lindenhof BV", "la SRL Ourthebois"), and a surname that opens with a particle is a person's ("Van de
Plas"). The legal forms are the ISO 20275 list's abbreviations (``lang/legal-forms.json``, written by
``tools/legal_forms.py``); the titles that are no part of a name ("Mevr.", "Maître", "Mr") and the particles are each
language's lists (``titles``, ``name_openers``, ``name_particles``). Nothing here guesses a name from a capital letter.

A pipeline is a trained model, not a rule: it gives the same names for the same text every time, and it can miss a
name or take a word for one. What it is measured on: ``tests/name_cases.json``.

The pipelines are Python packages installed with the harness: nothing is fetched at run time. Each loads on first
use (seconds, and about 1 GB of memory: some 2.8 GB with all three) and is kept.
"""
import json
import re
import threading
from functools import lru_cache
from pathlib import Path

from .language import WORDS, fold
from suveryn_limits import limits

# The pipeline of each language of suveryn_playbooks.LANGUAGES: a language added to the platform gets its pipeline here,
# its ``titles`` list, and its countries' legal forms (tests/test_names.py fails without; docs/translations.md).
MODELS = {"nl": "nl_core_news_lg", "fr": "fr_core_news_lg", "en": "en_core_web_lg"}
LABELS = {"PERSON", "PER", "ORG", "LOC", "GPE", "FAC"}  # a person, an organisation, a place: the labels differ per pipeline
PLACES = {"LOC", "GPE", "FAC"}
LEGAL_FORMS: list[str] = json.loads((Path(__file__).parent / "lang" / "legal-forms.json").read_text(encoding="utf-8"))["forms"]
MIN_NAME = limits.answer.shortest_name_chars
WORD = re.compile(r"[^\W\d_][\w'’-]*")  # a word, as every check reads one
_TITLES = {fold(w.rstrip(".")) for t in WORDS.values() for w in t["titles"]}
_FORMS = {fold(f.rstrip(".")) for f in LEGAL_FORMS}
_ARTICLES = sorted({w for t in WORDS.values() for w in t["articles"]})
_OPENERS = sorted({w for t in WORDS.values() for w in t["name_openers"]})
_PARTICLES = sorted({w for t in WORDS.values() for w in t["name_particles"]})
_CAPITALISED = {"TEXT": {"REGEX": r"^[A-ZÀ-Ý][\w'’&-]+$"}}
_FORM = {"TEXT": {"IN": LEGAL_FORMS}}
PATTERNS = [
    # "Lindenhof BV"; not "La SRL …", where the form comes first and the article is no name
    {"label": "ORG", "pattern": [{"POS": "PROPN", "OP": "*"}, {**_CAPITALISED, "LOWER": {"NOT_IN": _ARTICLES}}, _FORM]},
    {"label": "ORG", "pattern": [_FORM, _CAPITALISED, {"POS": "PROPN", "OP": "*"}]},  # "la SRL Ourthebois", "VZW De Brug"
    # "Van de Plas", "van den Broeck": a surname that opens with a particle no ordinary sentence opens with
    {"label": "PERSON", "pattern": [{"POS": "PROPN", "OP": "*"}, {"LOWER": {"IN": _OPENERS}}, {"LOWER": {"IN": _PARTICLES}, "OP": "*"}, _CAPITALISED]},
]


_LOCK = threading.Lock()  # one reading at a time: a spaCy pipeline isn't documented as safe to share between threads


@lru_cache(maxsize=None)
def pipeline(language: str):
    """spaCy's pipeline for a language, with the patterns before its recogniser, so the recogniser keeps them."""
    import spacy  # here, not at import: a process that checks no names loads nothing

    nlp = spacy.load(MODELS[language])
    nlp.add_pipe("entity_ruler", before="ner").add_patterns(PATTERNS)
    return nlp


def names(text: str, language: str) -> list[str]:
    """The words of the names of persons, organisations and places in ``text``, each once, in order: "Jan Peeters" is "Jan" and
    "Peeters". Not a title or an article before the name, not a legal form, and no word shorter than ``MIN_NAME``."""
    return list(dict.fromkeys(word for word, _ in named(text, language)))


def named(text: str, language: str) -> list[tuple[str, bool]]:
    """Each name word with whether its entity is a place."""
    return named_each([text], language)[0]


def named_each(texts: list[str], language: str) -> list[list[tuple[str, bool]]]:
    """``named`` for several texts, read together as spaCy reads a batch (``Language.pipe``): one call for an
    answer's claims instead of one each."""
    with _LOCK:
        docs = list(pipeline(language).pipe(texts))
    return [_named_in(text, doc.ents) for text, doc in zip(texts, docs)]


def _named_in(text: str, entities) -> list[tuple[str, bool]]:
    out: list[tuple[str, bool]] = []
    words = list(WORD.finditer(text))
    for entity in entities:
        if entity.label_ not in LABELS:
            continue
        leading = True  # a title or an article is no part of a name where it opens it ("Mevr. Els Maes", "The Federal …"), and is one inside ("Jan De Ridder")
        # the words the entity touches, whole, as the checks read a word: spaCy may split "Lefebvre-Wauthier" and keep
        # only "Lefebvre", and "Whitcombe-Hayes" is one word in a passage
        for written in (w.group(0) for w in words if w.start() < entity.end_char and w.end() > entity.start_char):
            for word in written.replace("’", "'").split("'"):  # "l'Acheteur": the elided article is no part of it
                if leading and (fold(word) in _TITLES or word.lower() in _ARTICLES):
                    continue
                leading = False
                if len(word) >= MIN_NAME and word[0].isupper() and fold(word) not in _FORMS:
                    out.append((word, entity.label_ in PLACES))
    return out
