"""A measurement, not a test: how many of the values a person gives in words does a real model place on the right fact
(suveryn-tracker#439)? Every message of ``words_cases.json`` goes through ``facts.map_answer`` as the gateway sends it, and
is counted per value: placed as the person gave it, placed otherwise, left out, or refused because it isn't all in their
words; and the values placed that nobody gave. Needs a llama-server (``scripts/gpu-round.sh`` with WORDS=on runs it):

    python packages/harness/tests/words_experiment.py --url http://127.0.0.1:8080 --out words.json

It also runs with the code from before #439 (a checkout of an older commit), where ``map_answer`` gives the values alone:
the round does so with COMPARE_REF, so that the two can be compared. Fictional text only.
"""
from __future__ import annotations

import argparse
import asyncio
import inspect
import json
import re
import time
from pathlib import Path

from suveryn_harness import LlamaServerClient, LLMSettings
from suveryn_harness.facts import map_answer
from suveryn_harness.service import ChatService
from suveryn_harness.values import read

SET = json.loads((Path(__file__).parent / "words_cases.json").read_text(encoding="utf-8"))
COUNTS = ("placed", "otherwise", "left_out", "refused", "nobody_gave", "nobody_gave_refused")


def meaning(value: str) -> tuple[set, set]:
    """A value's amounts, numbers and dates by what they mean, and its other words, but for the euro's."""
    found, rest = read(value), value
    for f in reversed(found):
        rest = rest[:f.start] + " " + rest[f.end:]
    return {(f.kind, f.value) for f in found}, set(re.findall(r"[^\W_]+", rest.casefold())) - {"eur", "euro", "euros"}


def count(gives: dict[str, str], values: dict[str, str], refused: dict[str, str]) -> dict[str, int]:
    out = dict.fromkeys(COUNTS, 0)
    for fact, value in gives.items():
        out["refused" if fact in refused else "left_out" if fact not in values
            else "placed" if meaning(values[fact]) == meaning(value) else "otherwise"] += 1
    out["nobody_gave"] = len(values.keys() - gives.keys())
    out["nobody_gave_refused"] = len(refused.keys() - gives.keys())
    return out


async def run(url: str) -> list[dict]:
    service, results = ChatService(LlamaServerClient(LLMSettings(base_url=url))), []
    takes_kinds = "kinds" in inspect.signature(map_answer).parameters
    try:
        for case in SET["cases"]:
            language = case["language"]
            labels, choices = SET["facts"][language], {"pay": SET["options"][language]}
            now = SET["now"][language] if case["at"] == "checkpoint" else {}
            started = time.monotonic()
            mapped, _ = await map_answer(lambda req: service.answer(req, "round"), labels, now, case["text"], choices, *([SET["kinds"]] if takes_kinds else []))
            values, refused = (mapped, {}) if isinstance(mapped, dict) else (mapped.values, mapped.refused)
            # a value the fact has already changes nothing, as the gateway sees it
            values = {f: v for f, v in values.items() if v != now.get(f)}
            results.append({**case, "seconds": round(time.monotonic() - started, 1), "values": values, "refused": refused,
                            "counts": count(case["gives"], values, refused)})
    finally:
        await service.llm.aclose()
    return results


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--url", required=True)
    p.add_argument("--out", type=Path)
    a = p.parse_args()
    results = asyncio.run(run(a.url))
    total = {name: sum(r["counts"][name] for r in results) for name in COUNTS}
    given = sum(len(r["gives"]) for r in results)
    seconds = sorted(r["seconds"] for r in results)
    print(f"a person's words: {total['placed']} of {given} values placed as given; otherwise {total['otherwise']}, left out {total['left_out']}, "
          f"refused {total['refused']}; nobody gave: {total['nobody_gave']} stored, {total['nobody_gave_refused']} refused; "
          f"median {seconds[len(seconds) // 2]} s")
    for r in results:
        if r["values"].keys() != r["gives"].keys() or r["counts"]["otherwise"]:
            print(f"  {r['language']} {r['at']}: {r['text']} -> {r['values']}; refused {r['refused']}")
    if a.out:
        a.out.write_text(json.dumps({"given": given, "total": total, "cases": results}, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
