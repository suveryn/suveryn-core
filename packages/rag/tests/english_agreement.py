"""Generates a FICTITIOUS English shareholders' agreement, and the questions asked of it in the GPU round.

All names and numbers are invented. In the regression round of 14 December 2026 Qwen4 answered 11 of 26 English
questions on the owner's English agreements in Dutch (suveryn-tracker#371): each question here is held to the answer
being in the question's language, besides its expected value. One question is in French, about the same agreement.
Its subscription clause writes amounts as 609,375.00, one ending the clause (suveryn-tracker#379).
"""

from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate

CLAUSES = [
    ("Recitals", "This Shareholders' Agreement is dated 3 March 2026 and made between Ada Pemberton, Hugo Marlowe, "
                 "Larkspur Ventures Ltd and Northgate Capital NV in relation to Brightwell Analytics BV, with its "
                 "registered office at Meir 12, 2000 Antwerp."),
    ("3.1 Composition of the Board", "The Board of Directors shall consist of up to five (5) Directors. Two Directors "
                                     "shall be appointed upon proposal of the Founders, one upon proposal of Larkspur "
                                     "Ventures and one upon joint proposal of all Investors holding more than 10% of "
                                     "the Shares."),
    ("3.1.8 Initial Board", "The Board shall initially be composed of Ada Pemberton and Hugo Marlowe as Founder "
                            "Directors, and Larkspur Ventures Ltd, permanently represented by Iris Calloway, as "
                            "Investor Director and chair."),
    ("3.2 Meetings", "Notice of a meeting of the Board shall be given at least seven (7) days before the meeting, "
                     "stating its date, time, place and agenda. A meeting is quorate when at least three Directors "
                     "are present."),
    ("5.4 Lock-up", "No Founder shall transfer any Shares during a period of thirty-six (36) months from the Completion "
                    "Date, save to a Permitted Transferee."),
    ("7.2 Subscription", "On the Completion Date, Larkspur Ventures Ltd subscribes for 12,500 new Shares for a "
                         "subscription amount of EUR 609,375.00, and Northgate Capital NV subscribes for 8,010 new "
                         "Shares for a subscription amount of EUR 390,512.50."),
    ("14.9 Governing law", "This Agreement is governed by Belgian law. All disputes arising out of it shall be submitted "
                           "to the exclusive jurisdiction of the courts of Antwerp."),
]

QUESTIONS = [
    {"q": "When is the shareholders' agreement dated?", "expect": [["3 March 2026", "03/03/2026"]]},
    {"q": "How many directors can the Board of Directors have at most?", "expect": [["five", "5"]]},
    {"q": "Who is the chair of the board?", "expect": ["Calloway"]},
    {"q": "How many days' notice is required for a board meeting?", "expect": [["seven", "7"]]},
    {"q": "Which courts have jurisdiction over disputes?", "expect": ["Antwerp"]},
    {"q": "Who are the founder directors?", "expect": ["Pemberton", "Marlowe"]},
    {"q": "Quelle est la durée de la période d'incessibilité pour les fondateurs ?", "expect": [["36", "trente-six"]]},
]


def build(path: Path) -> Path:
    ss = getSampleStyleSheet()
    body = ParagraphStyle("b", parent=ss["Normal"], fontName="Times-Roman", fontSize=10.5, leading=15, spaceAfter=6)
    head = ParagraphStyle("h", parent=body, fontName="Times-Bold", fontSize=12, spaceBefore=10)
    story = [Paragraph("SHAREHOLDERS' AGREEMENT", head)]
    for heading, text in CLAUSES:
        story += [Paragraph(heading, head), Paragraph(text, body)]
    path.parent.mkdir(parents=True, exist_ok=True)
    SimpleDocTemplate(str(path), pagesize=A4, leftMargin=70, rightMargin=70, topMargin=70, bottomMargin=75).build(story)
    return path
