"""Sale agreements in many variants, fictional, for measuring how reliably a model reads a playbook's facts
(suveryn-tracker#343, ``test_read_variants_e2e.py``).

The same kind of agreement written many ways: in Dutch or French; dated at its end ("signed at … on …") or at its
start ("on … it was agreed"); the date in words or in figures; read whole, like the long deed intake's agreement of
suveryn-tracker#343 (twenty clauses), or long enough to be read in excerpts (over ``WHOLE_DOCUMENT_CHARS``), either
way with other dates that are not the signing: the parties' births, clauses discussed earlier, and a soil
certificate of the same year right before the end, as in the long deed intake's agreement; the deed's
deadline as a term counted from the signing or as a date. Each variant knows the values a read must give, so a read
is measured on what it finds across wordings, not on one document.

The words are in ``agreement_variants.json`` beside this file; every name, place, amount and clause is made up.
"""

from __future__ import annotations

import itertools
import json
import random
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

WORDS = json.loads((Path(__file__).with_name("agreement_variants.json")).read_text(encoding="utf-8"))
FONT = Path("/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf")
SELLERS = [("Marc", "Veldhoek"), ("Ingrid", "Lammens"), ("Pieter", "Wolfaert"), ("Anne", "Clauwaert"),
           ("Luc", "Ravelinghe"), ("Sophie", "Dumortain"), ("Henri", "Lacombel"), ("Claire", "Vervoort")]
BUYERS = [("Tom", "Akkerman"), ("Lien", "Dewaal"), ("Bram", "Steylaert"), ("Eva", "Moerkerke"),
          ("Julien", "Marbaise"), ("Chloé", "Delvigne"), ("Hugo", "Ferrandel"), ("Noor", "Baetsle")]
CLAUSES = {"whole": 20, "long": 190}  # under WHOLE_DOCUMENT_CHARS (48,000), read whole; over it, read in excerpts


@dataclass
class Variant:
    """One agreement: how it is written, and what a read must find in it."""

    name: str
    language: str
    date_at: str      # "end" or "start"
    date_form: str    # "words" or "figures"
    length: str       # "whole" or "long"
    deadline: str     # "term" or "date"
    expect: dict[str, object] = field(default_factory=dict)  # fact id -> names, an amount (int) or a date
    blocks: list[str] = field(default_factory=list)          # paragraphs; "## " starts a heading

    def text(self) -> str:
        return "\n".join(b.removeprefix("## ") for b in self.blocks)

    def build(self, folder: Path) -> Path:
        """The agreement as a born-digital PDF in ``folder``."""
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import getSampleStyleSheet
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

        styles = getSampleStyleSheet()
        body, head = styles["BodyText"], styles["Heading2"]
        if FONT.exists():
            pdfmetrics.registerFont(TTFont("Fictional", str(FONT)))
            body.fontName = head.fontName = "Fictional"
        title = WORDS[self.language]["title"]
        story: list = [Paragraph(title, head), Spacer(1, 8)]
        for b in self.blocks:
            story += [Paragraph(b[3:], head), Spacer(1, 4)] if b.startswith("## ") else [Paragraph(b, body), Spacer(1, 6)]
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{self.name}.pdf"
        SimpleDocTemplate(str(path), pagesize=A4, title=title).build(story)
        return path


def written(d: date, lang: str, form: str) -> str:
    return f"{d.day} {WORDS[lang]['months'][d.month - 1]} {d.year}" if form == "words" else f"{d.day:02d}/{d.month:02d}/{d.year}"


def _months_later(d: date, n: int) -> date:
    m = d.month - 1 + n
    return date(d.year + m // 12, m % 12 + 1, d.day)


def variant(lang: str, date_at: str, date_form: str, length: str, deadline: str, seed: int) -> Variant:
    w, rng = WORDS[lang], random.Random(seed)
    sellers, buyers = rng.sample(SELLERS, 2), rng.sample(BUYERS, 2)
    place, street = rng.choice(w["places"]), rng.choice(w["streets"])
    signed = date(2026, rng.randint(2, 10), rng.randint(1, 28))
    months = rng.choice([3, 4, 6])
    deed_by = _months_later(signed, months)
    price = rng.randrange(240, 690) * 1000 + rng.choice([0, 500])
    deposit = price // 10
    when = written(signed, lang, date_form)
    # the same year, just before: the hardest other date (the signing is in February at the earliest, so it can be)
    certified = signed - timedelta(days=rng.randint(10, min(40, signed.timetuple().tm_yday - 1)))

    def born() -> str:
        return written(date(rng.randint(1955, 1995), rng.randint(1, 12), rng.randint(1, 28)), lang, date_form)

    def amount(n: int) -> str:
        return w["amount"].format(whole=f"{n:,}".replace(",", "."))

    clauses = []
    for i in range(CLAUSES[length]):
        other = date(rng.choice([2024, 2025]), rng.randint(1, 12), rng.randint(1, 28))  # never the signing
        aside = w["aside"].format(date=written(other, lang, date_form), n=rng.randint(1, 40))
        clauses.append(f"<b>{w['article'].format(n=i + 1)}</b> {w['clauses'][i % len(w['clauses'])]} {aside}")
    half = len(clauses) // 2
    v = Variant(f"{lang}-{date_at}-{date_form}-{length}-{deadline}-{seed}", lang, date_at, date_form, length, deadline)
    v.expect = {"sellers": [f"{a} {b}" for a, b in sellers], "buyers": [f"{a} {b}" for a, b in buyers],
                "price": price, "deposit": deposit, "agreement_date": signed, "deed_deadline": deed_by}
    v.blocks = [
        w["opening_start"].format(when=when, place=place) if date_at == "start" else w["opening_end"],
        w["sellers"].format(a=" ".join(sellers[0]), b=" ".join(sellers[1]), born_a=born(), born_b=born(), place=place,
                            street=street, number=rng.randint(2, 90)),
        w["buyers"].format(a=" ".join(buyers[0]), b=" ".join(buyers[1]), born_a=born(), born_b=born(),
                           place=rng.choice(w["places"]), street=rng.choice(w["streets"]), number=rng.randint(2, 90)),
        "## " + w["property_heading"],
        w["property"].format(place=place, street=street, number=rng.randint(2, 90)),
        *clauses[:half],
        "## " + w["price_heading"],
        w["price"].format(amount=amount(price)),
        *clauses[half:],
        "## " + w["deed_heading"],
        w["deposit"].format(amount=amount(deposit)),
        w["deadline_term"].format(months=w["numbers"][str(months)]) if deadline == "term"
        else w["deadline_date"].format(date=written(deed_by, lang, date_form)),
        w["certificate"].format(ref=f"{signed.year}-{rng.randint(1000, 9999)}-{rng.randint(10, 99)}",
                                date=written(certified, lang, date_form)),
        rng.choice(w["closings_end"]).format(place=place, when=when) if date_at == "end" else w["closing_start"],
    ]
    return v


def variants() -> list[Variant]:
    """Every combination of language, where the date is, how it is written and the length, once: 16 agreements,
    the deadline a term or a date by the parity of the other four (a half-fraction design: each form of each of
    them meets each deadline form equally often), each with facts of its own."""
    combos = itertools.product(("nl", "fr"), ("end", "start"), ("words", "figures"), ("whole", "long"))
    return [variant(*c, "term" if i.bit_count() % 2 == 0 else "date", seed=343 + i) for i, c in enumerate(combos)]
