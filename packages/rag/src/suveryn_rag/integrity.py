"""Checks that no document text is silently lost between the PDF and the stored chunks.

Five safeguards, prompted by losses seen on real documents (the fourth by a fictional one, suveryn-tracker#349):

1. Furniture rule: layout models label some text as page header/footer ("furniture") and
   drop it. Only text that really repeats (page numbers, a running title on most pages) may
   be dropped; anything else is restored as document text.
2. Completeness: every body text item must end up in a chunk. A heading with no text after
   it (e.g. a closing "Voor eensluidend afschrift") gets no chunk from the chunker, so it is
   recovered as a chunk of its own.
3. Text-layer recovery (``missing_words``, ``lines_with``): lines of a page's PDF text layer that
   hold words no stored chunk contains (e.g. table cells the table model couldn't place) are
   kept verbatim as a chunk of their own.
4. Reading order (``misplaced_lines``): a line the layout put in another paragraph than the PDF has it in,
   where the page's geometry agrees, is moved back (suveryn-tracker#349: a buyers' line inside the sellers'
   paragraph), with a note.
5. Page coverage: the words of each page's PDF text layer are compared with the stored
   chunks for that page. A shortfall that remains after recovery is reported as a warning and
   puts the document in ``needs_review``, because then text was lost in a way we don't
   recognise yet.

All functions here are pure (no Docling, no database), so they are cheap to test.
"""

import math
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from suveryn_harness.language import any_of, load
from suveryn_harness.messages import message
from suveryn_limits import limits

# The words of each language are in lang/<lang>.json (docs/translations.md), read together.
WORDS = load(Path(__file__).parent / "lang")


def _all(name: str) -> list[str]:
    return list(dict.fromkeys(w for table in WORDS.values() for w in table[name]))


# A page number standing alone: "12", "p. 3", "blz. 4 van 9", "page 2 sur 5", "3/7".
PAGE_NUMBER = re.compile(
    rf"^\W*({any_of(_all('page_words'))}\.?\s*)?\d{{1,4}}(\s*(/|{any_of(_all('page_of'))})\s*\d{{1,4}})?\W*$",
    re.IGNORECASE)
COVERAGE_THRESHOLD = limits.integrity.found_words_share
MIN_MISSING_WORDS = limits.integrity.ignored_missing_words




@dataclass(frozen=True)
class IntegrityWarning:
    """Something a reviewer of the document should know: where, what kind, and a text-free detail."""

    page: int | None
    code: str     # a warning of the registry's document area: document.text_recovered, .header_footer_recovered,
                  # .text_layer_recovered, .page_coverage_low, .instruction_like_text (text addressed to an AI;
                  # pipeline.py, suveryn-tracker#21), .layout_failed (Docling couldn't read the page; pipeline.py),
                  # .equation_unsupported, .numbers_unverified (a Word file) and .formulas_unverified (an Excel file),
                  # as the reader says them (suveryn_documents)
    detail: str

    def message(self) -> dict:
        """The warning as it is stored and sent: a code of the registry's document area with its page, ``{kind, code,
        params}`` like every message (docs/design/messages.md), and the detail, in English, for developers."""
        return {**message(self.code, **({} if self.page is None else {"page": self.page})), "detail": self.detail}

    @property
    def needs_review(self) -> bool:
        """True if this warning should put the document in ``needs_review``."""
        # Recovered or restored text is kept, so the document is complete; a coverage
        # shortfall means text may be missing, which a person has to check.
        return self.code in ("document.page_coverage_low", "document.layout_failed")


# Characters read with the wrong encoding. A PDF font can encode its text as Mac Roman; read as Windows-1252
# or Latin-1, “ ” ’ – é ö come out as Ò Ó Õ Ð Ž š (reported 2026-10-11: "ÒopdrachtenreglementeringÓ",
# "ŽŽn" for "één"). Text encoded as UTF-8 and read as Windows-1252 gives "Ã©" for "é". Fixed per document,
# and only characters that are unusual in Dutch, French, English or German text, so correct text next to
# them (a document can mix fonts) is left alone.
USUAL = set("éèêëàáâäçïîíìôöóòùûüúÿñœæßãõåøÉÈÊËÀÁÂÄÇÏÎÍÔÖÙÛÜÚÑŒÆÃÅØ"
            "“”‘’„‚–—…•€°§©®™«»·×±²³¹½¼¾µ‰′″¡¿¢£¥¶\u00a0\u202f\u2009\u2010\u2011\u00ad")
# PDFium marks a hyphen it put at a line break as U+FFFE (a noncharacter, never real text).
LINE_BREAK_HYPHEN = "\ufffe"
_UTF8_AS_CP1252 = re.compile("[\u00c2-\u00f4][\u0080-\u00bf\u0152\u0153\u0160\u0161\u0178\u017d\u017e\u0192\u02c6\u02dc\u2013-\u2122]{1,3}")
MIN_REPAIRS = limits.integrity.fewest_repairs


def _unusual(ch: str) -> bool:
    return ord(ch) > 127 and ch not in USUAL and ch != LINE_BREAK_HYPHEN


def _byte(ch: str) -> bytes | None:
    try:
        return ch.encode("cp1252")
    except UnicodeEncodeError:
        return bytes([ord(ch)]) if ord(ch) < 256 else None  # Latin-1 (cp1252 leaves 0x81, 0x8d, ... undefined)


def _mac_roman(ch: str) -> str | None:
    """What an unusual character was if its byte was Mac Roman, when that is a usual character."""
    b = _byte(ch)
    fixed = b.decode("mac_roman") if b else None
    return fixed if fixed in USUAL else None


def _utf8(run: str) -> str | None:
    try:
        fixed = b"".join(_byte(c) or b"\xff" for c in run).decode("utf-8")
    except UnicodeDecodeError:
        return None
    return fixed if len(fixed) == 1 and (fixed in USUAL or fixed.isalpha()) else None


def misdecoding(text: str) -> str | None:
    """How ``text`` was misread, if it clearly was: "utf-8" or "mac_roman" (at least ``MIN_REPAIRS`` characters
    put right, and nearly all unusual characters explained), else None."""
    utf8 = [m for m in _UTF8_AS_CP1252.finditer(text) if _utf8(m.group())]
    if len(utf8) >= MIN_REPAIRS:
        return "utf-8"
    unusual = [ch for ch in text if _unusual(ch)]
    fixable = [ch for ch in unusual if _mac_roman(ch)]
    return "mac_roman" if len(fixable) >= MIN_REPAIRS and len(fixable) >= 0.8 * len(unusual) else None


def repair_characters(text: str, how: str | None) -> str:
    """``text`` put right as ``misdecoding`` found the document misread; line-break hyphens always."""
    text = text.replace(LINE_BREAK_HYPHEN, "-")
    if how == "utf-8":
        return _UTF8_AS_CP1252.sub(lambda m: _utf8(m.group()) or m.group(), text)
    if how == "mac_roman":
        text = "".join((_mac_roman(ch) or ch) if _unusual(ch) else ch for ch in text)
        # Ô is usual (French), but in such a document Ô opening a word is a misread ‘ ("Ôwelzijn op het werk’").
        return re.sub(r"(?<![^\s(])Ô(?=[^\W\d_])(?=[^’\n]{1,%d}’)" % limits.integrity.quote_reach_chars, "‘", text)
    return text


def norm(text: str) -> str:
    """Lower-case, NFKC-normalised text with typographic dashes, quotes and the low comma (U+201A) unified."""
    text = unicodedata.normalize("NFKC", text).lower()
    text = text.replace("’", "'").replace("‚", ",").replace("—", "-").replace("–", "-")
    return re.sub(r"\s+", " ", text).strip()


def words(text: str) -> set[str]:
    """Comparable words: 2+ letters/digits, line-end hyphenation joined, punctuation ignored."""
    text = re.sub(r"(\w)-\s*\n\s*(\w)", r"\1\2", text)
    return set(re.findall(r"\w{2,}", norm(text)))


# OCR noise: text in a figure that is upside down or mirrored, read by OCR as letters (reported 2026-10-11:
# a rotated diagram came back as "(uesozoeysjeerdsuom — sBuinebwo) …" and was restored as missing text).
# Such words have a capital inside them, letters followed by a digit, or no vowel; real text rarely does.
_WEIRD = re.compile(r"[a-zß-ÿ][A-ZÀ-Þ]|[^\W\d_]\d|^[^\W\d_aeiouyàáâäèéêëìíîïòóôöùúûüAEIOUYÀ-ÏÒ-ÖÙ-Ü]{3,}$")


def ocr_noise(line: str, vocabulary: set[str]) -> bool:
    """Whether a text-layer line is OCR noise: several odd words (``_WEIRD``), and most of its words occur
    nowhere in the document's other text (``vocabulary``, as ``words`` gives them)."""
    tokens = [t for t in (re.sub(r"^\W+|\W+$", "", t) for t in line.split()) if len(t) >= 2]
    if not tokens:
        return False
    weird = sum(bool(_WEIRD.search(t)) for t in tokens)
    unknown = sum(not (words(t) <= vocabulary) for t in tokens)
    # A short line only when every word is odd twice over ("3Y91Za03"), not a name like "McDonald".
    short_ok = all(len(_WEIRD.findall(t)) >= 2 for t in tokens)
    return weird >= 1 and (len(tokens) >= 3 or short_ok) and weird / len(tokens) >= 0.15 and unknown / len(tokens) >= 0.5


def is_page_number(text: str) -> bool:
    """True for "3", "Pagina 3", "pagina 3 van 8", "Page 2 of 5", "p. 4", "- 7 -" and similar."""
    return bool(PAGE_NUMBER.match(text.strip()))


def split_furniture(furniture: list[tuple[int, str]], n_pages: int) -> tuple[list[tuple[int, str]], list[tuple[int, str]]]:
    """Split header/footer items into (dropped, restored).

    Dropped: page numbers, and text that (with digits ignored) recurs on at least half the
    pages, minimum two. Everything else is real content the layout model mislabelled.
    """
    key = lambda t: re.sub(r"\d+", "#", norm(t))
    pages_per_key: dict[str, set[int]] = {}
    for page, text in furniture:
        pages_per_key.setdefault(key(text), set()).add(page)
    needed = max(2, math.ceil(n_pages / 2))
    dropped, restored = [], []
    for page, text in furniture:
        if not text.strip():
            continue
        repeats = len(pages_per_key[key(text)]) >= needed
        (dropped if is_page_number(text) or repeats else restored).append((page, text))
    return dropped, restored


def missing_words(page_texts: list[str], chunk_pages: list[tuple[int | None, int | None, str]],
                  dropped: list[tuple[int, str]]) -> dict[int, tuple[set[str], set[str]]]:
    """Per page: (words of its text layer, those not found in the stored text that claims the page).

    chunk_pages: (page_start, page_end, text incl. headings) per stored chunk.
    dropped: furniture that was legitimately dropped (its words are not counted as missing).
    """
    out = {}
    for p, ref_text in enumerate(page_texts, 1):
        ref = words(ref_text)
        if not ref:
            continue
        have: set[str] = set()
        for start, end, text in chunk_pages:
            if start is not None and start - 1 <= p <= (end or start) + 1:  # chunks spanning a page break
                have |= words(text)
        for page, text in dropped:
            if page == p:
                have |= words(text)
        out[p] = (ref, ref - have)
    return out


def page_coverage(page_texts: list[str], chunk_pages: list[tuple[int | None, int | None, str]],
                  dropped: list[tuple[int, str]]) -> list[IntegrityWarning]:
    """Compare each page's text layer with the stored text that claims that page."""
    warnings = []
    for p, (ref, missing) in missing_words(page_texts, chunk_pages, dropped).items():
        coverage = 1 - len(missing) / len(ref)
        if coverage < COVERAGE_THRESHOLD and len(missing) >= MIN_MISSING_WORDS:
            warnings.append(IntegrityWarning(p, "document.page_coverage_low",
                                    f"{coverage:.1%} of the page's words found in stored text; {len(missing)} missing"))
    return warnings


def lines_with(page_text: str, missing: set[str]) -> str:
    """The text-layer lines of a page that contain any of the missing words, in reading order.

    Used to recover text the layout or table model dropped (e.g. table cells it couldn't place):
    the lines come straight from the PDF's text layer, so nothing is invented or reworded.
    """
    keep = [line.strip() for line in page_text.splitlines() if line.strip() and words(line) & missing]
    return "\n".join(dict.fromkeys(keep))  # drop repeated lines, keep order


# A line counts for the reading-order check with this many words: shorter ones ("vendeur.") can be anywhere.
MIN_LINE_WORDS = limits.integrity.order_line_words
# A list's number or bullet at the start of a line: the layout keeps it apart from the item's text.
_LIST_MARK = re.compile(r"^\s*(?:\(?\d{1,3}[.)]|[-•–·*])\s+")


def _sequence(text: str) -> str:
    """The words of a text, in order, one space apart, padded: so a line is found in a paragraph word for word."""
    return " " + " ".join(re.findall(r"\w+", norm(text))) + " "


@dataclass
class Move:
    """Lines of the text layer the layout put in the wrong paragraph (``misplaced_lines``): from paragraph
    ``source`` to paragraph ``target``, next to the target's line ``anchor`` (after it, or before it when ``before``)."""

    source: int
    target: int
    lines: list[int]
    anchor: int
    before: bool = False


Box = tuple[float, float, float, float]  # left, bottom, right, top, in PDF points (y up)


def _within(run: list[Box], block: list[Box]) -> bool:
    """Whether lines are drawn in a block of lines: in its column (their widths overlap by half the narrower at least)
    and within its height give or take one line."""
    left, right = min(b[0] for b in run), max(b[2] for b in run)
    b_left, b_right = min(b[0] for b in block), max(b[2] for b in block)
    overlap = min(right, b_right) - max(left, b_left)
    if overlap < 0.5 * min(right - left, b_right - b_left):
        return False
    line = max(b[3] - b[1] for b in [*run, *block])
    return min(b[1] for b in run) >= min(b[1] for b in block) - 1.5 * line and \
        max(b[3] for b in run) <= max(b[3] for b in block) + 1.5 * line


def misplaced_lines(page_text: str, boxes: list[Box | None], paragraphs: list[str]) -> list[Move]:
    """Lines the layout put in the wrong paragraph of a page (suveryn-tracker#349: a buyers' line inside the sellers'
    paragraph), found against the PDF's own text (``page_text``, the text layer, one line per line) and where each
    line is drawn (``boxes``, one per line or None).

    A paragraph should hold a run of lines that are next to each other in the text layer. One holding a second run,
    with another paragraph's line between, has had lines glued in. The run it holds most of stays; another run moves
    to the paragraph whose line it follows (or precedes) in the text layer, put right after the line just before it
    in the PDF (or before the line just after it), which that paragraph must hold; and only when it is drawn in that
    paragraph's block, below (or above) that line: the text layer is in the order the PDF was made, which is not
    always the reading order (a margin note stored mid-paragraph), and only where the page's geometry agrees is it
    taken as the order. Only lines of some length held by exactly one paragraph count: a deed repeats its
    boilerplate word for word, and a line found twice, or nowhere (a header the layout dropped), proves nothing.
    ``paragraphs`` are every paragraph with text on the page, those that run on from or to another page too."""
    lines = [_sequence(_LIST_MARK.sub("", line.replace("\ufffe", ""))) for line in page_text.splitlines()]
    if len(lines) != len(boxes):
        return []  # positions that don't match the lines: nothing can be said
    haves = [_sequence(p) for p in paragraphs]
    owner: dict[int, int] = {}  # line -> the one paragraph that holds it
    for i, line in enumerate(lines):
        if len(line.split()) >= MIN_LINE_WORDS and lines.count(line) == 1:
            holders = [j for j, have in enumerate(haves) if line in have]
            if len(holders) == 1:
                owner[i] = holders[0]
    moves: list[Move] = []
    for j in sorted(set(owner.values())):
        mine = sorted(i for i, o in owner.items() if o == j)
        runs: list[list[int]] = [[mine[0]]]
        for a, b in zip(mine, mine[1:]):
            if any(o != j for i, o in owner.items() if a < i < b):
                runs.append([])
            runs[-1].append(b)
        if len(runs) < 2:
            continue
        main = max(runs, key=len)
        for run in (r for r in runs if r is not main):
            after = run[0] > main[0]
            near = [i for i, o in owner.items() if o != j and (i < run[0] if after else i > run[-1])]
            anchor = run[0] - 1 if after else run[-1] + 1  # the line right before (after) the run in the PDF
            if not near or not 0 <= anchor < len(lines):
                continue
            k = owner[max(near) if after else min(near)]
            block = sorted({anchor, *(i for i, o in owner.items() if o == k)})  # the anchor is that paragraph's too
            if lines[anchor] not in haves[k] or any(boxes[i] is None for i in [*run, *block]):
                continue
            first, last = boxes[run[0]], boxes[run[-1]]
            in_order = boxes[anchor][3] > first[3] if after else boxes[anchor][3] < last[3]
            if in_order and _within([boxes[i] for i in run], [boxes[i] for i in block]):
                moves.append(Move(j, k, run, anchor, before=not after))
    return moves


def _pattern(lines: list[str]) -> re.Pattern | None:
    """The lines' words in order, whatever stands between them (spaces, punctuation, a list's number)."""
    tokens = [t for line in lines for t in re.findall(r"\w+", _LIST_MARK.sub("", line.replace("\ufffe", "")))]
    return re.compile(r"\W*".join(map(re.escape, tokens)), re.IGNORECASE) if tokens else None


def move_lines(source: str, target: str, run: list[str], anchor: str, before: bool) -> tuple[str, str] | None:
    """The two paragraphs' texts with the ``run`` of lines taken out of ``source`` and put in ``target`` right after
    its line ``anchor`` (or before it): the paragraph's own characters, moved, nothing reworded. None when either
    can't be found exactly once, so nothing is moved on a guess."""
    taking, at = _pattern(run), _pattern([anchor])
    if taking is None or at is None or len(taking.findall(source)) != 1 or len(at.findall(target)) != 1:
        return None
    m, a = taking.search(source), at.search(target)
    moved = source[m.start():m.end()]
    rest = (source[:m.start()].rstrip() + " " + source[m.end():].lstrip()).strip()
    placed = f"{moved} {target[a.start():].lstrip()}" if before else f"{target[:a.end()].rstrip()} {moved}"
    joined = (target[:a.start()] + placed) if before else (placed + " " + target[a.end():].lstrip())
    return rest, re.sub(r" {2,}", " ", joined).strip()


def put_back(page_text: str, boxes: list[Box | None], paragraphs: list[str]) -> tuple[list[str], int]:
    """A page's paragraphs with the lines the layout misplaced moved back (``misplaced_lines``, ``move_lines``), and how
    many lines were moved. One move at a time: of the moves found, the one that leaves the fewest misplaced runs, and
    only when it leaves fewer than before (a line glued into the clause before makes both clauses look interrupted;
    moving it back mends both, moving the other way mends neither). Nothing is moved on a guess."""
    texts, moved, lines = list(paragraphs), 0, page_text.splitlines()
    for _ in range(len(lines)):
        moves = misplaced_lines(page_text, boxes, texts)
        best = None
        for m in moves:
            pair = move_lines(texts[m.source], texts[m.target], [lines[i] for i in m.lines], lines[m.anchor], m.before)
            if pair is None:
                continue
            after = texts.copy()
            after[m.source], after[m.target] = pair
            left = len(misplaced_lines(page_text, boxes, after))
            if left < len(moves) and (best is None or left < best[0]):
                best = (left, after, len(m.lines))
        if best is None:
            break
        texts, moved = best[1], moved + best[2]
    return texts, moved


# ---------------------------------------------------------------- keyword search helpers
# Words of a question that are no search term.
STOPWORDS = set(_all("search_stop_words"))


def query_terms(question: str) -> list[str]:
    """Search terms from a question: no stopwords, no words under 3 letters (numbers are kept), order kept, no duplicates."""
    seen, out = set(), []
    for t in re.findall(r"\w+", norm(question)):
        if (len(t) >= 3 or t.isdigit()) and t not in STOPWORDS and t not in seen:
            seen.add(t)
            out.append(t)
    return out
