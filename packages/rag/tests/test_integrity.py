"""Integrity rules (pure functions, no GPU or database)."""

import pytest

pytest.importorskip("suveryn_rag")
from suveryn_rag.integrity import (
    as_passages,
    glued_lines,
    is_page_number,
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


def test_a_paragraph_holding_lines_from_elsewhere_is_glued():
    assert glued_lines(PARTIES, GLUED)
    assert not glued_lines(PARTIES, AS_WRITTEN)  # the list's numbers apart, as the layout keeps them: fine


def test_columns_in_another_order_are_not_glued_lines():
    """The text layer may hold a page's columns in the order they were made, not read: paragraphs that are whole
    are no sign of anything, in whatever order they come."""
    layer = "\n".join(PARTIES.splitlines()[5:] + PARTIES.splitlines()[:5])
    assert not glued_lines(layer, AS_WRITTEN)
    assert not glued_lines(PARTIES, list(reversed(AS_WRITTEN)))


def test_short_and_repeated_lines_prove_nothing():
    layer = "Artikel 1. De koper betaalt de prijs.\nZie hieronder.\nArtikel 2. De verkoper levert het goed.\nZie hieronder."
    assert not glued_lines(layer, ["Artikel 1. De koper betaalt de prijs. Zie hieronder.",
                                   "Zie hieronder. Artikel 2. De verkoper levert het goed."])


def test_a_page_read_from_its_text_layer_keeps_its_order_and_every_word():
    passages = as_passages(PARTIES, 200)
    assert all(len(p) <= 200 for p in passages)
    assert passages[1].startswith("1. Pieter Wolfaert") and passages[2].startswith("2. Hugo Ferrandel")  # a number stays with its line
    assert passages[2].endswith("Ci-après ensemble l'acquéreur.")
    assert words(" ".join(passages)) == words(PARTIES)
    assert as_passages(PARTIES, 10_000) == ["\n".join(as_passages(PARTIES, 200))]  # short pages: one passage
    long = "Een zin van enige lengte die eindigt. " * 40
    assert all(len(p) <= 300 for p in as_passages(long, 300)) and words(" ".join(as_passages(long, 300))) == words(long)


def test_boilerplate_found_in_two_paragraphs_proves_nothing():
    """The trap deed repeats a clause's words in several articles; a line of one that is word for word inside another
    paragraph is not glued (the GPU round, 10 December 2026: 43 of 211 pages flagged before this)."""
    layer = ("Artikel 1. Partijen verklaren dat mededelingen schriftelijk geschieden.\n"
             "Artikel 2. De koper betaalt de prijs op de dag van de akte.\n"
             "Artikel 3. Partijen verklaren dat mededelingen schriftelijk geschieden.")
    paragraphs = ["Artikel 1. Partijen verklaren dat mededelingen schriftelijk geschieden.",
                  "Artikel 2. De koper betaalt de prijs op de dag van de akte.",
                  "Artikel 3. Partijen verklaren dat mededelingen schriftelijk geschieden. Partijen verklaren dat "
                  "mededelingen schriftelijk geschieden."]
    assert not glued_lines(layer, paragraphs)
    assert glued_lines(PARTIES, GLUED)  # the real glue is still found


def test_a_paragraph_running_on_from_another_page_holds_its_own_lines():
    """The page's first lines belong to a paragraph that started on the page before; the same boilerplate words are
    in a later paragraph. Without knowing the running-on paragraph, its lines were taken for the later one's."""
    layer = ("verklaren dat mededelingen schriftelijk geschieden aan het adres.\n"
             "Artikel 7 - Algemene bepalingen\n"
             "De koper betaalt de prijs op de dag van de akte en niet later.\n"
             "Partijen verklaren dat mededelingen schriftelijk geschieden aan het adres.")
    later = "De koper betaalt de prijs op de dag van de akte en niet later. Partijen verklaren dat mededelingen schriftelijk geschieden aan het adres."
    assert glued_lines(layer, ["Artikel 7 - Algemene bepalingen", later])  # not knowing: a false alarm
    assert not glued_lines(layer, ["Artikel 7 - Algemene bepalingen", later],
                           running_on=["... Partijen verklaren dat mededelingen schriftelijk geschieden aan het adres."])
