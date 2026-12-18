# Architecture

Deep reference for the `/ask` pipeline, plus the `/agent/ask` agent and its conversation memory (section 11). Quick overview: [README](../README.md). Why-decisions: [decisions.md](decisions.md).

Threshold and model names live in `app/config.py` / `.env`; this doc does not hard-code them except in the derivation below.



## 1. Request flow

                                    ┌─────────────────────────────────────┐
                                    │ User                                │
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
                                YES                                         NO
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
                                │                          │ error feedback (3 max-attempts) │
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


The diagram steps cover my 8-step build pipeline (classify, retrieve, tool, context, generate, validate, retry, respond): retrieve = 1, context = 2, generate = 3, validate + retry = 4, respond = 5, ticket creation = the tool call. Classify is not a separate step: the two gates are the routing (answer vs escalate). `app/llm/classifier.py` is an empty stub; a general-chat branch is not built.



## 2. Layers

| Layer | File | Responsibility |
|---|---|---|
| HTTP | `app/api/routes.py` | Validate input (`AskRequest`), call service. Plain `def`: blocking work runs in FastAPI's threadpool. |
| Application | `app/answering/service.py` | `answer_or_escalate(db, query, top_k)`: the whole pipeline. No FastAPI imports. |
| Retrieval | `app/retrieval/` | `vector_store.py` search/upsert, `context.py` context building. |
| LLM | `app/llm/` | client, prompts, tools, schemas, `llm_utils.py`, response strings in `messages.py`. |
| Agent | `app/agent/` | `/agent/ask`: LangGraph graph (`graph.py`), tools (`tools.py`), request/response models (`schemas.py`), checkpointer (`memory.py`). See section 11. |
| Tickets | `app/ticket/service.py` | `create_ticket()`: the only DB side effect besides ingestion and the agent's saved conversations. |
| Persistence | `app/db/` | models, session. |

The service never touches the Ticket model directly; it goes through `create_ticket()`.



## 3. Retrieval and Gate 1

- Query is embedded, ordered by cosine distance in pgvector (HNSW index).
- `score = 1 - distance`; `top_score` is returned in every response for debugging and eval (`null` only if the embedding call failed).
- Gate 1 is deterministic and runs before the generation call. It saves the LLM call, not the query embedding call, which still happens (embedding is needed to get the score).

**Threshold derivation (0.35).** Picked from our own score table (`scripts/threshold_score.py`), not generic numbers: lowest in-scope query 0.369, highest out-of-scope query 0.328. The gap is 0.04 on a small query set, so treat 0.35 as provisional: it is sensitive to re-chunking, re-embedding and new queries. Re-derive it (`scripts/threshold_score.py`) after any change that moves similarity scores: chunking, embedding model, corpus, or retrieval/distance logic. Prompt changes don't affect the score. Validate on a larger labelled set that measures both false escalations and unanswerable questions that pass the gate.

**Eval update.** The 41-case run shows answerable and unanswerable queries overlapping in the 0.34-0.37 band (after the R3 chunker fix, P05 at 0.342 is now below A02 at 0.343), so lowering the threshold to save one case would break another. See section 12.

**Why two gates.** Gate 1 is a cheap deterministic early exit for very weak retrieval. Gate 2 handles the case where the score looks fine but the retrieved text still doesn't answer the question; only the model reading the context can judge that.



## 4. Context building

`build_context()` numbers each chunk `[1]`, `[2]`, … and appends chunks in rank order until the token budget (default 1000, tiktoken `cl100k_base`) would be exceeded. Whole chunks only. Source names are hidden from the model: it cites chunk numbers, and the service maps them to sources from chunk metadata.



## 5. Tool calling

Two tools, `tool_choice="required"`, so the model cannot answer in plain text.

| Tool | Use when | Args (Pydantic) |
|---|---|---|
| `answer_query` | a sentence in the context states the answer. An explicit "not offered / not possible" counts. The product's own name never answers "which provider" | `answer: str`, `used_chunks: list[int]` |
| `escalate_to_human` | context insufficient, irrelevant or missing | `reason: str`, `summary: str` |

JSON schemas sent to the model are generated from the Pydantic models, so schema and validation can't drift.

**Grounding is mitigated, not guaranteed.** Retrieval, a context-only prompt and the escalation tool reduce unsupported answers. Pydantic checks the argument schema, not whether the answer is supported by the context.

**Application-controlled execution.** The model only requests a tool and supplies arguments. Python validates them, then runs the action. The model has no DB access and cannot execute anything.

**One LLM call on the happy path.** The classic loop (tool result goes back to the LLM for phrasing) isn't needed: for escalation the LLM already wrote `summary`, and the DB step only yields a `ticket_id` that the app attaches to the response.



## 6. Validation and retry (`call_llm_with_tools`)

                            ┌─────────────────────────────────────────┐
                            │ call LLM                                │◄───┐ max 3 attempts,
                            │ tools=[answer_query, escalate_to_human] │    │ then LLMToolCallError
                            │ tool_choice = required                  │    │
                            └─────────────────────────────────────────┘    │
                                                │                         │
                                                ▼                         │
                            ┌─────────────────────────────────────────┐    │
                            │ tool_calls present?                     ├────┤ retry
                            │ NO -> append: "You must call one        │    │
                            │ of the provided tools"  (retry)         │    │
                            └─────────────────────────────────────────┘    │
                                                │                          │
                                                ▼                          │
                            ┌─────────────────────────────────────────┐    │
                            │ json.loads(call.function.arguments)     │    │
                            └─────────────────────────────────────────┘    │
                                                │                          │
                                                ▼                         │
                            ┌─────────────────────────────────────────┐    │
                            │ Pydantic validation by tool name        ├────┘ retry: append
                            │ answer_query -> AnswerToolArgs          │      role=tool error
                            │ escalate_to_human -> EscalateToolArgs   │      (tool_call_id)
                            │ unknown tool -> invalid                 │
                            └─────────────────────────────────────────┘
                                                │
                                                ▼
                            ┌─────────────────────────────────────────┐
                            │ valid -> return (tool_name, args)       │
                            └─────────────────────────────────────────┘


Errors go back as a `tool` message tied to the failing `tool_call_id`, so the model sees the error in context.

**Failure behaviour:** after 3 failed attempts `call_llm_with_tools` raises `LLMToolCallError`, and the service escalates with a ticket ("no valid tool call after 3 attempts"). Retries improve the odds of a valid call; they do not guarantee success. OpenAI API errors are handled the same way: both clients have a 30 s timeout and the SDK retries a failed call twice with backoff; if it still fails, the service logs the error and creates a ticket ("embedding failed: \<Error>" or "LLM call failed: \<Error>"). Only `openai.APIError` and `LLMToolCallError` are caught, so any other exception is a bug in our code and still returns a 500.

**Caveat on that fallback:** a ticket fallback only helps if ticket creation succeeds. `create_ticket` rolls back and re-raises, so a DB failure still surfaces as a 500. Needs an explicit policy (log with request context, return a clear error) rather than assuming escalation always works.

**Parallel tool calls:** `parallel_tool_calls=False` and `temperature=0.0` are set on the call, so the model returns at most one tool call per response and only `tool_calls[0]` is used.



## 7. Tickets

`create_ticket(session, query, reason, summary="", retrieved_sources=None)` inserts, commits, refreshes. On error it rolls back and re-raises.

- Gate 1 ticket: `reason="low retrieval confidence"`, no summary, no `retrieved_sources` (known gap).
- Gate 2 ticket: LLM's `reason` and `summary`, plus retrieved source names.



## 8. Response model

`AskResponse` covers all outcomes; fields that don't apply are `null`.

Answered:
```json
{"escalated": false, "top_score": 0.51, "answer": "...", "sources_used": ["roles"], "ticket_id": null, "message": "..."}
```
Gate 1 escalation (no `answer`):
```json
{"escalated": true, "top_score": 0.193, "answer": null, "sources_used": null, "ticket_id": 1, "message": "We couldn't find enough relevant information..."}
```
Gate 2 escalation (`answer` is the LLM's summary):
```json
{"escalated": true, "top_score": 0.531, "answer": "...", "sources_used": null, "ticket_id": 2, "message": "Your query has been escalated..."}
```
OpenAI failure (`top_score` is `null` only when the embedding call itself failed):
```json
{"escalated": true, "top_score": null, "answer": null, "sources_used": null, "ticket_id": 3, "message": "Your query has been escalated..."}
```

User-facing strings live in `app/llm/messages.py`, not in the service.


## 9. Ingestion

                            ┌─────────────────────────────────────┐
                            │ data/documents/*.md                 │
                            │ 7 support docs                      │
                            └─────────────────────────────────────┘
                                                │
                                                ▼
                            ┌─────────────────────────────────────┐
                            │ Extraction                          │
                            │ app/ingestion/extractor.py          │
                            └─────────────────────────────────────┘
                                                │
                                                ▼
                            ┌─────────────────────────────────────┐
                            │ Chunking                            │
                            │ app/ingestion/chunker.py            │
                            └─────────────────────────────────────┘
                                                │
                                                ▼
                            ┌─────────────────────────────────────┐
                            │ Embeddings                          │
                            │ text-embedding-3-small (1536-dim)   │
                            └─────────────────────────────────────┘
                                                │
                                                ▼
                            ┌─────────────────────────────────────┐
                            │ VectorStore.upsert()                │
                            │ ON CONFLICT (source, chunk_index)   │
                            │ DO UPDATE  -> idempotent            │
                            └─────────────────────────────────────┘
                                                │
                                                ▼
                            ┌─────────────────────────────────────┐
                            │ PostgreSQL + pgvector               │
                            │ HNSW index, vector_cosine_ops       │
                            └─────────────────────────────────────┘


Run from the repo root (it reads `data/documents` by relative path):

```bash
python -m app.ingestion.pipeline
```

Needs `OPENAI_API_KEY` and a database initialised with `python -m scripts.init_db`, which runs `CREATE EXTENSION IF NOT EXISTS vector` before creating the tables (the extension must exist before the `vector` column is created).
Settings used: recursive chunker, separators `["\n\n", "\n", ". ", ""]`, chunk_size=50, overlap=10. The carried overlap shrinks when needed, so no chunk exceeds chunk_size (`tests/test_chunker.py` checks this on the real corpus).

Idempotent: upsert on `(source, chunk_index)`, so re-running doesn't duplicate rows.
Gaps: if a file shrinks, stale higher-index chunks remain; content-hash dedup is a planned improvement.

## 10. Evaluation

- Golden set: `eval/golden_set.json`, 41 cases (direct 16, uncovered 7, paraphrase 5, negation 4, multi-chunk 3, off-topic 3, adversarial 3). 28 should be answered, 13 escalated. The 7 queries in `PROJECT_SPEC.md` predate it.
- Run: `python -m eval.run_golden_set [IDs]`. gpt-4o-mini, temperature 0, threshold 0.35, top_k 5. `grading.py` checks outcome, gate, required/forbidden phrases and cited sources.
- Result: baseline 37/41 (`eval/results/baseline.json`), 40/41 in R2 (3 runs) and R3 (after the chunker fix, `eval/results/R3.json`). The remaining failure is P05 (Hinglish query, score 0.342, blocked at Gate 1).
- Details: `eval/REPORT.md`. Re-run all cases after any change to chunking, embeddings, threshold, retrieval, prompts, tool schemas, model or application logic.


## 11. Agent endpoint and conversation memory

`POST /agent/ask` runs a LangGraph agent (`app/agent/graph.py`) over the same retrieval and tickets. `/ask` is unchanged and single-turn.

    START -> agent --tool calls--> tools --ok--> agent ... --text reply--> END
               |  5th LLM call still asks for tools   | a tool raised
               +-------------> escalate <-------------+ -> END

- **agent node:** one LLM call with the three tools. The model may also reply in plain text, which ends the turn. At most `MAX_STEPS = 5` LLM calls per turn.
- **tools node:** runs the requested tools. Any exception stops the turn and records the error.
- **escalate node:** at the step cap, after a tool error, or when the agent's LLM call fails with an OpenAI error, it creates a ticket ("agent step limit reached (5)" / "agent tool failure: ..." / "agent LLM failure: ..."), unless this turn already created one, which it reuses.

| Tool | What it does |
|---|---|
| `search_docs` | `VectorStore.search(top_k)`. Below the 0.35 threshold it returns "No relevant docs found."; otherwise chunk text and source names. Records the sources. |
| `create_ticket` | Stores a ticket with the user's own question, the LLM's reason and summary, and the sources searched so far. |
| `get_ticket_status` | Looks up a ticket by ID: status and created_at, or "Ticket not found." |

**Memory.** LangGraph's Postgres checkpointer (`app/agent/memory.py`) saves the graph's state after every step, keyed by `thread_id`, in tables in the app's own database. `scripts/init_db.py` creates the tables, and `app/main.py` opens the checkpointer once at start-up. A request without `thread_id` starts a new thread (a random UUID, returned in the response); sending it back continues the conversation, also after a restart.

Each turn, `run_agent`:
1. loads the thread's saved messages;
2. repairs them: a turn that ended in the escalate node leaves an assistant message whose tool calls never got replies, which OpenAI rejects. `repair_history` drops it and adds "Escalated to a human. Ticket ID: N.";
3. appends the new question and resets the per-turn fields (steps, sources, ticket_id, error, answer). Only messages carry over.

The prompt requires `search_docs` for every new product question, even if earlier turns covered it. History is used only to understand what a question refers to ("that ticket", "the email").

`AgentAskResponse`: `escalated`, `answer`, `sources` (this turn's searches), `ticket_id` (this turn's), `steps`, `message`, `thread_id`. Tests: `tests/test_agent.py` (graph and tools), `tests/test_agent_memory.py` (memory, with LangGraph's in-memory checkpointer). Live runs: [smoke_test.md](smoke_test.md).


## 12. Known limitations

- **The threshold is a rough filter, not a precise one.** 0.35 is a single cutoff I picked from this corpus's own scores, and the eval shows it can't cleanly tell answerable questions from unanswerable ones. A valid Hinglish question scored 0.342 and got escalated by mistake (P05), while an adversarial question scored *higher*, 0.343, and was blocked by only 0.007 (A02). No single cutoff can pass the first and block the second. That second pass was luck, so I don't treat the threshold as a security control.
- **Grounding helps but isn't guaranteed.** Pydantic checks that the tool arguments have the right shape, not that the answer is actually supported by the documents. The answer/escalate rules are prompt-based and were tuned on eval cases, so they reduce mistakes in both directions but can't rule them out.
- **The model chooses which chunks to cite.** Source names come from chunk metadata, so they can't be malformed. A chunk the answer used can still be left out. Citations are bounded by the retrieved chunks, not the ones shown: at `top_k` 19–20 the 1000-token context may not fit every chunk, and a citation of an unshown chunk would still map to its source.
- **Non-English queries score lower.** The corpus is English only, so questions in other languages match less well.
- **Failure handling covers OpenAI, not the database.** OpenAI errors and a failed tool call become tickets (section 6), so during an OpenAI outage every question lands in the human queue. A database failure while creating that ticket still returns a 500.
- **Gate 1 tickets are thin.** They don't store the retrieved sources yet.
- **Agent memory is basic.** Every turn resends the whole thread (no trimming or summarising), so cost grows with length and a long thread will eventually hit the model's context limit. Saved threads are never deleted. There is no thread ownership: anyone with a `thread_id` can continue that conversation, and any client-chosen UUID is accepted. Questions about the conversation itself ("What did I ask first?") are unreliable: the prompt allows the history only to resolve references such as "that ticket", never as the source of an answer, and in live runs the agent has both answered and refused them. The response describes only the current turn: a turn about an earlier ticket returns `ticket_id: null`. The repair after a step-cap or tool-error escalation is tested offline only.
- **Not built yet:** user document upload, background processing (Celery), caching (Redis), reranking, hybrid search, streaming, and auth.