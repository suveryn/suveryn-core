"""The manifest loader (``suveryn_playbooks.manifest``): what it accepts, what it refuses and how
it says so, and that deed intake as a manifest is the deed intake that was code."""

import dataclasses
import json
import os
import re
from pathlib import Path

import pytest
from suveryn_playbooks import DEED_INTAKE, Wording
from suveryn_playbooks.manifest import ManifestError, answer_scaffold, json_schema, load, parse, read_schema

FIXTURES = Path(__file__).parent / "fixtures"
PACK = Path(__file__).parents[1] / "src" / "suveryn_playbooks" / "be_notary"

MINIMAL = """\
manifest: 3
id: playbook/be-notary/example
pack: pack/be-notary
version: "1.0"
name: Example
case_types: [sale]
facts:
  - id: price
    ask: the price
    kind: amount
  - id: sellers
    ask: who sells
instructions: Read the excerpts and fill in the table.
steps:
  - {id: read, kind: read, facts: all}
  - {id: confirm, kind: checkpoint}
  - {id: summary, kind: produce}
"""

WORDS = {lang: Wording("Example", "An example", {"price": "Price", "sellers": "Sellers"}) for lang in ("en", "nl", "fr")}


def test_deed_intake_reads_what_1_0_read():
    """The snapshot is ``DEED_INTAKE`` 1.0 as main built it in Python (669e5c6). 1.1 added the routine
    (format 2); 1.2 asks for the answer as JSON of the facts' shape instead of a table (format 3); 1.3 makes
    the parties and the conditions lists and adds checks; 1.4 has the deed's deadline and a condition's term count
    from the agreement's date when written as a term; 1.5 reads each fact from the documents that state it; 1.6 works a
    deposit written as a share of the price out, and working days on the pack's calendar; 1.7 checks a party's register
    number by its check digits; 1.8 widens the agreement's date and the deed's deadline to what the documents write;
    1.9 says a seller and a buyer are one entry per person or company; 1.10 checks the cadastral reference's form.
    The thirteen facts are 1.0's by id and order (their questions too, but for those two, widened in 1.8), and
    every 1.0 label is kept byte for byte, so a run made under 1.0 reads the same facts and a notary sees
    the same words; the three lists' entries have words of their own. The instructions keep 1.0's rules
    (as written, never guess, the documents' language) and differ only in the answer's shape."""
    old = json.loads((FIXTURES / "deed-intake-1.0.json").read_text(encoding="utf-8"))
    new = json.loads(json.dumps(dataclasses.asdict(DEED_INTAKE)))  # tuples to lists, as the snapshot has them
    assert new["version"] == "1.10" and old["version"] == "1.0" and new["format"] == 3
    for k in ("id", "pack", "name", "case_types"):
        assert new[k] == old[k], k
    assert [f["id"] for f in new["facts"]] == [f["id"] for f in old["facts"]]
    lists = {"sellers", "buyers", "conditions"}
    widened = {"agreement_date": "the date the private agreement was signed or drawn up",  # 1.8: still the same facts
               "deed_deadline": "the date by which the notarial (authentic) deed must be signed or passed"}
    assert [{k: f[k] for k in ("id", "ask", "kind")} for f in new["facts"] if f["id"] not in lists | set(widened)] == \
        [f for f in old["facts"] if f["id"] not in lists | set(widened)]
    for fid, start in widened.items():
        was = next(f for f in old["facts"] if f["id"] == fid)
        now = next(f for f in new["facts"] if f["id"] == fid)
        assert now["ask"].startswith(start) and now["kind"] == was["kind"], fid
    assert all(f["kind"] == "list" and f["fields"] for f in new["facts"] if f["id"] in lists)
    for words in ("as the documents write it", "never guess, never fill in from general knowledge", "language of the documents"):
        assert words in old["instructions"] and words in new["instructions"], words
    assert "table" in old["instructions"] and "table" not in new["instructions"].split("Answer with one JSON")[0]
    assert new["instructions"].endswith(answer_scaffold(DEED_INTAKE.facts))
    renamed = {"fr": "Analyse de l'acte"}  # "Intake de l'acte" was an anglicism (pod round of aebf5bc, finding 15)
    for lang, words in old["text"].items():
        assert new["text"][lang]["summary"] == words["summary"], lang
        assert new["text"][lang]["title"] == renamed.get(lang, words["title"]), lang
        assert {k: v for k, v in new["text"][lang]["labels"].items() if "." not in k} == words["labels"], lang
        assert set(new["text"][lang]["checks"]) == {"a_seller", "a_buyer", "deposit_within_price", "deed_after_agreement", "conditions_before_deed"}
    assert [(s["id"], s["kind"]) for s in new["steps"]] == [("agreement", "request"), ("title_deed", "request"), ("certificates", "request"),
                                                            ("agreement_read", "read"), ("title_read", "read"), ("certificates_read", "read"), ("missing", "ask"),
                                                            ("a_seller", "check"), ("a_buyer", "check"), ("deposit_within_price", "check"),
                                                            ("deed_after_agreement", "check"), ("conditions_before_deed", "check"),
                                                            ("confirm", "checkpoint"), ("summary", "produce")]


def test_the_shortest_routine_reads_confirms_and_produces():
    p = parse(MINIMAL).to_playbook(WORDS)
    assert [(s.id, s.kind, s.needs, s.facts) for s in p.steps] == [
        ("read", "read", (), ("price", "sellers")), ("confirm", "checkpoint", ("read",), ()), ("summary", "produce", ("confirm",), ())]
    assert p.step("confirm") is not None and p.step("nothing") is None


STEPS = """\
steps:
  - {id: agreement, kind: request, min: 2, allow_none: true}
  - {id: read, kind: read, facts: all}
  - {id: missing, kind: ask, facts: [price]}
  - {id: confirm, kind: checkpoint}
  - {id: summary, kind: produce}
"""
WITH_STEPS = MINIMAL[:MINIMAL.index("steps:\n")] + STEPS


def test_a_manifest_resolves_its_steps():
    p = parse(WITH_STEPS).to_playbook(WORDS)
    assert p.format == 3
    agreement, read, missing, confirm, summary = p.steps
    assert agreement.kind == "request" and agreement.min == 2 and agreement.allow_none and agreement.needs == ()
    assert read.facts == ("price", "sellers") and read.needs == ("agreement",)   # "all" expanded; needs defaults to the step before
    assert missing.facts == ("price",) and confirm.by == "anyone_in_case" and summary.template == "summary"
    assert summary.needs == ("confirm",)


@pytest.mark.parametrize(
    "old, new, said",
    [
        ("manifest: 3", "manifest: 2", "'manifest' must be 3 (the format this product reads); got 2"),
        ("  - {id: confirm, kind: checkpoint}\n", "", "needs a checkpoint"),
        ("  - {id: summary, kind: produce}\n", "  - {id: summary, kind: produce, needs: [read]}\n", "nothing is produced before a checkpoint"),
        ("  - {id: missing, kind: ask, facts: [price]}\n", "  - {id: missing, kind: ask, facts: [price], needs: [agreement]}\n", "before any read step it needs reads them"),
        ("  - {id: read, kind: read, facts: all}\n", "  - {id: read, kind: read, facts: [colour]}\n", "fact 'colour' is not one of the playbook's facts"),
        ("  - {id: confirm, kind: checkpoint}\n", "  - {id: confirm, kind: checkpoint, needs: [summary]}\n", "in a circle"),
        ("  - {id: confirm, kind: checkpoint}\n", "  - {id: read, kind: checkpoint}\n", "read listed twice"),
        ("  - {id: agreement, kind: request, min: 2, allow_none: true}\n", "  - {id: agreement, kind: request, facts: all}\n", "facts does not apply to this kind"),
        ("  - {id: read, kind: read, facts: all}\n", "  - {id: read, kind: read}\n", "facts is required"),
        ("  - {id: summary, kind: produce}\n", "  - {id: summary, kind: produce, needs: [nowhere]}\n", "needs 'nowhere', which is not a step"),
    ],
    ids=["format-2-retired", "no-checkpoint", "produce-before-checkpoint", "ask-before-read", "unknown-fact", "cycle",
         "step-twice", "field-of-another-kind", "read-without-facts", "unknown-need"],
)
def test_a_wrong_routine_is_refused_and_the_error_names_the_step(old, new, said):
    text = WITH_STEPS.replace(old, new, 1)
    assert text != WITH_STEPS
    with pytest.raises(ManifestError) as e:
        parse(text, where="example.yaml")
    assert said in str(e.value), str(e.value)


def test_a_manifest_without_steps_is_refused():
    with pytest.raises(ManifestError, match="steps: Field required"):
        parse(MINIMAL[:MINIMAL.index("steps:\n")])


def test_questions_come_from_the_packs_wording():
    words = Wording("Example", "An example", {"price": "Price", "sellers": "Sellers"},
                    {"agreement": "Upload the agreement.", "missing": "What is {label}?", "missing.sellers": "Who sells?"})
    assert words.question("agreement") == "Upload the agreement."
    assert words.question("missing", "price") == "What is Price?"       # the template, with the label
    assert words.question("missing", "sellers") == "Who sells?"         # the fact's own text wins
    assert words.question("nothing") == "" and words.question("nothing", "price") == "Price"


def test_a_minimal_manifest_loads():
    m = parse(MINIMAL)
    p = m.to_playbook(WORDS)
    assert p.id == "playbook/be-notary/example" and p.slug == "example" and p.version == "1.0" and p.format == 3
    assert [(f.id, f.kind) for f in p.facts] == [("price", "amount"), ("sellers", "text")]
    assert p.instructions == "Read the excerpts and fill in the table.\n\n" + answer_scaffold(p.facts)
    assert p.instructions.endswith('"sources": [<excerpt numbers>]}\n}\nA fact the excerpts do not contain gets "value": null and '
                                   '"sources": []. Every value is a string copied as the documents write it; never a number or a date in another form.')
    assert '  "price": {"value": <the price; copied as written, or null>, "sources": [<excerpt numbers>]},\n  "sellers":' in p.instructions
    assert p.wording("nl").title == "Example" and p.wording("de") is p.wording("en")


def test_load_reads_the_packs_wording_beside_the_file():
    p = load(PACK / "deed-intake.yaml")
    assert p.id == DEED_INTAKE.id and set(p.text) == {"en", "nl", "fr"}
    assert p.text["nl"].labels["price"] and p.text["fr"].title


@pytest.mark.parametrize(
    "old, new, said",
    [
        ("manifest: 3\n", "", "'manifest' must be 3"),                                            # the format version is required
        ("id: playbook/be-notary/example", "id: playbook/be-lawyer/example", "does not belong to pack"),
        ('version: "1.0"', 'version: "1"', "version: String should match pattern"),
        ("case_types: [sale]", "case_types: [sale, sale]", "listed twice"),
        ("case_types: [sale]", "case_types: [Sale]", "lower-case letters"),
        ("  - id: sellers\n    ask: who sells\n", "  - id: price\n    ask: again\n", "fact 'price' is listed twice"),
        ("    kind: amount\n", "    kind: money\n", "kind: Input should be 'text', 'amount', 'date', 'number', 'choice' or 'list'"),
        ("name: Example\n", "name: Example\ncolour: blue\n", "colour: Extra inputs are not permitted"),
        ("instructions: Read the excerpts and fill in the table.\n", "", "instructions: Field required"),
        ("    ask: the price\n", '    ask: ""\n', "ask: String should have at least 1 character"),
    ],
    ids=["no-format-version", "id-outside-pack", "bad-version", "case-type-twice", "case-type-case", "fact-twice",
         "unknown-kind", "unknown-key", "no-instructions", "empty-ask"],
)
def test_a_wrong_manifest_is_refused_and_the_error_names_the_field(old, new, said):
    text = MINIMAL.replace(old, new, 1)
    assert text != MINIMAL, "the fixture must actually change"
    with pytest.raises(ManifestError) as e:
        parse(text, where="example.yaml")
    assert "example.yaml" in str(e.value) and said in str(e.value), str(e.value)


def test_a_facts_format_is_ours_or_a_standard_numbers_name():
    """suveryn-tracker#100: ``format`` names one of ours (``cadastral``) or any of python-stdnum's standard numbers by its
    module name (``eu.vat``); anything else is refused when the manifest loads, not when a value is read."""
    for form in ("cadastral", "eu.vat", "fr.siren", "isbn"):
        p = parse(MINIMAL.replace("  - id: sellers\n    ask: who sells\n", f"  - id: sellers\n    ask: who sells\n    format: {form}\n", 1),
                  where="example.yaml")
        assert next(f for f in p.facts if f.id == "sellers").format == form
    p = parse(MINIMAL.replace("  - id: sellers\n    ask: who sells\n", "  - id: sellers\n    ask: who sells\n    format: [be.ssn, be.vat]\n", 1),
              where="example.yaml")
    assert DEED_INTAKE.fact("sellers").fields[2].format == "be.ssn be.vat"  # kept as names separated by spaces
    for form in ("be.passport", "os.path", "../secret", "[cadastral, be.vat]", "[]", "person_or_company"):  # the last: a name
        # from before deed intake 1.10, gone with no run or pack using it
        with pytest.raises(ManifestError, match="unknown format|form of its own|names no form"):
            parse(MINIMAL.replace("  - id: sellers\n    ask: who sells\n", f"  - id: sellers\n    ask: who sells\n    format: {form if form.startswith('[') else repr(form)}\n", 1),
                  where="example.yaml")


def test_not_yaml_and_not_a_mapping_are_refused_plainly():
    with pytest.raises(ManifestError, match="not valid YAML"):
        parse("manifest: [1", where="x.yaml")
    with pytest.raises(ManifestError, match="a manifest is a mapping"):
        parse("- just\n- a list\n", where="x.yaml")
    with pytest.raises(ManifestError, match="'manifest' must be 3.*got 4"):
        parse(MINIMAL.replace("manifest: 3", "manifest: 4"), where="x.yaml")


# ------------------------------------------------------------------ numbers and lists

LISTS = MINIMAL.replace("  - id: sellers\n    ask: who sells\n", """  - {id: sellers, ask: the sellers}
  - {id: shares, ask: the number of shares, kind: number}
  - id: founders
    ask: the founders, one entry each
    kind: list
    of:
      - {id: name, ask: the full name}
      - {id: contribution, ask: the contribution, kind: amount}
  - {id: conditions, ask: the conditions, kind: list, of: text}
""")


def test_a_manifest_has_numbers_and_lists_and_names_their_leaves_by_path():
    p = parse(LISTS).to_playbook(WORDS)
    assert p.format == 3 and [(f.id, f.kind) for f in p.facts] == [("price", "amount"), ("sellers", "text"), ("shares", "number"),
                                                                     ("founders", "list"), ("conditions", "list")]
    founders, conditions = p.fact("founders"), p.fact("conditions")
    assert [(x.id, x.kind) for x in founders.fields] == [("name", "text"), ("contribution", "amount")] and founders.leaf_kind == "text"
    assert conditions.fields == () and conditions.item_kind == "text" and conditions.leaf_kind == "text"
    assert p.leaf("founders[2].contribution") is founders.field("contribution") and p.leaf_kind("founders[2].contribution") == "amount"
    assert p.leaf("conditions[1]") is conditions and p.leaf("shares") is p.fact("shares") and p.leaf_kind("shares") == "number"
    for wrong in ("founders[1]", "founders[1].age", "conditions[1].x", "price[1]", "nobody", "founders[0].name", "founders[99].name"):
        assert p.leaf(wrong) is None and p.leaf_kind(wrong) == "text", wrong
    s = read_schema(p.facts)
    assert s["properties"]["founders"]["items"]["required"] == ["name", "contribution"] and s["properties"]["shares"] == s["properties"]["price"]
    scaffold = answer_scaffold(p.facts)
    assert '"founders": [\n    {\n      "name": {"value": <the full name; copied as written, or null>' in scaffold
    assert "A list (founders, conditions) has one entry per item the documents name" in scaffold


def test_paths_name_one_value_of_a_list():
    from suveryn_playbooks.paths import MAX_ENTRIES, entry, root, split
    assert split("price") == ("price", None, None) and split("founders[2].name") == ("founders", 2, "name") and split("conditions[1]") == ("conditions", 1, None)
    assert split("founders[0].name") == (None, None, None) and split(f"founders[{MAX_ENTRIES + 1}]") == (None, None, None)
    assert split("Founders[1]") == (None, None, None) and split("") == (None, None, None) and split("a.b") == (None, None, None)
    assert root("founders[2].name") == "founders" and root("price") == "price" and root("not a path") == "not a path"
    assert entry("founders", 2, "name") == "founders[2].name" and entry("conditions", 1) == "conditions[1]"


def test_wording_labels_a_lists_leaves_from_the_lists_and_the_fields_labels():
    w = Wording("Formation", "Reads it", {"founders": "Founder(s)", "founders.name": "Name", "conditions": "Conditions", "price": "Price"},
                {"missing": "The documents don't mention {label}."})
    assert w.label("price") == "Price" and w.label("founders[2].name") == "Founder(s) 2 · Name" and w.label("conditions[1]") == "Conditions 1"
    assert w.label("founders") == "Founder(s)" and w.label("founders[1].age") == "Founder(s) 1 · age" and w.label("nobody") == "nobody"
    assert w.question("missing", "founders[2].name") == "The documents don't mention Founder(s) 2 · Name."


@pytest.mark.parametrize(
    "old, new, said",
    [
        ("kind: list\n    of:\n      - {id: name, ask: the full name}\n      - {id: contribution, ask: the contribution, kind: amount}\n", "kind: list\n", "kind list needs 'of'"),
        ("kind: number}", "kind: number, of: text}", "'of' only applies to kind list"),
        ("      - {id: contribution, ask: the contribution, kind: amount}\n", "      - {id: name, ask: again}\n", "field name is listed twice"),
        ("kind: list, of: text}", "kind: list, of: colour}", "of"),
        ("      - {id: contribution, ask: the contribution, kind: amount}\n", "      - {id: contribution, ask: the contribution, kind: list}\n", "kind: Input should be 'text', 'amount', 'date', 'number' or 'choice'"),
    ],
    ids=["list-without-of", "of-on-a-number", "field-twice", "of-unknown-kind", "no-list-in-a-list"])
def test_a_wrong_list_is_refused_and_the_error_names_the_fact(old, new, said):
    assert old in LISTS, old
    with pytest.raises(ManifestError, match=said):
        parse(LISTS.replace(old, new), where="x.yaml")


def test_missing_wording_is_a_manifest_error(tmp_path):
    (tmp_path / "example.yaml").write_text(MINIMAL, encoding="utf-8")
    with pytest.raises(ManifestError, match="no wording for en"):
        load(tmp_path / "example.yaml")
    (tmp_path / "text").mkdir()
    for lang in ("en", "nl", "fr"):
        (tmp_path / "text" / f"{lang}.json").write_text(json.dumps({"other": {}}), encoding="utf-8")
    with pytest.raises(ManifestError, match="no usable entry for 'example'"):
        load(tmp_path / "example.yaml")


def test_the_published_schema_is_the_models():
    """``schema/playbook-manifest.schema.json`` is generated from ``Manifest``; a change to one
    without the other fails here (regenerate: ``python -m suveryn_playbooks.manifest``)."""
    published = json.loads((Path(__file__).parents[1] / "schema" / "playbook-manifest.schema.json").read_text(encoding="utf-8"))
    assert published == json_schema()


def test_a_playbook_survives_the_record_a_run_keeps():
    """A run keeps the manifest it started under (docs/design/playbooks.md): the loaded playbook written
    out as plain data and read back is the same playbook, lists and words included."""
    import json

    from suveryn_playbooks import PLAYBOOKS, from_record, to_record
    for p in (*PLAYBOOKS, parse(LISTS).to_playbook(WORDS)):
        record = json.loads(json.dumps(to_record(p)))  # as the database hands it back
        assert from_record(record) == p, p.id
    with pytest.raises(KeyError):
        from_record({"id": "playbook/be-notary/x"})


# ------------------------------------------------------------------ documents by name

NAMED = MINIMAL.replace("""  - {id: read, kind: read, facts: all}
""", """  - {id: agreement, kind: request, expects: agreement}
  - {id: title, kind: request, expects: title_deed, allow_none: true}
  - {id: read, kind: read, facts: [price], documents: [agreement]}
  - {id: read_title, kind: read, facts: [sellers], documents: [title_deed]}
""")


def test_a_request_may_be_named_and_a_read_aimed_at_it():
    assert "expects: agreement" in NAMED, MINIMAL
    p = parse(NAMED).to_playbook(WORDS)
    by = {s.id: s for s in p.steps}
    assert by["agreement"].expects == "agreement" and by["title"].expects == "title_deed" and by["title"].allow_none
    assert by["read"].documents == ("agreement",) and by["read_title"].documents == ("title_deed",) and by["read_title"].needs == ("read",)
    assert parse(MINIMAL).to_playbook(WORDS).step("read").documents == ()  # unnamed: every document, as before
    from suveryn_playbooks import from_record, to_record
    assert from_record(to_record(p)) == p


@pytest.mark.parametrize(
    "old, new, said",
    [
        ("expects: title_deed, allow_none: true}", "expects: agreement, allow_none: true}", "agreement is expected by two requests"),
        ("documents: [title_deed]}", "documents: [bank]}", "reads bank, which no request step it needs expects"),
        ("facts: [sellers], documents: [title_deed]}", "facts: [price], documents: [title_deed]}", "fact 'price' is already read by step 'read'; a fact is read once"),
        ("{id: read, kind: read, facts: [price], documents: [agreement]}", "{id: read, kind: read, facts: [price], expects: agreement}", "expects does not apply to this kind"),
    ],
    ids=["expected-twice", "unknown-document", "fact-read-twice", "expects-on-a-read"])
def test_a_wrong_named_document_is_refused_and_the_error_names_the_step(old, new, said):
    assert old in NAMED, old
    with pytest.raises(ManifestError, match=said):
        parse(NAMED.replace(old, new), where="x.yaml")


# ------------------------------------------------------------------ checks

CHECKED = LISTS.replace("""  - {id: confirm, kind: checkpoint}
""", """  - {id: shares_add_up, kind: check, rule: sum(founders.contribution) == price}
  - {id: a_founder, kind: check, rule: "count(founders) >= 1"}
  - {id: confirm, kind: checkpoint}
""")


def test_a_check_states_one_comparison_a_notary_can_read():
    from suveryn_playbooks.rules import Rule, Term, parse_rule
    p = parse(CHECKED).to_playbook(WORDS)
    by = {s.id: s for s in p.steps}
    assert by["shares_add_up"].kind == "check" and by["shares_add_up"].rule == "sum(founders.contribution) == price"
    assert by["confirm"].needs == ("a_founder",)
    r = parse_rule(by["shares_add_up"].rule, p)
    assert r == Rule(Term("sum", "founders", "contribution"), "==", Term("fact", "price"), "amount") and r.facts == ("founders", "price")
    assert str(parse_rule("count(founders) >= 1", p)) == "count(founders) >= 1" and parse_rule("count(founders) >= 1", p).value_kind == "number"
    assert parse_rule("shares != 0.5", p).right == Term("literal", literal="0.5")
    # deed intake 1.3: the latest of a list's dates against a date (the conditions' terms before the deed)
    dated = CHECKED.replace("  - {id: conditions, ask: the conditions, kind: list, of: text}\n", """  - {id: deed_date, ask: the deed's date, kind: date}
  - id: conditions
    ask: the conditions
    kind: list
    of:
      - {id: condition, ask: the condition}
      - {id: term, ask: the term, kind: date}
""")
    q = parse(dated).to_playbook(WORDS)
    r = parse_rule("latest(conditions.term) <= deed_date", q)
    assert r == Rule(Term("latest", "conditions", "term"), "<=", Term("fact", "deed_date"), "date") and str(r) == "latest(conditions.term) <= deed_date"
    assert parse_rule("earliest(conditions.term) > deed_date", q).left.kind == "earliest"
    with pytest.raises(ValueError, match="a date compares only with a date fact, or the latest or earliest"):
        parse_rule("latest(conditions.term) <= 3", q)
    from suveryn_playbooks import from_record, to_record
    assert from_record(to_record(p)) == p


@pytest.mark.parametrize(
    "rule, said",
    [
        ("sum(founders.contribution) = price", "expected <term> <operator> <term>"),
        ("sum(founders.contribution) == sellers", "'sellers' is text; a check compares amounts, numbers or dates"),
        ("sum(founders.contribution) == shares", "compares amount with number"),
        ("sum(founders.name) == 3", "founders.name is text; a sum is of amounts or numbers"),
        ("sum(price.x) == 3", "'price' is not a list"),
        ("latest(founders.name) <= price", "founders.name is text; latest is of dates"),
        ("latest(founders.contribution) == 1", "founders.contribution is amount; latest is of dates"),
        ("count(founders) == colour", "'colour' is not one of the playbook's facts"),
        ("3 == 4", "compares two numbers and no fact"),
        ("price + 1 == 2", "a fact id, sum(<list>.<field>), count(<list>) or a number"),
    ],
    ids=["one-equals", "text-fact", "mixed-kinds", "sum-of-text", "sum-of-a-scalar", "latest-of-text", "latest-of-amounts",
         "unknown-fact", "two-literals", "arithmetic"])
def test_a_wrong_rule_is_refused_and_the_error_names_the_step(rule, said):
    with pytest.raises(ManifestError, match="step 'shares_add_up' \\(check\\): .*" + re.escape(said)):
        parse(CHECKED.replace("rule: sum(founders.contribution) == price", f"rule: {rule!r}"), where="x.yaml")


def test_a_check_comes_after_the_reads_that_supply_its_facts():
    with pytest.raises(ManifestError, match="compares price before any read step it needs reads them"):
        parse(CHECKED.replace("  - {id: read, kind: read, facts: all}\n", "  - {id: read, kind: read, facts: [founders]}\n"), where="x.yaml")
    early = CHECKED.replace("  - {id: shares_add_up, kind: check, rule: sum(founders.contribution) == price}\n", "").replace(
        "steps:\n", "steps:\n  - {id: shares_add_up, kind: check, rule: sum(founders.contribution) == price}\n")
    with pytest.raises(ManifestError, match="step 'shares_add_up' \\(check\\): comes after no read or ask step"):
        parse(early, where="x.yaml")


# ------------------------------------------------------------------ choices and when

BRANCHED = LISTS.replace("""  - {id: conditions, ask: the conditions, kind: list, of: text}
""", """  - {id: conditions, ask: the conditions, kind: list, of: text}
  - {id: contribution_kind, ask: how the founders contribute, kind: choice, options: [cash, in_kind]}
""").replace("""  - {id: confirm, kind: checkpoint}
""", """  - {id: kind, kind: ask, facts: [contribution_kind]}
  - {id: bank, kind: request, expects: bank_certificate, when: contribution_kind != in_kind}
  - {id: bank_read, kind: read, facts: [price], documents: [bank_certificate], when: contribution_kind != in_kind}
  - {id: paid, kind: check, rule: "price >= 1", when: contribution_kind == cash}
  - {id: confirm, kind: checkpoint}
""").replace("  - {id: read, kind: read, facts: all}\n", "  - {id: read, kind: read, facts: [sellers, shares, founders, conditions]}\n")


def test_a_choice_is_one_of_its_options_and_a_step_may_turn_on_it():
    from suveryn_playbooks.conditions import When, parse_when
    p = parse(BRANCHED).to_playbook(WORDS)
    f = p.fact("contribution_kind")
    assert f.kind == "choice" and f.options == ("cash", "in_kind") and f.leaf_kind == "choice"
    by = {s.id: s for s in p.steps}
    assert by["bank"].when == "contribution_kind != in_kind" and by["paid"].when == "contribution_kind == cash" and by["confirm"].when == ""
    w = parse_when(by["bank"].when, p)
    assert w == When("contribution_kind", "!=", "in_kind") and str(w) == "contribution_kind != in_kind"
    assert w.holds("cash") is True and w.holds("in_kind") is False and w.holds("") is None
    assert parse_when("contribution_kind == cash", p).holds("in_kind") is False
    assert read_schema(p.facts)["properties"]["contribution_kind"]["properties"]["value"] == {"enum": ["cash", "in_kind", None]}
    # a decision against something is the choice's answer, not null (the care mandate on a real deed, 10 November 2026)
    assert "A choice (contribution_kind) takes the option the documents give, also when they say it was decided against" in p.instructions
    assert "A choice (" not in answer_scaffold(tuple(x for x in p.facts if x.kind != "choice"))
    from suveryn_playbooks import from_record, to_record
    assert from_record(to_record(p)) == p
    w2 = Wording("F", "f", {"contribution_kind": "Contribution", "contribution_kind.cash": "In cash"}, steps={"bank": "Bank certificate"})
    assert w2.option("contribution_kind", "cash") == "In cash" and w2.option("contribution_kind", "in_kind") == "in_kind"
    assert w2.step("bank") == "Bank certificate" and w2.step("read") == "read"


@pytest.mark.parametrize(
    "old, new, said",
    [
        ("when: contribution_kind != in_kind}\n  - {id: bank_read", "when: contribution_kind is in_kind}\n  - {id: bank_read", "expected <choice fact> == <option>"),
        ("when: contribution_kind == cash}", "when: contribution_kind == gold}", "'gold' is not one of contribution_kind's options (cash, in_kind)"),
        ("when: contribution_kind == cash}", "when: shares == cash}", "'shares' is number; a condition turns on a choice"),
        ("when: contribution_kind == cash}", "when: colour == cash}", "'colour' is not one of the playbook's facts"),
        ("kind: choice, options: [cash, in_kind]}", "kind: choice}", "kind choice needs 'options'"),
        ("kind: choice, options: [cash, in_kind]}", "kind: choice, options: [cash]}", "a choice has 2 to 12 options"),
        ("kind: number}", "kind: number, options: [a, b]}", "'options' only applies to kind choice"),
        ("  - {id: kind, kind: ask, facts: [contribution_kind]}\n", "", "step 'bank': when turns on 'contribution_kind' before any ask step it needs asks a person about it"),
        # suveryn-tracker#413: what a document says never decides which steps run, and a person always confirms
        ("facts: [sellers, shares, founders, conditions]}", "facts: [sellers, shares, founders, conditions, contribution_kind]}",
         "step 'bank': when turns on 'contribution_kind', which step 'read' reads from the documents; a choice that decides which steps run is asked of a person"),
        ("{id: confirm, kind: checkpoint}", "{id: confirm, kind: checkpoint, when: contribution_kind == cash}", "step 'confirm' (checkpoint): carries a when; a checkpoint step is never skipped"),
        ("{id: summary, kind: produce}", "{id: summary, kind: produce, when: contribution_kind == cash}",
         "step 'summary' (produce): carries a when; a produce step is never skipped"),
    ],
    ids=["not-a-condition", "unknown-option", "not-a-choice", "unknown-fact", "choice-without-options", "one-option", "options-on-a-number", "choice-not-asked",
         "choice-read", "when-on-checkpoint", "when-on-produce"])
def test_a_wrong_choice_or_condition_is_refused_and_the_error_names_it(old, new, said):
    assert old in BRANCHED, old
    with pytest.raises(ManifestError, match=re.escape(said)):
        parse(BRANCHED.replace(old, new), where="x.yaml")


# ------------------------------------------------------------------ packs from a directory

def test_a_packs_directory_loads_beside_the_official_playbooks_and_refuses_a_second_id(tmp_path):
    """An appliance's installed packs (``packs.load_dir``, ``SUVERYN_PACKS_DIR``): one folder per pack, named as
    the pack's id; the fictional test pack is what core's own tests run on (conftest.py)."""
    from suveryn_playbooks import CASE_TYPES, PLAYBOOKS, by_slug, from_record, to_record
    from suveryn_playbooks.packs import load_dir, main
    test_pack = by_slug("company-formation")
    assert test_pack is not None and test_pack.pack == "pack/be-test" and test_pack.step("confirm").by == "manager"
    assert len([p for p in PLAYBOOKS if p.pack == "pack/be-notary"]) == 1  # core keeps one public reference playbook
    assert from_record(to_record(test_pack)) == test_pack
    # a directory of one pack, written as the test pack is, loads; wrong folder names and repeated ids don't
    pack = tmp_path / "be-example"
    (pack / "text").mkdir(parents=True)
    (pack / "example.yaml").write_text(MINIMAL.replace("id: playbook/be-notary/example", "id: playbook/be-example/example")
                                       .replace("pack: pack/be-notary", "pack: pack/be-example"), encoding="utf-8")
    for lang in ("en", "nl", "fr"):
        (pack / "text" / f"{lang}.json").write_text(json.dumps({"example": {"title": "Example", "summary": "x", "labels": {"price": "P", "sellers": "S"}}}), encoding="utf-8")
    (tmp_path / ".hidden").mkdir()
    (tmp_path / "empty").mkdir()
    assert [p.id for p in load_dir(tmp_path)] == ["playbook/be-example/example"]
    with pytest.raises(ManifestError, match="pack 'pack/be-example' in folder 'be-other'; a pack's folder is named as its id"):
        load_dir((lambda d: (pack.rename(d), tmp_path)[1])(tmp_path / "be-other"))
    (tmp_path / "be-other").rename(pack)
    with pytest.raises(ManifestError, match="is already one of the official playbooks"):
        load_dir(tmp_path, (parse(MINIMAL.replace("id: playbook/be-notary/example", "id: playbook/be-example/example")
                                  .replace("pack: pack/be-notary", "pack: pack/be-example")).to_playbook(WORDS),))
    with pytest.raises(ManifestError, match="not a directory of packs"):
        load_dir(tmp_path / "nowhere")
    assert main([str(tmp_path)], (), CASE_TYPES) == 0 and main([str(tmp_path / "nowhere")], ()) == 1 and main([], ()) == 2


def test_case_types_come_from_core_and_the_packs_one_source_each(tmp_path):
    """suveryn-tracker#229: a pack's case-types.yaml declares the case types it brings, with their words in its
    text files; core's reference content declares deed intake's (sale). A type has one source, and a playbook
    fits only declared types."""
    from suveryn_playbooks import CASE_TYPES, PLAYBOOKS, case_type
    from suveryn_playbooks.packs import case_types_dir, check, load_dir, main
    official = tuple(t for t in CASE_TYPES if t.pack == "pack/be-notary")
    assert [t.id for t in official] == ["sale"] and case_type("sale").text == {"en": "Sale", "nl": "Verkoop", "fr": "Vente"}
    # the test pack (SUVERYN_PACKS_DIR in these tests) brings its own, a type without a playbook among them
    assert [t.id for t in CASE_TYPES if t.pack == "pack/be-test"] == ["company-formation", "care-mandate", "estate"]
    assert case_type("estate").text["nl"] == "Nalatenschap" and case_type("gift") is None
    assert all(t in {c.id for c in CASE_TYPES} for p in PLAYBOOKS for t in p.case_types)

    def pack(name: str, types: str, words: dict | None = None):
        d = tmp_path / name
        (d / "text").mkdir(parents=True, exist_ok=True)
        (d / "case-types.yaml").write_text(f"pack: pack/{name}\ncase_types: [{types}]\n", encoding="utf-8")
        for lang in ("en", "nl", "fr"):
            (d / "text" / f"{lang}.json").write_text(json.dumps({"caseTypes": words if words is not None else
                                                                 {t.strip(): t.strip().title() for t in types.split(",")}}), encoding="utf-8")
        return d

    pack("be-example", "gift, marriage-contract")
    assert [(t.id, t.pack) for t in case_types_dir(tmp_path, official)] == [("gift", "pack/be-example"), ("marriage-contract", "pack/be-example")]
    assert load_dir(tmp_path) == ()  # case-types.yaml is never read as a playbook
    with pytest.raises(ManifestError, match="case type 'sale' is already declared by the official case types"):
        pack("be-example", "sale"), case_types_dir(tmp_path, official)
    with pytest.raises(ManifestError, match="case type 'gift' is already declared by pack folder 'be-example'"):
        pack("be-example", "gift"), pack("be-other", "gift"), case_types_dir(tmp_path)
    pack("be-other", "will")
    (tmp_path / "be-other" / "case-types.yaml").write_text("pack: pack/be-example\ncase_types: [will]\n", encoding="utf-8")
    with pytest.raises(ManifestError, match="in folder 'be-other'; a pack's folder is named as its id"):
        case_types_dir(tmp_path)
    with pytest.raises(ManifestError, match="no word for every case type under caseTypes"):
        pack("be-other", "will", {"testament": "Will"})
        case_types_dir(tmp_path)
    with pytest.raises(ManifestError, match="lower-case letters, digits and hyphens"):
        pack("be-other", "Will")
        case_types_dir(tmp_path)
    # a playbook that fits a type no source declares is refused, at load and by the pack check
    with pytest.raises(ManifestError, match="case type 'sale' is declared by no installed pack"):
        check(PLAYBOOKS, ())
    check(PLAYBOOKS, CASE_TYPES)
    for d in ("be-example", "be-other"):
        (tmp_path / d / "case-types.yaml").unlink()
    (tmp_path / "be-example" / "example.yaml").write_text(MINIMAL.replace("id: playbook/be-notary/example", "id: playbook/be-example/example")
                                                     .replace("pack: pack/be-notary", "pack: pack/be-example")
                                                     .replace("case_types: [sale]", "case_types: [gift]"), encoding="utf-8")
    for lang in ("en", "nl", "fr"):
        (tmp_path / "be-example" / "text" / f"{lang}.json").write_text(json.dumps({"example": {"title": "Example", "summary": "x", "labels": {"price": "P", "sellers": "S"}}}), encoding="utf-8")
    assert main([str(tmp_path)], (), official) == 1  # fits gift, which nothing declares
    pack("be-example", "gift")
    (tmp_path / "be-example" / "text" / "en.json").write_text(json.dumps({"example": {"title": "Example", "summary": "x", "labels": {"price": "P", "sellers": "S"}},
                                                                          "caseTypes": {"gift": "Gift"}}), encoding="utf-8")
    for lang in ("nl", "fr"):
        (tmp_path / "be-example" / "text" / f"{lang}.json").write_text((tmp_path / "be-example" / "text" / "en.json").read_text(), encoding="utf-8")
    assert main([str(tmp_path)], (), official) == 0


def test_an_installed_pack_whose_playbook_fits_an_undeclared_type_stops_the_import(tmp_path):
    """suveryn-tracker#229: the check runs when suveryn_playbooks loads, as for any pack that doesn't load."""
    import shutil
    import subprocess
    import sys
    packs = tmp_path / "packs"
    shutil.copytree(Path(__file__).parent / "fixtures" / "packs", packs)
    run = lambda: subprocess.run([sys.executable, "-c", "import suveryn_playbooks"], capture_output=True, text=True,  # noqa: E731
                                 env={**os.environ, "SUVERYN_PACKS_DIR": str(packs)})
    assert run().returncode == 0
    (packs / "be-test" / "case-types.yaml").write_text("pack: pack/be-test\ncase_types: [company-formation, estate]\n", encoding="utf-8")
    r = run()
    assert r.returncode != 0 and "playbook/be-test/care-mandate: case type 'care-mandate' is declared by no installed pack" in r.stderr


DEED = (PACK / "deed-intake.yaml").read_text(encoding="utf-8")


def test_a_date_written_as_a_term_counts_from_the_agreements_date():
    """Deed intake 1.4 (board P01): the deed's deadline and a condition's term count from the agreement's date."""
    assert DEED_INTAKE.fact("deed_deadline").counts_from == "agreement_date"
    assert DEED_INTAKE.leaf("conditions[1].term").counts_from == "agreement_date"
    assert DEED_INTAKE.fact("agreement_date").counts_from == "" and DEED_INTAKE.fact("price").counts_from == ""


@pytest.mark.parametrize(
    "old, new, said",
    [
        ("    kind: date\n    counts_from: agreement_date\n", "    kind: text\n    counts_from: agreement_date\n", "'counts_from' only applies to kind date"),
        ("    kind: date\n    counts_from: agreement_date\n", "    kind: date\n    counts_from: price\n", "counts_from 'price' is not a date fact"),
        ("        kind: date\n        counts_from: agreement_date\n", "        kind: date\n        counts_from: deed_deadline\n", "counts_from 'deed_deadline' is not a date fact"),
    ],
    ids=["not-a-date", "from-an-amount", "from-a-counted-date"])
def test_a_wrong_counts_from_is_refused_and_the_error_names_the_fact(old, new, said):
    assert old in DEED, old
    with pytest.raises(ManifestError, match=said):
        parse(DEED.replace(old, new, 1), where="deed-intake.yaml")


# ------------------------------------------------------------------ a pack's working days, a share of an amount

def test_a_packs_calendar_is_read_beside_its_manifests_and_checked(tmp_path):
    from suveryn_playbooks.manifest import calendar_from_dir
    assert calendar_from_dir(tmp_path) is None  # no calendar: working days are left to a person
    (tmp_path / "calendar.yaml").write_text("name: {en: Weekdays, nl: Weekdagen, fr: Jours}\nworkdays: [mon, tue]\n"
                                            "fixed: ['12-25']\nafter_easter: [1]\n", encoding="utf-8")
    cal = calendar_from_dir(tmp_path)
    assert cal.workdays == (0, 1) and cal.fixed == ("12-25",) and cal.after_easter == (1,) and cal.name["nl"] == "Weekdagen"
    (tmp_path / "calendar.yaml").write_text("name: {en: Weekdays}\nworkdays: [mon]\nfixed: ['25-12']\n", encoding="utf-8")
    with pytest.raises(ManifestError, match="missing in nl, fr|is not month-day"):
        calendar_from_dir(tmp_path)


@pytest.mark.parametrize(
    "fact, said",
    [
        ("  - {id: deposit, ask: the deposit, kind: amount, share_of: price}\n", None),
        ("  - {id: deposit, ask: the deposit, kind: date, share_of: price}\n", "'share_of' only applies to kind amount"),
        ("  - {id: deposit, ask: the deposit, kind: amount, share_of: sellers}\n", "share_of 'sellers' is not an amount fact"),
    ],
    ids=["an-amount-of-an-amount", "not-an-amount", "of-no-amount"])
def test_share_of_names_an_amount(fact, said):
    text = MINIMAL.replace("facts:\n", "facts:\n" + fact, 1)
    if said is None:
        assert parse(text).to_playbook(WORDS).fact("deposit").share_of == "price"
    else:
        with pytest.raises(ManifestError, match=said):
            parse(text, where="x.yaml")


def test_a_read_of_some_facts_is_shown_the_shape_of_those_facts_alone():
    """suveryn-tracker#348: a read of the facts still missing was shown the shape of every fact and told to give only
    some; Mistral then missed a date it had in front of it. Its instructions now show only the facts it asks for."""
    date = tuple(f for f in DEED_INTAKE.facts if f.id == "agreement_date")
    only = DEED_INTAKE.instructions_for(date)
    assert only.endswith(answer_scaffold(date)) and '"agreement_date"' in only and '"price"' not in only
    assert only.startswith(DEED_INTAKE.instructions[: -len(answer_scaffold(DEED_INTAKE.facts))])
    assert DEED_INTAKE.instructions_for(DEED_INTAKE.facts) == DEED_INTAKE.instructions
    plain = dataclasses.replace(DEED_INTAKE, instructions="Read the deed.")  # built by hand, no shape appended
    assert plain.instructions_for(date) == "Read the deed."


def test_a_lists_own_question_says_what_one_entry_is():
    """suveryn-tracker#350: a list's question was in no line of the answer's shape, only its fields'; a model joined two
    buyers named together as one party in one entry. The shape now says, per list, what one entry is."""
    scaffold = answer_scaffold(DEED_INTAKE.facts)
    for f in DEED_INTAKE.facts:
        if f.kind == "list":
            assert f"\n{f.id}: {f.ask}." in scaffold
    buyers = next(f for f in DEED_INTAKE.facts if f.id == "buyers")
    assert "one entry per person or company" in buyers.ask and "two entries" in buyers.ask
    assert "\nprice:" not in scaffold  # a plain fact's question is already on its own line


def test_a_fact_may_come_from_a_passage_past_99():
    """suveryn-tracker#187: a read with the room for it is given up to 999 passages; the grammar the model is held to
    must let it name any of them as a fact's source."""
    from suveryn_playbooks.manifest import LEAF_SCHEMA
    assert LEAF_SCHEMA["properties"]["sources"]["items"] == {"type": "integer", "minimum": 1, "maximum": 999}
