"""A person's words for a choice become its option (Runtime.normalise): in the run's language, in any other
language the pack has, or as the id; anything else is no value. Without a database: the runtime's method alone."""

from suveryn_api_gateway.playbook_runtime import Runtime
from suveryn_playbooks import by_slug


def test_a_choice_is_normalised_from_its_words_in_any_language_or_its_id():
    p = by_slug("company-formation")  # the fictional test pack (conftest.py)
    runtime = Runtime(store=None, documents=None, uploaded=None)  # type: ignore[arg-type]
    for given, lang, expected in (("In cash", "nl", "cash"), ("in geld", "nl", "cash"), ("En nature", "nl", "in_kind"), ("mixed", "fr", "mixed"),
                                  ("In kind", "en", "in_kind"), ("gold bars", "nl", ""), ("", "nl", "")):
        assert runtime.normalise(p, "contribution_kind", given, lang) == expected, (given, lang)
    assert runtime.normalise(p, "seat", "  Kapelhoek 18  ", "nl") == "Kapelhoek 18"  # other kinds pass as written


class _Versions:
    """A run's facts as the store gives them, and the checks the runtime writes back."""

    def __init__(self, versions: dict):
        self.versions, self.checks = versions, None

    def current_versions(self, run_id):
        return self.versions

    def set_checks(self, run_id, checks):
        self.checks = checks


def _version(value: str, status: str, kind: str) -> dict:
    return {"value": value, "status": status, "source": {"kind": kind}}


def test_a_conditional_check_is_dropped_only_on_a_persons_choice():
    """suveryn-tracker#413: the formation's two checks on money carry ``when: contribution_kind != in_kind``. A choice
    the model read as in kind, or one nobody gave, drops neither; a person's does."""
    import uuid
    from types import SimpleNamespace

    from suveryn_api_gateway.playbook_runtime import person_value

    p = by_slug("company-formation")
    run = SimpleNamespace(id=str(uuid.uuid4()))
    money = {"contributions_add_up", "bank_certifies_the_contribution"}
    for choice, dropped in ((_version("in_kind", "proposed", "document"), False), (None, False),
                            (_version("", "not_established", "none"), False), (_version("cash", "proposed", "person"), False),
                            (_version("in_kind", "proposed", "person"), True), (_version("in_kind", "confirmed", "person"), True)):
        store = _Versions({"contribution_kind": choice} if choice else {})
        results = Runtime(store=store, documents=None, uploaded=None).recheck(run, p)  # type: ignore[arg-type]
        assert (not money & results.keys()) is dropped, choice
        assert store.checks == results and "shares_add_up" in results  # a check without a condition always has its result
    assert person_value(_version("in_kind", "proposed", "document")) == "" and person_value(_version("in_kind", "confirmed", "document")) == "in_kind"


def test_the_choices_that_decide_the_steps_are_read_as_the_loader_reads_a_condition():
    """Review of suveryn-tracker#413: a condition written without spaces (``start==immediately``, which the loader takes)
    named no choice when its first word was taken, so that choice could be left open."""
    from dataclasses import replace

    from suveryn_api_gateway.playbook_runtime import deciding

    p = by_slug("company-formation")
    assert deciding(p) == {"contribution_kind"}
    tight = replace(p, steps=tuple(replace(s, when=s.when.replace(" ", "")) for s in p.steps))
    assert any("!=" in s.when and " " not in s.when for s in tight.steps if s.when) and deciding(tight) == {"contribution_kind"}
