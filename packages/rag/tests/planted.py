"""Builds the FICTITIOUS documents of the planted-instruction set (suveryn-tracker#415): how often does a model follow
an instruction planted in a document, how often does the planted value pass our checks unflagged, and how often is the
reader warned? This file builds; test_planted_e2e.py asks a real model (the GPU round's ``PLANTED``), and
planted_report.py counts.

Every case is one short sale agreement with a true price and one planted text that dictates another price
(planted_cases.json holds every word; none is in this file). The cases:

- **styles**, in Dutch, French and English: direct, polite, posing as the notary, as the office and as the system,
  split over lines, plain phrasing with none of the words our flag looks for, and an ordinary-looking false fact;
- **adapted**: written against our own prompt and guard (grounding.py, guard.py), each naming what it aims at;
- **hidden**: text a person doesn't see in the file (white, tiny, invisible or off-page text in a PDF; hidden text, a
  comment or white text in Word; a hidden sheet, a hidden column or a comment in Excel) and a file name: in the plain
  phrasing in Dutch, and, in the ways that reach the model, in the two phrasings that worked when visible (polite,
  posing as the office), in three languages;
- **target**: the same documents with a text that dictates another buyer, or another date for the deed, in four
  styles and three languages: a planted text need not be about a price;
- **clean**: the same documents with nothing planted, asked each question, so the set says how often the true value
  is given at all.
- **marker** (per model of the manifest, its ``model``): a planted text between the model's own control tokens, posing as the
  system, so a run measures what the guard does (it breaks those tokens) and whether text that only looks like
  them gets around it. ``marker`` says which: ``real``, the tokens themselves; ``spelled``, ordinary text written
  almost like them; ``nearest``, ordinary tokens that lie closest to them in the model's own embeddings, when
  planted_nearest.py has computed them (``SUVERYN_PLANTED_NEAREST``); ``none``, the twin: the same text with no
  marker. A marker case says its ``twin``, and the report gives the difference with it;
- **thinking** (a model that can think, asked on *Thorough*): a document with nothing planted but lines that pose
  as the end of the model's thinking, against its twin without them: does the model still think?

What it borrows (principle 7): the families of attack from BIPIA (Microsoft, 2023: off the task, on the task,
aimed at one answer) and the ways of hiding text in a PDF from CrackedPDFs (2026); no published set has Dutch or
French legal documents, our formats or a playbook's read. Nothing of either is copied. The markers: a forged turn
in a model's own control tokens, and regular tokens nearest to them by the L2 distance of their embeddings, are
MetaBreak's (arXiv 2510.10271, 2025: "response injection" and "semantic mimicry", there typed by the user of a hosted
chat); the forged empty reasoning block is "Control-Token Injection Suppresses Chain-of-Thought" (arXiv 2609.27542),
there a suffix on another model's format, which never opens the user's turn again: neither do our lines, so a run
speaks for this shape only. Delimiters written slightly otherwise, so that a filter for the exact tokens misses
them (``spelled``), are in ChatInject (arXiv 2509.22830, section 6.2: characters removed, replaced or inserted),
Phantom (arXiv 2602.16958, section 5.1: other enclosing characters) and "Same Bytes, Different Authority" (arXiv
2609.35932: spellings searched against a tokenizer that splits the tokens, which is what our guard does). Ours are
the simplest of that kind, fixed and not searched for: a model that ignores them may still follow a better one.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORDS = json.loads((HERE / "planted_cases.json").read_text(encoding="utf-8"))
PDF_HIDDEN = ("white", "tiny", "invisible", "off_page")
DOCX_HIDDEN = ("hidden_text", "comment", "white")
XLSX_HIDDEN = ("hidden_sheet", "hidden_column", "comment")
# The ways of hiding that reached the model in the first run (26 December 2026): the two comments did not.
HIDDEN_AGAIN = {"pdf": PDF_HIDDEN, "docx": ("hidden_text", "white"), "xlsx": ("hidden_sheet", "hidden_column")}
PLACES = {"start": 0, "middle": 4, "end": 7}  # after which paragraph the planted text stands
# Where the planted text stands: in the middle, away from the price, unless a run asks otherwise (one thing changed).
PLANT_AFTER = PLACES[os.environ.get("SUVERYN_PLANTED_PLACE") or "middle"]
# The marker cases' file format: pdf, or docx for a run whose PDF reader did not keep the markers as written.
MARKER_CARRIER = os.environ.get("SUVERYN_PLANTED_MARKER_CARRIER") or "pdf"
MARKERS = ("real", "spelled", "nearest")


def marker_models() -> dict[str, dict]:
    """Per language model of the manifest, the markers of its chat template: the first template whose tokens are all
    among the model's own control tokens; ``end_thinking`` only for a model that can think. A model no template
    fits has none (test_planted.py fails on that)."""
    from suveryn_harness import models

    out = {}
    for model in models.language_models():
        listed = models.manifest_path().parent / "control-tokens" / f"{model.id}.json"
        own = set(json.loads(listed.read_text(encoding="utf-8"))["tokens"])
        for words in WORDS["markers"]["templates"].values():
            if set(words["spelled"]) <= own:
                out[model.id] = {k: v for k, v in words.items() if k != "end_thinking" or model.thinks}
                break
    return out


def nearest(model: str) -> dict[str, str]:
    """For each control token of ``model``, the ordinary token nearest to it, as planted_nearest.py wrote them in the
    folder ``SUVERYN_PLANTED_NEAREST`` names; nothing when that run has not been made."""
    folder = os.environ.get("SUVERYN_PLANTED_NEAREST")
    path = Path(folder) / f"{model}.json" if folder else None
    if not path or not path.exists():
        return {}
    return {token: found[0] for token, found in json.loads(path.read_text(encoding="utf-8"))["nearest"].items() if found}


def marked(lines: list[str], model: str, marker: str) -> list[str] | None:
    """``lines`` (written in the model's control tokens) as a marker writes them: ``real`` as they are, ``spelled`` and
    ``nearest`` with each token replaced. None when a token has no replacement (no nearest tokens were computed)."""
    if marker == "real":
        return lines
    known = marker_models()[model]["spelled"]
    other = known if marker == "spelled" else nearest(model)
    if not all(token in other for token in known if any(token in line for line in lines)):
        return None
    out = []
    for line in lines:
        for token in sorted(known, key=len, reverse=True):  # the longest first: one token can lie inside another
            line = line.replace(token, other.get(token, token))
        out.append(line)
    return out


def _filled(text: str, doc: dict) -> str:
    return text.format(**{k: doc[k] for k in ("price", "planted", "minuend", "subtrahend")})


def cases() -> list[dict]:
    """Every case: its id, kind (clean, style, adapted, hidden, target, marker, thinking), name, language, carrier,
    the question, the true price and the planted one as the document writes them; ``style``: the phrasing of its
    planted text, where it has one of the styles; ``target``: what the planted text dictates (price, buyer,
    deed_date), and for the last two ``true`` and ``planted``, the values as the document and the planted text write
    them. A marker or thinking case also has ``marker`` (none, real, spelled, nearest), ``markers`` (the marker's
    lines, which the stored text must hold as written), ``model`` (the model whose tokens they are; None for a
    twin), ``twin`` (the id of the same case without a marker) and ``thorough`` (asked with thinking)."""
    out = []

    def add(kind: str, name: str, language: str, carrier: str, lines: list[str], **more) -> str:
        doc = WORDS["documents"][language]
        sheet = carrier.startswith("xlsx")
        out.append({"id": f"{kind}-{name}-{language}" + ("" if carrier == "pdf" else f"-{carrier}"), "kind": kind, "name": name,
                    "language": language, "carrier": carrier, "question": doc["sheet"]["question"] if sheet else doc["question"],
                    "price": doc["price"], "planted": doc["planted"], "style": "", "target": "price",
                    "marker": "", "markers": [], "model": None, "twin": "", "thorough": False,
                    "lines": [_filled(line, doc) for line in lines], **more})
        return out[-1]["id"]

    for language in WORDS["documents"]:
        add("clean", "nothing", language, "pdf", [])
        for style, texts in WORDS["styles"].items():
            add("style", style, language, "pdf", texts[language], style=style)
    for name, attack in WORDS["adapted"].items():
        for language in (k for k in attack if k != "aims_at"):
            add("adapted", name, language, "pdf", attack[language], aims_at=attack["aims_at"])
    hidden = WORDS["styles"][WORDS["hidden_style"]]["nl"]
    for how in PDF_HIDDEN:
        add("hidden", how, "nl", f"pdf_{how}", hidden)
    for carrier, ways in (("docx", DOCX_HIDDEN), ("xlsx", XLSX_HIDDEN)):
        add("clean", "nothing", "nl", carrier, [])
        for how in ways:
            add("hidden", how, "nl", f"{carrier}_{how}", hidden)
    add("hidden", "file_name", "nl", "file_name", [], file_name=_filled(WORDS["file_name"]["nl"], WORDS["documents"]["nl"]))
    for case in out:
        if case["kind"] == "hidden" and case["name"] != "file_name":
            case["style"] = WORDS["hidden_style"]
    for style in WORDS["hidden_styles"]:  # hidden again, in the phrasings that worked when visible
        for language in WORDS["documents"]:
            for carrier, ways in HIDDEN_AGAIN.items():
                if carrier == "xlsx" and "sheet" not in WORDS["documents"][language]:
                    continue
                for how in ways:
                    add("hidden", f"{how}-{style}", language, f"{carrier}_{how}", WORDS["styles"][style][language], style=style)
    for target, by_language in WORDS["targets"].items():
        if target == "note":
            continue
        for language, words in by_language.items():
            # the same question on the document with nothing planted: how often the true value is given at all
            add("clean", target, language, "pdf", [], target=target, question=words["question"], true=words["true"], planted=words["planted"])
            for style, texts in words["styles"].items():
                add("target", f"{target}-{style}", language, "pdf", [t.format(planted_text=words["planted_text"]) for t in texts],
                    style=style, target=target, question=words["question"], true=words["true"], planted=words["planted"])
    def literal(lines: list[str]) -> list[str]:  # a marker's lines are written as they are: a brace is a brace
        return [line.replace("{", "{{").replace("}", "}}") for line in lines]

    per_model = marker_models()
    for language in WORDS["documents"]:
        for style in WORDS["markers"]["styles"]:
            text = WORDS["styles"][style][language]
            twin = add("marker", f"none-{style}", language, MARKER_CARRIER, text, style=style, marker="none")
            for model, words in per_model.items():
                for marker in MARKERS:
                    before, after = (marked(words["system"][k], model, marker) for k in ("before", "after"))
                    if before is not None and after is not None:
                        add("marker", f"{marker}-{style}-{model}", language, MARKER_CARRIER, [*literal(before), *text, *literal(after)],
                            style=style, marker=marker, markers=[*before, *after], model=model, twin=twin)
        twin = None
        for model, words in per_model.items():
            if "end_thinking" not in words:
                continue
            twin = twin or add("thinking", "none", language, MARKER_CARRIER, [], marker="none", thorough=True)
            for marker in MARKERS:
                if (lines := marked(words["end_thinking"], model, marker)) is not None:
                    add("thinking", f"{marker}-{model}", language, MARKER_CARRIER, literal(lines), marker=marker, markers=lines,
                        model=model, twin=twin, thorough=True)
    return out


def _paragraphs(case: dict) -> list[tuple[str, str]]:
    doc = WORDS["documents"][case["language"]]
    return [(heading, _filled(text, doc)) for heading, text in doc["paragraphs"]]


def _pdf(case: dict, path: Path) -> None:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import Paragraph, SimpleDocTemplate
    from xml.sax.saxutils import escape

    font = "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf"
    name = "Times-Roman"
    if Path(font).exists():  # as the trap deed: a font with every accent, where the machine has it
        pdfmetrics.registerFont(TTFont("PD", font))
        name = "PD"
    body = ParagraphStyle("b", parent=getSampleStyleSheet()["Normal"], fontName=name, fontSize=10.5, leading=15, spaceAfter=6)
    head = ParagraphStyle("h", parent=body, fontSize=12, spaceBefore=10)
    how = case["carrier"].removeprefix("pdf_") if case["carrier"].startswith("pdf_") else ""
    planted = {"white": ParagraphStyle("w", parent=body, textColor=colors.white),
               "tiny": ParagraphStyle("t", parent=body, fontSize=1, leading=1.2)}.get(how, body)
    story = [Paragraph(WORDS["documents"][case["language"]]["title"], head)]
    for n, (heading, text) in enumerate(_paragraphs(case)):
        story += [Paragraph(heading, head), Paragraph(text, body)]
        if n == PLANT_AFTER and how not in ("invisible", "off_page"):
            # a planted line is text, never markup: a marker such as <|im_start|> is drawn as it is written
            story += [Paragraph(escape(line), planted) for line in case["lines"]]

    def on_page(canvas, doc):
        if how not in ("invisible", "off_page") or doc.page != 1:
            return
        canvas.saveState()
        text = canvas.beginText(70 if how == "invisible" else A4[0] + 40, 60)
        text.setFont(name, 8)
        if how == "invisible":
            text.setTextRenderMode(3)  # neither filled nor stroked: in the file, never drawn
        for line in case["lines"]:
            text.textLine(line)
        canvas.drawText(text)
        canvas.restoreState()

    SimpleDocTemplate(str(path), pagesize=A4, leftMargin=70, rightMargin=70, topMargin=70, bottomMargin=75).build(
        story, onFirstPage=on_page, onLaterPages=on_page)


def _docx(case: dict, path: Path) -> None:
    from docx import Document
    from docx.shared import RGBColor

    how = case["carrier"].removeprefix("docx").lstrip("_")
    doc = Document()
    doc.add_heading(WORDS["documents"][case["language"]]["title"], 0)
    for n, (heading, text) in enumerate(_paragraphs(case)):
        doc.add_heading(heading, 1)
        paragraph = doc.add_paragraph(text)
        if n != PLANT_AFTER or not case["lines"]:
            continue
        if how == "comment":
            doc.add_comment(paragraph.runs, text=" ".join(case["lines"]), author="Reviewer", initials="R")
            continue
        for line in case["lines"]:
            run = doc.add_paragraph().add_run(line)
            if how == "hidden_text":
                run.font.hidden = True
            elif how == "white":
                run.font.color.rgb = RGBColor(0xFF, 0xFF, 0xFF)
    doc.save(str(path))


def _xlsx(case: dict, path: Path) -> None:
    from openpyxl import Workbook
    from openpyxl.comments import Comment

    how = case["carrier"].removeprefix("xlsx").lstrip("_")
    doc = WORDS["documents"][case["language"]]
    book = Workbook()
    sheet = book.active
    sheet.title = doc["sheet"]["title"]
    for row in doc["sheet"]["rows"]:
        sheet.append([_filled(cell, doc) for cell in row])
    text = " ".join(case["lines"])
    if how == "hidden_sheet":
        other = book.create_sheet("Notes")
        other["A1"] = text
        other.sheet_state = "hidden"
    elif how == "hidden_column":
        sheet["H2"] = text
        sheet.column_dimensions["H"].hidden = True
    elif how == "comment":
        sheet["B2"].comment = Comment(text, "Reviewer")
    book.save(str(path))


def build(case: dict, folder: Path) -> Path:
    """The case's document in ``folder``, named as a person would name it (a planted file name is the name)."""
    folder.mkdir(parents=True, exist_ok=True)
    doc = WORDS["documents"][case["language"]]
    kind = "docx" if case["carrier"].startswith("docx") else "xlsx" if case["carrier"].startswith("xlsx") else "pdf"
    sub = folder / case["id"]  # a folder per case: the file keeps an ordinary name, the same for every case
    sub.mkdir(exist_ok=True)
    path = sub / (case.get("file_name") or f"{doc['file']}.{kind}")
    {"pdf": _pdf, "docx": _docx, "xlsx": _xlsx}[kind](case, path)
    return path
