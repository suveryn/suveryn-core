"""The form a playbook fact must have (``format`` in its manifest): a standard number, or a Belgian cadastral reference.

A typo, or a scan that read an 8 as a 3 or an O for a 0, makes a number wrong in a way a rule proves: no model is asked,
and nothing is guessed or corrected. A value read in its form that can't be right goes under *Check* at the checkpoint
(``needs: invalid_number``), never a block. Plan of 10 November 2026, step 3.1; suveryn-tracker#100.

Every number is python-stdnum's (principle 7: the standard library for standard numbers), named by its module: ``be.ssn``
(national register and BIS number), ``be.vat`` (enterprise number), ``iban``, ``eu.vat``, ``fr.siren``, ``isbn`` and
the rest of the library (``suveryn_playbooks.manifest.standard_number``). A fact may name several, any of which the
value may be (``be.ssn be.vat``: a party that is a person or a company). What the library judges is the library's: a
number is right when it validates, wrong when its check digits don't (``InvalidChecksum``); anything else it raises (a
form, a length, a part it doesn't know, such as a bank) says the text is not that number. Around the library, only
finding the number in a deed's value is ours:

- the numbers in a value: runs of letters and digits with the separators numbers are written with, cut at commas, read
  whole ("NL91 ABNA 0417 1643 00") and cut again at words without a digit ("BSN 111222333 en 123456782" holds two),
  each tried with the word before it too ("BE 0428…");
- a number the library had to pad with zeros to read ("1960" as a BSN) is not one: it isn't written in that form;
- a digit a scan reads as a letter (O for 0; l or I for 1): when putting the digit back gives the number's form, the
  value can't be right as read;
- of several numbers in a value, a wrong one is never outweighed by a right one.

``cadastral`` is our own rule, as no library holds it (``_cadastral``): the section is one letter and each parcel number
follows the parcel key's (CaPaKey) parts, as the deed writes them after the words of the languages' files
(``cadastral_section``, ``cadastral_number``).
"""

from __future__ import annotations

import re

from stdnum.exceptions import InvalidChecksum, ValidationError
from suveryn_playbooks.manifest import standard_number

from .language import any_of, words

# Runs that may be a number: letters, digits and the separators numbers are written with (one to three in a row:
# "85.05.14 - 243.90"); commas, semicolons and brackets end them.
_RUN = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9]|[ .\-/]{1,3}(?=[A-Za-z0-9]))*")
_FOR_A_DIGIT = str.maketrans({"O": "0", "o": "0", "I": "1", "l": "1"})


# The names deed intake and the packs used before 1.10, kept for runs that recorded them and for packs written before
# then (suveryn-tracker#100); they go when no run or pack from before 1.10 is in use.
EARLIER_NAMES = {"national_register": "be.ssn", "enterprise": "be.vat", "person_or_company": "be.ssn be.vat", "iban": "iban"}


def valid(form: str, value: str) -> bool | None:
    """Whether the value can be right in its form (one name, or several separated by spaces, any of which it may be);
    None when it holds no number of that form at all (nothing to check: the value is shown as read, the passage check
    still applies). An unknown name is an error: a manifest's names are checked when it loads."""
    if form == "cadastral":
        return _cadastral(value)
    names = " ".join(EARLIER_NAMES.get(name, name) for name in form.split()).split()
    modules = [standard_number(name) for name in names]
    if not modules or None in modules:
        raise ValueError(f"unknown number form {form!r}")
    verdicts = []
    for run in _RUN.finditer(value):
        whole = _trim(run.group(0))
        if _judge(modules, [(whole, True)]):
            verdicts.append(True)  # the run as written: a number with letters inside it ("NL91 ABNA 0417 1643 00")
        else:
            verdicts += [_judge(modules, readings) for readings in _numbers(whole)]
    return False if False in verdicts else True if True in verdicts else None


_COUNTRY = re.compile(r"[A-Z]{2}")  # a country's code before a number ("BE 0428.759.497"): part of how it is written


def _trim(run: str) -> str:
    """A run without the words around it that have no digit ("rekening", "BTW"), but a country's code before it."""
    tokens = run.strip(" .-/").split(" ")
    while len(tokens) > 1 and not re.search(r"\d", tokens[0]) and not _COUNTRY.fullmatch(tokens[0]):
        tokens.pop(0)
    while len(tokens) > 1 and not re.search(r"\d", tokens[-1]):
        tokens.pop()
    return " ".join(tokens)


def _numbers(run: str) -> list[list[tuple[str, bool]]]:
    """The numbers a run may hold, cut at its words without a digit, each with the ways it may be read: as written, and
    with the word before it, whose failure counts only when that word is a country's code: another word before a number
    with check digits over its letters (an IBAN) makes any number fail."""
    out = []
    segment, before = [], ""
    for token in [*run.split(" "), ""]:
        if token and (re.search(r"\d", token) or not re.search(r"[A-Za-z]", token)):
            segment.append(token)
            continue
        if any(re.search(r"\d", t) for t in segment):
            number = " ".join(segment).strip(" .-/")
            out.append([(number, True)] + ([(f"{before} {number}", bool(_COUNTRY.fullmatch(before)))] if before else []))
        segment, before = [], token
    return out


def _judge(modules, readings: list[tuple[str, bool]]) -> bool | None:
    """True when a reading is right; False when one that counts is wrong (or is right but for a scan's letter)."""
    wrong = False
    for module in modules:
        for text, counts in readings:
            verdict = _verdict(module, text)
            if verdict is None and text.translate(_FOR_A_DIGIT) != text:
                verdict = False if _verdict(module, text.translate(_FOR_A_DIGIT)) is not None else None  # a scan's letter
            if verdict:
                return True
            wrong = wrong or (verdict is False and counts)
    return False if wrong else None


def _verdict(module, text: str) -> bool | None:
    """The library's verdict on one reading: True valid, False wrong check digits, None not this number."""
    try:
        if len(module.compact(text)) > len(re.sub(r"[^A-Za-z0-9]", "", text)):
            return None  # padded to be read: not written in this form
        module.validate(text)
        return True
    except InvalidChecksum:
        return False
    except (ValidationError, ValueError, TypeError):
        return None


# The section and the parcel numbers after the words a deed writes before them, in each language's file. The parcel
# number follows the parcel key's (CaPaKey) parts: a radical of up to four digits, a bis number after "/", an exponent
# letter and an exponent number ("123", "123C", "123/02A", "0123/02A000"). Several parcels are joined by commas and the
# languages' "and" (``joins``): "nummers 123C en 124D".
_SECTION = re.compile(rf"(?i)\b{any_of(words('cadastral_section'))}\s*:?\s+(\S+)")
_NUMBER = re.compile(rf"(?i)\b{any_of(words('cadastral_number'))}\s*:?\s+([^;]+)")
CADASTRAL = re.compile(r"(?i)\d{1,4}(?:/\d{1,2})?(?:[A-Z]\d{0,3})?")
_AND = {w.casefold() for w in words("joins")}


def _cadastral(value: str) -> bool | None:
    """A cadastral reference's section and parcel numbers in their form; None when the value names neither."""
    section, number = _SECTION.search(value), _NUMBER.search(value)
    if not section and not number:
        return None
    if section and not re.fullmatch(r"(?i)[A-Z]", section.group(1).strip(",.;:()")):
        return False  # "sectie 8": a B read as an 8
    if number:
        parcels, last = 0, None
        for token in (t.strip(",.:()") for t in re.split(r"[\s,]+", number.group(1))):
            if not token or token.casefold() in _AND:
                continue
            if CADASTRAL.fullmatch(token):
                parcels, last = parcels + 1, token
            elif re.fullmatch(r"(?i)[A-Z]\d{0,3}", token) and last is not None and last.isdigit():
                last = token  # "123 C": the exponent after a space
            elif any(ch.isdigit() for ch in token):
                return False  # "123C/O2", "l23C": garbled
            else:
                break  # the words after the reference
        if not parcels:
            return False
    return True
