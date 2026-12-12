"""Integration tests for answer_or_escalate().

The real pipeline runs (gates, build_context, retry loop, citation mapping, create_ticket);
only retrieval, OpenAI and the DB are faked (see conftest.py).
"""
import pytest

from app.answering.service import answer_or_escalate, chunks_to_sources

ANSWER = ("answer_query", {"answer": "Use Forgot password.", "used_chunks": [2, 3]})
ESCALATE = ("escalate_to_human", {"reason": "refunds not covered", "summary": "User asks about refunds."})
BAD_JSON = ("answer_query", "{not json")


# ---------- chunks_to_sources: [n] in the prompt -> source file stems ----------

@pytest.mark.parametrize("used, expected", [
    pytest.param([1, 2], ["accounts_and_login", "troubleshooting"], id="maps_in_cited_order"),
    pytest.param([3, 1, 2], ["accounts_and_login", "troubleshooting"], id="dedups_keeping_first_seen"),
    pytest.param([0, 4, -1, 2], ["troubleshooting"], id="drops_out_of_range"),  # -1 would silently hit the last chunk
])
def test_chunks_to_sources(chunks, used, expected):
    assert chunks_to_sources(used, chunks) == expected


# ---------- Gate 1: low retrieval confidence -> ticket, LLM never called ----------

@pytest.mark.parametrize("results, top_score", [
    pytest.param([{"source": "data/documents/roles.md", "content": "x", "score": 0.2}], 0.2, id="low_score"),
    pytest.param([], 0.0, id="no_chunks"),
])
def test_gate1_escalates_without_calling_llm(db, llm, retrieval, results, top_score):
    retrieval(results)
    fake = llm()  # no scripted replies: any LLM call would fail the test

    resp = answer_or_escalate(db, "How do refunds work?")

    assert resp.escalated and resp.ticket_id == 1 and resp.top_score == top_score
    assert db.added[0].reason == "low retrieval confidence"
    assert fake.requests == []


def test_score_exactly_at_threshold_reaches_llm(db, llm, retrieval, chunks):
    retrieval([{**chunks[0], "score": 0.35}])
    fake = llm(("answer_query", {"answer": "ok", "used_chunks": [1]}))

    resp = answer_or_escalate(db, "How do I reset my password?")

    assert not resp.escalated  # Gate 1 uses `<`, so a score equal to the threshold passes
    assert len(fake.requests) == 1


# ---------- Gate 2: the LLM decides ----------

def test_gate2_escalation_creates_ticket_with_llm_reason(db, llm, retrieval, chunks):
    retrieval(chunks)
    llm(ESCALATE)

    resp = answer_or_escalate(db, "What is your refund policy?")

    ticket = db.added[0]
    assert resp.escalated and resp.ticket_id == ticket.id
    assert resp.answer == "User asks about refunds."
    assert (ticket.reason, ticket.summary) == ("refunds not covered", "User asks about refunds.")
    assert ticket.retrieved_sources == [c["source"] for c in chunks]


def test_answer_cites_sources_and_creates_no_ticket(db, llm, retrieval, chunks):
    retrieval(chunks)
    fake = llm(ANSWER)

    resp = answer_or_escalate(db, "How do I reset my password?")

    assert not resp.escalated and resp.ticket_id is None
    assert resp.answer == "Use Forgot password."
    assert resp.sources_used == ["troubleshooting", "accounts_and_login"]  # [2], [3] by prompt position
    assert db.added == []
    prompt = fake.requests[0]["messages"][1]["content"]
    assert "How do I reset my password?" in prompt and "[1]" in prompt


def test_llm_failing_three_times_escalates_with_ticket(db, llm, retrieval, chunks):
    retrieval(chunks)
    fake = llm(BAD_JSON, BAD_JSON, BAD_JSON)

    resp = answer_or_escalate(db, "How do I reset my password?")  # no exception reaches the caller

    assert len(fake.requests) == 3
    ticket, = db.added
    assert ticket.reason == "no valid tool call after 3 attempts"
    assert ticket.retrieved_sources == [c["source"] for c in chunks]
    assert resp.escalated is True and resp.ticket_id == 1 and resp.top_score == 0.62


# ---------- OpenAI errors: a ticket instead of a 500 ----------

def test_embedding_failure_escalates_without_llm_call(db, llm, monkeypatch, api_error):
    def failing_search(self, query, filters=None, top_k=5):
        raise api_error()
    monkeypatch.setattr("app.answering.service.VectorStore.search", failing_search)
    fake = llm()

    resp = answer_or_escalate(db, "How do I reset my password?")

    assert fake.requests == []                             # no LLM call without retrieval
    ticket, = db.added
    assert ticket.reason == "embedding failed: APIConnectionError"
    assert resp.escalated is True and resp.ticket_id == 1
    assert resp.top_score is None                          # there is no score when the search failed


def test_llm_api_failure_escalates_with_sources(db, llm, retrieval, chunks, api_error):
    retrieval(chunks)
    fake = llm(api_error(429))

    resp = answer_or_escalate(db, "How do I reset my password?")

    assert len(fake.requests) == 1                         # the app doesn't retry an API error; the SDK already did
    ticket, = db.added
    assert ticket.reason == "LLM call failed: RateLimitError"
    assert ticket.retrieved_sources == [c["source"] for c in chunks]
    assert resp.escalated is True and resp.ticket_id == 1 and resp.top_score == 0.62
