"""Numbers that carry their own check: a Belgian national register number, an enterprise number, an IBAN; and the form
of a cadastral reference.

A typo, or a scan that read an 8 as a 3 or an O for a 0, makes such a number wrong in a way a rule proves: no model is
asked, and nothing is guessed or corrected. A playbook names the form a fact must have (``format`` in its manifest); a
value read in that form that can't be right goes under *Check* at the checkpoint (``needs: invalid_number``), never a
block. Plan of 10 November 2026, step 3.1; suveryn-tracker#100.

The checks are python-stdnum's (principle 7: the standard library for standard numbers), not our own arithmetic. A
playbook may name any of its standard numbers by its module name (``format: eu.vat``, ``fr.siren``, ``isbn``;
``_standard``); ours are shorthands for what the be-notary pack reads:

- ``national_register``: ``stdnum.be.nn``, or ``stdnum.be.bis`` for a BIS number (month + 20 or + 40). Eleven digits,
  YYMMDD, a serial of three, two check digits (97 minus the first nine modulo 97, with a "2" in front for a birth from
  2000). A birth date in the future can't be right either.
- ``enterprise``: ``stdnum.be.vat``: ten digits (a number of nine, written before 2005 without its leading 0, is read with
  it), the last two 97 minus the first eight modulo 97.
- ``person_or_company``: either of the two (a party that is a person or a company).
- ``iban``: ``stdnum.iban`` with ``check_country=False``: ISO 13616's modulo 97 and each country's length. Not
  ``stdnum.be.iban``, whose bank list ages with the version (an IBAN of a bank it doesn't know isn't wrong); that also
  leaves out the Belgian account number's own modulo 97, which the IBAN's already covers for a single wrong character.
- ``cadastral``: our own rule, as no library holds it (``_cadastral``): the section is one letter and each parcel number
  follows the parcel key's (CaPaKey) parts, as the deed writes them after the words of the languages' files
  (``cadastral_section``, ``cadastral_number``).

A digit OCR commonly reads as a letter (O for 0; l or I for 1) inside a run that is otherwise the number makes it wrong
too: today's scans do this, and with the letter the run has too few digits to be checked at all.
"""

from __future__ import annotations

import re

from stdnum import iban as _iban
from stdnum.be import bis, nn, vat
from stdnum.exceptions import InvalidChecksum, ValidationError

from suveryn_playbooks.manifest import standard_number

from .language import any_of, words

FORMATS = ("national_register", "enterprise", "person_or_company", "iban", "cadastral")

_IBAN = re.compile(r"\b([A-Z]{2}\d{2}(?:[ ]?[A-Z0-9]){10,30})\b")
# A run that could be one number: digits, the letters OCR reads for 0 and 1, and the separators deeds write between
# them, one or a few ("85.05.14 - 243.90"). A slash is no separator: "10/101" is a house and its box.
_RUN = re.compile(r"(?<![\w/])(?:BE\s?)?[0-9OoIl](?:[0-9OoIl]|[ .\-]{1,3}(?=[0-9OoIl])){7,20}(?![\w/])")
_FOR_A_DIGIT = re.compile(r"[OoIl]")
# An enterprise number of nine digits, from before 2005, is read only as written then: "BE 428.759.497", "428.759.497".
_NINE = re.compile(r"^(?:BE\s?)?\d{3}[ .]\d{3}[ .]\d{3}$|^BE\s?\d{9}$")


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
        module = standard_number(form)
        if module is None:
            raise ValueError(f"unknown number form {form!r}")
        return _standard(module, value)
    found, wrong_person = [], False
    for m in _RUN.finditer(value):
        run = m.group(0).strip(" .-")
        digits = re.sub(r"\D", "", re.sub(r"^BE", "", run))
        if _FOR_A_DIGIT.search(run) and len(re.sub(r"[^0-9OoIl]", "", run)) in lengths:
            found.append(False)  # a letter where a digit belongs: a scan's misreading
        elif len(digits) in lengths and (len(digits) != 9 or _NINE.match(run)):
            found.append(_person(digits) if len(digits) == 11 else vat.is_valid(digits))
            wrong_person = wrong_person or (len(digits) == 11 and not found[-1])
    # Of several numbers, one that is right is enough: the others may be a phone number or a postcode, nine or ten digits.
    # A wrong one of eleven digits, a register number's length, is never outweighed.
    return False if wrong_person or (found and True not in found) else True if found else None


# A candidate for any standard number: a run of letters and digits with the separators numbers are written with, holding
# at least one digit ("NL004495445B01", "552 008 443", "978-90-1234-567-8").
_CANDIDATE = re.compile(r"(?<![\w])[A-Za-z0-9](?:[A-Za-z0-9]|[ .\-/](?=[A-Za-z0-9])){3,40}")


def _standard(module, value: str) -> bool | None:
    """Any of python-stdnum's standard numbers named by a playbook (``format: eu.vat``), judged by the library's own
    errors: a run of the value (or a span of its words) that is valid makes it right; one of the number's form and length
    whose check digits are wrong (``InvalidChecksum``) makes it wrong, and is never outweighed by a
    right one; runs of another form or length (an address, a date), or with a part it doesn't know (``InvalidComponent``:
    for ``eu.vat``, any text without a known country code), are no number of that form: nothing to check."""
    spans = [value]
    for m in _CANDIDATE.finditer(value):
        if re.search(r"\d", m.group(0)):
            parts = m.group(0).split(" ")
            spans += [" ".join(parts[a:z]) for a in range(len(parts)) for z in range(len(parts), a, -1)]
    right = wrong = False
    for span in dict.fromkeys(spans):
        try:
            module.validate(span)
            right = True
        except InvalidChecksum:
            wrong = True
        except ValidationError:
            pass  # another form or length: not this number
    return False if wrong else True if right else None


def _person(digits: str) -> bool:
    return nn.is_valid(digits) or bis.is_valid(digits)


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
