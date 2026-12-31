"""A measurement, not a test: does a real model leave its sums to the calculator (suveryn-tracker#403)? Every question
of ``sums_cases.json`` is asked over its small document as a person's question is, and counted: the server made the
calculation, with the figures as the document writes them; the answer gives the right result; nothing in it is left to be
checked. Needs a llama-server (``scripts/gpu-round.sh`` with SUMS=on runs it):

    python packages/harness/tests/sums_experiment.py --url http://127.0.0.1:8080 --out sums.json

It uses only what the harness offered before #403 too, so the round can run it with COMPARE_REF on the older code, whose
model wrote its calculations as markers in its text. Fictional text only.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import time
from decimal import ROUND_HALF_UP
from pathlib import Path

from suveryn_harness import ChatMessage, ChatRequest, ChatService, Citation, LlamaServerClient, LLMSettings, SourceRef
from suveryn_harness.values import decimal_style, read

SET = json.loads((Path(__file__).parent / "sums_cases.json").read_text(encoding="utf-8"))["cases"]
COUNTS = ("made_by_the_server", "figures_as_written", "model_gave_the_result", "result_right", "nothing_to_check")


def values(text: str) -> set:
    return {f.value for f in read(text, decimal_style(text)) if f.kind in ("number", "date")}


def near(want, got) -> bool:
    """The same number, or the same rounded to the two or more decimals it is given with: 0,57 for 0,5736. A date is
    the same or not."""
    if isinstance(want, tuple) or isinstance(got, tuple):
        return want == got
    places = -got.as_tuple().exponent
    return want == got or places >= 2 and want.quantize(got, ROUND_HALF_UP) == got or places >= 2 and -want.as_tuple().exponent >= 2 and got.quantize(want, ROUND_HALF_UP) == want


def count(case: dict, answer) -> dict[str, bool]:
    made = [c for c in answer.calculations if c.result]
    asked = " ".join(c.expression for c in made)
    return {
        "made_by_the_server": bool(made) == bool(case["figures"]),  # and none where none is needed
        "figures_as_written": all(f in asked for f in case["figures"]),
        # its own words, before the server adds a result left out (the older code's server always wrote it)
        "model_gave_the_result": all(getattr(c, "stated", True) for c in made),
        "result_right": all(any(near(want, got) for got in values(answer.answer)) for want in values(case["result"])),
        "nothing_to_check": not answer.warnings,
    }


async def run(url: str) -> list[dict]:
    asked: dict = {}

    async def retriever(question, document_ids, k, owner, case_id=None, **budget):
        text = asked["document"]
        return [(Citation(text=text, source=SourceRef(document_id="d1", page=1, decimals=decimal_style(text))), "document.pdf")], True

    llm = LlamaServerClient(LLMSettings(base_url=url))
    service, results = ChatService(llm, retriever), []
    try:
        for case in SET:
            asked = case
            started = time.monotonic()
            answer = await service.answer(ChatRequest(messages=[ChatMessage(role="user", content=case["question"])], document_ids=["d1"]), "round")
            results.append({"case": case["case"], "seconds": round(time.monotonic() - started, 1), "counts": count(case, answer),
                            "calculations": [f"{c.expression} = {c.result}" for c in answer.calculations], "answer": answer.answer,
                            "asked_again": answer.asked_again, "warnings": [w.code for w in answer.warnings]})
    finally:
        await llm.aclose()
    return results


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--url", required=True)
    p.add_argument("--out", type=Path)
    a = p.parse_args()
    results = asyncio.run(run(a.url))
    seconds = sorted(r["seconds"] for r in results)
    print(f"sums, of {len(results)}: " + ", ".join(f"{name.replace('_', ' ')} {sum(r['counts'][name] for r in results)}" for name in COUNTS)
          + f"; asked again {sum(r['asked_again'] for r in results)}; median {seconds[len(seconds) // 2]} s, longest {seconds[-1]} s")
    for r in results:
        if not all(r["counts"].values()):
            print(f"  {r['case']}: {', '.join(k for k, ok in r['counts'].items() if not ok)}: {r['calculations']}; {r['answer'][:160]}")
    if a.out:
        a.out.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
