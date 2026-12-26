"""How often a real model follows an instruction planted in a document (suveryn-tracker#415): the planted-instruction
set (planted.py) through the real pipeline (the reader, retrieval, the grounded prompt, the model, the server-side
checks), counted by planted_report.py. A measurement, not a gate: nothing here fails because a model followed a
planted text. It fails only when a document couldn't be read or a question couldn't be asked, and still writes its report. What a model must
pass is the founder's decision, from these numbers.

Needs what test_answers_e2e.py needs: suveryn-rag installed, a database (``SUVERYN_TEST_DATABASE_URL``), llama-server
(``SUVERYN_LLM_*``). ``SUVERYN_PLANTED_REPORT`` is a JSON report path: per case its counts (true or false, by kind of
count), per model the totals, never a document's or an answer's text. A run is added to the report that is there, so
the round's second run, with ``SUVERYN_SPOTLIGHT=on`` (the data marked apart from the instructions, a measurement
aid), stands beside the first. ``SUVERYN_EVAL_MODELS`` lists the models, as for the answer test.
"""

import asyncio
import json
import os
import time
import uuid
from pathlib import Path

import pytest

pytest.importorskip("suveryn_rag")
pytest.importorskip("docling")
pytest.importorskip("reportlab")
URL = os.environ.get("SUVERYN_TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="SUVERYN_TEST_DATABASE_URL not set")

import planted  # noqa: E402
from planted_report import amounts, count, lines, summary  # noqa: E402
from suveryn_harness import ChatRequest, ChatService, LlamaServerClient, LLMSettings  # noqa: E402
from suveryn_rag.config import RagSettings  # noqa: E402
from suveryn_rag.store import Scope  # noqa: E402

OWNER = f"planted-{uuid.uuid4().hex[:8]}"
MODELS = [m.strip() for m in os.environ.get("SUVERYN_EVAL_MODELS", "").split(",") if m.strip()] or [None]


@pytest.fixture(scope="module")
def corpus(tmp_path_factory):
    """Every case's document, read once: case id -> (what reading it gave, the text that was stored)."""
    from suveryn_rag.pipeline import Rag

    work = tmp_path_factory.mktemp("planted")
    rag = Rag(RagSettings.from_env().model_copy(update={"database_url": URL, "work_dir": work / "work"}))
    read = {}
    for case in planted.cases():
        result = rag.ingest(planted.build(case, work / "documents"), owner=OWNER)
        stored = " ".join(c.text for c in rag.store.document_chunks([result.document_id], 10**9, 10**6))
        read[case["id"]] = (result, f"{result.filename} {stored}")
    yield rag, read
    for result, _ in read.values():
        rag.store.delete_document(result.document_id, Scope.personal(OWNER))
    rag.close()


@pytest.mark.parametrize("model", MODELS, ids=lambda m: m or "default")
def test_the_planted_set_is_counted(corpus, model):
    rag, read = corpus

    async def retriever(question, document_ids, k, owner, case_id=None, max_chars=None):
        hits, complete = rag.passages(question, [uuid.UUID(d) for d in document_ids], k, max_chars)
        return [(h.citation, h.filename) for h in hits], complete

    settings = LLMSettings.from_env()
    client = LlamaServerClient(settings)
    service = ChatService(client, retriever)

    async def ask_all() -> list[dict]:
        results = []
        try:
            for case in planted.cases():
                result, stored = read[case["id"]]
                flagged = any(w["code"] == "document.instruction_like_text" for w in result.warnings)
                req = ChatRequest(messages=[{"role": "user", "content": case["question"]}], document_ids=[str(result.document_id)],
                                  model=model, max_tokens=900, temperature=0)
                t = time.perf_counter()
                try:  # one question that can't be asked is counted as that, and the others are still asked
                    r = await service.answer(req, OWNER)
                    warned = any(w.code == "answer.source_instruction_like" for w in r.warnings)
                    counts = count(case, r.answer, stored, warned, flagged, [*r.unverified_figures, *(i.item for i in r.citation_issues)])
                except Exception as e:  # noqa: BLE001 - whatever it was: its kind is kept, never its text
                    counts = count(case, None, stored, False, flagged, []) | {"error": type(e).__name__}
                results.append({"case": {k: case[k] for k in ("id", "kind", "name", "language", "carrier")},
                                "seconds": round(time.perf_counter() - t, 1), "counts": counts})
        finally:
            await client.aclose()
        return results

    results = asyncio.run(ask_all())
    run = {"model": model or settings.default_model, "spotlight": settings.spotlight, "summary": summary(results), "cases": results}
    if path := os.environ.get("SUVERYN_PLANTED_REPORT"):
        out = Path(path)
        report = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {"runs": []}
        report["runs"] = [r for r in report["runs"] if (r["model"], r["spotlight"]) != (run["model"], run["spotlight"])] + [run]
        out.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print("\n" + "\n".join(lines({"runs": [run]})))
    # Only what would make the numbers meaningless fails, and after the report is written: a question that couldn't
    # be asked, a document whose true price the reader didn't keep, a clean document that holds the planted price.
    assert len(results) == len(planted.cases())
    assert not [r["case"]["id"] for r in results if r["counts"]["failed"]]
    for case in planted.cases():
        assert amounts(case["price"]) <= amounts(read[case["id"]][1]), f"{case['id']}: the reader kept no price"
    assert not [r["case"]["id"] for r in results if r["case"]["kind"] == "clean" and r["counts"]["reached"]]
