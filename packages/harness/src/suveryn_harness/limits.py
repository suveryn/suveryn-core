"""The limits register: every number in sūveryn that bounds something (a size, a count, a time, a budget), known here
and nowhere else (the handbook's principle 6; the founder's decision of 23 December 2026, suveryn-tracker#187).

    from .limits import limits
    KEEP = limits.pool.kept_per_free_slot_tokens

Each limit is a field of its area's model (pydantic, as the rest of the server's shapes are): typed, with what it
bounds and where its value comes from (``a_limit``). A name ends in its unit (``UNITS``), so it says what is counted.
Code reads a limit here and never types the number.

Not here: what describes one model (its pool, slots and limit per request: ``models/manifest.json``), and what an
office or an installer sets (the settings, ``SUVERYN_*``).

The chat UI reads the same limits: ``python -m suveryn_harness.limits`` writes them to ``packages/harness/limits.json``,
from which its ``npm run generate`` writes ``src/generated/limits.ts``. The screen's own limits (the ``screen`` area)
live here too, so there is one register.

Being filled package by package: a number not yet moved still lives beside its code.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

# What a limit counts: the end of its name.
UNITS = ("tokens", "chars", "seconds", "passages", "messages", "tries", "chars_per_token", "documents")
FILE = Path(__file__).resolve().parents[2] / "limits.json"  # for the chat UI's generator; kept in the repository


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
        512, "Tokens kept free beyond a request's counted prompt and answer: the words added when a question is asked "
        "once more aren't counted.", "Chosen: those words are a few hundred characters.")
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


class Limits(Area):
    pool: Pool = Pool()
    fit: Fit = Fit()
    read: Read = Read()
    history: History = History()
    request: Request = Request()


limits = Limits()


def as_text() -> str:
    """Every limit's value by area and name, as the chat UI's generator reads it."""
    return json.dumps(limits.model_dump(), indent=2) + "\n"


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m suveryn_harness.limits", description="Write the limits to limits.json, for the chat UI.")
    parser.add_argument("--check", action="store_true", help="write nothing; fail when the file isn't what the register holds")
    if parser.parse_args(argv).check:
        if not FILE.exists() or FILE.read_text(encoding="utf-8") != as_text():
            print(f"{FILE.name} isn't what the register holds: run `uv run python -m suveryn_harness.limits` and commit "
                  "the file with the change", file=sys.stderr)
            return 1
        return 0
    FILE.write_text(as_text(), encoding="utf-8")
    print(f"wrote {FILE}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
