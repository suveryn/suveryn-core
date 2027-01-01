"""The limits register, a package below every other so that each can read it: every number in sūveryn that bounds something (a size, a count, a time, a budget), known here
(the handbook's principle 6; the founder's decision of 23 December 2026, suveryn-tracker#187).

    from suveryn_limits import limits
    KEEP = limits.pool.kept_per_free_slot_tokens

Each limit is a field of its area's model (pydantic, as the rest of the server's shapes are): typed, with what it
bounds and where its value comes from (``a_limit``). A name ends in its unit (``UNITS``), so it says what is counted.
Code reads a limit here and never types the number.

Not here: what describes one model (its pool, slots and limit per request: ``models/manifest.json``). A setting an
office or an installer can give (``SUVERYN_*``) is read where it always was; where it is a number that bounds
something, its default is a limit here.

The chat UI reads the same limits: ``python -m suveryn_limits`` writes them to ``packages/limits/limits.json``,
from which its ``npm run generate`` writes ``src/generated/limits.ts``. The screen's own limits (the ``screen`` area)
live here too, so there is one register.

Also not here, each for its reason: a fact of a file format or of a method (``tests/test_limits.py`` lists them);
a series or a scale (the waits between tries to reach the database, the steps of a usage chart, the periods an office may keep a case); how long the
screen shows a passing sign or waits between two looks at a job; the sizes of the small in-memory caches
(``lru_cache``); and the shapes the messages module checks a failure's fields by, as the appliance reads that module
with the standard library only.

Nor a fact of a method written as a cut: the twelve bytes an AES-GCM seal starts with, the 1,024 bytes HTML gives
its character set in, the sixteen characters of a picture's version tag.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

# What a limit counts: the end of its name.
UNITS = ("tokens", "chars", "seconds", "passages", "messages", "tries", "chars_per_token", "documents", "share", "times", "places", "facts", "bytes", "uploads", "entries", "pixels", "dpi", "cells", "levels", "parts", "words", "repairs", "sentences", "searches", "days", "ms", "users", "events", "sessions", "keys", "runs", "turns", "results", "references", "oclock", "rows", "conversations", "cases", "hours", "per_million", "pages", "requests", "months", "steps", "types", "options", "fields", "sources", "lines", "year")
FILE = Path(__file__).resolve().parents[2] / "limits.json"  # for the chat UI's generator; kept in the repository
# The web setup's field lengths, for the setup screen and the appliance's setup service; kept in the repository
SETUP_FILE = Path(__file__).resolve().parents[3] / "harness" / "src" / "suveryn_harness" / "setup-limits.json"


def a_limit(value: int | float, bounds: str, origin: str):
    """A limit: its value, what it bounds, and where the value comes from (measured: when and on what; chosen: why)."""
    return Field(default=value, description=bounds, json_schema_extra={"origin": origin})


class Area(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Pool(Area):
    """The model server's shared cache, shared out by the load (``pool.py``)."""

    kept_per_free_slot_tokens: int = a_limit(
        20_480, "Tokens of the model server's cache kept free for each slot still free beside a request, so that a "
        "question asked while others are at work reads as much as a question read before the pool (about 48,000 "
        "characters of passages and its answer).",
        "Measured on 23 December 2026 (suveryn-tracker#187, broad questions on long documents): with 8,192 a busy "
        "question found 49% of what it should list, against 64% before the pool; the founder chose the larger room, "
        "and that a fourth or fifth person waits more often.")
    playbook_wait_seconds: int = a_limit(
        600, "The longest a playbook's read waits for its share of the pool before its run fails as run.too_many.",
        "Chosen: well under the half hour after which a silent run is taken for interrupted.")
    stop_hold_seconds: float = a_limit(
        3.0, "How long a stopped request's share is still held: the model server works on it until it notices the closed "
        "connection.",
        "Measured on 23 December 2026 (llama.cpp b13171): the slot was free 0 to 0.9 s after the stop on a CPU, 0.05 to "
        "0.8 s on an L40S with Qwen4; three times that.")


class Fit(Area):
    """Making a request fit its share (``llm.fit``, ``service._retrieve``)."""

    margin_tokens: int = a_limit(
        512, "Tokens kept free beyond a request's counted prompt and answer, for the words added when a question is asked "
        "once more; it isn't asked when they need more.", "Chosen: those words are a few hundred characters.")
    smaller_read_tries: int = a_limit(
        3, "How many times a request too long for its share has its passages taken again in a smaller budget.",
        "Chosen: each try is a search and a count.")
    fewest_read_chars: int = a_limit(
        4000, "The smallest budget of passages a request is cut down to; below it, the request is too long.",
        "Chosen: a few passages; fewer can't answer.")
    estimate_chars_per_token: float = a_limit(
        3.0, "Characters of passages a token of room is taken to hold, when a request asks for its share's worth before "
        "counting.",
        "Measured: 48,000 characters of Dutch or French were about 14,000 tokens (3.4); 3 seldom needs a second search.")


class Read(Area):
    """How much of the documents a question or a playbook's read is given."""

    usual_chars: int = a_limit(
        48_000, "The documents' text a read is given: documents that fit are given whole, larger ones as their best "
        "passages.",
        "Measured in the benchmark of 2026: about 14,000 tokens, 15 to 20 pages of a deed, a slot's share of a "
        "65,536-token context for four.")
    usual_passages: int = a_limit(99, "The most passages within the usual read.", "Chosen when citation markers were two digits long.")
    largest_chars: int = a_limit(
        300_000, "The most text a read may ask for when its share of the pool has the room: a ceiling behind the model's "
        "own limit per request.", "Chosen: about four 58-page deeds; more than today's pool holds.")
    largest_passages: int = a_limit(999, "The most passages a read may hold.",
                                    "The most that three-digit citation markers can point to.")
    fewest_passages: int = a_limit(6, "The fewest passages a larger document gives.",
                                   "Measured: the right passage was in the top 3 for all 19 real-deed questions.")
    context_sentences: int = a_limit(
        2, "The sentences shown around a cited passage, on each side.",
        "The design board G11.")
    context_chars: int = a_limit(
        400, "The characters shown around a cited passage, on each side, at most.",
        "The design board G11.")


class History(Area):
    """What the model reads of a conversation before a new question (``history.py``)."""

    kept_messages: int = a_limit(40, "The most earlier messages of a conversation the model is given.", "Chosen.")
    kept_chars: int = a_limit(60_000, "The most text of earlier turns the model is given, oldest pairs first out.",
                              "Chosen: room for the question and the documents' passages within a request.")


class Request(Area):
    """A question as it is received (``schemas.ChatRequest``)."""

    chars: int = a_limit(150_000, "The most text a request's messages may hold together.",
                         "Chosen after the security review of 21 October 2026 (finding 6): a bound on what one request "
                         "can occupy.")
    documents: int = a_limit(50, "The most documents one question may be put to.",
                             "Chosen: each one is checked and searched before the answer starts.")
    schema_chars: int = a_limit(
        60_000, "The most characters the shape an answer must have (a JSON Schema) may hold.",
        "Chosen: a playbook's read schema is a few thousand.")
    searches: int = a_limit(
        64, "The most searches one request may bring: each ranks every passage of its documents.",
        "Chosen: a playbook's read has one per fact.")
    search_chars: int = a_limit(
        8000, "The most characters one search may hold.",
        "Chosen.")
    messages: int = a_limit(
        200, "The most messages one request may bring.",
        "Chosen.")
    message_chars: int = a_limit(
        100000, "The most characters one message may hold.",
        "Chosen when a model held about 25,000 tokens: more than fitted it.")
    answer_most_tokens: int = a_limit(
        8192, "The most tokens a request may ask its answer to have.",
        "Chosen.")
    excerpt_least_chars: int = a_limit(
        1000, "The fewest characters of passages a request may ask to be given.",
        "Chosen.")
    model_name_chars: int = a_limit(
        120, "The most characters the name of the model a request asks for may have.",
        "Chosen.")


class Answer(Area):
    """An answer as it is written and checked (``service.py``, ``support.py``, ``calc.py``)."""

    meaning_wait_seconds: float = a_limit(
        3.0, "The longest marking by meaning waits for the embedding model (busy reading a document, say); after it, an answer's sources are marked by their words only.",
        "Chosen: the answer isn't held up.")
    calculation_chars: int = a_limit(
        300, "The longest calculation the model may ask the calculator for.",
        "Chosen: no calculation is that long.")
    written_out_chars: int = a_limit(
        2000, "The longest a calculation may be with the earlier ones it names written out.",
        "Chosen (suveryn-tracker#403): a few steps of the longest calculation.")
    calculator_seconds: int = a_limit(
        20, "The longest LibreOffice may take for one calculation; then the calculator is said not to work.",
        "Chosen (suveryn-tracker#403): one takes well under a second; the rest is a busy machine.")
    calculator_figure_chars: int = a_limit(
        15, "The digits the calculator keeps of a number; a calculation that needs more is refused.",
        "What a spreadsheet keeps (an IEEE 754 double): amounts up to 9.999.999.999.999,99.")
    calculation_tries: int = a_limit(
        4, "How many times in one answer the model may turn to the calculator; then it writes its answer.",
        "Chosen (suveryn-tracker#403): one is usual; the rest leave room for a calculation refused and asked again.")
    calculator_requests: int = a_limit(
        8, "The most calculations the model may ask for in one turn.",
        "Chosen (suveryn-tracker#403): an overview's totals.")
    least_after_calculating_tokens: int = a_limit(
        256, "The least room for an answer after its calculations: with less, the calculations themselves end it.",
        "Chosen (suveryn-tracker#403): a few sentences.")
    telling_figure_chars: int = a_limit(
        3, "The digits a number in an answer needs to be taken for a calculation's result: fewer is more often an article, a plot or a count.",
        "Chosen (suveryn-tracker#403).")
    calculator_turn_tokens: int = a_limit(
        64, "What one call to the calculator, or its result, is taken to add around its text when it can't be counted.",
        "Chosen (suveryn-tracker#403): the two models' templates add some 40.")
    fine_decimal_places: int = a_limit(
        4, "The most decimals of a root, a sine or a logarithm under 10.",
        "Chosen (suveryn-tracker#403): what a table of sines gives.")
    product_decimal_places: int = a_limit(
        6, "The most decimal places a product is shown with.",
        "Chosen: beyond it, a product's exact decimals say nothing a reader uses.")
    shortest_name_chars: int = a_limit(
        3, "A word shorter than this is never checked as a name.",
        "Chosen: initials and particles are shorter.")
    defined_term_share: float = a_limit(
        0.3, "The share of a capitalised word's uses that must follow an article for it to be a defined term, not a name.",
        "Chosen on the agreements of the citation benchmark.")


class Thinking(Area):
    """Thinking before answering (*Thorough*, ``thinking.py``)."""

    budget_tokens: int = a_limit(
        4096, "The tokens the model may think before it answers; the model server ends the reasoning there.",
        "Measured on 6 December 2026 (suveryn-tracker#320: 4,096, 8,192 and 16,384 tokens): Qwen reasons in about this many, and a longer wait gave no better answer.")
    slack_tokens: int = a_limit(
        256, "Tokens on top of the thinking budget for the server's closing sentence and end tag; past both with no answer, the harness stops the reasoning itself.",
        "Chosen: that sentence and tag are far shorter.")


class Language(Area):
    """Telling which language a text is written in (``language.py``)."""

    sure_share: float = a_limit(
        0.9, "The confidence the language detector must reach for a text with none of a language's short words.",
        "Measured on short questions: one clear word scores 0.99, an abbreviation 0.57.")
    mixed_times: int = a_limit(
        3, "How many times another language's short words must outnumber the chosen one's for a text to count as mixed.",
        "Chosen.")
    main_share: float = a_limit(
        0.7, "The share of a document's clear text one language must hold to be its language; less is mixed.",
        "Chosen.")
    clear_share: float = a_limit(
        0.25, "The share of a document's text that must be clear for its content to say its language; else its file name does.",
        "Chosen.")
    second_share: float = a_limit(
        0.15, "The share of its clear text a second language must hold for a document to be written in it too.",
        "Chosen.")


class Facts(Area):
    """A playbook's facts, read and checked (``facts.py``)."""

    value_chars: int = a_limit(
        2000, "The most characters one fact's value may have, as read or as confirmed.",
        "Chosen: a list of parties fits.")
    read_answer_tokens: int = a_limit(
        6144, "The room a playbook's read has for its answer: a dozen values with their sources, and a list of parties.",
        "Chosen on the deed intake's reads.")
    asked_alone_chars: int = a_limit(
        8000, "The passages given when a fact a read didn't find is asked for once more on its own.",
        "Chosen (suveryn-tracker#348): about six of the pack's passages, not the whole budget.")
    asked_alone_facts: int = a_limit(
        6, "The most facts of one read that are asked for once more on their own; each is one call more.",
        "Chosen (suveryn-tracker#348, #394).")
    words_answer_tokens: int = a_limit(
        1024, "The room the model has to place an answer given in words onto the facts.",
        "Chosen (suveryn-tracker#439): some thirty tokens per fact in the reply's form, for a list of parties in one answer.")
    beside_number_chars: int = a_limit(
        60, "How far from a number a person writes its currency, its minus sign or a half is looked for.",
        "Chosen (suveryn-tracker#439): the longest currency's name in our languages fits.")
    year_gap_chars: int = a_limit(
        12, "The most characters between a date's year and its day for them to be read as one date.",
        "Chosen: a comma, a full stop, a line or two.")
    earliest_year: int = a_limit(
        1800, "The earliest year read as a date's year.",
        "Chosen.")
    latest_year: int = a_limit(
        2100, "The latest year read as a date's year.",
        "Chosen.")


class Scan(Area):
    """Telling a scanned page from one with text (``suveryn_documents.extract``)."""

    fewest_text_chars: int = a_limit(
        50, "A page with fewer extractable characters than this is treated as a scan.",
        "Chosen.")
    image_share: float = a_limit(
        0.1, "The share of a page an image must cover for the page to be read by OCR as well.",
        "Chosen: logos, signatures and stamps cover 1 to 5% of an A4 page; a pasted-in scan far more.")


class Integrity(Area):
    """Checking that what was stored is what the page says (``suveryn_rag.integrity``)."""

    found_words_share: float = a_limit(
        0.95, "The share of a page's words that must be found in the stored text.",
        "Chosen.")
    ignored_missing_words: int = a_limit(
        3, "Fewer missing words than this on a page are no warning (hyphenation, stray OCR marks).",
        "Chosen.")
    fewest_repairs: int = a_limit(
        3, "The fewest wrongly decoded characters before a text is repaired: a single odd character is no evidence.",
        "Chosen.")
    order_line_words: int = a_limit(
        4, "A line counts for the reading-order check with this many words; shorter ones can be anywhere.",
        "Chosen.")
    quote_reach_chars: int = a_limit(
        80, "How far after a misread opening quote its closing quote is looked for.",
        "Chosen.")


class Upload(Area):
    """A file sent to be read, and the queue it waits in (``suveryn_rag.service``)."""

    file_bytes: int = a_limit(
        104_857_600, "The largest file that may be uploaded.",
        "Chosen: a 60-page scan at 300 dpi is about 60 MB.")
    waiting_per_person_uploads: int = a_limit(
        20, "The most uploads one person may have waiting to be read; an archive counts as one.",
        "Chosen after the review of 11 October 2026.")
    waiting_uploads: int = a_limit(
        200, "The most uploads that may wait to be read, of everyone together.",
        "Chosen after the review of 11 October 2026.")
    database_tries: int = a_limit(
        3, "How many times a document is tried again while the database can't be reached.",
        "Chosen.")
    finished_kept_seconds: int = a_limit(
        3600, "How long a finished upload, and its file name, is remembered.",
        "Chosen: an hour.")
    archive_entries: int = a_limit(
        1000, "The most entries an uploaded archive may list.",
        "Chosen.")
    unpacked_bytes: int = a_limit(
        314_572_800, "The most a zip may unpack to: an archive of documents in all, or one Office file's content.",
        "Chosen: a zip bomb stops here.")
    form_overhead_bytes: int = a_limit(
        65_536, "The room allowed around an uploaded file for the form's boundaries and headers.",
        "Chosen.")
    file_name_chars: int = a_limit(
        200, "The most characters of an uploaded file's name that are kept.",
        "Chosen.")


class Reader(Area):
    """Reading one document, in the isolated reader (``suveryn_documents``)."""

    libreoffice_seconds: int = a_limit(
        180, "The longest LibreOffice may take over a Word file or a .ppt.",
        "Chosen.")
    image_pixels: int = a_limit(
        100_000_000, "The most pixels one image may have; a larger one is refused before it is decoded.",
        "Chosen: an A3 page scanned at 600 dpi is 70 million.")
    image_default_dpi: int = a_limit(
        300, "The resolution an image is taken to have when it gives none worth trusting.",
        "Chosen: what offices scan at.")
    startup_seconds: int = a_limit(
        600, "The longest the reader may take to start (loading its models).",
        "Measured: 20 to 40 s on a GPU, longer on a CPU.")
    cancel_check_seconds: float = a_limit(
        0.25, "How often a cancel request is looked at while the reader works.",
        "Chosen.")
    spare_ready_seconds: int = a_limit(
        30, "The longest a spare reader may take to say it is ready.",
        "Measured on an L40S: under a second.")
    office_file_entries: int = a_limit(
        10_000, "The most entries an Office file (a zip) may hold.",
        "Chosen.")
    cells: int = a_limit(
        250_000, "The most filled cells of a workbook or CSV, or values of a JSON or XML file, that are read.",
        "Chosen.")
    document_chars: int = a_limit(
        5_000_000, "The most text one document may hold.",
        "Chosen: a 60-page deed is about 150,000.")
    nesting_levels: int = a_limit(
        100, "JSON or XML nested deeper than this isn't read.",
        "Chosen: no document is.")
    email_nesting_levels: int = a_limit(
        20, "Parts inside parts of an email, at most.",
        "Chosen: deeper than any mail program writes.")
    email_parts: int = a_limit(
        5000, "The most parts one email may have.",
        "Chosen: far beyond a real one's; it bounds the parsing.")
    layout_picture_bytes: int = a_limit(
        102_400, "An email's picture smaller than this is layout (a logo, an icon), not an attachment to read.",
        "Chosen: a logo is a few kilobytes, a phone photo or a scanned page more.")
    reread_recovered_share: float = a_limit(
        0.5, "A stored document is read again on a new upload when more than this share of its text came from the text-layer recovery.",
        "Chosen after the report of 11 October 2026.")
    message_bytes: int = a_limit(
        536_870_912, "The largest message the isolated reader may send back.",
        "Chosen: a 60-page deed's document is a few MB of JSON.")
    sandbox_check_seconds: int = a_limit(
        10, "The longest checking whether the converter's sandbox works may take.",
        "Chosen.")
    ocr_page_seconds: int = a_limit(
        180, "The longest reading the text of one scanned page may take.",
        "Chosen.")
    image_least_dpi: int = a_limit(
        50, "Below this, a picture's stated resolution is taken as not written by a scanner or camera.",
        "Chosen.")
    image_most_dpi: int = a_limit(
        2400, "Above this, a picture's stated resolution is taken as not written by a scanner or camera.",
        "Chosen.")
    document_pages: int = a_limit(
        2000, "The most pages a PDF may have; one with more is refused before its text is read. The default of the setting ``SUVERYN_MAX_PAGES``.",
        "Chosen: a scan of 2,000 pages takes about an hour.")
    document_seconds: int = a_limit(
        1800, "The longest reading one document may take. The default of the setting ``SUVERYN_EXTRACT_TIMEOUT_S``.",
        "Chosen: a 60-page scan takes one to two minutes on 8 cores.")
    passage_tokens: int = a_limit(
        384, "The most tokens one passage of a document holds. The default of the setting ``SUVERYN_CHUNK_MAX_TOKENS``.",
        "Chosen: it holds a full article of a deed, and a citation still points at a specific passage.")
    layout_batch_pages: int = a_limit(
        4, "The pages the layout model takes at once on the GPU. The default of the setting ``SUVERYN_LAYOUT_BATCH_SIZE``.",
        "Docling's default, until measured (suveryn-tracker#58).")
    table_batch_pages: int = a_limit(
        4, "The pages the table model takes at once on the GPU. The default of the setting ``SUVERYN_TABLE_BATCH_SIZE``.",
        "Docling's default, until measured (suveryn-tracker#58).")
    embed_batch_passages: int = a_limit(
        16, "The passages the embedding model takes at once. The default of the setting ``SUVERYN_EMBED_BATCH_SIZE``.",
        "Chosen, until measured (suveryn-tracker#58).")
    mark_by_meaning_share: float = a_limit(
        0.6, "The least likeness by meaning for the source card to mark a sentence that shares too few words with its claim; 0 turns it off. The default of the setting ``SUVERYN_MARK_BY_MEANING``.",
        "Measured on 11 November 2026 with bge-m3 on real contracts and deeds, 106 questions (suveryn-tracker#123).")
    crash_places_chars: int = a_limit(
        1000, "The most characters of the places a crashed reader names that the gateway logs.",
        "The same bound the messages module puts on a failure's places.")
    error_chars: int = a_limit(
        200, "The most characters of what went wrong with a document that are kept and logged.",
        "Chosen.")
    failure_chars: int = a_limit(
        300, "The most characters of a reader's failure that the gateway keeps.",
        "Chosen.")
    mark_line_chars: int = a_limit(
        200, "The most characters of the line a status mark was found on that are kept.",
        "Chosen.")
    csv_sample_lines: int = a_limit(
        20, "The lines of a CSV file looked at to tell which separator it uses.",
        "Chosen.")


class Search(Area):
    """Finding the passages for a question (``suveryn_rag.store``)."""

    common_term_share: float = a_limit(
        0.2, "A keyword found in more than this share of the passages is ignored in the keyword search.",
        "Chosen.")


class Accounts(Area):
    """Administration › Users: the office's accounts and their events (``accounts.py``)."""

    listed_users: int = a_limit(
        1000, "The most accounts Administration lists.",
        "Chosen: far more than an office has.")
    listed_events: int = a_limit(
        200, "The most sign-in and account events one listing gives.",
        "Chosen.")
    one_change_seconds: int = a_limit(
        2, "Events of one account this close together are one change, shown as one line.",
        "Chosen: what one change does in several calls, one right after the other.")
    name_chars: int = a_limit(
        120, "The most characters a person's name may have.",
        "Chosen.")
    email_chars: int = a_limit(
        254, "The most characters an email address may have.",
        "The longest address a mail server takes (RFC 5321).")
    reply_seconds: int = a_limit(
        15, "The longest the accounts service may take to reply.",
        "Chosen.")
    first_events: int = a_limit(
        20, "The events the screen lists before it offers all of them.",
        "Chosen.")
    id_chars: int = a_limit(
        64, "The most characters an account's id may have, where a request names the account.",
        "Chosen: Keycloak's ids are 36.")


class Events(Area):
    """How long what happened is kept (sign-ins, a case's access log)."""

    kept_days: int = a_limit(
        180, "How long sign-in events and a case's access log are kept.",
        "The realm's eventsExpiration (suveryn-tracker#16): the two are kept alike.")


class Clock(Area):
    """The appliance's clock, checked against the people's browsers (``clock.py``)."""

    slowest_report_ms: int = a_limit(
        1000, "A browser's time report with a slower round trip than this isn't counted.",
        "Chosen: a slower one says too little about the difference.")
    report_counts_seconds: int = a_limit(
        86_400, "How long a browser's time report counts.",
        "Chosen: a day.")
    agree_ms: int = a_limit(
        2000, "Reports agree when each is within this of the middle one.",
        "Chosen.")
    smallest_nudge_ms: int = a_limit(
        500, "A difference smaller than this isn't worth moving the clock for.",
        "Chosen.")
    largest_nudge_ms: int = a_limit(
        60_000, "A difference larger than this is an administrator's choice, on Status.",
        "Chosen.")
    nudge_every_seconds: int = a_limit(
        3600, "The clock is nudged at most this often.",
        "Chosen: an hour.")
    warn_ms: int = a_limit(
        10_000, "Status warns from this difference on.",
        "Chosen: sign-in codes fail from about 30 seconds.")
    synced_cache_seconds: int = a_limit(
        60, "How long the answer to whether the clock is synchronised is reused.",
        "Chosen.")
    largest_reported_ms: int = a_limit(
        31_622_400_000, "The largest difference a browser may report; more isn't a clock that is off.",
        "Chosen: a year.")
    asked_seconds: int = a_limit(
        3, "The longest asking the system whether a time server keeps the clock may take.",
        "Chosen.")
    slowest_trip_ms: int = a_limit(
        60000, "The longest round trip a browser's clock report may state.",
        "Chosen: a minute.")


class Signin(Area):
    """Signing in through Keycloak (``auth.py``, ``routes/signin.py``)."""

    finish_seconds: int = a_limit(
        600, "A sign-in must be completed within this long.",
        "Chosen: ten minutes.")
    cookie_kept_seconds: int = a_limit(
        43_200, "How long the sign-in cookie is kept: longer than the sign-in itself, so a late return is known for what it is.",
        "Chosen (suveryn-tracker#94).")
    clock_leeway_seconds: int = a_limit(
        30, "The clock difference tolerated between the gateway and Keycloak.",
        "Chosen.")
    keys_reread_seconds: int = a_limit(
        60, "Keycloak's keys are read again at most this often, on an unknown key id.",
        "Chosen: once a minute.")
    reachable_counts_seconds: int = a_limit(
        15, "How long a Keycloak that answered counts as reachable, for /health and Status.",
        "Chosen after round 2, finding 3.")
    reachable_wait_seconds: float = a_limit(
        3.0, "The longest the check whether Keycloak answers waits.",
        "Chosen.")
    return_path_chars: int = a_limit(
        1024, "A longer path to return to after signing in falls back to the start page.",
        "Chosen: the sign-in cookie must stay small.")
    again_seconds: int = a_limit(
        120, "How long a sign-in started again by itself is remembered, so a second in a row isn't.",
        "Chosen.")
    reply_seconds: int = a_limit(
        10, "The longest the sign-in service may take to reply.",
        "Chosen.")
    cookie_chars: int = a_limit(
        4096, "The longest sign-in cookie that is opened.",
        "The size browsers keep for one cookie (RFC 6265).")
    error_name_chars: int = a_limit(
        40, "The most characters of the sign-in service's error name shown with a failed sign-in.",
        "Chosen.")


class Session(Area):
    """A signed-in browser's session (``auth.py``)."""

    refresh_margin_seconds: int = a_limit(
        30, "The access token is refreshed this long before it expires.",
        "Chosen.")
    seen_written_seconds: int = a_limit(
        60, "A session's last-seen time is written at most this often.",
        "Chosen: it only orders sessions for the cap.")
    ending_kept_seconds: int = a_limit(
        600, "How long an ended session is remembered, against a read already under way.",
        "Chosen: longer than an access token lives.")
    sessions: int = a_limit(
        10_000, "The most sessions kept; beyond it the least recently seen go.",
        "Chosen.")


class Ratelimit(Area):
    """How many requests one person may make (``ratelimit.py``)."""

    window_seconds: float = a_limit(
        60.0, "The window a person's requests are counted in.",
        "Chosen: a minute.")
    tracked_keys: int = a_limit(
        10_000, "The most people and addresses whose requests are counted at once.",
        "Chosen: it bounds the memory.")
    sign_in_requests: int = a_limit(
        30, "The sign-in requests one address may make in a window. The default of the setting ``SUVERYN_RATE_SIGN_IN``.",
        "Chosen.")
    chat_requests: int = a_limit(
        20, "The questions one person may ask in a window. The default of the setting ``SUVERYN_RATE_CHAT``.",
        "Chosen.")
    upload_requests: int = a_limit(
        30, "The uploads one person may send in a window. The default of the setting ``SUVERYN_RATE_UPLOADS``.",
        "Chosen.")


class References(Area):
    """The references an unplanned failure leaves for the administrator (``references.py``)."""

    kept_days: int = a_limit(
        30, "How long a failure's reference is kept for the administrator.",
        "Chosen.")
    listed_references: int = a_limit(
        500, "The most references Status lists, newest first.",
        "Chosen: should something fail in a loop.")


class Run(Area):
    """A playbook's run (``playbooks.py``, ``playbook_runtime.py``)."""

    suggested_documents: int = a_limit(
        3, "The most documents suggested under one request of a playbook.",
        "Chosen, not measured: more than three buttons under one question is a row to read, not a tap.")
    same_stem_chars: int = a_limit(
        7, "Words that share this many first letters are taken for the same kind of document.",
        "Chosen, not measured: where Dutch compounds of one kind still agree and a different word already differs.")
    listed_runs: int = a_limit(
        100, "The most runs of a case one listing gives.",
        "Chosen.")
    answer_chars: int = a_limit(
        4000, "The most characters an answer given to a playbook in words may have.",
        "Chosen.")
    silent_seconds: int = a_limit(
        1800, "A run reading this long without a word has lost its model call, and is ended as interrupted.",
        "Chosen: half an hour.")
    fact_id_chars: int = a_limit(
        120, "The most characters a fact's id, or its path into a list, may have.",
        "Chosen.")
    confirmed_facts: int = a_limit(
        1000, "The most facts one confirmation may bring.",
        "Chosen.")
    reason_chars: int = a_limit(
        500, "The most characters the reason for stopping a run may have.",
        "Chosen.")
    per_person_runs: int = a_limit(
        2, "The playbook runs one person may have reading at once. The default of the setting ``SUVERYN_PLAYBOOK_RUNS_PER_USER``.",
        "Chosen.")
    at_once_runs: int = a_limit(
        4, "The playbook runs that may be reading at once, of everyone. The default of the setting ``SUVERYN_PLAYBOOK_RUNS``.",
        "Chosen: llama-server answers four requests side by side.")


class Conversation(Area):
    """A conversation the server keeps (``conversations.py``)."""

    turns: int = a_limit(
        500, "The most turns one conversation may hold.",
        "Chosen.")
    title_chars: int = a_limit(
        200, "The most characters a conversation's title may have.",
        "Chosen.")
    turn_chars: int = a_limit(
        200_000, "The most text one stored turn holds.",
        "Chosen.")
    answer_tokens: int = a_limit(
        3000, "The room an answer in a conversation has.",
        "Measured on the VM check of adccf00: long answers were cut off below it.")
    first_title_chars: int = a_limit(
        80, "The most characters of a first question that become a new conversation's title.",
        "Chosen.")
    file_name_chars: int = a_limit(
        80, "The most characters of a question in the name of an answer saved as a file.",
        "Chosen.")


class Cases(Area):
    """Cases, their access log and their keep periods (``cases.py``, ``app.py``)."""

    listed_events: int = a_limit(
        1000, "The most lines one listing of a case's access log gives.",
        "Chosen.")
    sweep_seconds: int = a_limit(
        3600, "How often closed cases past their keep period are deleted.",
        "Chosen: hourly.")
    sweep_retry_seconds: int = a_limit(
        120, "How soon the sweep runs again when a case couldn't be deleted because a store wasn't reachable yet.",
        "Chosen after a VM regression round (finding 4: a restart).")
    deletion_flush_seconds: float = a_limit(
        5.0, "Deletions in a row are flushed once, this long after the last.",
        "Chosen: a case's documents go one by one.")
    reference_chars: int = a_limit(
        100, "The most characters a case's reference may have.",
        "Chosen.")
    name_chars: int = a_limit(
        200, "The most characters a case's name may have.",
        "Chosen.")
    type_chars: int = a_limit(
        50, "The most characters a case's type may have.",
        "Chosen.")
    member_chars: int = a_limit(
        200, "The most characters the id of a person given access may have.",
        "Chosen.")
    named_from_directory_users: int = a_limit(
        20, "The most people without a name in a case's access log whose names are looked up in the directory for one listing.",
        "Chosen: each is a request to the directory.")


class Office(Area):
    """The office's own settings (``cases.py``)."""

    name_chars: int = a_limit(
        120, "The most characters the office's name may have.",
        "Chosen.")


class Backup(Area):
    """Backups (``routes/backups.py``)."""

    key_file_bytes: int = a_limit(
        4096, "The largest recovery-key file that is read.",
        "Chosen: a key file is a few hundred bytes.")
    nightly_oclock: int = a_limit(
        2, "The hour of the night the backup is made, until the office chooses another.",
        "Chosen: two o'clock, when nobody works.")
    disk_chars: int = a_limit(
        160, "The most characters a backup disk's name may have.",
        "Chosen.")
    address_chars: int = a_limit(
        512, "The most characters a backup place's address may have.",
        "Chosen.")
    user_chars: int = a_limit(
        256, "The most characters the user name for a backup place may have.",
        "Chosen.")
    password_chars: int = a_limit(
        512, "The most characters the password for a backup place may have.",
        "Chosen.")
    disk_id_chars: int = a_limit(
        120, "The most characters of a USB disk's id after its prefix.",
        "Chosen.")
    reported_field_chars: int = a_limit(
        40, "The most characters of a field's name in what a backup check reports.",
        "Chosen.")
    disk_name_chars: int = a_limit(
        120, "The most characters of a backup disk's name that are shown.",
        "Chosen.")


class Status(Area):
    """Administration › Status (``routes/status.py``)."""

    check_seconds: int = a_limit(
        60, "How often Status checks the appliance's parts.",
        "Chosen: a minute.")
    fresh_seconds: int = a_limit(
        15, "A page asking within this long of the last check gets that one.",
        "Chosen.")
    low_disk_share: float = a_limit(
        0.1, "Disk space is short below this share of the disk.",
        "Chosen: a tenth.")
    low_disk_bytes: int = a_limit(
        10_737_418_240, "Disk space is short below this much, whatever the disk's size.",
        "Chosen: room for a night's backup and a few uploads.")


class Picture(Area):
    """A person's picture (``avatars.py``)."""

    side_pixels: int = a_limit(
        256, "A person's picture is stored as a square of this many pixels a side.",
        "Chosen: the largest the screen draws is 96 CSS pixels, twice that for sharp screens.")
    file_bytes: int = a_limit(
        2_097_152, "The largest picture file that may be uploaded.",
        "Chosen.")
    pixels: int = a_limit(
        24_000_000, "The most pixels an uploaded picture may have; the decoder refuses more.",
        "Chosen: a 6000 x 4000 photo.")
    cached_seconds: int = a_limit(
        3600, "How long a browser may keep a person's picture before asking again.",
        "Chosen: an hour.")


class Directory(Area):
    """The office's people, read from Keycloak (``directory.py``)."""

    cache_seconds: int = a_limit(
        30, "How long the directory's answers are reused.",
        "Chosen.")
    working_counts_seconds: int = a_limit(
        15, "How long a sign-in check's answer counts, for /health and Status.",
        "Chosen.")
    results: int = a_limit(
        20, "The most people a search of the directory gives.",
        "Chosen.")
    reply_seconds: int = a_limit(
        10, "The longest the directory of people may take to reply.",
        "Chosen.")
    id_chars: int = a_limit(
        200, "The most characters a person's id may have, where the directory or a picture is asked for it.",
        "Chosen.")
    cached_searches: int = a_limit(
        200, "The most searches of the directory kept in memory; one more empties it.",
        "Chosen: it bounds the memory.")


class Usage(Area):
    """What was used, and what it is priced at (``usage.py``)."""

    span_days: int = a_limit(
        1830, "The longest period one question about usage may span.",
        "Chosen: five years.")
    price_most_per_million: int = a_limit(
        10000, "The highest price per million tokens an office may set.",
        "Chosen.")
    kept_months: int = a_limit(
        24, "The months a person's usage rows are kept before they become the office's monthly totals. The default of the setting ``SUVERYN_USAGE_KEEP_MONTHS``.",
        "Chosen.")


class Model(Area):
    """The language model's server, as the harness asks it (``llm.py``)."""

    status_seconds: float = a_limit(
        5.0, "The longest the model's server may take to say how it is.",
        "Chosen.")
    silent_seconds: float = a_limit(
        300.0, "The longest the model may stay silent before an answer's first piece, or between two. The default of the setting ``SUVERYN_LLM_TIMEOUT_S``.",
        "Chosen: a whole-document summary of a 60-page deed took about 60 s in the benchmark; the rest is room for a queue.")
    error_chars: int = a_limit(
        200, "The most characters of the model server's error that a failure keeps.",
        "Chosen.")
    content_type_chars: int = a_limit(
        50, "The most characters of an unexpected content type that a failure keeps.",
        "Chosen.")


class Playbook(Area):
    """A playbook's manifest, a pack's calendar and the model's answer to a read (the playbooks package:
    ``manifest.py``, ``paths.py``)."""

    steps: int = a_limit(
        50, "The most steps a playbook's routine may have.",
        "Chosen.")
    facts: int = a_limit(
        100, "The most facts a playbook may read.",
        "Chosen.")
    case_types: int = a_limit(
        100, "The most case types a pack may offer.",
        "Chosen.")
    instructions_chars: int = a_limit(
        4000, "The most characters a playbook's instructions to the model may have.",
        "Chosen.")
    name_chars: int = a_limit(
        80, "The most characters a playbook's name may have; it names the stored result's file.",
        "Chosen.")
    ask_chars: int = a_limit(
        500, "The most characters of what a fact or a field is, in the words the model gets.",
        "Chosen.")
    rule_chars: int = a_limit(
        200, "The most characters one check's comparison may have.",
        "Chosen.")
    condition_chars: int = a_limit(
        120, "The most characters the condition a step runs on may have.",
        "Chosen.")
    id_chars: int = a_limit(
        50, "The most characters the id of a step, a fact, a field or a case type may have.",
        "Chosen.")
    choice_fewest_options: int = a_limit(
        2, "The fewest options a choice may offer.",
        "A choice of one is none.")
    choice_most_options: int = a_limit(
        12, "The most options a choice may offer.",
        "Chosen.")
    entry_fields: int = a_limit(
        20, "The most fields one entry of a list may have.",
        "Chosen.")
    list_entries: int = a_limit(
        50, "The most entries a list may have.",
        "Chosen: a deed with more parties than this is one nobody checks at a glance.")
    request_documents: int = a_limit(
        50, "The most uploaded documents a request step may need.",
        "Chosen.")
    value_sources: int = a_limit(
        8, "The most passages the model may name as the source of one value.",
        "Chosen.")
    holiday_before_easter_days: int = a_limit(
        60, "The most days before Easter a pack's calendar may place a holiday.",
        "Chosen: the holidays counted from Easter fall within it.")
    holiday_after_easter_days: int = a_limit(
        70, "The most days after Easter a pack's calendar may place a holiday.",
        "Chosen: the holidays counted from Easter fall within it.")


class Guard(Area):
    """Spotting text that tries to instruct the model (``guard.py``)."""

    token_name_chars: int = a_limit(
        30, "The most characters the name inside a chat template's control token may have to be taken as one.",
        "Chosen.")
    ignore_gap_chars: int = a_limit(
        40, "The most characters between the word for ignoring and the word for what came before.",
        "Chosen.")
    previous_gap_chars: int = a_limit(
        30, "The most characters between the word for what came before and the word for instructions.",
        "Chosen.")


class Setup(Area):
    """The first administrator's account, as the web setup takes it. The setup screen and the appliance's setup
    service read these from ``setup-limits.json`` in the harness, which is written from here (``python -m
    suveryn_limits``); the email address's length is ``accounts.email_chars``."""

    name_chars: int = a_limit(
        200, "The most characters the first administrator's name may have.",
        "Chosen.")
    password_fewest_chars: int = a_limit(
        15, "The fewest characters a password may have.",
        "The password policy of the realm (the gateway's ``keycloak`` folder).")
    password_most_chars: int = a_limit(
        512, "The most characters a password may have.",
        "Chosen.")


class Screen(Area):
    """The chat UI's own limits, which the server doesn't use: here so there is one register (the UI reads its
    generated copy)."""

    references_page_rows: int = a_limit(
        10, "The references Administration shows per page.",
        "Chosen.")
    overview_page_rows: int = a_limit(
        25, "The rows an overview (cases, conversations, documents) shows per page.",
        "Chosen.")
    deletion_warning_days: int = a_limit(
        30, "A closed case warns this many days before it is deleted.",
        "docs/design/cases.md, stage 3.")
    recent_conversations: int = a_limit(
        8, "The conversations listed under Recent.",
        "Chosen.")
    run_poll_ms: int = a_limit(
        1500, "How often the screen asks how a playbook's run is doing.",
        "Chosen.")
    picture_frame_pixels: int = a_limit(
        240, "The side of the canvas a picture is edited on, in CSS pixels.",
        "Chosen.")
    picture_sent_pixels: int = a_limit(
        512, "The side of the square picture sent to the server.",
        "Chosen: twice what the server stores.")
    picture_zoom_times: int = a_limit(
        4, "How far a picture can be zoomed in while it is edited.",
        "Chosen.")
    chip_cases: int = a_limit(
        8, "The cases offered in the question box's case chip before searching.",
        "Chosen.")
    health_every_ms: int = a_limit(
        10_000, "How often the screen asks whether the server is well.",
        "Chosen.")
    models_every_ms: int = a_limit(
        60_000, "How often the screen asks which models are installed and loaded.",
        "Chosen.")
    pin_hint_conversations: int = a_limit(
        5, "The hint to pin a conversation shows once a person has this many.",
        "Chosen.")
    clock_report_tries: int = a_limit(
        3, "How many times a browser measures the server's time for one report.",
        "Chosen: the quickest round trip counts.")
    clock_report_every_ms: int = a_limit(
        3_600_000, "How often a browser reports the time to the server.",
        "Chosen: hourly.")
    backup_stale_hours: int = a_limit(
        48, "A last backup older than this is shown as overdue.",
        "Chosen: two nights.")
    key_test_days: int = a_limit(
        90, "A recovery-key test older than this is shown as due again.",
        "Chosen.")
    signin_loop_ms: int = a_limit(
        60_000, "Coming back signed out this soon after signing in means the sign-in didn't complete: no second redirect.",
        "Chosen.")
    quote_whole_chars: int = a_limit(
        240, "A passage this short is quoted whole.",
        "Chosen.")
    upload_wait_tries: int = a_limit(
        60, "How many times an upload waits its turn before giving up.",
        "Chosen: ten minutes of a full queue, more of the rate limit.")
    upload_wait_seconds: int = a_limit(
        120, "The longest one wait for an upload's turn.",
        "Chosen.")
    status_every_ms: int = a_limit(
        60000, "How often the status page asks again.",
        "Chosen.")
    backups_every_ms: int = a_limit(
        3000, "How often the backups page asks again while a backup runs.",
        "Chosen.")
    documents_every_ms: int = a_limit(
        30000, "How often a case's documents are asked again while the page is in view.",
        "Chosen.")
    runs_every_ms: int = a_limit(
        15000, "How often the runs at work are asked again.",
        "Chosen.")
    backups_reread_ms: int = a_limit(
        600000, "The shortest time between two reads of the backups' state for the administrator's warning.",
        "Chosen: ten minutes.")
    sidebar_title_chars: int = a_limit(
        80, "The most characters of a first question shown as a conversation's name.",
        "Chosen.")
    file_name_chars: int = a_limit(
        80, "The most characters of a source's name in the name of a copied file.",
        "Chosen.")


class Limits(Area):
    pool: Pool = Pool()
    fit: Fit = Fit()
    read: Read = Read()
    history: History = History()
    request: Request = Request()
    answer: Answer = Answer()
    thinking: Thinking = Thinking()
    language: Language = Language()
    facts: Facts = Facts()
    scan: Scan = Scan()
    integrity: Integrity = Integrity()
    upload: Upload = Upload()
    reader: Reader = Reader()
    search: Search = Search()
    accounts: Accounts = Accounts()
    events: Events = Events()
    clock: Clock = Clock()
    signin: Signin = Signin()
    session: Session = Session()
    ratelimit: Ratelimit = Ratelimit()
    references: References = References()
    run: Run = Run()
    conversation: Conversation = Conversation()
    cases: Cases = Cases()
    office: Office = Office()
    backup: Backup = Backup()
    status: Status = Status()
    picture: Picture = Picture()
    directory: Directory = Directory()
    usage: Usage = Usage()
    model: Model = Model()
    playbook: Playbook = Playbook()
    guard: Guard = Guard()
    setup: Setup = Setup()
    screen: Screen = Screen()


limits = Limits()


def as_text() -> str:
    """Every limit's value by area and name, as the chat UI's generator reads it."""
    return json.dumps(limits.model_dump(), indent=2) + "\n"


def setup_text() -> str:
    """The web setup's field lengths under the names its readers know them by."""
    return json.dumps({"name_max": limits.setup.name_chars, "email_max": limits.accounts.email_chars,
                       "password_min": limits.setup.password_fewest_chars,
                       "password_max": limits.setup.password_most_chars}, indent=2) + "\n"


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m suveryn_limits", description="Write the limits to limits.json, for the chat UI, and the web setup's to setup-limits.json.")
    parser.add_argument("--check", action="store_true", help="write nothing; fail when a file isn't what the register holds")
    files = ((FILE, as_text()), (SETUP_FILE, setup_text()))
    if parser.parse_args(argv).check:
        stale = [f.name for f, text in files if not f.exists() or f.read_text(encoding="utf-8") != text]
        if stale:
            print(f"{', '.join(stale)} isn't what the register holds: run `uv run python -m suveryn_limits` and commit "
                  "the file with the change", file=sys.stderr)
            return 1
        return 0
    for f, text in files:
        f.write_text(text, encoding="utf-8")
        print(f"wrote {f}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
