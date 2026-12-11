import pytest
from pydantic import ValidationError
from suveryn_harness import ChatMessage, ChatRequest, ChatResponse, Citation, SourceRef


def test_citations_default_empty():
    r = ChatResponse(id="x", model="m", answer="a")
    assert r.model_dump()["citations"] == []


def test_citation_source_is_nullable_now_and_structured_later():
    unsourced = Citation(text="EUR 230.000,00")
    assert unsourced.model_dump() == {"text": "EUR 230.000,00", "source": None, "context": None}  # no text around it either
    sourced = Citation(text="EUR 230.000,00", source=SourceRef(document_id="doc-1", page=3, location="art. 2"))
    assert sourced.model_dump()["source"] == {"document_id": "doc-1", "page": 3, "location": "art. 2", "decimals": None}


def test_a_conversation_too_long_to_send_is_refused_before_any_work():
    """Audit of 21 October 2026, finding 6: 200 messages of 100,000 characters each were allowed."""
    from suveryn_harness.schemas import MAX_TOTAL_CHARS

    half = "x" * (MAX_TOTAL_CHARS // 2)
    ChatRequest(messages=[ChatMessage(role="user", content=half), ChatMessage(role="assistant", content="ok"),
                          ChatMessage(role="user", content="x" * (MAX_TOTAL_CHARS // 2 - 2))])
    with pytest.raises(ValidationError, match="too long"):
        ChatRequest(messages=[ChatMessage(role="user", content=half), ChatMessage(role="assistant", content=half),
                              ChatMessage(role="user", content="And?")])


def test_a_requests_searches_are_bounded():
    """suveryn-tracker#343: a read searches once per fact; each search ranks every passage, so there are limits."""
    from suveryn_harness.schemas import MAX_SEARCH_CHARS, MAX_SEARCHES
    ask = [ChatMessage(role="user", content="?")]
    assert ChatRequest(messages=ask, search=["the price", "the date"]).search == ["the price", "the date"]
    assert ChatRequest(messages=ask, search="the price").search == "the price"
    for search in (["x"] * (MAX_SEARCHES + 1), ["x" * (MAX_SEARCH_CHARS // 2 + 1)] * 2, ["the price", " "],
                   "x" * (MAX_SEARCH_CHARS + 1)):
        with pytest.raises(ValidationError):
            ChatRequest(messages=ask, search=search)


def test_a_requests_excerpt_budget_is_bounded():
    """suveryn-tracker#348: a read may ask for less text than the whole-document budget, never more, never next to none."""
    ask = [ChatMessage(role="user", content="?")]
    assert ChatRequest(messages=ask).excerpt_chars is None
    assert ChatRequest(messages=ask, excerpt_chars=8000).excerpt_chars == 8000
    for chars in (0, 999, 48_001):
        with pytest.raises(ValidationError):
            ChatRequest(messages=ask, excerpt_chars=chars)
