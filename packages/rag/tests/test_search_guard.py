"""What the document service lets reach an answer, and how it rides out a lost database connection.

``retrieve`` is the one road from stored documents to a prompt: every id must be an uploaded document in the
asker's scope, or nothing is read at all. ``_with_search`` reconnects once after a lost connection. Both are
covered by the model tests on CI as a side effect; these say it on purpose, with a fake store, no models and
no PostgreSQL (audit of 4 November 2026: the reader's package had the least coverage).
"""

import uuid

import pytest

pytest.importorskip("psycopg")
import psycopg  # noqa: E402

from suveryn_rag.config import RagSettings  # noqa: E402
from suveryn_rag.service import DocumentNotFound, DocumentService, SearchUnavailable  # noqa: E402
from suveryn_rag.store import Scope  # noqa: E402

FR, NL = str(uuid.uuid4()), str(uuid.uuid4())
SAMPLES = {
    FR: ("12. Power of Attorney (FR) - signed copy.pdf", ["Le soussigné donne procuration à la société pour"]),
    NL: ("Volmacht Algemene Vergadering.pdf", ["De ondergetekende geeft volmacht aan de voorzitter van de vergadering om"]),
}


class Hit:
    def __init__(self, doc: uuid.UUID):
        self.citation, self.filename = f"citation of {doc}", SAMPLES.get(str(doc), ("file.pdf",))[0]


class FakeStore:
    """The documents a scope holds, and how a query fares: ``fail`` lists what each next call raises."""

    def __init__(self, held: set[str], uploaded: set[str] | None = None, fail: list[Exception] | None = None):
        self.held, self.uploaded, self.fail = held, uploaded if uploaded is not None else held, list(fail or [])
        self.reconnects, self.asked = 0, []

    def _maybe_fail(self):
        if self.fail:
            raise self.fail.pop(0)

    def in_scope(self, ids, scope, sources_only=False):
        self._maybe_fail()
        self.asked.append(("in_scope", sources_only))
        pool = self.uploaded if sources_only else self.held
        return {i for i in ids if str(i) in pool}

    def document_samples(self, ids):
        return {str(i): SAMPLES[str(i)] for i in ids if str(i) in SAMPLES}

    def list_documents(self, scope):
        self._maybe_fail()
        return [{"id": d} for d in sorted(self.held)]

    def reconnect(self):
        self.reconnects += 1


class FakeRag:
    def __init__(self, store: FakeStore):
        self.store, self.read = store, []

    def passages(self, question, ids, k, max_chars=None):
        self.read.append(sorted(str(i) for i in ids))
        self.budget = max_chars
        return [Hit(i) for i in ids], True


def service_with(store: FakeStore, tmp_path) -> tuple[DocumentService, FakeRag]:
    docs = DocumentService(RagSettings(work_dir=tmp_path))
    rag = FakeRag(store)
    docs._search, docs.state = rag, "ready"
    return docs, rag


MINE = Scope.personal("user-a")
LOST = psycopg.OperationalError("server closed the connection unexpectedly")


def test_one_document_from_elsewhere_and_nothing_is_read(tmp_path):
    docs, rag = service_with(FakeStore(held={FR}), tmp_path)
    with pytest.raises(DocumentNotFound):
        docs.retrieve("Wat is de prijs?", [FR, NL], 5, MINE)    # NL is another scope's, or gone
    assert rag.read == []                                        # not even FR's passages were fetched


def test_suveryns_own_output_is_never_a_source(tmp_path):
    summary = str(uuid.uuid4())
    store = FakeStore(held={FR, summary}, uploaded={FR})
    docs, rag = service_with(store, tmp_path)
    with pytest.raises(DocumentNotFound):
        docs.retrieve("Wat staat erin?", [summary], 5, MINE)
    assert store.asked == [("in_scope", True)] and rag.read == []
    assert docs.in_scope([summary], MINE) is True                 # it exists in the scope ...
    assert docs.in_scope([summary], MINE, sources_only=True) is False  # ... but isn't a source


def test_a_question_naming_one_document_reads_only_that_one(tmp_path):
    docs, rag = service_with(FakeStore(held={FR, NL}), tmp_path)
    passages, complete, narrowed = docs.retrieve("Wie geeft de Franstalige volmacht, en aan wie?", [FR, NL], 5, MINE)
    assert rag.read == [[FR]] and narrowed == SAMPLES[FR][0] and complete is True
    assert [name for _, name in passages] == [SAMPLES[FR][0]]
    rag.read.clear()
    _, _, narrowed = docs.retrieve("Wie geeft een volmacht?", [FR, NL], 5, MINE)  # both fit: both are read
    assert rag.read == [sorted([FR, NL])] and narrowed is None


def test_existing_with_no_ids_asks_nothing(tmp_path):
    store = FakeStore(held={FR})
    docs, _ = service_with(store, tmp_path)
    assert docs.existing([], MINE) == set() and store.asked == []
    assert docs.existing([FR, NL], MINE) == {FR}


def test_a_lost_connection_is_reconnected_once_and_the_query_asked_again(tmp_path):
    store = FakeStore(held={FR}, fail=[LOST])
    docs, _ = service_with(store, tmp_path)
    assert docs.documents(MINE) == [{"id": FR}] and store.reconnects == 1


def test_a_connection_still_lost_after_reconnecting_says_the_database_cant_be_reached(tmp_path):
    store = FakeStore(held={FR}, fail=[LOST, LOST])
    docs, _ = service_with(store, tmp_path)
    with pytest.raises(SearchUnavailable, match="can't be reached"):
        docs.documents(MINE)
    assert store.reconnects == 1                                  # once, not in a loop


def test_any_other_failure_is_raised_as_it_is_without_reconnecting(tmp_path):
    store = FakeStore(held={FR}, fail=[ValueError("a bug, not the network")])
    docs, _ = service_with(store, tmp_path)
    with pytest.raises(ValueError, match="a bug"):
        docs.documents(MINE)
    assert store.reconnects == 0
    store.fail = [LOST, ValueError("after reconnecting")]         # a different failure on the second try
    with pytest.raises(ValueError, match="after reconnecting"):
        docs.documents(MINE)


def test_nothing_is_searched_before_the_service_is_ready(tmp_path):
    docs, rag = service_with(FakeStore(held={FR}), tmp_path)
    docs.state = "starting"
    with pytest.raises(RuntimeError, match="starting"):
        docs.retrieve("Wat is de prijs?", [FR], 5, MINE)
    assert rag.read == []


def test_a_set_of_documents_says_the_language_most_of_them_are_in(tmp_path, monkeypatch):
    """suveryn-tracker#131: what a playbook's document is written in when nobody chose; #371: each document by the
    harness's one reader (its content; the file name when the content says little). Two languages as often, or a
    text that says nothing and a name that says nothing: none."""
    nl, fr2, scan = str(uuid.uuid4()), str(uuid.uuid4()), str(uuid.uuid4())
    monkeypatch.setitem(SAMPLES, nl, ("Compromis (NL).pdf", ["De partijen komen overeen."]))
    monkeypatch.setitem(SAMPLES, fr2, ("Compromis (FR).pdf", ["Les parties conviennent."]))
    monkeypatch.setitem(SAMPLES, scan, ("scan_0001.pdf", ["12/03/2026 — 412.500,00"]))
    docs, _ = service_with(FakeStore(held={FR, NL, nl, fr2, scan}), tmp_path)
    assert docs.document_language([FR]) == "fr" and docs.document_language([nl]) == "nl" and docs.document_language([NL]) == "nl"
    assert docs.document_language([FR, fr2, nl]) == "fr"   # most of them
    assert docs.document_language([FR, nl]) is None        # as often
    assert docs.document_language([scan]) is None         # nothing to tell by, in the text or the name
    assert docs.document_language([]) is None and docs.document_language([str(uuid.uuid4())]) is None


def test_a_reads_searches_never_narrow_to_one_document(tmp_path):
    """suveryn-tracker#343: a playbook's read searches per fact; a fact's labels may happen to name a kind of document
    ("Franstalige volmacht"), but the read was asked of these documents, and all of them are read."""
    docs, rag = service_with(FakeStore(held={FR, NL}), tmp_path)
    _, _, narrowed = docs.retrieve(["Wie geeft de Franstalige volmacht, en aan wie?", "the price"], [FR, NL], 5, MINE)
    assert rag.read == [sorted([FR, NL])] and narrowed is None


def test_passages_hand_every_search_to_the_ranking():
    """``Rag.passages`` with several searches: one embedding each, ranked together (``Store.best_chunks``)."""
    import numpy as np
    from suveryn_rag.pipeline import WHOLE_DOCUMENT_CHARS, Rag

    class Embedder:
        def embed(self, texts):
            return np.stack([np.full(4, i + 1, dtype=np.float32) for i in range(len(texts))])

    class Store:
        def document_chunks(self, ids, chars, *args):
            self.budgets = [chars]
            return None  # too long to give whole

        def best_chunks(self, query, question, ids, chars, *args):
            self.asked = (query, question)
            self.budgets.append(chars)
            return []

    rag = Rag.__new__(Rag)
    rag.embedder, rag.store = Embedder(), Store()
    hits, complete = rag.passages(["the price", "the date", "the parties"], [uuid.uuid4()], 6)
    query, question = rag.store.asked
    assert (hits, complete) == ([], False) and question == ["the price", "the date", "the parties"]
    assert [float(q[0]) for q in query] == [1.0, 2.0, 3.0]  # one vector per search, in order
    rag.passages("the price", [uuid.uuid4()], 6)
    query, question = rag.store.asked
    assert question == "the price" and query.shape == (4,)  # one search: as always
    assert rag.store.budgets == [WHOLE_DOCUMENT_CHARS] * 2
    rag.passages("the price", [uuid.uuid4()], 6, 8000)  # a fact asked once more, its best passages only (#348)
    assert rag.store.budgets == [8000, 8000]
    from suveryn_rag.pipeline import LARGE_READ_CHARS
    rag.passages("the price", [uuid.uuid4()], 6, 2 * WHOLE_DOCUMENT_CHARS)  # a request with the room for it (#187)
    assert rag.store.budgets == [2 * WHOLE_DOCUMENT_CHARS] * 2
    rag.passages("the price", [uuid.uuid4()], 6, 10 * LARGE_READ_CHARS)  # never more than the largest read
    assert rag.store.budgets == [LARGE_READ_CHARS] * 2


def test_a_reads_excerpt_budget_reaches_the_passages(tmp_path):
    """suveryn-tracker#348: a fact asked for once more on its own: the budget the read asks for reaches ``Rag.passages``."""
    docs, rag = service_with(FakeStore(held={FR, NL}), tmp_path)
    docs.retrieve(["the date"], [FR, NL], 6, MINE, 8000)
    assert rag.budget == 8000
    docs.retrieve(["the date"], [FR, NL], 6, MINE)
    assert rag.budget is None


def test_a_reads_excerpt_budget_is_at_most_the_whole_document_budget():
    """suveryn-tracker#348: the harness can't import this package; the most a read may ask for is the same number."""
    from suveryn_harness.schemas import ChatRequest
    from suveryn_rag.pipeline import WHOLE_DOCUMENT_CHARS
    limit = next(m.le for m in ChatRequest.model_fields["excerpt_chars"].metadata if hasattr(m, "le"))
    assert limit == WHOLE_DOCUMENT_CHARS
