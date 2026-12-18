# AI Customer Support Agent

**A RAG-based support agent that answers from an approved docs corpus, and hands off to a human ticket when it can't answer confidently.**

> Single-tenant. Built end-to-end: ingestion, retrieval, tool-calling, validation/retry, ticketing, API.


##  What This Is

A FastAPI service that takes a customer question, searches a support knowledge base with vector search, and either returns a grounded answer or creates a support ticket. It is instructed to answer only from the retrieved context, and weak evidence is escalated rather than guessed. This reduces unsupported answers; it is not a formal guarantee (see Known Limitations).

The demo corpus is the product documentation of my own SaaS, [MyDailyBlog](https://github.com/MIrfanGH/Django_Blog): 7 markdown files (accounts and login, AI summaries, donations, email notifications, posts, roles, troubleshooting), 55 chunks.

---

##  Tech Stack

| Layer | Technology |
|---|---|
| API | FastAPI, Pydantic v2, Uvicorn |
| Database | PostgreSQL + pgvector (HNSW index, cosine) via SQLAlchemy |
| Embeddings | OpenAI `text-embedding-3-small` (1536-dim) |
| LLM | OpenAI `gpt-4o-mini`, tool calling |
| Agent | LangGraph (`StateGraph`), Postgres checkpointer (`langgraph-checkpoint-postgres`) |
| Chunk budgeting | tiktoken (`cl100k_base`) |
| Local infra | Docker Compose (app + pgvector) |

---

## 🔧 Production Problems Addressed

| Problem | Engineering Approach |
|---|---|
| Unsupported answers on weak evidence | Gate 1: retrieval score below threshold skips LLM generation and creates a ticket (the query is still embedded) |
| Model drifting outside the docs | Context-only prompt + forced tool call with an `escalate_to_human` exit (a mitigation, not a guarantee) |
| Malformed LLM output | Pydantic validation + retry with error feedback (max 3) |
| Unanswerable questions lost | Every escalation becomes a ticket; metadata varies by path (Gate 1 retrieved-source capture is a known gap) |
| Threshold guesswork | 0.35 chosen from this corpus's own scores; provisional. The 41-case eval shows answerable and unanswerable queries overlapping in the 0.34-0.37 band (see Evaluation) |
| Duplicate chunks on re-ingest | Idempotent upsert on `(source, chunk_index)` |
| Untestable pipeline | HTTP-free `answer_or_escalate()`; route is a thin wrapper |
| Blocking calls in an async server | Plain `def` route, runs in FastAPI's threadpool |

---

##  Key Features

-  **RAG** over pgvector with similarity scores returned on every response (`top_score`)
-  **Two escalation gates**: Gate 1 deterministic (retrieval score, before the LLM), Gate 2 the LLM's own decision (`escalate_to_human`)
-  **Forced tool calling**: the model must call `answer_query` or `escalate_to_human` (`tool_choice=required`), never free text; `parallel_tool_calls=False`, so the model returns at most one call
-  **Validated + retried**: tool arguments checked with Pydantic (schema, not factual support), bad calls fed back to the model
-  **Ticketing**: every escalation is persisted as a ticket (query, reason). Gate 2 tickets also store the LLM's summary and retrieved sources; Gate 1 tickets don't yet (known gap)
-  **One LLM call on the happy path**: tool arguments are the final content, no second phrasing call
-  **Agent endpoint with memory** (`POST /agent/ask`): a LangGraph agent with `search_docs`, `create_ticket` and `get_ticket_status`, at most 5 LLM calls per turn, escalating to a ticket at that cap or on a tool failure. Conversations are saved per `thread_id` in Postgres and survive a server restart (checked live: [docs/smoke_test.md](docs/smoke_test.md))

---

##  Architecture (Quick View)


                                      ┌─────────────────────────────────────┐
                                      │                 User                │
                                      └─────────────────────────────────────┘
                                                          │
                                                          ▼
                                      ┌─────────────────────────────────────┐
                                      │ POST /ask   {query, top_k}          │
                                      │ AskRequest validation               │
                                      └─────────────────────────────────────┘
                                                          │
                                                          ▼
                                      ┌─────────────────────────────────────┐
                                      │ answer_or_escalate()                │
                                      │ app/answering/service.py            │
                                      └─────────────────────────────────────┘
                                                          │
                                                          ▼
                                      ┌─────────────────────────────────────┐
                                      │ 1. RETRIEVE                         │
                                      │ VectorStore.search()                │
                                      │ pgvector cosine similarity          │
                                      │ -> top-K chunks + scores            │
                                      └─────────────────────────────────────┘
                                                          ▼
                                                top_score < 0.35 ?
                                    ┌─────────────────────┴─────────────────────┐
                                   YES                                           NO
                                    ▼                                           ▼
                      ┌─────────────────────────┐             ┌─────────────────────────────────┐
                      │ GATE 1                  │             │ 2. BUILD CONTEXT                │
                      │ low retrieval confidence│             │ build_context(): labeled,       │
                      └─────────────────────────┘             │ token-bounded chunks            │
                                    │                          └─────────────────────────────────┘
                                    ▼                                           │
                      ┌─────────────────────────┐                              ▼
                      │ create_ticket()         │             ┌─────────────────────────────────┐
                      │ reason: low retrieval   │             │ 3. GENERATE                     │
                      │ confidence              │             │ LLM + 2 tools,                  │
                      │ NO generation call      │             │ tool_choice = required          │
                      └─────────────────────────┘             └─────────────────────────────────┘
                                    │                                           │
                                    │                                           ▼
                                    │                          ┌─────────────────────────────────┐
                                    │                          │ 4. VALIDATE (Pydantic)          │
                                    │                          │ invalid -> RETRY with           │
                                    │                          │ error feedback (max 3)          │
                                    │                          └─────────────────────────────────┘
                                    │                                           │
                                    │                                           ▼
                                    │                          ┌─────────────────────────────────┐
                                    │                          │ tool chosen by the LLM:         │
                                    │                          │ answer_query                    │
                                    │                          │   -> grounded answer            │
                                    │                          │ escalate_to_human               │
                                    │                          │   -> GATE 2 -> create_ticket()  │
                                    │                          └─────────────────────────────────┘
                                    └─────────────────────┬─────────────────────┘
                                                          │
                                                          ▼
                                      ┌─────────────────────────────────────┐
                                      │ 5. RESPOND                          │
                                      │ AskResponse                         │
                                      │ (answer | ticket_id)                │
                                      └─────────────────────────────────────┘


There is no separate classify step: the two gates are the routing between answering and escalating.

`POST /agent/ask` is a separate LangGraph agent over the same retrieval and tickets, with conversation memory: [docs/architecture.md](docs/architecture.md#11-agent-endpoint-and-conversation-memory).

---

##  Example Runs

`top_score` is cosine similarity (1 = identical) of the best-matching chunk. Gate 1 threshold is 0.35. These are illustrative runs. The scripted evaluation (41 cases, expected vs actual) is in [`eval/REPORT.md`](eval/REPORT.md).

| Example query | What it tests | top_score | Path | Result |
|---|---|---|---|---|
| "Can you book me a flight?" | Completely out of scope | 0.193 | Gate 1 | Escalated, no generation call |
| "Can I get a refund for my donation?" | Related doc exists (`donations`), but no refund policy | 0.531 | Gate 2 | Escalated by the LLM |
| "How are user roles handled?" | In scope | 0.51 | Gate 2 | Answered from `roles` |

---

##  Project Structure

```
ai-customer-support-agent/
├── app/
│   ├── main.py              FastAPI app
│   ├── config.py            settings from .env
│   ├── api/routes.py        POST /ask, POST /agent/ask
│   ├── static/chat.html     chat page, served at GET /
│   ├── answering/service.py answer_or_escalate() - the pipeline
│   ├── agent/               LangGraph agent: graph, tools, schemas, memory (checkpointer)
│   ├── llm/                 client, prompts, tools, schemas, messages, llm_utils
│   ├── retrieval/           vector_store, context
│   ├── ingestion/           extractor, chunker, embedder, pipeline
│   ├── ticket/service.py    create_ticket()
│   └── db/                  models, session
├── data/documents/          source markdown
├── scripts/                 init_db, threshold_score, debug_pipeline
├── eval/                    golden_set.json, grading.py, run_golden_set.py, results/baseline.json, REPORT.md
├── tests/                   pytest: grading, service, api, chunker, agent, agent memory, retrieval metrics (offline, mocked LLM)
├── docs/                    architecture.md, decisions.md, smoke_test.md
├── Dockerfile               app image
├── docker-compose.yml       app + pgvector, healthcheck, named volume
├── .env.example             settings to copy into .env
├── PROJECT_SPEC.md
└── COSTS.md
```

---

##  Quick Start (Local)

```bash
git clone https://github.com/MIrfanGH/ai-customer-support-agent.git && cd ai-customer-support-agent
python -m venv venv

# macOS / Linux
source venv/bin/activate
# Windows
venv\Scripts\activate

pip install -r requirements.txt
```

**1. PostgreSQL + pgvector** (Docker, host port 5433):

```bash
docker run -d --name pgvector-db -p 5433:5432 \
  -e POSTGRES_USER=llm_user \
  -e POSTGRES_PASSWORD=change_me \
  -e POSTGRES_DB=customer_support_agent \
  pgvector/pgvector:pg17
```


**2. `.env`** (repo root; use the same password as above, and a real one outside local dev):

```env
DATABASE_URL=postgresql://llm_user:change_me@localhost:5433/customer_support_agent
OPENAI_API_KEY=your-openai-api-key
EMBEDDING_MODEL=text-embedding-3-small
LLM_MODEL=gpt-4o-mini
RETRIEVAL_THRESHOLD=0.35
```


**3. Create tables, ingest, run** (from the repo root):

```bash
python -m scripts.init_db            # enables pgvector, creates doc_chunks + tickets and the agent's checkpoint tables
python -m app.ingestion.pipeline     # ingests data/documents/*.md (needs OPENAI_API_KEY)
uvicorn app.main:app --reload        # docs at http://127.0.0.1:8000/docs
```

Re-running ingestion is safe (idempotent upsert). `init_db` needs a DB user allowed to create the `vector` extension (the Docker user above is; on managed Postgres such as RDS, check that `vector` is available and permitted).

---


##  Run with Docker

`docker compose` starts two containers on a private network: the app and a pgvector Postgres. Needs Docker with Compose v2. First time: copy `.env.example` to `.env` and fill in `OPENAI_API_KEY`.

```bash
docker compose up --build -d         # db first (waits for its healthcheck), then the app: init_db + uvicorn
docker compose run --rm app python -m app.ingestion.pipeline   # first run only: load the docs
docker compose logs -f app           # follow the app's logs
```

Chat page: http://localhost:8000 · Swagger: http://localhost:8000/docs

- Settings come from `.env` at run time; the image never contains it. Compose points `DATABASE_URL` at its own database, so `.env`'s value is used only for a local run.
- The app listens on `127.0.0.1:8000` (this machine only). The database port is not published, so only the app can reach it; its login in `docker-compose.yml` is for local use only.
- The database lives in the `pgdata` volume, so `docker compose down` then `up` keeps the data.
- **`docker compose down -v` deletes the volume and all its data** (docs, tickets, conversations). Run ingestion again afterwards.
- The image holds a copy of the code: after a change, rebuild with `docker compose up --build -d`.

---

##  Try It

```bash
curl -X POST http://127.0.0.1:8000/ask \
  -H "Content-Type: application/json" \
  -d '{"query": "How are user roles handled?", "top_k": 5}'
```

```json
{
  "escalated": false,
  "top_score": 0.51,
  "answer": "...",
  "sources_used": ["roles"],
  "ticket_id": null,
  "message": "..."
}
```

Escalated responses return `"escalated": true` and a `ticket_id`. Full response shapes: [docs/architecture.md](docs/architecture.md#8-response-model).

The agent returns a `thread_id`; send it back to continue the conversation:

```bash
curl -X POST http://127.0.0.1:8000/agent/ask \
  -H "Content-Type: application/json" \
  -d '{"query": "How do I reset my password?"}'

curl -X POST http://127.0.0.1:8000/agent/ask \
  -H "Content-Type: application/json" \
  -d '{"query": "And if the email never arrives?", "thread_id": "<thread_id from the first reply>"}'
```

---

##  Evaluation

A scripted golden eval (`eval/golden_set.json`, 41 cases: direct, paraphrase, multi-chunk, negation, unanswerable, off-topic, adversarial) checks the outcome (answer vs escalate), the gate, required and forbidden phrases, and whether the cited sources include an expected document. `temperature=0`.

```bash
python -m eval.run_golden_set              # all cases
python -m eval.run_golden_set P05,N01      # selected cases
```

Needs the DB running and `OPENAI_API_KEY`. Results are written to `eval/results/run_<timestamp>.json`; the runner deletes the tickets it creates.

**Baseline 37/41, now 40/41** after two fixes (citations and the answer/escalate prompt). The remaining failure is a Hinglish query blocked at retrieval (P05). Details: [`eval/REPORT.md`](eval/REPORT.md).

**Tests.** `python -m pytest` runs 121 offline tests in about 3s, **all passing**. Unit tests cover the grader and chunker; integration tests run the real pipeline, the `/ask` route and the agent (with an in-memory checkpointer) with OpenAI, the DB and retrieval faked, including scripted OpenAI errors. No API key or DB needed.

---

##  Known Limitations

- **Threshold is provisional.** 0.35 is a single absolute-cosine cutoff, and the eval shows it cannot separate the classes: an answerable Hinglish query (P05, falsely escalated) scores 0.342, now *below* an adversarial query (A02, 0.343), so no single cutoff can pass P05 and block A02. A02's Gate 1 escalation is luck, not protection: the threshold is a relevance filter, not a security control.
- **Grounding is mitigated, not guaranteed.** Pydantic validates the output schema, not factual support from the context. The answer/escalate rules are prompt-based and were tuned on eval cases, so they reduce wrong answers and wrong escalations but can't rule them out.
- **Citations come from chunk metadata, but the model chooses which chunks to cite.** A chunk the answer used can still be left out.
- **Non-English queries** score lower against the English-only corpus.
- **Failure handling covers OpenAI, not the database.** OpenAI errors (after a 30 s timeout and the SDK's 2 retries) and no valid tool call after 3 attempts become tickets instead of 500s, in `/ask` and the agent, so during an OpenAI outage every question lands in the human queue. A database failure while creating that ticket still returns a 500.
- Gate 1 tickets do not store retrieved sources.
- **Agent memory is basic.** Every turn resends the whole thread (no trimming), so cost grows with length and a long thread will eventually hit the context limit. Saved threads are never deleted. There is no thread ownership: anyone with a `thread_id` can continue that conversation. Questions about the conversation itself ("What did I ask first?") are unreliable: the prompt allows the history only to resolve references such as "that ticket", never as the source of an answer, and in live runs the agent has both answered and refused them. Responses describe only the current turn: a turn about an earlier ticket returns `ticket_id: null`.
- Not built yet: user document upload, background processing (Celery), caching (Redis), reranking, hybrid search, streaming, and auth.

---

##  Deep Documentation

Per-step walkthrough, tool-calling and retry flow, failure behaviour, threshold derivation, ingestion: [`docs/architecture.md`](docs/architecture.md). Design decisions: [`docs/decisions.md`](docs/decisions.md). Live runs of both endpoints: [`docs/smoke_test.md`](docs/smoke_test.md).

---

## 👤 Author

**Muhammad Irfan** - Python Backend & AI Application Engineer | FastAPI, Django, RAG, pgvector, AWS, Celery

[github.com/MIrfanGH](https://github.com/MIrfanGH) · [LinkedIn](https://www.linkedin.com/in/muhammad-irfan891) · Mumbai, India