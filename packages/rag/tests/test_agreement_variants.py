"""The fictional agreements of ``agreement_variants.py`` say what they claim to (suveryn-tracker#343): without this,
a low score in ``test_read_variants_e2e.py`` could be the generator's fault rather than the read's."""

import agreement_variants as av
from suveryn_harness.values import read

VARIANTS = av.variants()


def _dates(text: str) -> list[tuple[int, int, int]]:
    return [f.value for f in read(text) if f.kind == "date"]


def test_sixteen_agreements_each_way_of_writing_meets_each_deadline_form_equally():
    assert len(VARIANTS) == 16 and len({v.name for v in VARIANTS}) == 16
    for dim in ("language", "date_at", "date_form", "length"):
        for form in {getattr(v, dim) for v in VARIANTS}:
            these = [v.deadline for v in VARIANTS if getattr(v, dim) == form]
            assert these.count("term") == these.count("date") == 4, (dim, form)


def test_each_agreement_gives_its_facts_once_and_the_signing_date_where_it_says():
    for v in VARIANTS:
        text, e = v.text(), v.expect
        signed = (e["agreement_date"].day, e["agreement_date"].month, e["agreement_date"].year)
        deed = (e["deed_deadline"].day, e["deed_deadline"].month, e["deed_deadline"].year)
        assert all(n in text for n in e["sellers"] + e["buyers"]), v.name
        dates = _dates(text)
        assert any(d != signed and d[2] == signed[2] for d in dates), v.name  # another date of the signing's year
        assert dates.count(signed) == 1, v.name
        assert dates.count(deed) == (1 if v.deadline == "date" else 0), v.name
        where = text.index(av.written(e["agreement_date"], v.language, v.date_form))
        assert (where < len(text) // 10) == (v.date_at == "start"), v.name
        if v.length == "long":
            assert len(text) > 48_000 and len(dates) > 100, v.name  # read in excerpts, among many other dates
        else:
            assert len(text) < 48_000 and len(dates) > 15, v.name  # read whole, among a dozen other dates or more
