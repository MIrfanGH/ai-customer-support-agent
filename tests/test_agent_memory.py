"""Tests for /agent/ask conversation memory: run_agent with a checkpointer.
InMemorySaver stands in for the app's PostgresSaver (same interface). Fakes only, no LLM or DB."""
from uuid import UUID

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from app.agent.graph import MAX_STEPS, run_agent

SEARCH = ("search_docs", {"query": "reset password"})
CREATE = ("create_ticket", {"reason": "Docs don't cover refunds", "summary": "User asks about refunds"})


@pytest.fixture
def saver():
    """A fresh in-memory checkpointer for each test."""
    return InMemorySaver()


def test_follow_up_sees_earlier_turn_and_keeps_thread(db, llm, saver):
    fake = llm("Hi Sam.", "Your name is Sam.")

    first = run_agent(db, "My name is Sam.", checkpointer=saver)
    second = run_agent(db, "What is my name?", thread_id=first.thread_id, checkpointer=saver)

    assert second.thread_id == first.thread_id
    sent = fake.requests[1]["messages"]                    # turn 2's LLM call
    assert [m["content"] for m in sent[1:]] == ["My name is Sam.", "Hi Sam.", "What is my name?"]


def test_threads_do_not_share_history(db, llm, saver):
    fake = llm("Hi Sam.", "Hi Ana.", "Your name is Sam.")

    sam = run_agent(db, "My name is Sam.", checkpointer=saver)
    ana = run_agent(db, "My name is Ana.", checkpointer=saver)
    run_agent(db, "What is my name?", thread_id=sam.thread_id, checkpointer=saver)

    assert sam.thread_id != ana.thread_id
    assert len(fake.requests[1]["messages"]) == 2          # Ana's thread starts empty: system + user
    sent = fake.requests[2]["messages"]
    assert [m["content"] for m in sent[1:]] == ["My name is Sam.", "Hi Sam.", "What is my name?"]


def test_each_turn_starts_with_fresh_ticket_steps_and_sources(db, llm, retrieval, chunks, saver):
    retrieval(chunks)
    llm(SEARCH, CREATE, "Ticket 1 created.", "You're welcome.")

    first = run_agent(db, "Can I get a refund?", checkpointer=saver)
    second = run_agent(db, "Thanks!", thread_id=first.thread_id, checkpointer=saver)

    assert first.escalated is True and first.ticket_id == 1 and first.steps == 3
    assert second.escalated is False and second.ticket_id is None   # turn 1's ticket not carried over
    assert second.steps == 1 and second.sources == []
    assert len(db.added) == 1                              # still one ticket


def test_new_conversation_gets_a_saved_thread_id(db, llm, saver):
    llm("Hello!")

    resp = run_agent(db, "Hi", checkpointer=saver)

    assert isinstance(resp.thread_id, UUID) and resp.thread_id.version == 4
    assert saver.get_tuple({"configurable": {"thread_id": str(resp.thread_id)}}) is not None  # saved under it


def test_turn_after_step_limit_gets_valid_history(db, llm, retrieval, chunks, saver):
    retrieval(chunks)
    fake = llm(*[SEARCH] * MAX_STEPS, "A human will reply on ticket 1.")

    first = run_agent(db, "How do I reset my password?", checkpointer=saver)  # step cap -> ticket 1
    second = run_agent(db, "Any update?", thread_id=first.thread_id, checkpointer=saver)

    sent = fake.requests[MAX_STEPS]["messages"]            # turn 2's LLM call
    asked = [c["id"] for m in sent for c in m.get("tool_calls", [])]
    answered = [m["tool_call_id"] for m in sent if m["role"] == "tool"]
    assert asked == answered                               # every tool call has its reply
    assert sent[-2:] == [{"role": "assistant", "content": "Escalated to a human. Ticket ID: 1."},
                         {"role": "user", "content": "Any update?"}]
    assert first.ticket_id == 1 and second.answer == "A human will reply on ticket 1."
