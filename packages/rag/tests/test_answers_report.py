"""The answer test's report on one's own documents holds counts and kinds of check only (answers_report.py,
suveryn-tracker#323), on a made-up spec and made-up answers."""

import json
from pathlib import Path
from types import SimpleNamespace

from answers_compare import compare
from answers_report import case_name, check, own_cases, report, with_value

QUESTION, PRICE, PARTY, FORBIDDEN = "What does 7 Lime Lane cost the Peeters family?", "EUR 987,654.32", "Peeters", "Wolfs"


def answer(text, *, cited=1, issues=()):
    passage = SimpleNamespace(text="A passage of the documents.")
    return SimpleNamespace(answer=text, citations=[passage] * cited, unverified_figures=[], citation_issues=list(issues),
                           instruction_like_sources=[], calculations=[])


def spec(tmp_path):
    (tmp_path / "case03.json").write_text(json.dumps({"show_answers": True, "questions": [
        {"q": "Who signs?", "expect": [PARTY]},
        {"q": QUESTION, "expect": [[PRICE, "987.654,32"], PARTY], "forbid": [FORBIDDEN]}]}))
    (tmp_path / "case03.pdf").write_bytes(b"%PDF-1.4")
    return own_cases(tmp_path)


def run(cases, answers):
    results = [{"case": case_name(c), "seconds": 1.0, "checks": check(c, a)} for c, a in zip(cases, answers, strict=True)]
    return report(None, results)


def test_a_report_on_ones_own_documents_holds_no_question_no_expected_or_forbidden_value_and_no_answer(tmp_path):
    said = f"The buyers, the {PARTY} family [1], pay {PRICE} [1]; {FORBIDDEN} [1] sells."
    written = run(spec(tmp_path), [answer(said), answer(f"{FORBIDDEN} pays [1].")])
    text = json.dumps(written, ensure_ascii=False)
    for secret in (QUESTION, "Who signs?", PRICE, "987.654,32", PARTY, FORBIDDEN, "Lime Lane", "buyers", "pays"):
        assert secret not in text, secret
    assert [c["case"] for c in written["cases"]] == ["case03 #1", "case03 #2"]
    assert written["failures"] == ["case03 #2 -> says the expected value #1", "case03 #2 -> says the expected value #2",
                                   "case03 #2 -> doesn't say the forbidden value #1"]
    assert (written["passed"], written["total"], written["model"]) == (1, 2, "default")


def test_what_the_gpu_round_prints_from_it_holds_none_of_them_either(tmp_path):
    cases = spec(tmp_path)
    here = run(cases, [answer(f"{PARTY} [1]."), answer(f"{PRICE} [1], {PARTY} [1].")])
    there = run(cases, [answer(f"{PARTY}."), answer(f"{FORBIDDEN} pays [1].")])
    text = "\n".join(compare(here, there)) + "\n".join(here["failures"] + there["failures"])
    assert "case03 #1 (cites a source)" in text and "case03 #2 (doesn't say what is forbidden; says what is expected)" in text
    for secret in (QUESTION, "Who signs?", PRICE, PARTY, FORBIDDEN):
        assert secret not in text, secret


def test_a_question_keeps_its_number_in_its_spec_and_the_trap_deeds_keep_their_invented_questions(tmp_path):
    cases = spec(tmp_path)
    assert [(c["spec"], c["number"], c["doc"]) for c in cases] == [("case03", n, ["external:case03.pdf"]) for n in (1, 2)]
    assert case_name({"doc": "born-digital", "q": "Wat is de koopprijs?"}) == "born-digital: Wat is de koopprijs?"
    follow_up = {"doc": "born-digital", "q": "Wat is de koopprijs?", "conversation": "follow-ups"}
    assert case_name(follow_up, 2) == "born-digital (follow-ups, question 3): Wat is de koopprijs?"


def test_the_owners_own_file_keeps_naming_the_value_as_it_did(tmp_path):
    _, case = spec(tmp_path)
    failed = [name for name, ok in check(case, answer(f"{FORBIDDEN} pays [1].")).items() if not ok]
    assert [with_value(name, case) for name in failed] == [f"says '{PRICE} or 987.654,32'", f"says '{PARTY}'",
                                                           f"doesn't say '{FORBIDDEN}'"]


def test_a_value_that_isnt_text_is_refused_by_its_spec_and_number_only(tmp_path):
    # As a number it would fail inside a check, where a long traceback prints the answer and the value beside it.
    for bad in ({"expect": [987654]}, {"expect": [[PRICE, 987654]]}, {"forbid": [987654]}, {"calc": 987654}):
        (tmp_path / "case04.json").write_text(json.dumps({"questions": [{"q": "Fine?"}, {"q": QUESTION, **bad}]}))
        try:
            own_cases(tmp_path)
        except ValueError as e:
            assert str(e).startswith("case04 #2: ") and "987654" not in str(e) and QUESTION not in str(e)
        else:
            raise AssertionError(f"accepted {bad}")


def test_the_gpu_round_runs_the_answer_test_with_short_tracebacks_and_keeps_an_older_refs_output_off_the_screen():
    script = (Path(__file__).parents[3] / "scripts" / "gpu-round.sh").read_text()
    assert '[ "$file" = test_answers_e2e.py ] && tb=(--tb=short)' in script and '"${tb[@]}"' in script
    ref = script[script.index("answers_on_ref() {"):script.index("playbook_runs() {")]
    assert "--tb=short" in ref and '> "$RESULTS/$name.log" 2>&1' in ref and "tee" not in ref
