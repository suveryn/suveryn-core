"""Does the source say it? Two checks of an answer against its passages, read through ``values`` (the one reader of
amounts, numbers and dates, so a check and the source marking can't disagree).

``unverified_figures`` flags figures that are in *no* passage and no calculation made (suveryn-tracker#11).
``citation_issues`` checks the citations themselves: for each claim in the answer, the concrete facts in it must be in the
passages it cites, not merely somewhere in the documents. A claim is the text from the previous
marker group (or the start of the sentence) up to a marker group such as ``[2]`` or ``[1][3]``.

Facts checked, deterministically and without another model call:
- **figures**: amounts and other numbers with a separator, of 5+ digits, with a scale word ("1,2 miljoen") or
  in words from a thousand (as ``unverified_figures``), compared by value ("410.000" matches "410.000,00");
  figures that are a calculation's result, or in no passage at all (already reported), are skipped;
- **dates**: however written (12/03/2021, 2021-03-12, 12 maart 2021, March 12, 2021, the twelfth day of March, in
  words), compared as day, month and year;
- **years** on their own (1800-2099): a cited year must be in the cited passage, also inside a date
  there ("1989" in "12 maart 1989"), or written in words. Unlike other four-digit numbers (article numbers, counts), a year
  is a fact a reader checks; one in no passage at all is reported too, as nothing else reports it;
- **names**: capitalised words (outside the model's **bold labels**) that the passages only ever write capitalised (so "Artikel" in a passage
  that also says "artikel" is a common word, not a name). A sentence's first word is one only when the passages also
  capitalise it inside a sentence ("Based on" opens sentences there too; suveryn-tracker#373). A name in no passage at all is reported only
  when a passage has a near spelling ("Peters" for "Peeters"): the benchmark saw models misspell
  names, while translated words in an English answer about a Dutch deed are not near spellings.

The result lists, per marker occurrence (the k-th valid marker in the answer, as the chat UI counts),
the facts its passages don't contain and which other given passages do. What this can't see: a claim
whose words are all in the passage but whose meaning isn't ("mag niet" for "mag"). Answers still say
"check the source"; this makes the obvious mismatches visible.
"""

import re
from decimal import Decimal

from .calc import failed_marker
from .language import words as language_words
from .marking import answer_sentences, cited_style, sentence_ranges
from .messages import message
from .schemas import Calculation, Citation, CitationIssue, Message
from .values import MONTHS, PERCENT_SIGN, Found, Style, decimal_style, fold, read

GROUP = re.compile(r"(?:\[\d{1,2}\])+")
BOLD = re.compile(r"\*\*[^*]+\*\*")
ONE = re.compile(r"\[(\d{1,2})\]")
WORD = re.compile(r"[^\W\d_][\w'’-]*")
MIN_NAME = 4
YEAR = re.compile(r"(?<![\d.,/-])(?:1[89]|20)\d\d(?![\d.,/-]\d)")


def _dates(text: str) -> set[tuple[int, int, int]]:
    return {f.value for f in read(text) if f.kind == "date"}


def stated_values(text: str) -> set:
    """The figures worth checking (by value) and the dates a text states, however it writes them: what a second answer
    must still state when it replaces the first in another language (``service._keeps_facts``, suveryn-tracker#371)."""
    return set(_figures(text)) | {("date", d) for d in _dates(text)}


def _worth_checking(f: Found, text: str) -> bool:
    """A figure worth checking: with a separator or a scale word ("410.000", "6.507,11", "12,5", "1,2 miljoen"), of
    five digits or more, written in words from a thousand, or, however short, one the text says the measure of: money,
    a percentage, a surface, a time ("€ 500", "6 %", "6 weken"; step 3 of the benchmark, 10 November 2026). Plain
    numbers up to four digits (plot 1, page 57, the year 2026) and counts of things ("2 kopers": a model may count
    what a passage lists) are left alone: flagging them would bury the real warnings."""
    if f.kind != "number":
        return False
    if f.measure:
        return True
    if f.words:
        return f.value >= 1000 or f.currency
    figure = PERCENT_SIGN.sub("", text[f.start:f.end]) if f.percent else text[f.start:f.end]  # "10 %" is a short figure
    return bool(re.search(r"[.,\s\u00a0\u202f]", figure)) or f.value >= 10000


def _figures(text: str, style: Style = None) -> dict[Decimal, str]:
    """Figures worth checking, by value, as written (dates aren't figures)."""
    out: dict[Decimal, str] = {}
    for f in read(text, style):
        if _worth_checking(f, text):
            out.setdefault(f.value, text[f.start:f.end])
    return out


def _held(text: str, style: Style = None) -> dict[Decimal, set[str | None]]:
    """Every number a passage holds, short ones too, with what the passage says each measures (None: it doesn't say)."""
    out: dict[Decimal, set[str | None]] = {}
    for f in read(text, style):
        if f.kind == "number":
            out.setdefault(f.value, set()).add(f.measure)
    return out


def _measured(text: str, style: Style = None) -> dict[Decimal, tuple[str, str | None]]:
    """A claim's figures worth checking: by value, as written and what the claim says each measures."""
    out: dict[Decimal, tuple[str, str | None]] = {}
    for f in read(text, style):
        if _worth_checking(f, text):
            out.setdefault(f.value, (text[f.start:f.end], f.measure))
    return out


def _as_measured(held: dict[Decimal, set[str | None]], value: Decimal, measure: str | None) -> bool:
    """The passage holds the value as the claim measures it: the same measure, or one of the two doesn't say. "€ 12.500"
    is not held by "12.500 m²", nor "6 weken" by "6 maanden"."""
    measures = held.get(value)
    return measures is not None and (measure is None or None in measures or measure in measures)


def _years_held(text: str) -> set[str]:
    """The years a passage holds, however it writes them: in figures, alone or inside a date, and in words, alone or
    inside a date ("tweeduizend eenentwintig", "le douze mars deux mille vingt et un"; suveryn-tracker#373)."""
    held = set(YEAR.findall(text))
    for f in read(text):
        if f.kind in ("date", "month"):
            held.add(str(f.value[-1]))
        elif f.words and not f.measure and 1800 <= f.value <= 2099:  # "duizend negenhonderd vijftig euro" is no year
            held.add(str(f.value))
    return held


def _years(text: str) -> set[str]:
    """Years on their own: those outside a date."""
    for f in reversed([f for f in read(text) if f.kind in ("date", "month")]):
        text = text[:f.start] + " " * (f.end - f.start) + text[f.end:]
    return set(YEAR.findall(text))


MARKERS = re.compile(r"\[\d{1,2}\]")


def unverified_figures(answer: str, calculations: list[Calculation], source: str, asked: str = "", style: Style = None) -> list[str]:
    """Figures in the answer text that are neither in the passages nor computed by the system.

    The model must not calculate itself (it writes ``[[calc: …]]``); a figure that appears in no
    passage and is no calculation's result is one it worked out or made up, and the reader must
    check it. Values are compared, not text: "410.000" matches "410.000,00" in a passage. Figures
    the user wrote in the question (``asked``) count as given. Shown calculations ("a + b = c") and
    citation markers are skipped. Returns the figures as the answer writes them, in order, once each.
    """
    style = style or decimal_style(source)
    known = {f.value for text in (source, asked, *(c.result or "" for c in calculations))
             for f in read(text, style) if f.kind == "number"}
    for c in calculations:
        shown = f"{c.expression} = {c.result}" if c.result is not None else failed_marker(c.expression)
        answer = answer.replace(shown, " ")
    answer = MARKERS.sub(" ", answer)
    out: list[str] = []
    for f in read(answer, style):
        written = answer[f.start:f.end]
        if _worth_checking(f, answer) and f.value not in known and written not in out:
            out.append(written)
    return out


def _words(text: str) -> set[str]:
    return {fold(w) for w in WORD.findall(text)}


ARTICLES = set(language_words("articles"))
ELIDED = tuple(a for a in ARTICLES if a.endswith("'"))  # "l'Acheteur": the article is written onto the word
TERM_SHARE = 0.3  # of a capitalised word's uses in the passages that follow an article, for it to be a term


def _terms(passages: str) -> set[str]:
    """Capitalised words the passages use as a contract's defined terms, not as names (suveryn-tracker#108): "de
    Koper", "the Buyer", "l'Acheteur", "de Passieve Aandeelhouder". A term follows an article, a name doesn't
    ("de heer Peeters"; in "Jan de Smet" the "de" follows a name, and in "de heer De Smet" it has a capital inside
    the sentence: neither is an article). A word is a term when a fair share of its capitalised uses follow an
    article; one such use could be chance. Read twice: an article after a term is one ("aan de Koper het Goed")."""
    terms: set[str] = set()
    for _ in range(2):
        uses: dict[str, list[int]] = {}
        previous, previous_start, previous_end, before_previous = "", 0, 0, ""
        for m in WORD.finditer(passages):
            w = m.group(0).replace("’", "'")
            elided = next((a for a in ELIDED if w.lower().startswith(a) and w[len(a):len(a) + 1].isupper()), None)
            word, after_article = w, False
            if elided:
                word, after_article = w[len(elided):], True
            elif w[0].isupper() and not passages[previous_end:m.start()].strip():
                head = passages[:previous_start]
                opens = not head.strip() or head.rstrip()[-1:] in ".:;!?" or "\n" in head[len(head.rstrip()):]
                inside_a_name = before_previous[:1].isupper() and fold(before_previous) not in terms
                after_article = (previous.lower() in ARTICLES and opens) or (previous in ARTICLES and not inside_a_name)
            if word[0].isupper() and len(word) >= MIN_NAME:
                count = uses.setdefault(fold(word), [0, 0])
                count[0] += after_article
                count[1] += 1
            before_previous, previous, previous_start, previous_end = previous, w, m.start(), m.end()
        terms = {word for word, (after, total) in uses.items() if after and after >= TERM_SHARE * total}
    return terms


def _names(claim: str, sentence_start: bool, lowercase_in_sources: set[str], terms: set[str] = frozenset()) -> list[tuple[str, bool]]:
    """Capitalised words in the claim that the passages never write in lower case and don't use as a defined term
    (``_terms``), each with whether it opens the sentence (then it may just be a capitalised common word: see
    ``citation_issues``)."""
    out: list[tuple[str, bool]] = []
    for i, m in enumerate(WORD.finditer(claim)):
        w = m.group(0)
        if len(w) < MIN_NAME or not w[0].isupper() or fold(w) in MONTHS or fold(w) in terms:
            continue
        if fold(w) not in lowercase_in_sources and w not in (x for x, _ in out):
            out.append((w, i == 0 and sentence_start))
    return out


def _near(word: str, vocabulary: set[str]) -> str | None:
    """A word in the passages one edit away (two for long words), with the same first letter."""
    w = fold(word)
    limit = 1 if len(w) < 9 else 2
    for v in vocabulary:
        if v[:1] == w[:1] and abs(len(v) - len(w)) <= limit and v != w and _distance(v, w, limit) <= limit:
            return v
    return None


def _distance(a: str, b: str, limit: int) -> int:
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        if min(cur) > limit:
            return limit + 1
        prev = cur
    return prev[-1]


def _claims(answer: str, available: int):
    """(claim text, is sentence start, marker numbers, index of the group's first valid marker)."""
    occurrence = 0
    # The same sentences as the source card's marking (marking.py): "art. 3" doesn't end one.
    for sentence in answer_sentences(answer):
        start = 0
        for g in GROUP.finditer(sentence):
            numbers = [int(n) for n in ONE.findall(g.group(0))]
            valid = [n for n in numbers if 1 <= n <= available]
            yield sentence[start:g.start()], start == 0, valid, occurrence
            occurrence += len(valid)
            start = g.end()


def misplaced_names(issues: list[CitationIssue]) -> list[CitationIssue]:
    """The issues that are a name cited to a passage that doesn't hold it while another passage given does
    (suveryn-tracker#109): the model had the name and pointed at the wrong source. Not a name spelled differently
    (``written_as``): that is spelling, not citing. Not a figure or a date: an issue's item is a name when it is one
    word, as ``_names`` reads them (figures and dates hold a digit or are words written lower case)."""
    return [i for i in issues if i.found_in and i.written_as is None and WORD.fullmatch(i.item) and i.item[0].isupper()]


def states_words(answer: str, items: set[str]) -> bool:
    """Whether ``answer`` has each of ``items`` as a word of its own (``Jan`` is not stated by ``Janssens``)."""
    return {fold(i) for i in items} <= _words(answer)


def citation_issues(answer: str, citations: list[Citation], calculations: list[Calculation]) -> list[CitationIssue]:
    """Facts in the answer that the passages its markers cite don't contain. See the module docstring."""
    if not citations:
        return []
    texts = [c.text for c in citations]
    everything = "\n".join(texts)
    style = cited_style(citations)
    computed = {v for c in calculations if c.result for v in _held(c.result, style)}
    figures = [_held(t, style) for t in texts]
    dates = [_dates(t) for t in texts]
    words = [_words(t) for t in texts]
    years = [_years_held(t) for t in texts]
    vocabulary = set().union(*words)
    lowercase = {fold(w) for w in WORD.findall(everything) if w[0].islower()}
    terms = _terms(everything)
    # What a name in the claim may be a misspelling of: a word the passages write as a name (always with a capital,
    # not a defined term), never an ordinary word. "Partij" is no misspelling of the French "partie", nor "Actieve"
    # of "Active", nor "Aandeelhouder" of "Aandeelhouders" (suveryn-tracker#108).
    names_in_sources = {fold(w) for w in WORD.findall(everything) if w[0].isupper()} - lowercase - terms
    inside = _capitalised_inside(texts)
    for c in calculations:  # the shown "a + b = c" isn't a claim about the sources
        if c.result is not None:
            answer = answer.replace(f"{c.expression} = {c.result}", " ")

    issues: list[CitationIssue] = []
    for claim, sentence_start, cited, first in _claims(answer, len(citations)):
        if not cited:
            continue
        found: list[tuple[str, list[int], str | None]] = []
        for value, (written, measure) in _measured(claim, style).items():
            if value in computed or not any(value in f for f in figures):
                continue  # a calculation's result, or in no passage (unverified_figures reports those)
            if not any(_as_measured(figures[n - 1], value, measure) for n in cited):  # not there, or there as something else
                found.append((written, [n for n in range(1, len(figures) + 1)
                                        if n not in cited and _as_measured(figures[n - 1], value, measure)], None))
        for year in sorted(_years(claim)):
            if not _in_cited(years, year, cited):
                found.append((year, _elsewhere(years, year, cited), None))
        for d in _dates(claim):
            if not _in_cited(dates, d, cited):
                found.append((_written_date(claim, d), _elsewhere(dates, d, cited), None))
        # Bold text is the model's own label ("**Kettingbeding en Bodemrapport**: …"), not a fact from the
        # source: its words aren't checked as names (figures and dates in bold still are). Seen on the pod.
        for name, opens_sentence in _names(BOLD.sub(" ", claim), sentence_start, lowercase, terms):
            key = fold(name)
            if _in_cited(words, key, cited):
                continue
            if opens_sentence and key not in inside:
                continue  # a sentence's capitalised first word ("Based on", "Volgens"), unless the passages write it as a name
            if key in vocabulary:
                found.append((name, _elsewhere(words, key, cited), None))
            elif not opens_sentence and (near := _near(name, names_in_sources)) is not None:
                spelled = next(w for w in WORD.findall(everything) if fold(w) == near)
                found.append((name, [n for n in range(1, len(texts) + 1) if near in words[n - 1]], spelled))
        if not found:
            continue
        k = first
        for n in cited:
            for item, other, spelled in found:
                issues.append(CitationIssue(marker=k, n=n, item=item, found_in=other, written_as=spelled))
            k += 1
    return issues


def _capitalised_inside(texts: list[str]) -> set[str]:
    """The words the passages write as a name is written: with a capital inside a sentence, or first in a sentence
    with a name's company: another capitalised word right after it ("Peeters Jan", "Dupont, Marie") or alone in a
    table's cell ("| Peeters |"). Not a sentence's first word that a lower-case word follows ("Based on the survey",
    "- Volgens het plan"). The sentences are the source marking's (``marking.sentence_ranges``): "M. Dupont" and
    "Dhr. Peeters" are inside one. A sentence's first word in an answer is a name to check only when it is one of
    these (suveryn-tracker#373)."""
    out: set[str] = set()
    for text in texts:
        for a, z in sentence_ranges(text):
            found = list(WORD.finditer(text, a, z))
            out |= {fold(m.group(0)) for m in found[1:] if m.group(0)[0].isupper()}
            if found and found[0].group(0)[0].isupper():
                first, after = found[0], text[found[0].end():z].lstrip(" \t,")
                if after.startswith("|") or not after or (len(found) > 1 and found[1].group(0)[0].isupper()
                                                          and not text[first.end():found[1].start()].strip(" \t,")):
                    out.add(fold(first.group(0)))
    return out


def _in_cited(per_source: list, item, cited: list[int]) -> bool:
    return any(item in per_source[n - 1] for n in cited)


def _elsewhere(per_source: list, item, cited: list[int]) -> list[int]:
    """The other given passages (1-based) that contain ``item``."""
    return [n for n in range(1, len(per_source) + 1) if n not in cited and item in per_source[n - 1]]


def _written_date(claim: str, d: tuple[int, int, int]) -> str:
    return next((claim[f.start:f.end] for f in read(claim) if f.kind == "date" and f.value == d), f"{d[0]}/{d[1]}/{d[2]}")


def answer_warnings(calculations: list[Calculation], unverified: list[str], issues: list[CitationIssue],
                    instruction_like: list[int]) -> list[Message]:
    """What a grounded answer's checks found, as the warnings of the registry it carries (suveryn-tracker#157): the
    one place the findings become messages, for a new answer and for one stored before (the gateway's
    ``conversations.current_answer``). In the order a reader meets them: each calculation's (``calc.*``, by its place
    in ``calculations``), the figures in no passage, each citation's (one per other passage that holds the item, so
    every value is one parameter), the passages that address an AI (0: a passage of a playbook's later reading, which
    has no number the reader sees, so its warning names none)."""
    out = []
    for i, c in enumerate(calculations):
        if c.result is None:
            out.append(message(c.code or "calc.unreadable", calculation=i))
        out += [message("calc.figure_unverified", calculation=i, figure=f) for f in c.figures_not_in_sources]
    out += [message("answer.figure_unverified", figure=f) for f in unverified]
    for issue in issues:
        said = {"marker": issue.marker, "source": issue.n, "item": issue.item,
                **({"written_as": issue.written_as} if issue.written_as else {})}
        out += [message("answer.citation_mismatch", **said, found_in=n) for n in issue.found_in] or \
            [message("answer.citation_mismatch", **said)]
    out += [message("answer.source_instruction_like", **({"source": n} if n else {})) for n in instruction_like]
    return [Message(**m) for m in out]
