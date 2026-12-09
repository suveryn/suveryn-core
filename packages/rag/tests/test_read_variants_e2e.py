"""How reliably the real model reads a sale agreement's facts, across wordings (GPU round, suveryn-tracker#343).

One read of deed intake's agreement step (``agreement_read``, as the gateway asks it) on each of the sixteen
fictional agreements of ``agreement_variants.py``: Dutch and French, dated at the end or the start, the date in words
or figures, short or read in excerpts, the deed's deadline as a term or a date. Per fact, whether the value read is
the agreement's: the sellers and buyers by name, the price and deposit as amounts, the signing date and the deed's
deadline as dates (worked out from the signing when the agreement gives a term).

``SUVERYN_EVAL_READ_CONFIGS``: the ways of reading to compare, space-separated, each of ``plain``, ``think``
(the model reasons first), ``quote`` (each value after the words it is read from) and ``think+quote``; by default the
way ``read_playbook`` reads. ``SUVERYN_EVAL_READ_REPEATS``: how many times each (default 1). The first is held to
``SUVERYN_EVAL_READ_MIN`` (default 1.0: every fact of every agreement); the others are measured only.

Needs what ``test_playbook_reads_e2e.py`` needs, and ``SUVERYN_LLM_BASE_URL``: without it the test is skipped.
``SUVERYN_EVAL_REPORT_VARIANTS``, if set, is a JSON report path: per way of reading, per fact and per variant whether
it was right, and the seconds. No value is written, only whether it was the agreement's.
"""

import asyncio
import json
import os
import re
import time
import uuid
from collections import defaultdict
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

pytest.importorskip("suveryn_rag")
pytest.importorskip("docling")
pytest.importorskip("reportlab")
URL = os.environ.get("SUVERYN_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not (URL and os.environ.get("SUVERYN_LLM_BASE_URL")),
                                reason="needs SUVERYN_TEST_DATABASE_URL and a model server (SUVERYN_LLM_BASE_URL)")

import agreement_variants  # noqa: E402
from suveryn_harness import ChatService, LlamaServerClient, LLMSettings  # noqa: E402
from suveryn_harness.facts import read_playbook  # noqa: E402
from suveryn_harness.values import as_amount, as_date  # noqa: E402
from suveryn_playbooks import DEED_INTAKE  # noqa: E402
from suveryn_rag.config import RagSettings  # noqa: E402
from suveryn_rag.store import Scope  # noqa: E402

OWNER = f"variants-{uuid.uuid4().hex[:8]}"
STEP = next(s for s in DEED_INTAKE.steps if s.id == "agreement_read")
CONFIGS = {"plain": {}, "think": {"thinking": True}, "quote": {"quotes": True},
           "think+quote": {"thinking": True, "quotes": True}}
FACTS = ("sellers", "buyers", "price", "deposit", "agreement_date", "deed_deadline")


def _plain(text: str) -> str:
    return re.sub(r"[\s  ]+", " ", text).casefold()


def score(facts, expect: dict) -> dict[str, bool]:
    """Per fact, whether the read gave the agreement's value."""
    found = {f.id: f.value for f in facts if f.found and f.value}

    def names(prefix: str) -> bool:
        said = " | ".join(_plain(v) for k, v in found.items() if k.startswith(prefix + "[") and k.endswith(".name"))
        return all(_plain(n) in said for n in expect[prefix])

    def amount(key: str) -> bool:
        return key in found and as_amount(found[key]) == Decimal(expect[key])

    def day(key: str) -> bool:
        d = expect[key]
        return key in found and as_date(found[key]) == (d.day, d.month, d.year)  # values reads day, month, year

    return {"sellers": names("sellers"), "buyers": names("buyers"), "price": amount("price"),
            "deposit": amount("deposit"), "agreement_date": day("agreement_date"), "deed_deadline": day("deed_deadline")}


def summary(runs: list[dict]) -> dict:
    """Right answers per fact and per form of each dimension, out of how many reads."""
    by_fact = {k: sum(r["right"][k] for r in runs) for k in FACTS}
    by_form: dict[str, dict[str, int]] = defaultdict(dict)
    for dim in ("language", "date_at", "date_form", "length", "deadline"):
        for form in sorted({r[dim] for r in runs}):
            these = [r for r in runs if r[dim] == form]
            by_form[dim][form] = sum(all(r["right"].values()) for r in these)
    return {"reads": len(runs), "all_right": sum(all(r["right"].values()) for r in runs), "per_fact": by_fact,
            "all_right_by": dict(by_form), "seconds": round(sum(r["seconds"] for r in runs), 1)}


def test_reads_every_variant(tmp_path):
    from suveryn_rag.pipeline import Rag

    names = os.environ.get("SUVERYN_EVAL_READ_CONFIGS", "").split() or ["plain"]
    unknown = [n for n in names if n not in CONFIGS]
    assert not unknown, f"unknown ways of reading: {unknown}; known: {list(CONFIGS)}"
    repeats = int(os.environ.get("SUVERYN_EVAL_READ_REPEATS", "1"))
    least = float(os.environ.get("SUVERYN_EVAL_READ_MIN", "1.0"))

    rag = Rag(replace(RagSettings.from_env(), database_url=URL, work_dir=tmp_path / "work"))
    variants = agreement_variants.variants()
    ingested = {v.name: (v, rag.ingest(v.build(tmp_path / "agreements"), owner=OWNER)) for v in variants}

    async def retriever(question, document_ids, k, owner, case_id=None):
        hits, complete = rag.passages(question, [uuid.UUID(d) for d in document_ids], k)
        return [(h.citation, h.filename) for h in hits], complete

    client = LlamaServerClient(LLMSettings.from_env())
    service = ChatService(client, retriever)

    async def read_all() -> dict[str, list[dict]]:
        out: dict[str, list[dict]] = {n: [] for n in names}
        try:
            for _ in range(repeats):
                for n in names:
                    for v, r in ingested.values():
                        retries: list[int] = []
                        start = time.monotonic()
                        facts, _ = await read_playbook(lambda req: service.answer(req, OWNER), DEED_INTAKE,
                                                       {str(r.document_id): f"{v.name}.pdf"}, None,
                                                       on_retry=lambda attempt, shape: retries.append(attempt),
                                                       fact_ids=set(STEP.facts), **CONFIGS[n])
                        out[n].append({"variant": v.name, "language": v.language, "date_at": v.date_at,
                                       "date_form": v.date_form, "length": v.length, "deadline": v.deadline,
                                       "right": score(facts, v.expect), "retries": len(retries),
                                       "seconds": round(time.monotonic() - start, 1)})
        finally:
            await client.aclose()
        return out

    try:
        results = asyncio.run(read_all())
    finally:
        for _, r in ingested.values():
            rag.store.delete_document(r.document_id, Scope.personal(OWNER))
        rag.close()

    report = {"playbook": f"{DEED_INTAKE.id} {DEED_INTAKE.version}", "repeats": repeats,
              "ways": {n: {"summary": summary(runs), "reads": runs} for n, runs in results.items()}}
    if path := os.environ.get("SUVERYN_EVAL_REPORT_VARIANTS"):
        Path(path).write_text(json.dumps(report, indent=1))
    for n, runs in results.items():
        s = summary(runs)
        print(f"\n{n}: {s['all_right']}/{s['reads']} agreements read right, {s['seconds']} s; per fact "
              + ", ".join(f"{k} {v}/{s['reads']}" for k, v in s["per_fact"].items()))
    first = results[names[0]]
    wrong = [f"{r['variant']}: {k}" for r in first for k, ok in r["right"].items() if not ok]
    total = len(first) * len(FACTS)
    assert (total - len(wrong)) / total >= least, f"{names[0]}: {len(wrong)} of {total} facts not read right:\n" + "\n".join(wrong)
