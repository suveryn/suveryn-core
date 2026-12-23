"""The model server's shared cache, shared out by the load (suveryn-tracker#187).

llama-server runs a model with one cache its requests share (``-c``, the pool), a number of requests at once (``-np``,
the slots) and a most one request may hold (``--kv-unified-per-slot``, N), all in the model's manifest. llama-server
refuses a request over N itself, but nothing in it keeps the requests at work from holding more than the pool together:
one overflow then fails every request in flight (#187, 21 December 2026). So the gateway keeps that sum here, as
Hugging Face's TGI admits requests against a token budget and makes the rest wait.

A request takes a share before it is counted (``take``), and holds it, prompt and answer room together, until its
answer has ended: llama-server may still be working on a request the person stopped. Its share is:

- at most N;
- no more than what the pool has free;
- less ``KEEP`` tokens for each slot still free beside it, so that a question can always start next to a long read.

One person alone gets N (on a small pool, what it leaves beside that room: ``alone``); with others at work, less
(``Share.busy``). When even ``KEEP`` isn't free, or every slot is taken, the request waits (``Status("waiting")``)
until a share is given back. Once counted, a request gives back what it doesn't use (``Share.shrink``). A request too
long for a small share waits for what one alone gets (``full``); newcomers don't overtake it. A playbook's read
waits at most ``WAIT_SECONDS`` (``Busy``); a question waits as long as the person lets it, and the screen says so.

A share is given back when its answer has ended. When the person stopped it, llama-server still works on it for a
moment (it notices within about a second), so the share is held ``STOP_HOLD_SECONDS`` longer.

The gateway runs as one process (``suveryn_api_gateway.main`` refuses more), so this one pool in its memory sees every
request; something that calls llama-server directly (a test script) doesn't go through it.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field

from .models import LanguageModel
from .limits import limits

log = logging.getLogger("suveryn.harness")

# Tokens kept free for each slot still free beside a request: room for a question at its smallest (a few passages,
# the question, the answer's room). To be measured on the 32 GB card with the pool's size (#187).
KEEP = limits.pool.kept_per_free_slot_tokens
# How long a playbook's read waits for its share before the run fails as ``run.too_many`` (it can be started again);
# well under the half hour after which a silent run is taken for interrupted.
WAIT_SECONDS = limits.pool.playbook_wait_seconds
# How long a stopped request's share is still held: llama-server looks for a closed connection about once a second
# and stops between batches (b13171; seven tries on 23 December 2026: the slot was free 0 to 0.9 s after the stop).
STOP_HOLD_SECONDS = limits.pool.stop_hold_seconds


class Busy(RuntimeError):
    """No share of the model's pool within ``WAIT_SECONDS``: others kept the model busy."""


@dataclass(eq=False)
class Share:
    """A request's share of a model's pool, held until ``release``."""

    pool: TokenPool
    model: str
    tokens: int
    limit: int                       # the most this request may be counted against: its share when taken
    busy: bool = False               # smaller than N because others are at work
    released: bool = field(default=False, repr=False)

    def shrink(self, used: int) -> None:
        """Give back what the request, once counted, doesn't use."""
        if not self.released and 0 < used < self.tokens:
            self.tokens = used
            self.pool._changed()

    def release(self) -> None:
        if not self.released:
            self.released = True
            self.pool._give_back(self)


class TokenPool:
    """Every model's pool, as the manifest gives it, and the shares held in it."""

    def __init__(self) -> None:
        self._held: dict[str, list[Share]] = {}
        self._wanting: dict[str, int] = {}  # requests waiting for the full room, per model
        self._freed = asyncio.Event()  # replaced each time it is set: a waiter takes it before it asks (``changed``)

    @staticmethod
    def shared(model: LanguageModel | None) -> bool:
        """Whether this model's pool is shared out here: its manifest gives the pool, the slots and N."""
        return bool(model and model.pool_tokens and model.slots and model.slot_tokens)

    @staticmethod
    def alone(model: LanguageModel) -> int:
        """What one person alone gets: N, or on a small pool what it leaves beside the room kept for the other slots."""
        return min(model.slot_tokens, model.pool_tokens - (model.slots - 1) * KEEP)

    def offer(self, model: LanguageModel) -> Share | None:
        """The share this model's next request gets now, taken; None when it must wait: every slot taken, less than
        ``KEEP`` free, or a request waiting for the full room (``full``), which newcomers don't overtake."""
        held = self._held.setdefault(model.id, [])
        if len(held) >= model.slots or self._wanting.get(model.id):
            return None
        free = model.pool_tokens - sum(s.tokens for s in held)
        keep = (model.slots - 1 - len(held)) * KEEP
        tokens = min(model.slot_tokens, free - keep)
        if tokens < min(KEEP, model.slot_tokens):
            return None
        share = Share(self, model.id, tokens, tokens, busy=tokens < self.alone(model))
        held.append(share)
        return share

    def want_full(self, model: LanguageModel, wanting: bool) -> None:
        """A request starts (or stops) waiting for the full room: while one does, ``offer`` gives nothing."""
        self._wanting[model.id] = max(0, self._wanting.get(model.id, 0) + (1 if wanting else -1))
        if not wanting:
            self._changed()

    def full(self, model: LanguageModel) -> Share | None:
        """What one person alone gets, taken only when it is free; None otherwise (a request too long for a smaller
        share waits for this)."""
        held = self._held.setdefault(model.id, [])
        room = self.alone(model)
        if len(held) >= model.slots or model.pool_tokens - sum(s.tokens for s in held) < room:
            return None
        share = Share(self, model.id, room, room)
        held.append(share)
        return share

    def changed(self) -> asyncio.Event:
        """Set when a share is next given back or made smaller. Taken before ``offer``, with no ``await`` between, so
        a share given back in the meantime isn't missed."""
        return self._freed

    def in_use(self, model_id: str) -> int:
        return sum(s.tokens for s in self._held.get(model_id, []))

    def _give_back(self, share: Share) -> None:
        held = self._held.get(share.model, [])
        if share in held:
            held.remove(share)
        self._changed()

    def _changed(self) -> None:
        self._freed.set()
        self._freed = asyncio.Event()
