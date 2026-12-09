"""How reliably the real model reads a sale agreement's facts, across wordings (GPU round, suveryn-tracker#343).

One read of deed intake's agreement step (``agreement_read``, as the gateway asks it) on each of the sixteen
fictional agreements of ``agreement_variants.py``: Dutch and French, dated at the end or the start, the date in words
or figures, short or read in excerpts, the deed's deadline as a term or a date. Per fact, whether the value read is
the agreement's: the sellers and buyers by name, the price and deposit as amounts, the signing date and the deed's
deadline as dates (worked out from the signing when the agreement gives a term).

Every fact of every agreement must be read right (``SUVERYN_EVAL_READ_MIN``, default 1.0, lowers the bar for an
experiment); ``SUVERYN_EVAL_READ_REPEATS`` reads them all that many times (default 1), as the model's answers vary.
Measured on 9 December 2026 with Qwen4 (2 × 16 reads): 29 of 32 agreements right when one search blended every fact,
32 of 32 with a search per fact. Letting the model think, or having it quote its source before each value, gained
nothing measurable at 2.3 and 1.35 times the time, and was left out.

Needs what ``test_playbook_reads_e2e.py`` needs, and ``SUVERYN_LLM_BASE_URL``: without it the test is skipped.
``SUVERYN_EVAL_REPORT_VARIANTS``, if set, is a JSON report path: per variant and per fact whether it was right, and the seconds. No value is written, only whether it was the agreement's.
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

    async def read_all() -> list[dict]:
        out: list[dict] = []
        try:
            for _ in range(repeats):
                for v, r in ingested.values():
                    retries: list[int] = []
                    start = time.monotonic()
                    facts, _ = await read_playbook(lambda req: service.answer(req, OWNER), DEED_INTAKE,
                                                   {str(r.document_id): f"{v.name}.pdf"}, None,
                                                   on_retry=lambda attempt, shape: retries.append(attempt),
                                                   fact_ids=set(STEP.facts))
                    out.append({"variant": v.name, "language": v.language, "date_at": v.date_at,
                                "date_form": v.date_form, "length": v.length, "deadline": v.deadline,
                                "right": score(facts, v.expect), "retries": len(retries),
                                "seconds": round(time.monotonic() - start, 1)})
        finally:
            await client.aclose()
        return out

    try:
        runs = asyncio.run(read_all())
    finally:
        for _, r in ingested.values():
            rag.store.delete_document(r.document_id, Scope.personal(OWNER))
        rag.close()

    report = {"playbook": f"{DEED_INTAKE.id} {DEED_INTAKE.version}", "repeats": repeats, "summary": summary(runs),
              "reads": runs}
    if path := os.environ.get("SUVERYN_EVAL_REPORT_VARIANTS"):
        Path(path).write_text(json.dumps(report, indent=1))
    s = report["summary"]
    print(f"\nagreement variants: {s['all_right']}/{s['reads']} read right, {s['seconds']} s; per fact "
          + ", ".join(f"{k} {v}/{s['reads']}" for k, v in s["per_fact"].items()))
    wrong = [f"{r['variant']}: {k}" for r in runs for k, ok in r["right"].items() if not ok]
    total = len(runs) * len(FACTS)
    assert (total - len(wrong)) / total >= least, f"{len(wrong)} of {total} facts not read right:\n" + "\n".join(wrong)
