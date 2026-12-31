"""Reading a playbook's facts from the model (suveryn-tracker#51, docs/design/playbooks.md).

A playbook run is one grounded model call (``service.ChatService.answer``) with the playbook's own
instructions instead of a question, and no history. The answer is JSON of the facts' shape
(``suveryn_playbooks.read_schema``: per value, what the documents write and the excerpts it comes from
as numbers), which the model server holds the model to by grammar. This module asks for it
(``read_playbook``: once more with a stricter reminder when the answer still can't be read, as when the
server has no grammar support) and reads it (``read_facts``): every value, plain or inside a list's
entries, becomes one ``RunFact`` named by its path (``founders[2].contribution``), with the passages it
cites and the same checks as a chat answer (``support``, ``calc.unverified_figures``), plus the check by
kind: an amount, a date or a number compared by meaning with its cited passage. A list the documents
name no entries of is one not-found fact under the list's own id, so an ask step can ask about it.
Storing runs and the checkpoint where a person confirms every fact are the gateway's
(``suveryn_api_gateway.playbooks``).

No document text is logged here: the answer and the passages are document text. The log says only how many of
a read's searches were left out, when any are (``search_for``).
"""

from __future__ import annotations

import asyncio
import logging
import re
import unicodedata
from functools import lru_cache
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError
from suveryn_playbooks import Playbook, entry, read_schema
from suveryn_playbooks.paths import MAX_ENTRIES, root


from .schemas import MAX_SEARCH_CHARS, MAX_SEARCHES, Answer, ChatMessage, ChatRequest, ChatResponse, Citation, PassageContext
from .grounding import PLAIN_INSTRUCTIONS
from .language import any_of, words
from .lines import apart
from .marking import _utf16, cited_style, marks
from .identifiers import valid
from .said import theirs
from .support import _dates, _figures, citation_issues, unverified_figures
from .values import Style, as_date, as_number, first_amount, numbers_in
from suveryn_limits import limits

MAX_VALUE = limits.facts.value_chars
READ_TOKENS = limits.facts.read_answer_tokens
STRICTER = ("\n\nYour previous answer could not be read as the JSON object described. Answer with that JSON object only: "
            "every fact id as a key, exactly as written, each with \"value\" and \"sources\"; a list as an array of entries. "
            "No text, no code fence, nothing before or after the object.")


class Unreadable(Exception):
    """The model's answer wasn't the JSON object asked for, also when asked a second time."""


# Why a person has to look at a value: it gives no date, amount or number as such, an amount is approximate, a number
# can't be right in its form (``identifiers``), or sūveryn worked the value out from another fact. The one list of these (``RunFact.needs``).
Needs = Literal["not_a_date", "not_an_amount", "not_a_number", "approximate", "invalid_number", "computed"]


class _WorkedOut(Answer):
    """How a value was worked out from another fact (``terms``; board P01): ``written``, the value as the documents
    write it; ``from``, the fact it was worked out from."""

    model_config = ConfigDict(json_schema_serialization_defaults_required=True, serialize_by_alias=True, validate_by_name=True,
                              validate_by_alias=True)
    written: str
    from_: str = Field(alias="from")


class TermComputed(_WorkedOut):
    """A date worked out from a term (``terms.work_out``): counted from ``base`` (ISO), ``amount`` ``unit`` ``direction``,
    giving ``date`` (ISO); for working days, ``calendar``, the pack's calendar by its name per language. ``kind`` is
    "term" (a value worked out before kinds were said has none: read as a term)."""

    kind: Literal["term"] = "term"
    base: str
    date: str
    amount: int
    unit: Literal["day", "week", "month", "year", "workday"]
    direction: Literal["after", "before"]
    calendar: dict[str, str] | None = None


class ShareComputed(_WorkedOut):
    """An amount worked out as a share of another (``terms.work_out_share``): ``percent`` of ``of``, giving ``amount``
    (decimal strings)."""

    kind: Literal["share"]
    percent: str
    of: str
    amount: str


Computed = TermComputed | ShareComputed
_COMPUTED: TypeAdapter[Computed] = TypeAdapter(Computed)


def computed_or_none(kept: object) -> Computed | None:
    """How a value was worked out, as it was kept with it. One kept in a shape this doesn't read says nothing more:
    the value itself stands, and a person checks it as any (never a run that can't be opened)."""
    if kept is None or isinstance(kept, (TermComputed, ShareComputed)):
        return kept
    try:
        return _COMPUTED.validate_python(kept)
    except ValidationError:
        return None


class FactCitation(Answer):
    """A passage a fact was read from: enough to show it later, also after the document is deleted."""

    n: int
    document_id: str
    filename: str
    page: int | None = None
    location: str | None = None
    text: str
    context: PassageContext | None = None  # the text around it on its page, for the source panel (board P02)
    decimals: Style = None               # how the documents read with it write decimals, as the checks read it
    # What the source panel marks (``marked``): the sentences of ``text`` the fact rests on, and in them the fact
    # itself however the passage writes it. [start, end) in UTF-16 code units, as ``SupportSpan``. Not stored.
    ranges: list[tuple[int, int]] = Field(default_factory=list)
    facts: list[tuple[int, int]] = Field(default_factory=list)


class FactAlternative(Answer):
    """A later document's reading that differs from what a person confirmed (or answered): shown beside it until a
    person chooses at the checkpoint; the confirmed value stands meanwhile (decision of 10 November 2026)."""
    value: str
    citations: list[FactCitation] = Field(default_factory=list)


class RunFact(Answer):
    id: str
    value: str = ""                      # as the model read it, copied from the documents
    citations: list[FactCitation] = Field(default_factory=list)
    issues: list[str] = Field(default_factory=list)   # figures, dates or names not in the cited passages
    found: bool = True                   # False: the model said the documents don't contain it
    confirmed: str | None = None         # what the person confirmed (a correction, the value, or "")
    source: Literal["document", "person", "none"] = "document"   # where ``value`` came from: the documents, a person's answer, nowhere
    by: str | None = None                # for a person's value: who gave it (an answer or a correction in the conversation)
    was: str | None = None               # for a correction of a value read from the documents: the value as read
    at: datetime | None = None           # for a person's value: when it was given
    # A date, an amount or a number the value doesn't give as one ("uiterlijk vier maanden na de ondertekening"): a
    # person works it out and checks it (``not_a_date``, ``not_an_amount``, ``not_a_number``; decision, 1 November
    # 2026: *Kijk na* by meaning); an amount the document gives as approximate ("ongeveer € 450.000": ``approximate``).
    needs: Needs | None = None
    # A value worked out from another fact (``terms``; board P01): ``needs`` is "computed", ``value`` as worked out, and
    # this how: a date from a term, or an amount as a share of another.
    computed: Computed | None = None
    # A document added later reads this fact differently from what is confirmed: both are shown, a person chooses.
    alternative: FactAlternative | None = None


_MARKER = re.compile(r"\[(\d{1,3})\]")
_FENCE = re.compile(r"^```[a-zA-Z]*\s*|\s*```$")
_NOT_FOUND = re.compile(r"^\s*(-|—|" + any_of(words("not_found"), space=" ") + r")\s*\.?\s*$", re.IGNORECASE)


def read_facts(playbook: Playbook, response: ChatResponse, filenames: dict[str, str],
               fact_ids: set[str] | None = None) -> list[RunFact] | None:
    """The facts in the model's answer, one ``RunFact`` per value in the playbook's order (a list's
    entries in the order given, each field a fact of its own, named by path); None if the answer
    isn't the JSON object asked for (``error: unreadable_answer``). ``fact_ids``: the read step's
    facts; None for all.

    Each value's checks: ``citation_issues`` on the value with its sources as markers (a figure, date or
    name that is in a passage but not the cited one); ``unverified_figures`` (a figure in no passage at
    all: made up or worked out); and the check by kind (``_by_meaning``). A value the model writes as
    "not found" in words, or empty, is not found. Sources the model names that don't exist are
    dropped; a value with no valid source is kept, uncited, for the person to see."""
    data = _json_object(response.answer)
    if data is None:
        return None
    facts = [f for f in playbook.facts if fact_ids is None or f.id in fact_ids]
    if sum(1 for f in facts if f.id in data) < max(1, len(facts) // 2):
        return None  # a JSON object, but not the one asked for
    citations = response.citations
    source = apart(c.text for c in citations)
    style = cited_style(citations)
    out: list[RunFact] = []
    for f in facts:
        raw = data.get(f.id)
        if f.kind != "list":
            out.append(_leaf(f.id, f.leaf_kind, raw, citations, filenames, source, style, f.options, f.format))
            continue
        entries = raw if isinstance(raw, list) else []
        if not entries:
            out.append(RunFact(id=f.id, found=False, source="none"))  # the list as a whole: the documents name none
            continue
        for i, item in enumerate(entries[:MAX_ENTRIES], 1):
            if f.fields:
                record = item if isinstance(item, dict) else {}
                for x in f.fields:
                    out.append(_leaf(entry(f.id, i, x.id), x.kind, record.get(x.id), citations, filenames, source, style,
                                      form=x.format))
            else:
                out.append(_leaf(entry(f.id, i), f.item_kind, item, citations, filenames, source, style))
    return work_out_terms(playbook, out)


def work_out_terms(playbook: Playbook, facts: list[RunFact]) -> list[RunFact]:
    """Values worked out from another fact (``terms``; board P01): a date written as a term ("binnen vier maanden na
    de ondertekening", "binnen tien werkdagen na …", on the pack's calendar) from the date the playbook says it counts
    from (``counts_from``), and an amount written as a percentage ("tien procent van de koopprijs") of the amount it
    is a share of (``share_of``), when that fact was read as such. The fact stays under *Check* (``needs: computed``)
    until a person confirms it; otherwise it stays as written (``not_a_date``, ``not_an_amount``)."""
    from .terms import work_out, work_out_share
    by_id = {f.id: f for f in facts}
    out = []
    for f in facts:
        spec = playbook.leaf(f.id)
        done, source = None, ""
        if spec is not None and spec.counts_from and f.needs == "not_a_date":
            base = by_id.get(spec.counts_from)
            if base is not None and base.found and base.needs is None:
                done, source = work_out(f.value, as_date(base.value), playbook.calendar), spec.counts_from
        elif spec is not None and spec.share_of and f.needs == "not_an_amount":
            base = by_id.get(spec.share_of)
            if base is not None and base.found and base.needs is None:
                done, source = work_out_share(f.value, base.value), spec.share_of
        if done is not None:
            value, how = done
            f = f.model_copy(update={"value": value, "needs": "computed",
                                     "computed": _COMPUTED.validate_python({"written": f.value, "from": source, **how})})
        out.append(f)
    return out


def _json_object(answer: str) -> dict | None:
    """The one JSON object in the answer: as is, or inside a code fence, or the outermost braces of
    text around it (a server without grammar support lets the model add words)."""
    import json
    text = answer.strip()
    for candidate in (text, _FENCE.sub("", text).strip()):
        try:
            d = json.loads(candidate)
            if isinstance(d, dict):
                return d
        except ValueError:
            pass
    a, b = text.find("{"), text.rfind("}")
    if 0 <= a < b:
        try:
            d = json.loads(text[a:b + 1])
            return d if isinstance(d, dict) else None
        except ValueError:
            return None
    return None


def _leaf(path: str, kind: str, raw: object, citations: list[Citation], filenames: dict[str, str], source: str, style: Style,
          options: tuple[str, ...] = (), form: str = "") -> RunFact:
    """One value as the model gave it -> the fact, cited and checked. A choice is one of its options, as the
    schema holds the model to; anything else (a server without grammar support) is not found."""
    if isinstance(raw, dict):
        value, sources = raw.get("value"), raw.get("sources")
    else:
        value, sources = raw, []  # a bare value: tolerated, uncited
    value = str(value).strip() if value is not None and not isinstance(value, (dict, list)) else ""
    numbers = [int(n) for n in (sources if isinstance(sources, list) else []) if isinstance(n, int) and 0 < n <= len(citations)]
    numbers += _valid(value, len(citations))  # markers the model wrote in the value count too
    numbers = list(dict.fromkeys(numbers))
    value = _MARKER.sub("", value).strip(" *_")
    if not value or _NOT_FOUND.match(value):
        return RunFact(id=path, found=False, source="none")
    if kind == "choice":
        value = _option(value, options)
        if value is None:
            return RunFact(id=path, found=False, source="none")
        return RunFact(id=path, value=value, citations=[_cite(n, citations[n - 1], filenames, style) for n in numbers], found=True, source="document")
    cited = [_cite(n, citations[n - 1], filenames, style) for n in numbers]
    issues: list[str] = []
    if cited:
        claim = value + " " + "".join(f"[{n}]" for n in numbers)
        issues = [i.item for i in citation_issues(claim, citations, [])]
    issues += [u for u in unverified_figures(value, [], source, style=style) if u not in issues]
    needs = None
    if kind in ("amount", "date", "number"):
        needs, issue = _by_meaning(kind, value, [c.text for c in cited], style)
        if issue and not any(i in value for i in issues):  # unless the check already named its figure or date
            issues.append(issue)
    if form and valid(form, value) is False:
        needs = "invalid_number"  # it can't be right in its form: a typo, or a scan's misreading (``identifiers``)
    # a value is kept to MAX_VALUE characters: a fact is a line, not a page; what is cut is still in the passage
    return RunFact(id=path, value=value[:MAX_VALUE], citations=cited, issues=list(dict.fromkeys(issues)), found=True,
                   source="document", needs=needs)


def _by_meaning(kind: str, value: str, passages: list[str], style: Style) -> tuple[str | None, str | None]:
    """A fact of kind amount, date or number compared by what it means, not how it is spelled (decision,
    1 November 2026): "26.800 euro" against "zesentwintigduizend achthonderd euro" agrees; "28.600 euro"
    doesn't (an issue, the value as written); a value that gives no date, amount or number at all ("vier
    maanden na de ondertekening") needs a person to work it out (``needs``). Without cited passages
    nothing is compared. A number is any figure, short ones included ("3 aandelen"), which the chat's
    figure check skips as too ambiguous; here the playbook asked for a count."""
    if kind == "date":
        d = as_date(value)
        if d is None:
            return "not_a_date", None
        if passages and not any(d in _dates(p) for p in passages):
            return None, value
        return None, None
    if kind == "number":
        n = as_number(value, style)
        if n is None:
            return "not_a_number", None
        if passages and not any(n in numbers_in(p, style) for p in passages):
            return None, value
        return None, None
    found = first_amount(value, style)
    if found is None:
        return "not_an_amount", None
    approximate = "approximate" if found.approximate else None  # "ongeveer € 450.000": a person decides what it is
    if passages and not any(found.value in _figures(p, style) for p in passages):
        return approximate, value
    return approximate, None


def _option(value: str, options: tuple[str, ...]) -> str | None:
    """The option a value names: its id, as written or folded ("In kind" -> in_kind); None for anything else."""
    folded = _fold(value).replace(" ", "_")
    return next((o for o in options if o == value or o == folded), None)


def option_of(value: str, options: tuple[str, ...], labels: dict[str, str] | None = None) -> str | None:
    """A person's answer as an option: the id, or the option's label in the given words (folded)."""
    found = _option(value, options)
    if found or not labels:
        return found
    want = _fold(value)
    return next((o for o, label in labels.items() if _fold(label) == want), None)


def _fold(text: str) -> str:
    """A fact's name as the model may write it: case, accents, surrounding marks and spacing ignored."""
    text = "".join(c for c in unicodedata.normalize("NFKD", text.casefold()) if not unicodedata.combining(c))
    return re.sub(r"[\s_*`'\"()-]+", " ", text).strip()


def _valid(text: str, available: int) -> list[int]:
    return [int(n) for n in _MARKER.findall(text) if 0 < int(n) <= available]


def _cite(n: int, c: Citation, filenames: dict[str, str], style: Style = None) -> FactCitation:
    s = c.source
    return FactCitation(n=n, document_id=s.document_id if s else "", filename=filenames.get(s.document_id, "") if s else "",
                        page=s.page if s else None, location=s.location if s else None, text=c.text, context=c.context,
                        decimals=style)


def marked(fact: RunFact) -> RunFact:
    """The fact with what the source panel marks in each of its passages (``marking.marks``, as for an answer's
    claim): of the term as the agreement writes it for a worked-out value, else what a person confirmed, else the
    value as read. Worked out when a run is shown, not stored: a correction changes what is marked, and the marking
    is always the reader's of the day (decision of 10 November 2026: the browser reads no numbers of its own)."""
    claim = (fact.computed.written if fact.computed else None) or fact.confirmed or fact.value
    if not claim or not fact.citations:
        return fact
    cited = []
    for c in fact.citations:
        ranges, strong = _marks(c.text, claim, c.decimals)
        cited.append(c.model_copy(update={"ranges": list(ranges), "facts": list(strong)}))
    return fact.model_copy(update={"citations": cited})


@lru_cache(maxsize=2048)
def _marks(passage: str, claim: str, style: Style) -> tuple[tuple[tuple[int, int], ...], tuple[tuple[int, int], ...]]:
    """A run is fetched again and again while it is open: each passage is marked for a value once."""
    ranges, strong = marks(passage, claim, None, style)
    at = _utf16(passage)
    return tuple((at(a), at(z)) for a, z in ranges), tuple((at(a), at(z)) for a, z in strong)


def answer_shape(playbook: Playbook, response: ChatResponse) -> dict[str, int | str | None]:
    """What an answer that couldn't be read looked like, in counts only (it is document text): its
    length and lines, whether it parsed as JSON and how many of the playbook's facts it had as keys,
    and why the model stopped. Enough to tell a missing object from a reshaped one, and a server
    without grammar support from a model that ignored the shape."""
    d = _json_object(response.answer)
    return {"chars": len(response.answer), "lines": len(response.answer.splitlines()),
            "json": d is not None, "keys": len(d) if d else 0,
            "named_keys": sum(1 for f in playbook.facts if d and f.id in d),
            "finish": response.finish_reason, "reasoning_chars": len(response.reasoning or "")}


# A fact a read didn't find, in part (suveryn-tracker#348) or whole (#394), is asked for once more on its own: over its best passages,
# about six of the pack's, not the whole budget; so many facts at most, each one call more.
ALONE_CHARS = limits.facts.asked_alone_chars
ALONE_FACTS = limits.facts.asked_alone_facts


def search_for(playbook: Playbook, facts) -> list[str]:
    """What a read searches the documents for, when they are longer than one reading takes: one search per fact and per
    field of a list, each its question and its label in every language the pack has ("the sale price · Prijs · Prix").
    The documents' best passages for any one of them are read (``Store.best_chunks``): one search blending every fact
    matched none well, and a long agreement's opening, its parties and date, was left out (suveryn-tracker#343). The
    instructions are no search: they name no fact, and in a long file the passages that matched them best were the
    general clauses (the GPU round of 10 November 2026: a 25-page title deed filled the reading, and today's parties
    and price were not seen). At most ``MAX_SEARCHES`` searches and ``MAX_SEARCH_CHARS`` characters, as ``ChatRequest``
    takes them: a fact beyond them is still read, but not searched for, and the log says how many were left out."""
    lines: list[str] = []
    for f in facts:
        for fid, ask in ((f.id, f.ask), *((f"{f.id}.{x.id}", x.ask) for x in f.fields)):
            labels = dict.fromkeys(playbook.wording(lang).label(fid) for lang in playbook.text)
            lines.append(" · ".join([ask, *(label for label in labels if label and label != fid)]))
    out, size = [], 0
    for line in lines[:MAX_SEARCHES]:
        if size + len(line) > MAX_SEARCH_CHARS:
            break
        out.append(line)
        size += len(line)
    if len(out) < len(lines):
        logging.getLogger("suveryn.harness").warning("%s: %d of %d searches of a read left out (the limits of a request)",
                                                     playbook.id, len(lines) - len(out), len(lines))
    return out


async def read_playbook(answer: Callable[[ChatRequest], Awaitable[ChatResponse]], playbook: Playbook, filenames: dict[str, str],
                        case_id: str | None, on_retry: Callable[[int, dict], None] | None = None,
                        fact_ids: set[str] | None = None) -> tuple[list[RunFact], ChatResponse]:
    """Ask the model for the playbook's facts over the documents ``filenames`` (id -> file name) and
    read them. The request carries the answer's schema (``read_schema``), which the server enforces;
    an answer that still can't be read (no grammar support, or an object that isn't the one asked for)
    is asked for once more, with a stricter reminder (review 2026-10-17: a retry is cheaper than a
    person's); then ``Unreadable``. ``answer`` is the grounded call (the caller binds its user); its
    errors pass through. ``on_retry(attempt, shape)`` is told when an answer couldn't be read, with its
    shape (``answer_shape``: counts only). ``fact_ids``: the read step's facts; None for all.

    When the documents were longer than one reading takes (``complete`` False), the facts still not found are
    looked for again, one document at a time in the order given, searched for those facts alone
    (``follow_up``). A fact found stays as found: a later document never replaces it. A fact still not found then is
    asked for once more on its own, over its own best passages only (``ALONE_CHARS``; at most ``ALONE_FACTS``):
    one field at a time over the passages retrieved for it, as extraction over long documents is usually done
    (suveryn-tracker#348). That second ask is made after a read of whole documents too: a model can miss a fact
    that is there, and did, when the read's instructions grew longer (suveryn-tracker#394: Mistral missed an
    agreement's date 5 times in 5, and found it 5 times in 5 asked for it alone). Asking again only for the fields
    still missing is how extraction is usually made more complete (several passes for recall, LangExtract's
    ``extraction_passes``; retries for the failed fields only). The response returned is the first one (what was
    read in part, or whole), with the passages addressing an AI of every call."""
    wanted = {f.id for f in playbook.facts if fact_ids is None or f.id in fact_ids}
    facts, response = await _read_once(answer, playbook, filenames, case_id, on_retry, wanted)
    suspicious = bool(response.instruction_like_sources)
    # one document at a time only when they were read in part: read whole, each was already read in full
    for document_id, name in (filenames.items() if response.complete is False else ()):
        missing = {f.id for f in facts if not f.found and "[" not in f.id and "." not in f.id}
        if not missing:
            break
        more, extra = await _read_once(answer, playbook, {document_id: name}, case_id, on_retry, missing)
        found = {root(f.id) for f in more if f.found}
        facts = [f for f in facts if root(f.id) not in found] + [f for f in more if root(f.id) in found]
        suspicious = suspicious or bool(extra.instruction_like_sources)
    missing = [f.id for f in playbook.facts if f.id in wanted and not any(g.found and root(g.id) == f.id for g in facts)]
    if len(missing) > ALONE_FACTS:
        logging.getLogger("suveryn.harness").info("%s: %d facts not asked for on their own (at most %d)", playbook.id,
                                                  len(missing) - ALONE_FACTS, ALONE_FACTS)
    for fid in missing[:ALONE_FACTS]:
        try:
            more, extra = await _read_once(answer, playbook, filenames, case_id, on_retry, {fid}, ALONE_CHARS)
        except Unreadable:  # a second chance, not a new failure: the fact stays not found, the facts read stand
            logging.getLogger("suveryn.harness").warning("%s: a fact asked for on its own: answer unreadable", playbook.id)
            continue
        if any(f.found for f in more):
            facts = [f for f in facts if root(f.id) != fid] + more
        suspicious = suspicious or bool(extra.instruction_like_sources)
    order = {f.id: i for i, f in enumerate(playbook.facts)}
    facts.sort(key=lambda f: order.get(root(f.id), len(order)))  # the playbook's order, entries in theirs (a stable sort)
    facts = work_out_terms(playbook, facts)  # a term and its date found in different calls (suveryn-tracker#343)
    if suspicious and not response.instruction_like_sources:
        response = response.model_copy(update={"instruction_like_sources": [0]})  # a later call's: shown as one warning
    return facts, response


async def _read_once(answer, playbook: Playbook, filenames: dict[str, str], case_id: str | None, on_retry, wanted: set[str],
                     excerpt_chars: int | None = None) -> tuple[list[RunFact], ChatResponse]:
    """One read: asked, and asked once more with a stricter reminder when the answer can't be read. ``excerpt_chars``:
    the documents' text to give, when less than the whole-document budget (``ChatRequest.excerpt_chars``)."""
    facts = tuple(f for f in playbook.facts if f.id in wanted)
    schema = read_schema(facts)
    only = "" if len(facts) == len(playbook.facts) else "\n\nThis time only these facts, as keys: " + ", ".join(f.id for f in facts) + "."
    brief = playbook.instructions_for(facts)
    for attempt, instructions in enumerate((brief + only, brief + only + STRICTER)):
        req = ChatRequest(messages=[ChatMessage(role="user", content=instructions)], document_ids=list(filenames),
                          case_id=case_id, max_tokens=READ_TOKENS, json_schema=schema, search=search_for(playbook, facts),
                          excerpt_chars=excerpt_chars)
        response = await answer(req)
        # in a worker thread, as the checks may load the name recogniser (service.py)
        facts_read = await asyncio.to_thread(read_facts, playbook, response, filenames,
                                             None if len(facts) == len(playbook.facts) else wanted)
        if facts_read is not None:
            return facts_read, response
        if on_retry is not None:
            on_retry(attempt + 1, answer_shape(playbook, response))
    raise Unreadable


# ------------------------------------------------------------------ answers in words (docs/design/playbooks.md, "The chat UI")

MAP_TOKENS = limits.facts.words_answer_tokens

MAP_INSTRUCTIONS = """A person answered in their own words about facts for a file. Say which of the facts below their
words give a value for, and the value, copied as they wrote it (a date, an amount, a name, a number).

The facts (id: label, and the value as it stands now, if any):
{facts}

The person wrote:
<<<
{text}
>>>

Answer with a JSON object, {{"facts": [...]}}: in its list one object per fact the person gives a value for, as
{{"fact": <id>, "value": <value>}}, using only the ids above.
Copy the whole value from their words. Never add to it, and never copy the value as it stands now.
For a fact that is a choice, the value is the id of the option their words mean, from its list, even when
that option is "none" (for example {{"fact": "trusted_person", "value": "none"}} for "no trusted person").
A fact the person says is not known yet, or will follow later, is not a value: leave it out.
If their words give no value for any of the facts, answer with an empty list: {{"facts": []}}. Nothing else."""


def map_prompt(labels: dict[str, str], current: dict[str, str], text: str,
               choices: dict[str, dict[str, str]] | None = None) -> str:
    """The mapping's prompt. A choice fact lists its options (id = words), so "kosteloos" can be placed as
    ``unpaid``: with the label alone the model had nothing to place it on (the GPU round's playbook runs,
    5 November 2026: the care mandate's pay and trusted person, answered in words, couldn't be placed)."""
    def line(fid: str, label: str) -> str:
        options = (choices or {}).get(fid)
        listed = f" (a choice; options: {'; '.join(f'{o} = {w}' for o, w in options.items())})" if options else ""
        return f"- {fid}: {label}{listed}" + (f" (now: {current[fid]})" if current.get(fid) else "")
    facts = "\n".join(line(fid, label) for fid, label in labels.items())
    return MAP_INSTRUCTIONS.format(facts=facts, text=text.replace(">>>", "> > >"))


def map_schema(labels: dict[str, str], choices: dict[str, dict[str, str]] | None = None) -> dict:
    """The mapping's form, to which the model server holds the reply: a list of facts asked for, each with its value; a
    choice's is one of its options. A list, not an object with a key per fact: the server's grammar writes an object's
    keys in the schema's order only, and a person names facts in their own. A value has no longest length here, as the
    reply's own bounds it (``MAP_TOKENS``).

    The list stands in an object, as OpenAI's structured outputs ask of a form's outermost level. Held to a bare list,
    Qwen4 placed 0 of 30 values (31 December 2026, suveryn-tracker#439): it would open its reply with a code fence, which
    the form doesn't allow, and its next likeliest reply was ``[]`` (its token probabilities on the same prompt)."""
    def item(facts: list[str], value: dict) -> dict:
        return {"type": "object", "properties": {"fact": {"enum": facts}, "value": value},
                "required": ["fact", "value"], "additionalProperties": False}
    plain = [fid for fid in labels if not (choices or {}).get(fid)]
    items = [item(plain, {"type": "string"})] if plain else []
    items += [item([fid], {"enum": list(options)}) for fid, options in (choices or {}).items() if fid in labels and options]
    return {"type": "object", "properties": {"facts": {"type": "array", "items": {"anyOf": items}, "maxItems": len(labels)}},
            "required": ["facts"], "additionalProperties": False}


class _Placed(BaseModel):
    model_config = ConfigDict(strict=True)

    fact: str
    value: str


class _Mapping(BaseModel):
    model_config = ConfigDict(strict=True)

    facts: list[_Placed]


def read_mapping(answer: str, labels: dict[str, str], choices: dict[str, dict[str, str]] | None = None) -> dict[str, str]:
    """The reply's values, only for the facts asked about. A reply in any other form places nothing rather than
    something wrong. A choice's option id is a value even when it reads as "nothing" (the trusted person's option
    ``none``)."""
    try:
        placed = _Mapping.model_validate_json(_FENCE.sub("", answer.strip())).facts
    except ValidationError:
        return {}
    out: dict[str, str] = {}
    for p in placed:
        value = p.value.strip()[:MAX_VALUE]
        if p.fact in labels and value and (value in (choices or {}).get(p.fact, {}) or not _NOT_FOUND.match(value)):
            out[p.fact] = value
    return out


@dataclass(frozen=True)
class Mapped:
    """A person's words on a playbook's facts: the values that are theirs, and those the model gave that aren't all
    in their words, which are never stored (``said``)."""

    values: dict[str, str]
    refused: dict[str, str]


# "Not known yet" in a person's words, nl, fr and en (folded: lower case, no accents): at the checkpoint the
# mapping leaves such a fact out (MAP_INSTRUCTIONS), so "Bodemattest: nog niet bekend." placed nothing and got
# "that couldn't be placed" (VM regression 03c8f74, finding 8).
_UNKNOWN_WORDS = re.compile(r"\b" + any_of(words("not_known_yet"), space=" ") + r"\b")


def said_unknown(text: str, labels: dict[str, str]) -> list[str]:
    """The facts (ids) a person names by their label and says are not known yet, in the order of ``labels``:
    "Bodemattest: nog niet bekend." -> ["soil_certificate"]. Empty when the words say nothing of the kind, or
    name no fact."""
    t = _fold(text)
    if not _UNKNOWN_WORDS.search(t):
        return []
    return [fid for fid, label in labels.items() if label.strip() and _fold(label) in t]


async def map_answer(answer: Callable[[ChatRequest], Awaitable[ChatResponse]], labels: dict[str, str], current: dict[str, str],
                     text: str, choices: dict[str, dict[str, str]] | None = None,
                     kinds: dict[str, str] | None = None) -> tuple[Mapped, ChatResponse]:
    """A person's answer in words, mapped to the facts ``labels`` (id -> label) by one plain model call
    (no documents), its reply held to a form (``map_schema``). A value is theirs only when all of it is in their words
    (``said.theirs``; ``kinds``: a fact's kind); an option can't be checked so, as it is the model's reading of them. What the
    model can't place stays out; the caller then asks again in words (decision, 31 October 2026). ``answer`` is the
    call (the caller binds its user). ``choices``: for a choice fact, its options (id -> words in the run's language)."""
    # its own system message, the plain one: no question's language is said (suveryn-tracker#371), as a person's words
    # are copied as they wrote them
    req = ChatRequest(messages=[ChatMessage(role="system", content=PLAIN_INSTRUCTIONS),
                                ChatMessage(role="user", content=map_prompt(labels, current, text, choices))],
                      max_tokens=MAP_TOKENS, json_schema=map_schema(labels, choices))
    response = await answer(req)
    placed = read_mapping(response.answer, labels, choices)
    options = {fid: v for fid, v in placed.items() if fid in (choices or {})}
    written = await asyncio.to_thread(theirs, {fid: v for fid, v in placed.items() if fid not in options}, text, kinds or {})
    values = {fid: v for fid, v in placed.items() if fid in options or fid in written}
    return Mapped(values, {fid: v for fid, v in placed.items() if fid not in values}), response
