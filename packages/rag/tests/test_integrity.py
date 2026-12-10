"""Integrity rules (pure functions, no GPU or database)."""

import pytest

pytest.importorskip("suveryn_rag")
from suveryn_rag.integrity import (
    is_page_number,
    misplaced_lines,
    move_lines,
    put_back,
    lines_with,
    missing_words,
    page_coverage,
    query_terms,
    split_furniture,
    words,
)


@pytest.mark.parametrize("text", ["3", " 12 ", "Pagina 3", "pagina 3 van 8", "Page 2 of 5", "p. 4", "- 7 -", "3/8"])
def test_page_numbers(text):
    assert is_page_number(text)


@pytest.mark.parametrize("text", ["49.118 12.095 54.107 89.016 100%", "Voor eensluidend afschrift", "Artikel 3"])
def test_not_page_numbers(text):
    assert not is_page_number(text)


def test_furniture_drops_only_what_repeats():
    furniture = [(p, "AKTE VAN LEVERING · Kenmerk TST/2026/001") for p in range(1, 7)]
    furniture += [(p, f"Pagina {p} van 6") for p in range(1, 7)]
    furniture += [(4, "Totaal ten laste van koper: EUR 425.986,35")]  # content mislabelled as a footer
    dropped, restored = split_furniture(furniture, n_pages=6)
    assert restored == [(4, "Totaal ten laste van koper: EUR 425.986,35")]
    assert len(dropped) == 12


def test_furniture_single_page_keeps_non_numbers():
    dropped, restored = split_furniture([(1, "1"), (1, "Kantoor Notaris X")], n_pages=1)
    assert dropped == [(1, "1")] and restored == [(1, "Kantoor Notaris X")]


def test_words_joins_hyphenation_and_normalises():
    assert words("eigendoms-\noverdracht — Sectie K‚ nummer 4182") == {"eigendomsoverdracht", "sectie", "nummer", "4182"}


def test_page_coverage_flags_missing_text_only():
    pages = ["Artikel 1 De koopprijs bedraagt EUR 412.500,00 voor het woonhuis.",
             "Artikel 2 Voor eensluidend afschrift getekend door de notaris te Gent op heden.\n2"]
    chunks = [(1, 1, "De koopprijs bedraagt EUR 412.500,00 voor het woonhuis. Artikel 1")]
    w = page_coverage(pages, chunks, dropped=[(2, "2")])
    assert [(x.page, x.code, x.needs_review) for x in w] == [(2, "document.page_coverage_low", True)]
    chunks.append((2, 2, "Artikel 2 Voor eensluidend afschrift getekend door de notaris te Gent op heden."))
    assert page_coverage(pages, chunks, dropped=[(2, "2")]) == []


def test_query_terms_drop_stopwords_keep_numbers():
    assert query_terms("Welke huurder heeft een huurachterstand?") == ["huurder", "huurachterstand"]
    assert query_terms("Van welk artikel wordt afgeweken, 1563?") == ["artikel", "afgeweken", "1563"]
    assert query_terms("What is the maximum pre-money valuation?") == ["maximum", "pre", "money", "valuation"]


def test_lines_with_recovers_only_lines_holding_missing_words():
    page = "Rekeningoverzicht\nRekeninghouder  Jansens Pieter\nPeriode 01/09 - 30/09\nSaldo EUR 1.234,56\nPeriode 01/09 - 30/09"
    missing = {"jansens", "pieter", "periode"}
    assert lines_with(page, missing) == "Rekeninghouder  Jansens Pieter\nPeriode 01/09 - 30/09"


def test_missing_words_feeds_recovery_and_coverage():
    pages = ["Tabel Rekeninghouder Jansens Pieter Periode september Saldo positief"]
    stored = [(1, 1, "Tabel Saldo positief")]
    ref, missing = missing_words(pages, stored, dropped=[])[1]
    assert missing == {"rekeninghouder", "jansens", "pieter", "periode", "september"}
    recovered = lines_with(pages[0], missing)
    assert page_coverage(pages, stored + [(1, 1, recovered)], dropped=[]) == []


def test_ocr_noise_from_an_upside_down_figure_is_not_recovered():
    from suveryn_rag.integrity import ocr_noise, words

    vocabulary = words("Voor zeer kleine bedrijven volstaat één map. Het beheersysteem wordt geïmplementeerd. Formaat A4.")
    # made-up lines shaped like the reported one: mirrored OCR words with inner capitals and digits
    assert ocr_noise("(uesozoeysjeerdsuom — sBuinebwo) enuabe oyosish4 gy enueBe ayosiBororg g oyosweyd", vocabulary)
    assert ocr_noise("jenaBuospiaqsy or | (enensiBes ns nr Lo + saaw nn", vocabulary)
    assert ocr_noise("3Y91Za03)", vocabulary)
    assert not ocr_noise("zeer kleine bedrijven volstaat één map.", vocabulary)
    assert not ocr_noise("Rekeninghouder Jansens Pieter, Periode 01/09 - 30/09", vocabulary)  # names, not noise
    assert not ocr_noise("Gebruik het formaat A4 voor de map van de bedrijven.", vocabulary)  # one odd word in real text
    assert not ocr_noise("McDonald", set())  # a single odd word could be a name



# A page as the PDF's text layer has it, and as the layout grouped it (suveryn-tracker#349, fictional): the
# buyers' second line came out inside the sellers' paragraph.
PARTIES = """Compromis de vente
Le 20 octobre 2026, à Essaiville, il a été convenu entre les soussignés ce qui suit.
1. Pieter Wolfaert, né(e) le 11 février 1963, et Marc Veldhoek, né(e) le 27 octobre
1982, domiciliés ensemble à Essaiville, rue du Moulin 44. Ci-après ensemble le
vendeur.
2. Hugo Ferrandel, né(e) le 13 janvier 1958, et Bram Steylaert, né(e) le 10 décembre
1965, domiciliés ensemble à Testmont, rue du Moulin 34. Ci-après ensemble
l'acquéreur."""
GLUED = ["Compromis de vente",
         "Le 20 octobre 2026, à Essaiville, il a été convenu entre les soussignés ce qui suit. 1. Pieter Wolfaert, né(e) le "
         "11 février 1963, et Marc Veldhoek, né(e) le 27 octobre 1982, domiciliés ensemble à Essaiville, rue du Moulin 44. "
         "Ci-après ensemble le vendeur. 1965, domiciliés ensemble à Testmont, rue du Moulin 34. Ci-après ensemble",
         "Hugo Ferrandel, né(e) le 13 janvier 1958, et Bram Steylaert, né(e) le 10 décembre l'acquéreur."]
AS_WRITTEN = ["Compromis de vente", "Le 20 octobre 2026, à Essaiville, il a été convenu entre les soussignés ce qui suit.",
              "Pieter Wolfaert, né(e) le 11 février 1963, et Marc Veldhoek, né(e) le 27 octobre 1982, domiciliés ensemble à "
              "Essaiville, rue du Moulin 44. Ci-après ensemble le vendeur.",
              "Hugo Ferrandel, né(e) le 13 janvier 1958, et Bram Steylaert, né(e) le 10 décembre 1965, domiciliés ensemble "
              "à Testmont, rue du Moulin 34. Ci-après ensemble l'acquéreur."]


def drawn(n: int, left: float = 72, right: float = 520, top: float = 760, step: float = 14):
    """Boxes for ``n`` lines drawn one under the other, as the text layer has them."""
    return [(left, top - step * i - 10, right, top - step * i) for i in range(n)]


def test_a_line_the_layout_put_in_another_paragraph_is_moved_back():
    moves = misplaced_lines(PARTIES, drawn(8), GLUED)
    assert [(m.source, m.target, m.lines, m.anchor, m.before) for m in moves] == [(1, 2, [6], 5, False)]
    lines = PARTIES.splitlines()
    sellers, buyers = move_lines(GLUED[1], GLUED[2], [lines[6]], lines[5], False)
    assert sellers.endswith("Ci-après ensemble le vendeur.")
    assert buyers == AS_WRITTEN[3]
    assert misplaced_lines(PARTIES, drawn(8), AS_WRITTEN) == []  # read right: nothing to move
    assert put_back(PARTIES, drawn(8), GLUED) == ([GLUED[0], sellers, buyers], 1)
    assert put_back(PARTIES, drawn(8), AS_WRITTEN) == (AS_WRITTEN, 0)


def test_a_line_stored_mid_paragraph_but_drawn_elsewhere_is_not_moved():
    """Clauseau's review of 10 December 2026: a margin note the PDF stores between a paragraph's lines but draws
    lower on the page. The layout read it right; the text layer's order is not the reading order there."""
    layer = ("Le vendeur déclare que le bien comprend un abri de jardin situé\n"
             "dans le jardin arrière du bien, construit en bois sur une dalle\n"
             "Renvoi approuvé par les parties en marge de la page deux ici\n"
             "en béton, sans permis requis selon les règles locales en vigueur.\n"
             "L'acquéreur en prend connaissance et renonce à tout recours contre lui.")
    boxes = drawn(5)
    boxes[2] = (420, 300, 560, 310)  # the note: drawn far lower, in the margin
    paragraph = ("Le vendeur déclare que le bien comprend un abri de jardin situé dans le jardin arrière du bien, construit en "
                 "bois sur une dalle en béton, sans permis requis selon les règles locales en vigueur. L'acquéreur en prend "
                 "connaissance et renonce à tout recours contre lui.")
    assert misplaced_lines(layer, boxes, [paragraph, "Renvoi approuvé par les parties en marge de la page deux ici"]) == []


def test_columns_in_another_order_move_nothing():
    """The text layer may hold a page's columns in the order they were made, not read: whole paragraphs, in whatever
    order they come, are no sign of anything."""
    layer = "\n".join(PARTIES.splitlines()[5:] + PARTIES.splitlines()[:5])
    boxes = drawn(3, left=300, right=540) + drawn(5, left=60, right=280)
    assert misplaced_lines(layer, boxes, AS_WRITTEN) == []
    assert misplaced_lines(PARTIES, drawn(8), list(reversed(AS_WRITTEN))) == []


def test_boilerplate_found_in_two_paragraphs_proves_nothing():
    """The trap deed repeats a clause's words in several articles; a line of one that is word for word inside another
    paragraph is not misplaced (the GPU round of 10 December 2026: 43 of 211 fictional pages taken for glued)."""
    layer = ("Artikel 1. Partijen verklaren dat mededelingen schriftelijk geschieden.\n"
             "Artikel 2. De koper betaalt de prijs op de dag van de akte.\n"
             "Artikel 3. Partijen verklaren dat mededelingen schriftelijk geschieden.")
    paragraphs = ["Artikel 1. Partijen verklaren dat mededelingen schriftelijk geschieden.",
                  "Artikel 2. De koper betaalt de prijs op de dag van de akte.",
                  "Artikel 3. Partijen verklaren dat mededelingen schriftelijk geschieden. Partijen verklaren dat "
                  "mededelingen schriftelijk geschieden."]
    assert misplaced_lines(layer, drawn(3), paragraphs) == []


def test_a_paragraph_running_on_from_another_page_holds_its_own_lines_and_takes_part():
    """A paragraph that runs on from the page before takes part like any other (Clauseau's follow-up review: a
    misplaced line in such a paragraph was left, with no note). Here the sellers' paragraph began on the page before:
    its text holds more than this page, and the buyers' line glued into it still goes back."""
    running = "Suite de la page précédente, convenue entre les parties. " + GLUED[1]
    texts, moved = put_back(PARTIES, drawn(8), [GLUED[0], running, GLUED[2]])
    assert moved == 1 and texts[2] == AS_WRITTEN[3] and texts[1].endswith("Ci-après ensemble le vendeur.")
    layer = ("verklaren dat mededelingen schriftelijk geschieden aan het adres.\n"
             "Artikel 7 - Algemene bepalingen gelden voor alle partijen\n"
             "De koper betaalt de prijs op de dag van de akte en niet later.\n"
             "Partijen verklaren dat mededelingen schriftelijk geschieden aan het adres.")
    lines = layer.splitlines()
    whole = ["Artikel 6. ... " + lines[0], lines[1], lines[2] + " " + lines[3]]
    assert put_back(layer, drawn(4), whole) == (whole, 0)  # its boilerplate isn't taken for another paragraph's


def test_a_line_in_order_but_drawn_in_another_column_is_not_moved():
    """The text layer has the line right after the other paragraph's, but it is drawn in another column: no move
    (without the column check, this would move)."""
    boxes = [(60, b, 280, t) for _, b, _, t in drawn(8)]
    assert misplaced_lines(PARTIES, boxes, GLUED)  # same column: moved
    boxes[6] = (300, boxes[6][1], 540, boxes[6][3])  # the glued line drawn in the right-hand column
    assert misplaced_lines(PARTIES, boxes, GLUED) == []


def test_no_positions_no_move():
    assert misplaced_lines(PARTIES, [], GLUED) == []  # boxes that don't match the lines
    assert misplaced_lines(PARTIES, [None] * 8, GLUED) == []


def test_lines_are_only_moved_when_found_exactly_once():
    lines = PARTIES.splitlines()
    assert move_lines(GLUED[1], GLUED[2], ["not in the paragraph at all, these words"], lines[5], False) is None
    assert move_lines(GLUED[1] + " " + GLUED[1], GLUED[2], [lines[6]], lines[5], False) is None


def test_a_line_goes_back_right_after_the_line_before_it_in_the_pdf():
    """A clause's last line glued into the clause before (a fictional long agreement, the GPU round of 10 December
    2026). The clause repeats the one before word for word but for its number and date, so the line just before the
    glued one is in both; the glued line still goes right after it, not after the clause's first line."""
    layer = ("Artikel 118. Het goed wordt verkocht voor vrij en onbelast van alle schulden,\n"
             "voorrechten en hypotheken; de verkoper laat de bestaande inschrijvingen op eigen\n"
             "kosten doorhalen. Deze bepaling werd besproken op 02/03/2024 en doet\n"
             "geen afbreuk aan artikel 21 van de bijzondere voorwaarden.\n"
             "Artikel 128. Het goed wordt verkocht voor vrij en onbelast van alle schulden,\n"
             "voorrechten en hypotheken; de verkoper laat de bestaande inschrijvingen op eigen\n"
             "kosten doorhalen. Deze bepaling werd besproken op 04/05/2025 en doet\n"
             "geen afbreuk aan artikel 22 van de bijzondere voorwaarden.")
    lines = layer.splitlines()
    glued = [" ".join(lines[0:4] + [lines[6]]), " ".join([lines[4], lines[5], lines[7]])]
    assert len(misplaced_lines(layer, drawn(8), glued)) == 2  # both clauses look interrupted by the other
    assert put_back(layer, drawn(8), glued) == ([" ".join(lines[0:4]), " ".join(lines[4:8])], 1)  # one line moved mends both


def test_the_line_before_counts_as_the_paragraphs_block_even_when_repeated_elsewhere():
    """The target paragraph owns only its first line: its second is boilerplate found in the clause before as well.
    The glued line is two lines under the first, one under the second; the block reaches it (variant 346, page 12)."""
    layer = ("Artikel 118. Het goed wordt verkocht voor vrij en onbelast van alle schulden,\n"
             "voorrechten en hypotheken; de verkoper laat de bestaande inschrijvingen op eigen\n"
             "kosten doorhalen. Deze bepaling werd besproken op 02/03/2024 en doet\n"
             "Artikel 128. Het goed wordt verkocht voor vrij en onbelast van alle schulden,\n"
             "voorrechten en hypotheken; de verkoper laat de bestaande inschrijvingen op eigen\n"
             "kosten doorhalen. Deze bepaling werd besproken op 04/05/2025 en doet\n"
             "geen afbreuk aan de bijzondere voorwaarden.")
    lines = layer.splitlines()
    glued = [" ".join(lines[0:3] + [lines[5]]), " ".join([lines[3], lines[4], lines[6]])]
    boxes = drawn(7, step=12)
    boxes[3:] = [(l, b - 12, r, t - 12) for l, b, r, t in boxes[3:]]  # a blank line between the clauses
    assert put_back(layer, boxes, glued) == ([" ".join(lines[0:3]), " ".join(lines[3:7])], 1)
