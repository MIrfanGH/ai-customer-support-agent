"""Tests for the LangGraph agent (run_agent): normal answer, step limit, tool failure, ticket tools.
Fakes only, no LLM or DB."""
import json

from app.agent.graph import MAX_STEPS, run_agent
from app.llm.messages import ESCALATION_MESSAGE
from app.ticket.service import create_ticket

SEARCH = ("search_docs", {"query": "reset password"})
CREATE = ("create_ticket", {"reason": "Docs don't cover refunds", "summary": "User asks about refunds"})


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


def test_agent_escalates_on_llm_failure_keeping_searched_sources(db, llm, retrieval, chunks, api_error):
    retrieval(chunks)
    fake = llm(SEARCH, api_error())                        # step 1 searches, step 2's LLM call fails

    resp = run_agent(db, "How do I reset my password?")   # no exception reaches the caller

    assert len(fake.requests) == 2
    ticket, = db.added
    assert ticket.reason == "agent LLM failure: APIConnectionError"
    assert ticket.retrieved_sources == ["accounts_and_login", "troubleshooting"]  # from step 1's search
    assert resp.escalated is True and resp.answer is None and resp.ticket_id == 1
    assert resp.steps == 2                                 # the failed call counts as a step


# ---------- ticket tools: create_ticket and get_ticket_status ----------

def test_create_ticket_stores_user_query_and_searched_sources(db, llm, retrieval, chunks):
    retrieval(chunks)
    fake = llm(SEARCH, CREATE, "Ticket 1 created; a human will follow up.")

    resp = run_agent(db, "Can I get a refund?")

    ticket, = db.added                                     # exactly one ticket
    assert ticket.query == "Can I get a refund?"           # the user's words, not the LLM's
    assert (ticket.reason, ticket.summary) == ("Docs don't cover refunds", "User asks about refunds")
    assert ticket.retrieved_sources == ["accounts_and_login", "troubleshooting"]  # from the earlier search
    assert fake.requests[2]["messages"][-1]["content"] == "Ticket 1 created."     # what the tool told the LLM
    assert resp.escalated is True and resp.ticket_id == 1
    assert resp.answer == "Ticket 1 created; a human will follow up."


def test_ticket_status_reports_existing_ticket(db, llm):
    existing = create_ticket(db, query="Can I get a refund?", reason="not covered")  # ticket 1 already stored
    fake = llm(("get_ticket_status", {"ticket_id": 1}), "Ticket 1 is open.")

    resp = run_agent(db, "What is the status of ticket 1?")

    tool_reply = json.loads(fake.requests[1]["messages"][-1]["content"])
    assert tool_reply == {"ticket_id": 1, "status": "open", "created_at": existing.created_at.isoformat()}
    assert db.added == [existing]                          # a lookup creates no ticket
    assert resp.escalated is False and resp.answer == "Ticket 1 is open."


def test_ticket_status_unknown_id_is_an_answer_not_a_failure(db, llm):
    fake = llm(("get_ticket_status", {"ticket_id": 99}), "I couldn't find ticket 99.")

    resp = run_agent(db, "What is the status of ticket 99?")

    assert fake.requests[1]["messages"][-1]["content"] == "Ticket not found."
    assert resp.escalated is False and db.added == []      # not treated as a tool failure


def test_escalation_after_create_ticket_reuses_that_ticket(db, llm, retrieval, chunks):
    retrieval(chunks)
    fake = llm(CREATE, *[SEARCH] * (MAX_STEPS - 1))        # ticket at step 1, still searching at step 5

    resp = run_agent(db, "Can I get a refund?")

    ticket, = db.added                                     # the escalate node made no second ticket
    assert ticket.reason == "Docs don't cover refunds"     # the LLM's ticket, not a "step limit" one
    assert len(fake.requests) == MAX_STEPS
    assert resp.escalated is True and resp.ticket_id == 1
    assert resp.message == ESCALATION_MESSAGE.format(ticket_id=1)
