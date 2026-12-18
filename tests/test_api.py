"""Integration tests for POST /ask (HTTP -> request validation -> route -> service -> fakes) and the chat page."""
import pytest
from fastapi.testclient import TestClient

from app.db.session import get_db
from app.llm.messages import ANSWER_QUERY_MESSAGE, ESCALATION_MESSAGE
from app.main import app

ANSWER = ("answer_query", {"answer": "Use Forgot password.", "used_chunks": [1]})


@pytest.fixture
def api(db):
    """An in-process HTTP client; each request gets the fake DB session instead of a real one."""
    app.dependency_overrides[get_db] = lambda: db
    yield TestClient(app)
    app.dependency_overrides.clear()  # undo, so the override can't leak into other tests


def test_ask_returns_answer(api, llm, retrieval, chunks):
    retrieval(chunks)
    llm(ANSWER)

    resp = api.post("/ask", json={"query": "How do I reset my password?", "top_k": 3})

    assert resp.status_code == 200
    assert resp.json() == {  # the full AskResponse shape, field by field
        "escalated": False,
        "top_score": 0.62,
        "answer": "Use Forgot password.",
        "sources_used": ["accounts_and_login"],
        "ticket_id": None,
        "message": ANSWER_QUERY_MESSAGE,
    }


def test_ask_returns_200_with_ticket_when_openai_fails(api, llm, retrieval, chunks, api_error):
    retrieval(chunks)
    llm(api_error())

    resp = api.post("/ask", json={"query": "How do I reset my password?"})

    assert resp.status_code == 200  # not a 500
    assert resp.json() == {
        "escalated": True,
        "top_score": 0.62,
        "answer": None,
        "sources_used": None,
        "ticket_id": 1,
        "message": ESCALATION_MESSAGE.format(ticket_id=1),
    }


@pytest.mark.parametrize("body", [
    pytest.param({"query": ""}, id="empty_query"),
    pytest.param({"query": "x" * 1001}, id="query_too_long"),
    pytest.param({"query": "hi", "top_k": 0}, id="top_k_too_small"),
    pytest.param({"query": "hi", "top_k": 21}, id="top_k_too_large"),
    pytest.param({}, id="missing_query"),
])
def test_ask_rejects_invalid_body(api, llm, body):
    fake = llm()

    resp = api.post("/ask", json=body)

    assert resp.status_code == 422  # rejected by AskRequest before the route runs
    assert fake.requests == []


def test_chat_page_is_served(api):
    resp = api.get("/")

    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/html")
    assert 'fetch("/agent/ask"' in resp.text  # the page talks to the agent endpoint
