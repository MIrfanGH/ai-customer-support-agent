# Decisions

## 1. Pipeline logic lives outside the route
**Decision:** `answer_or_escalate(db, query, top_k)` in `app/answering/service.py` holds the whole pipeline. `routes.py` only validates input (`AskRequest`) and calls it.
**Why:**
- Eval: the golden script imports the function directly, no HTTP.
- Testing: `tests/test_service.py` fakes retrieval, the LLM and the DB to assert gate behaviour; `tests/test_api.py` covers HTTP validation and the response shape.
- Reuse: Streamlit, Celery or Kaarkhana can call it without FastAPI.
- Sync/async: the work is blocking (sync SQLAlchemy and OpenAI), so the route is a plain `def` and runs in FastAPI's threadpool. `async def` would block the event loop. Switching to full async later means changing the service and the route's `def`, nothing else.
**Trade-off:** one extra layer for a small app.

## 2. Agent memory: LangGraph's Postgres checkpointer in the app's own database
**Decision:** `/agent/ask` saves the agent's state after every step with LangGraph's `PostgresSaver`, keyed by `thread_id`, in tables in the same Postgres (`app/agent/memory.py`; tables created by `scripts/init_db.py`).
**Why:**
- Survives restarts, which in-memory state can't (checked live, `docs/smoke_test.md`).
- No new service to run: the database already exists. Redis would add one.
- LangGraph loads and saves the state itself, so the graph's nodes didn't change, and tests swap in the in-memory checkpointer with the same interface.
**Trade-off:** several rows per turn (one checkpoint per step) and nothing deletes them yet; a second, small connection pool (psycopg, max 5) next to SQLAlchemy's.

## 3. thread_id is a random UUID the client holds, with no ownership check
**Decision:** a request without `thread_id` gets a new UUID4, returned in the response; sending it back continues the thread. Any UUID is accepted.
**Why:** the app has no accounts yet (single-tenant), and a random UUID can't be guessed.
**Trade-off:** whoever has the ID can continue the conversation, and a client-chosen UUID starts a thread under that ID. Swagger's placeholder UUID put every Swagger user in one shared thread (fixed with a body example without `thread_id`). Ownership comes with auth.

## 4. Each turn starts fresh except the messages; an escalated history is repaired in `run_agent`
**Decision:** `run_agent` resets steps, sources, ticket_id, error and answer every turn; only the messages carry over. Before the new question, `repair_history` drops an assistant message whose tool calls never got replies (left by a step-cap or tool-error escalation) and adds "Escalated to a human. Ticket ID: N."
**Why:**
- The step cap and the escalation belong to one question. A carried-over `ticket_id` would mark every later turn as escalated.
- OpenAI rejects a history with unanswered tool calls, so without the repair every follow-up in an escalated thread would fail.
- Doing it while loading the history keeps the graph's nodes unchanged.
**Trade-off:** the response describes only the current turn: empty `sources` for an answer drawn from history, `ticket_id: null` on a turn about an earlier ticket.

## 5. Follow-ups must search the docs again
**Decision:** the agent prompt requires `search_docs` for every new product question, even if earlier turns covered it. The history is used only to understand what the question refers to.
**Why:** in live runs the agent sometimes answered a follow-up from its earlier answer, with empty sources. Grounding should come from this turn's search.
**Trade-off:** each follow-up costs one embedding and one more LLM call. The rule is in the prompt, so this is mitigated, not guaranteed (checked in 1 fresh thread).

## 6. Agent tool failures stay tickets
**Decision:** any exception inside an agent tool becomes a ticket (S00), bugs included, while elsewhere only OpenAI errors are caught; the user gets a human handoff instead of a 500, and `logger.exception` keeps the full traceback so a bug is still visible in the log.

## 7. Docker Compose: database login in the compose file, app on 127.0.0.1, db port not published
**Decision:** `docker-compose.yml` sets the db service's user, password and database, and the app's `DATABASE_URL` points at `db:5432`; everything else comes from `.env` through `env_file`. The app is published on `127.0.0.1:8000` only; the db port is not published.
**Why:**
- `app/config.py` rejects any unknown key in `.env` (`extra_forbidden`), so a `POSTGRES_PASSWORD` line there would break the local app at import (checked).
- With no published db port, only the app container can reach the database, so a local-only password is acceptable. Binding to 127.0.0.1 keeps other devices on the network from using the app and its OpenAI key.
**Trade-off:** the password sits in a committed file, which is fine only locally; it must move out before deploying. Postgres reads it only when the volume is first created, so changing it later needs `down -v` or an `ALTER USER`.
