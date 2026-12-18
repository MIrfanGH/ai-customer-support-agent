# AI Customer Support Agent — Spec

## Problem
Answer support questions using only the user's approved documents. When the documents can't support an answer, escalate to a human by creating a ticket.

## Users
Single-tenant for now, no accounts. Planned: users upload their own documents and query them.

## Built
- Ingest markdown docs: chunk, embed, store in pgvector. Re-ingestion is idempotent (upsert on source + chunk_index).
- POST /ask retrieves top-k chunks with similarity scores.
- Gate 1: top score below threshold (0.35) -> ticket, no LLM call.
- Gate 2: LLM must call answer_query or escalate_to_human (tool_choice=required).
- Tool arguments validated with Pydantic; invalid output retried with error feedback (max 3).
- OpenAI errors (30 s timeout, SDK retries) and no valid tool call after 3 attempts -> ticket instead of a 500, in /ask and the agent.
- Every escalation creates a ticket (query, reason; Gate 2 also stores summary and sources).
- POST /agent/ask: LangGraph agent with search_docs, create_ticket and get_ticket_status; at most 5 LLM calls per turn, then a ticket (also on a tool failure).
- Multi-turn memory on /agent/ask: state saved per thread_id in Postgres (LangGraph checkpointer), survives restarts. /ask stays single-turn.
- Eval: 41-case golden set, baseline 37/41, now 40/41 (see eval/REPORT.md).
- Docker Compose runs the app and a pgvector Postgres locally with one command: healthcheck, data in a named volume that survives restarts and down/up.
- Chat page at GET /: talks to /agent/ask and keeps the thread_id; same 1000-character limit as the API.

## Planned
- User document upload and per-user querying (data isolation to be designed with it)
- Asynchronous ingestion and LLM calls with Celery
- Redis caching
- Hybrid search, reranking
- Agent memory: history trimming, cleanup of old threads, thread ownership (with auth)
- Deployment: EC2 with Nginx and HTTPS (the compose database login must move out of the file first)

## Must NOT do
- No refunds, payment actions, or modifying user data.
- The model never touches the DB or executes actions; the app validates tool arguments, then runs the action.

## Success criteria
- Answerable queries retrieve relevant chunks and get a grounded answer.
- Unanswerable queries escalate to a ticket instead of being guessed.
- Sources reported with an answer match the retrieved chunks.
- Re-ingestion creates no duplicate chunks.
- Golden-set results are re-run after any change to prompts, retrieval, threshold, or tool schemas.

## Golden queries
See eval/golden_set.json (41 cases).