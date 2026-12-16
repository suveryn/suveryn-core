"""The words of each language the harness reads in documents: one file per language in ``lang/``, none in the code
(docs/translations.md). The languages are those sūveryn speaks (``suveryn_playbooks.LANGUAGES``), read together:
a deed in Dutch can quote a clause in French, and a question in English can be about either.

``<lang>.numbers.json`` is generated from the standard spelling rules (``tools/number_words.py``), never edited.
``<lang>.json`` is written by hand, lists of words and phrases a translator can read: no patterns. The code above
this module makes its patterns from them (``any_of``). ``lang/README.md`` says what each list is for.
"""
from __future__ import annotations

import functools
import json
import logging
import re
import unicodedata
from pathlib import Path

from lingua import IsoCode639_1, Language, LanguageDetectorBuilder
from suveryn_playbooks import LANGUAGES

DIR = Path(__file__).parent / "lang"
_log = logging.getLogger("suveryn.harness")


def load(directory: Path, suffix: str = ".json") -> dict[str, dict]:
    """Every language's file ``<lang><suffix>`` in ``directory``. The harness's own words are in ``lang/`` here; a
    package with words of its own keeps them in a ``lang/`` of its own and loads them with this (the rag, the
    gateway). A language without its file stops the load."""
    return {lang: json.loads((directory / f"{lang}{suffix}").read_text(encoding="utf-8")) for lang in LANGUAGES}


def _load(suffix: str) -> dict[str, dict]:
    return load(DIR, suffix)


def together(tables: dict[str, dict], name: str) -> dict:
    """One table of every language's entries under ``name``. A word that means two things stops the load: the
    languages are read together, so it would be read as either."""
    out: dict = {}
    for lang, table in tables.items():
        for word, value in table[name].items():
            if out.setdefault(word, value) != value:
                raise ValueError(f"{word!r} ({lang}, {name}) means {value} and {out[word]}")
    return out


NUMBER_WORDS = _load(".numbers.json")
WORDS = _load(".json")
_COMMON = {lang: set(t["common_words"]) for lang, t in WORDS.items()}
_SHORT_WORDS = {w for t in WORDS.values() for w in (*t["common_words"], *t["stop_words"])}


def words(name: str) -> list[str]:
    """Every language's words or phrases under ``name``, each once."""
    return list(dict.fromkeys(w for table in WORDS.values() for w in table[name]))


def table(name: str) -> dict:
    """Every language's entries under ``name`` as one table."""
    return together(WORDS, name)


def languages_of(name: str, word: str) -> list[str]:
    """The languages whose list or table ``name`` holds ``word``."""
    return [lang for lang, t in WORDS.items() if word in t[name]]


def any_of(phrases, space: str = r"\s+") -> str:
    """A pattern that matches any of the phrases, the longest first; a space in a phrase matches ``space``."""
    longest_first = sorted(dict.fromkeys(phrases), key=len, reverse=True)
    return "(?:" + "|".join(space.join(re.escape(part) for part in p.split(" ")) for p in longest_first) + ")"


# The language a text is written in, among sūveryn's (suveryn-tracker#371): a question, to tell the model which
# language to answer in, and an answer, to check it did. "The language of the question" alone was not enough: in the
# regression round of 14 December 2026 Qwen4 answered 11 of 26 English questions on English agreements in Dutch.
#
# Lingua decides (Apache-2.0, offline, made for short text, limited to our languages). Looked at and not chosen:
# fastText's language models (share-alike or non-commercial licences), langdetect (not the same result twice without
# a seed, weak on short text), langid.py and CLD3 (older, weaker on short text). Lingua alone takes a Dutch question
# with English terms for English ("Wie is de chairman of the board?": English, 0.77), and notaries write such
# questions; so its answer stands only where the text's own short words (``common_words``) don't point to another
# language as well. A text that is neither is in no language, and the model is asked as before: an answer in the
# wrong language is worse than none told.
SURE = 0.9    # Lingua's confidence a text with none of the short words must reach ("Totaal?" 0.99; "SHA?" 0.57)
MIXED = 3     # another language's short words, times this, outnumber the chosen one's: a mixed text


@functools.lru_cache(maxsize=8192)
def fold(text: str) -> str:
    """Lower case without accents, as the word lists are written (``common_words``; ``values`` folds words with it)."""
    return "".join(c for c in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(c))


@functools.cache
def _detector():
    return LanguageDetectorBuilder.from_iso_codes_639_1(*(IsoCode639_1.from_str(c) for c in LANGUAGES)).build()


def has_a_languages_words(text: str) -> bool:
    """Whether the text holds any short word of our languages: its ``common_words``, or the ``stop_words`` they share
    ("en", "de", "is"). A text with none ("SHA?", "Bedankt") says nothing about its language."""
    return bool(set(re.findall(r"[a-z]+", fold(text))) & _SHORT_WORDS)


def common_word_counts(text: str) -> dict[str, int]:
    """Per language, how many of the text's words are its ``common_words``."""
    words = re.findall(r"[a-z]+", fold(text))
    return {lang: sum(w in common for w in words) for lang, common in _COMMON.items()}


def written_in(text: str) -> str | None:
    """The language ``text`` is written in, as its ISO 639-1 code among ``LANGUAGES``, or None when that isn't clear:
    Lingua's choice, where the text's short words agree (above)."""
    if not text.strip():
        return None
    best = _detector().compute_language_confidence_values(text)[0]
    chosen = best.language.iso_code_639_1.name.lower()
    counts = common_word_counts(text)
    others = max(n for lang, n in counts.items() if lang != chosen)
    if counts[chosen] == 0:
        return chosen if others == 0 and best.value >= SURE else None
    return None if MIXED * others > counts[chosen] else chosen


def english_name(code: str) -> str:
    """A language's name in English, as Lingua names the ISO 639-1 code (``nl`` is "Dutch"): what the model is told."""
    return Language.from_iso_code_639_1(IsoCode639_1.from_str(code)).name.title()


_NAMES = [fold(w) for lang_table in WORDS.values() for ws in lang_table["language_names"].values() for w in ws]
_NAMES_IN = re.compile(r"\b(?:" + "|".join(re.escape(w).replace(r"\ ", r"\s+") for w in sorted(_NAMES, key=len, reverse=True)) + r")\b")


def names_a_language(text: str) -> bool:
    """Whether the text names one of our languages ("in het Engels", "translate into Dutch", "en français"): a
    question that asks for an answer or a document in a language is told none (suveryn-tracker#371)."""
    return bool(_NAMES_IN.search(fold(text)))


# A document's language (suveryn-tracker#371, the founder's choice of 15 December 2026: one reader for the whole
# product). As word processors and the web tag language (Word's ``w:lang`` per run, HTML's ``lang`` per element), a
# document has no single language but a profile: each of its passages read on its own (``written_in``), weighed by
# its length; "und" (BCP 47: undetermined) for a passage that isn't clear. The content decides; the file name only
# when the content says nothing, as a name says what its writer called the file, not what is in it ("Prospectus FR -
# For Distribution" is an English name). Language tags the file itself carries (``w:lang``, a PDF's ``/Lang``) are
# not read: they hold whatever a template or a computer was set to.
UNDETERMINED = "und"
MAIN = 0.7      # the share of a document's clear text one language must hold to be its language; less is mixed
CLEAR = 0.25    # the share of its text that must be clear for the content to say anything; else the file name
PART = 0.15     # the share of its clear text a second language must hold for the document to be written in it too: a
                # few pages in another language count, a stray phrase doesn't (measured on real documents, #375)


def profile(passages: list[str]) -> dict[str, float]:
    """The share of the text in each language (``written_in`` per passage, by length), ``und`` for what isn't clear;
    the shares add up to 1. Empty for no text."""
    sizes: dict[str, int] = {}
    for p in passages:
        if p.strip():
            lang = written_in(p) or UNDETERMINED
            sizes[lang] = sizes.get(lang, 0) + len(p)
    total = sum(sizes.values())
    return {lang: n / total for lang, n in sorted(sizes.items())} if total else {}


def main_language(shares: dict[str, float]) -> str | None:
    """The language holding at least ``MAIN`` of the clear text of a profile, or None: mixed, or nothing clear."""
    clear = 1 - shares.get(UNDETERMINED, 0)
    if not shares or clear <= 0:
        return None
    best = max((lang for lang in shares if lang != UNDETERMINED), key=shares.get)
    return best if shares[best] / clear >= MAIN else None


def says_little(shares: dict[str, float]) -> bool:
    """Whether a profile's clear text is too little to go by (under ``CLEAR`` of the text): an empty or bad scan."""
    return not shares or 1 - shares.get(UNDETERMINED, 0) < CLEAR


_MARKERS = {lang: {fold(m) for m in t["file_markers"]} for lang, t in WORDS.items()}


def file_name_language(filename: str) -> str | None:
    """The language a file's name speaks of: a marker of one language ("Akte (FR).pdf", "akte-ned.docx"), else the
    language its words are written in ("Statutenwijziging 2004 euro.pdf"); None when it says none or two."""
    words = [w for w in re.split(r"[^a-z]+", fold(filename.rsplit(".", 1)[0])) if w]
    marked = {lang for lang, markers in _MARKERS.items() if markers & set(words)}
    if marked:
        return marked.pop() if len(marked) == 1 else None
    return written_in(" ".join(words))


def document_language(passages: list[str], filename: str = "") -> str | None:
    """A document's language: its content's (``profile``, ``main_language``); None when that is mixed; the file
    name's (``file_name_language``) only when the content says little. When both say a language and differ, the
    content's stands and the log says so (codes only)."""
    shares = profile(passages)
    named = file_name_language(filename) if filename else None
    if says_little(shares):
        return named
    found = main_language(shares)
    if found and named and named != found:
        _log.info("document language: the content's %s, the file name's %s; the content's stands", found, named)
    return found


def document_languages(passages: list[str], filename: str = "") -> set[str]:
    """The languages a document is substantially written in: each holding more than ``PART`` of its clear text (both
    halves of a bilingual deed, an English part before a French one), or the file name's when the content says
    little. For "de Franstalige volmacht": a document that is partly French is one."""
    shares = profile(passages)
    if says_little(shares):
        named = file_name_language(filename) if filename else None
        return {named} if named else set()
    clear = 1 - shares.get(UNDETERMINED, 0)
    return {lang for lang, share in shares.items() if lang != UNDETERMINED and share / clear > PART}
