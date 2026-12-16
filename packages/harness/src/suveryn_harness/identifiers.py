"""Numbers that carry their own check: a Belgian national register number, an enterprise number, an IBAN; and the form
of a cadastral reference.

A typo, or a scan that read an 8 as a 3 or an O for a 0, makes such a number wrong in a way a rule proves: no model is
asked, and nothing is guessed or corrected. A playbook names the form a fact must have (``format`` in its manifest); a
value read in that form that can't be right goes under *Check* at the checkpoint (``needs: invalid_number``), never a
block. Plan of 10 November 2026, step 3.1; suveryn-tracker#100.

The check digits are python-stdnum's (principle 7: the standard library for standard numbers), not our own arithmetic:

- ``national_register``: ``stdnum.be.nn``, or ``stdnum.be.bis`` for a BIS number (month + 20 or + 40). Eleven digits,
  YYMMDD, a serial of three, two check digits (97 minus the first nine modulo 97, with a "2" in front for a birth from
  2000). A birth date in the future can't be right either.
- ``enterprise``: ``stdnum.be.vat``: ten digits (a number of nine, written before 2005 without its leading 0, is read with
  it), the last two 97 minus the first eight modulo 97.
- ``person_or_company``: either of the two (a party that is a person or a company).
- ``iban``: ``stdnum.iban`` with ``check_country=False``: ISO 13616's modulo 97 and each country's length. Not the bank
  list of ``stdnum.be.iban``: it ages with the version, and an IBAN of a bank it doesn't know isn't wrong.
- ``cadastral``: our own, as no library holds it (``CADASTRAL``): the section is one capital letter and the parcel number
  is digits with an optional bis number and exponent ("123", "123C", "123/02A", "0123/02A000"), as the deed writes them
  after the words of the languages' files (``cadastral_section``, ``cadastral_number``).

A digit OCR commonly reads as a letter (O for 0; l or I for 1) inside a run that is otherwise the number makes it wrong
too: today's scans do this, and with the letter the run has too few digits to be checked at all.
"""

from __future__ import annotations

import re

from stdnum import iban as _iban
from stdnum.be import bis, nn, vat

from .language import any_of, words

FORMATS = ("national_register", "enterprise", "person_or_company", "iban", "cadastral")

_IBAN = re.compile(r"\b([A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]){10,30})\b")
# A run that could be one number: digits, the letters OCR reads for 0 and 1, and the separators deeds write.
_RUN = re.compile(r"(?<![\w])(?:BE\s?)?[0-9OoIl](?:[0-9OoIl]|[ .\-/](?=[0-9OoIl])){7,16}(?![\w])")
_FOR_A_DIGIT = re.compile(r"[OoIl]")


def valid(form: str, value: str) -> bool | None:
    """Whether the number in ``value`` can be right in its form; None when ``value`` holds no number of that form at all
    (nothing to check: the value is shown as read, the passage check still applies)."""
    if form == "iban":
        m = _IBAN.search(value.upper())
        return _iban.is_valid(m.group(1), check_country=False) if m else None
    if form == "cadastral":
        return _cadastral(value)
    lengths = {"national_register": (11,), "enterprise": (9, 10), "person_or_company": (9, 10, 11)}.get(form)
    if lengths is None:
        raise ValueError(f"unknown number form {form!r}")
    for m in _RUN.finditer(value):
        run = m.group(0)
        digits = re.sub(r"\D", "", re.sub(r"^BE", "", run))
        if _FOR_A_DIGIT.search(run) and len(re.sub(r"[^0-9OoIl]", "", run)) in lengths:
            return False  # a letter where a digit belongs: a scan's misreading
        if len(digits) in lengths:
            return _person(digits) if len(digits) == 11 else vat.is_valid(digits)
    return None


def _person(digits: str) -> bool:
    return nn.is_valid(digits) or bis.is_valid(digits)


# The section and the parcel number after the words a deed writes before them, in each language's file.
_SECTION_WORDS = any_of(words("cadastral_section"))
_NUMBER_WORDS = any_of(words("cadastral_number"))
_SECTION = re.compile(rf"(?i)\b{_SECTION_WORDS}\s*:?\s*(\S+?)[,.;]?(?=\s|$)")
_NUMBER = re.compile(rf"(?i)\b{_NUMBER_WORDS}\s*:?\s*(\S+?)[,.;]?(?=\s|$)")
CADASTRAL = re.compile(r"\d{1,4}(?:/\d{1,2})?(?:[A-Z]\d{0,3})?")


def _cadastral(value: str) -> bool | None:
    """A cadastral reference's section and parcel number in their form; None when the value names neither."""
    section, number = _SECTION.search(value), _NUMBER.search(value)
    if not section and not number:
        return None
    if section and not re.fullmatch(r"[A-Z]", section.group(1)):
        return False  # "sectie 8": a B read as an 8, or a section split from its letter
    if number and not CADASTRAL.fullmatch(number.group(1)):
        return False
    return True
