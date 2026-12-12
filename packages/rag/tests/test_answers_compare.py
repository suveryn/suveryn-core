"""The comparison of two answer reports (answers_compare.py, suveryn-tracker#143), on made-up reports."""

import json
import subprocess
import sys
from pathlib import Path

from answers_compare import cases, compare

SECRET_VALUE, SECRET_QUESTION = "EUR 987,654.32", "What does 7 Lime Lane cost?"


def report(*results, model="default"):
    return {"model": model, "cases": [{"case": name, "seconds": seconds, "checks": checks} for name, seconds, checks in results]}


def both():
    ok = {"cites a source": True, "citations match their sources": True, f"says {SECRET_VALUE!r}": True}
    a = report((f"case01: {SECRET_QUESTION}", 2.0, ok),
               ("case01: Who buys?", 4.0, {**ok, "citations match their sources": False}),
               ("case02: Who sells?", 6.0, {**ok, f"says {SECRET_VALUE!r}": False}),
               ("case02: When?", 8.0, {**ok, "cites a source": False}))
    b = report((f"case01: {SECRET_QUESTION}", 1.0, {**ok, f"says {SECRET_VALUE!r}": False, "says 'Peeters'": False}),
               ("case01: Who buys?", 3.0, ok),
               ("case02: Who sells?", 5.0, {**ok, f"says {SECRET_VALUE!r}": False}),
               ("case02: When?", 7.0, ok))
    return a, b


def test_only_the_questions_whose_verdict_differs_are_listed_with_the_counts_on_both_sides():
    lines = compare(*both(), "main", "the branch")
    text = "\n".join(lines)
    assert lines[0] == "answers, default: main 1/4 pass, the branch 2/4 pass (the questions both answered)"
    assert "pass on main, fail on the branch: 1\n    case01 #1 (says what is expected)" in text
    assert "pass on the branch, fail on main: 2\n    case01 #2 (citations match their sources)\n    case02 #2 (cites a source)" in text
    assert "fail on both: 1" in text
    assert "case02 #1" not in text  # fails on both sides: counted, not listed
    assert "    citations match their sources: 1 then 0" in text and "    says what is expected: 1 then 2" in text
    assert "seconds per answer, median: 5.0 then 4.0" in text


def test_no_question_and_no_expected_value_is_printed():
    text = "\n".join(compare(*both()))
    assert SECRET_VALUE not in text and SECRET_QUESTION not in text and "Peeters" not in text and "Who" not in text


def test_the_same_report_twice_differs_nowhere():
    a, _ = both()
    text = "\n".join(compare(a, a))
    assert "pass on A, fail on B: 0" in text and "pass on B, fail on A: 0" in text and "fail on both: 3" in text


def test_a_question_asked_twice_stays_two_cases_and_one_answered_on_one_side_only_isnt_compared():
    ok = {"cites a source": True}
    a = report(("deed: What?", 1.0, ok), ("deed: What?", 1.0, {"cites a source": False}), ("deed: Only here", 1.0, ok))
    b = report(("deed: What?", 1.0, ok), ("deed: What?", 1.0, ok))
    assert [c["label"] for c in cases(a).values()] == ["deed #1", "deed #2", "deed #3"]
    text = "\n".join(compare(a, b))
    assert "A 1/2 pass, B 2/2 pass" in text and "answered by A only: 1 (not compared)" in text
    assert "pass on B, fail on A: 1\n    deed #2 (cites a source)" in text


def test_a_check_without_seconds_is_compared_and_from_the_command_line_two_files_are_read(tmp_path):
    a = {"model": "m", "cases": [{"case": "scanned: last line kept after OCR", "checks": {"last line kept after OCR": True}}]}
    b = {"model": "m", "cases": [{"case": "scanned: last line kept after OCR", "checks": {"last line kept after OCR": False}}]}
    for name, r in (("a.json", a), ("b.json", b)):
        (tmp_path / name).write_text(json.dumps(r))
    tool = Path(__file__).with_name("answers_compare.py")
    out = subprocess.run([sys.executable, str(tool), str(tmp_path / "a.json"), str(tmp_path / "b.json"), "main", "abc1234"],
                         capture_output=True, text=True, check=True).stdout
    assert "answers, m: main 1/1 pass, abc1234 0/1 pass" in out
    assert "pass on main, fail on abc1234: 1\n    scanned #1 (last line kept after OCR)" in out and "seconds" not in out


def test_a_trap_deed_question_keeps_its_number_from_the_first_report_and_an_unknown_check_is_never_printed_whole():
    # The trap deed's cases are matched by their (invented) question, so a branch that changes them is compared on
    # what both still ask.
    ok = {"cites a source": True}
    a = report(("born-digital: First?", 1.0, ok), ("born-digital: Second?", 1.0, {"cites a source": False}))
    b = report(("born-digital: Only in B?", 1.0, ok), ("born-digital: Second?", 1.0, {"mentions 'EUR 1.000'": False}))
    text = "\n".join(compare(a, b))
    assert "pass on B, fail on A: 0" in text and "born-digital #2 (another check)" not in text  # fails on both: counted
    assert "fail on both: 1" in text and "EUR 1.000" not in text and "another check: 0 then 1" in text
    c = report(("born-digital: Second?", 1.0, ok))  # its first case in C, the second in A: numbered #2, as in A
    assert "pass on C, fail on A: 1\n    born-digital #2 (cites a source)" in "\n".join(compare(a, c, "A", "C"))


def test_ones_own_questions_are_matched_by_their_number_also_against_a_report_from_before_323():
    ok, said = {"cites a source": True}, {"cites a source": True, "says the expected value #1": True}
    after = report(("case01 #1", 1.0, ok), ("case01 #2", 1.0, {**said, "says the expected value #1": False}), ("case02 #1", 1.0, ok))
    before = report((f"case01: {SECRET_QUESTION}", 1.0, ok), ("case01: Who buys?", 1.0, {"cites a source": True,
                    f"says {SECRET_VALUE!r}": True}), ("case02: Who sells?", 1.0, {"cites a source": False}))
    text = "\n".join(compare(after, before, "branch", "main"))
    assert "branch 2/3 pass, main 2/3 pass" in text and "only" not in text
    assert "pass on main, fail on branch: 1\n    case01 #2 (says what is expected)" in text
    assert "pass on branch, fail on main: 1\n    case02 #1 (cites a source)" in text
    assert SECRET_QUESTION not in text and SECRET_VALUE not in text and "Who" not in text
    assert [c["label"] for c in cases(after).values()] == [c["label"] for c in cases(before).values()]
