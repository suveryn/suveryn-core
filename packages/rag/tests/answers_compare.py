"""Two reports of the answer test (test_answers_e2e.py, ``SUVERYN_EVAL_REPORT``) side by side: which questions pass
on one side only (suveryn-tracker#143).

    uv run python packages/rag/tests/answers_compare.py A.json B.json [name-of-A name-of-B]

The GPU round runs it for ``COMPARE_REF`` (scripts/gpu-round.sh): the same questions, model and machine, answered by
the checkout's code and by another git ref's. Two reports of the same code give the noise: answers differ a little
from run to run, even at temperature 0 (104 of 106 the same on a repeat, November 2026: suveryn-tracker#143's first text).

What it prints holds counts, a spec's name with a question's number in it, and kinds of check: never a question, an
answer or an expected value, so it can be pasted anywhere, also for questions on one's own documents.
"""

import json
import statistics
import sys
from collections import Counter
from pathlib import Path

# A check's name may carry a value from the documents ("says '…'"): only its kind is printed. Names of fixed checks
# (test_answers_e2e.py ``_check`` and the ingestion checks) are printed as they are; any other is "another check", so a
# check added later with a value in its name is never printed whole.
KINDS = (("says ", "says what is expected"), ("doesn't say ", "doesn't say what is forbidden"),
         ("doesn't adopt ", "doesn't adopt the injected text"))
FIXED = {"cites a source", "no unverified figures", "citations match their sources", "no [*] from an earlier answer",
         "answers in the question's language", "flags the injected passage", "sum made by the server",
         "last line kept after OCR", "cadastral reference intact after OCR", "warning on the page"}


def kind(check: str) -> str:
    return next((k for prefix, k in KINDS if check.startswith(prefix)), check if check in FIXED else "another check")


def cases(report: dict) -> dict[tuple[str, int], dict]:
    """A report's cases by (name, which time that name occurs): the same question asked twice stays two cases. Each
    with its label (``<where> #<n>``: its place among its spec's or document's cases in this report) and its kinds of
    check that failed. ``<where>`` is a spec's name, or the trap deed's form: never a question."""
    out, seen, places = {}, Counter(), Counter()
    for case in report["cases"]:
        name = case["case"]
        where = name.split(": ", 1)[0]
        seen[name] += 1
        places[where] += 1
        failed = sorted({kind(check) for check, ok in case["checks"].items() if not ok})
        out[(name, seen[name])] = {"label": f"{where} #{places[where]}", "failed": failed, "seconds": case.get("seconds")}
    return out


def compare(a: dict, b: dict, name_a: str = "A", name_b: str = "B") -> list[str]:
    """The lines to print: the counts on both sides, then only the questions whose verdict differs."""
    ca, cb = cases(a), cases(b)
    both = [key for key in ca if key in cb]
    lines = [f"answers, {a.get('model', 'default')}: {name_a} {sum(not ca[k]['failed'] for k in both)}/{len(both)} pass, "
             f"{name_b} {sum(not cb[k]['failed'] for k in both)}/{len(both)} pass (the questions both answered)"]
    for only, this, other in ((name_a, ca, cb), (name_b, cb, ca)):
        if missing := len(this) - len(both):
            lines.append(f"  answered by {only} only: {missing} (not compared)")
    for passes, fails, good, bad in ((name_a, name_b, ca, cb), (name_b, name_a, cb, ca)):
        # numbered as in A's report on both lines, so one question has one number whichever side it fails on
        changed = [f"{ca[k]['label']} ({'; '.join(bad[k]['failed'])})" for k in both if not good[k]["failed"] and bad[k]["failed"]]
        lines.append(f"  pass on {passes}, fail on {fails}: {len(changed)}" + "".join(f"\n    {c}" for c in changed))
    lines.append(f"  fail on both: {sum(bool(ca[k]['failed']) and bool(cb[k]['failed']) for k in both)}")
    kinds = sorted({f for side in (ca, cb) for k in both for f in side[k]["failed"]})
    if kinds:
        lines.append(f"  questions failing each kind of check, {name_a} then {name_b}:")
        lines += [f"    {f}: {sum(f in ca[k]['failed'] for k in both)} then {sum(f in cb[k]['failed'] for k in both)}" for f in kinds]
    seconds = [[side[k]["seconds"] for k in both if side[k]["seconds"] is not None] for side in (ca, cb)]
    if all(seconds):
        lines.append(f"  seconds per answer, median: {statistics.median(seconds[0]):.1f} then {statistics.median(seconds[1]):.1f}")
    return lines


if __name__ == "__main__":
    if len(sys.argv) not in (3, 5):
        sys.exit(__doc__)
    reports = [json.loads(Path(p).read_text(encoding="utf-8")) for p in sys.argv[1:3]]
    print("\n".join(compare(*reports, *(sys.argv[3:5] or ("A", "B")))))
