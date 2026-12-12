"""
Shared test setup for the whole suite (pytest loads this file automatically).

Goal: run the REAL app code (gates, citation mapping, API) with its settings
and three outside dependencies replaced by fakes, so tests are fast, free, and
need no Postgres, no OpenAI key, and no network.

Faked here:
  1. Settings  -> env vars pointing at a dead DB (localhost:1) and a fake key,
                  so a stray real call errors instead of passing.
  2. OpenAI    -> FakeLLM: returns scripted replies, records what was sent.
  3. Postgres  -> FakeSession: stores added objects (tickets) in a list.
  4. Retrieval -> `retrieval` fixture makes VectorStore.search return given chunks.

Tests ask for fakes by parameter name (db, llm, retrieval, chunks);
pytest builds a fresh one per test, so no state leaks between tests.
"""

import os

# Must run before any `app` import: app/config.py reads settings at import time.
# Real environment variables override .env, so these win over your local .env.
os.environ["DATABASE_URL"] = "postgresql://test:test@localhost:1/test"
os.environ["OPENAI_API_KEY"] = "test-key-not-real"
os.environ["RETRIEVAL_THRESHOLD"] = "0.35"

import json
from datetime import datetime, timezone
from types import SimpleNamespace as NS   # an object built from keyword args: NS(a=1).a == 1

import httpx2   # the HTTP library the openai SDK (3.x) builds its errors on
import openai
import pytest


def fake_response(reply, call_id):
    """Builds what the app reads: resp.choices[0].message.content / .tool_calls[0].id / .function.name / .function.arguments"""
    if isinstance(reply, str):                 # str = plain text reply, no tool call (the agent's final answer)
        return NS(choices=[NS(message=NS(content=reply, tool_calls=None))])
    tool_calls = None
    if reply is not None:                      # None = model called no tool
        name, args = reply
        if not isinstance(args, str):          # str = deliberately broken JSON
            args = json.dumps(args)
        tool_calls = [NS(id=call_id, function=NS(name=name, arguments=args))]
    return NS(choices=[NS(message=NS(content=None, tool_calls=tool_calls))])


class FakeLLM:
    # FakeLLM mimics client.chat.completions.create(...).
    # In:  scripted replies, e.g. ("answer_query", {...}), ("x", "{bad json"), None (no tool call), "text" (text reply),
    #      or an exception such as openai.RateLimitError, which is raised as if the API call failed
    # Out: an object shaped like a real OpenAI response.
    # Records every request in .requests, so tests can assert what was sent and how often.
    # No replies left -> IndexError, so an unexpected extra LLM call fails the test.
    def __init__(self, replies):
        self.replies = list(replies)
        self.requests = []
        self.chat = NS(completions=NS(create=self.create))  # makes client.chat.completions.create(...) work

    def create(self, **kwargs):
        self.requests.append({**kwargs, "messages": list(kwargs["messages"])})  # copy: app mutates the list on retries
        reply = self.replies.pop(0)  # no replies left -> IndexError
        if isinstance(reply, Exception):
            raise reply
        return fake_response(reply, f"call_{len(self.requests)}")


class FakeSession:
    # FakeSession mimics the SQLAlchemy calls the ticket service uses: add, commit, refresh, rollback, get.
    # Tickets the app creates land in .added; refresh() fakes the DB-assigned id and created_at.

    def __init__(self):
        self.added = []

    def add(self, obj):
        self.added.append(obj)

    def commit(self):
        pass

    def refresh(self, obj):
        obj.id = len(self.added)  # the real DB assigns the id; we fake 1, 2, 3...
        obj.created_at = datetime(2026, 1, 1, tzinfo=timezone.utc)  # and the server-default timestamp

    def rollback(self):
        pass

    def get(self, model, obj_id):
        """session.get(Model, id): the stored object of that type and id, or None."""
        return next((o for o in self.added if isinstance(o, model) and o.id == obj_id), None)


@pytest.fixture
def db():
    """A fresh fake DB session for each test."""
    return FakeSession()


@pytest.fixture
def llm(monkeypatch):
    """Factory: `llm(reply, ...)` swaps the service's and the agent's OpenAI client for a FakeLLM and returns it."""
    def make(*replies):
        fake = FakeLLM(replies)
        monkeypatch.setattr("app.answering.service.client", fake)
        monkeypatch.setattr("app.agent.graph.client", fake)
        return fake
    return make


@pytest.fixture
def retrieval(monkeypatch):
    """Factory: `retrieval(chunks)` makes VectorStore.search return `chunks` (no pgvector, no embedding call)."""
    def set_results(results):
        monkeypatch.setattr(
            "app.answering.service.VectorStore.search",
            lambda self, query, filters=None, top_k=5: results,
        )
    return set_results


@pytest.fixture
def api_error():
    """Factory for real OpenAI SDK errors: `api_error()` = can't reach OpenAI, `api_error(429)` = rate limited."""
    def make(status=None):
        request = httpx2.Request("POST", "https://api.openai.com/v1")
        if status == 429:
            return openai.RateLimitError("Rate limit reached", response=httpx2.Response(429, request=request), body=None)
        return openai.APIConnectionError(request=request)
    return make


@pytest.fixture
def chunks():
    """Three chunks shaped like VectorStore.search output, best score first.

    Chosen on purpose:
      - ids 0, 4, 1 (not 0, 1, 2): citations use the chunk's POSITION in the
        prompt ([1], [2], [3]), not its "id" (the chunk_index inside its file).
        Out-of-order ids catch that mix-up.
      - two chunks share accounts_and_login.md: tests that sources are de-duplicated.
      - all scores > 0.35: passes Gate 1 by default; Gate 1 tests pass their own low scores.
    """
    
    return [
        {"id": 0, "content": "Use Forgot password on the login page.",
         "source": "data/documents/accounts_and_login.md", "metadata": {}, "score": 0.62},
        {"id": 4, "content": "Check spam or junk if the reset email is missing.",
         "source": "data/documents/troubleshooting.md", "metadata": {}, "score": 0.55},
        {"id": 1, "content": "The reset link is sent to the account email.",
         "source": "data/documents/accounts_and_login.md", "metadata": {}, "score": 0.48},
    ]
