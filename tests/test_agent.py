"""Tests for the LangGraph agent (run_agent): normal answer, step limit, tool failure. Fakes only, no LLM or DB."""
from app.agent.graph import MAX_STEPS, run_agent

SEARCH = ("search_docs", {"query": "reset password"})


def test_agent_answers_from_search_results(db, llm, retrieval, chunks):
    retrieval(chunks)
    fake = llm(SEARCH, "Use Forgot password on the login page.")

    resp = run_agent(db, "How do I reset my password?")

    assert resp.escalated is False
    assert resp.answer == "Use Forgot password on the login page."
    assert resp.sources == ["accounts_and_login", "troubleshooting"]  # deduplicated, order kept
    assert resp.steps == 2
    assert db.added == []                                  # no ticket
    tool_msg = fake.requests[1]["messages"][-1]            # the 2nd LLM call sees the search result
    assert tool_msg["role"] == "tool"
    assert "Use Forgot password on the login page." in tool_msg["content"]


def test_agent_escalates_at_step_limit(db, llm, retrieval, chunks):
    retrieval(chunks)
    fake = llm(*[SEARCH] * MAX_STEPS)                      # never gives a final answer

    resp = run_agent(db, "How do I reset my password?")

    assert resp.escalated is True
    assert resp.answer is None
    assert resp.steps == MAX_STEPS
    assert len(fake.requests) == MAX_STEPS                 # a 6th call would raise IndexError
    assert resp.ticket_id == 1
    assert [t.reason for t in db.added] == ["agent step limit reached (5)"]


def test_agent_escalates_on_tool_failure(db, llm, monkeypatch):
    def broken_search(self, query, filters=None, top_k=5):
        raise RuntimeError("db down")
    monkeypatch.setattr("app.agent.tools.VectorStore.search", broken_search)
    fake = llm(SEARCH)

    resp = run_agent(db, "How do I reset my password?")   # no exception reaches the caller

    assert resp.escalated is True
    assert resp.answer is None
    assert resp.ticket_id == 1
    assert len(fake.requests) == 1                         # no LLM call after the failure
    assert [t.reason for t in db.added] == ["agent tool failure: search_docs: db down"]
