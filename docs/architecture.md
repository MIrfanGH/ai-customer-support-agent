# Architecture

Deep reference for the `/ask` pipeline. Quick overview: [README](../README.md). Why-decisions: [decisions.md](decisions.md).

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
| Tickets | `app/ticket/service.py` | `create_ticket()`: the only DB side effect besides ingestion. |
| Persistence | `app/db/` | models, session. |

The service never touches the Ticket model directly; it goes through `create_ticket()`.



## 3. Retrieval and Gate 1

- Query is embedded, ordered by cosine distance in pgvector (HNSW index).
- `score = 1 - distance`; `top_score` is returned in every response for debugging and eval.
- Gate 1 is deterministic and runs before the generation call. It saves the LLM call, not the query embedding call, which still happens (embedding is needed to get the score).

**Threshold derivation (0.35).** Picked from our own score table (`scripts/threshold_score.py`), not generic numbers: lowest in-scope query 0.369, highest out-of-scope query 0.328. The gap is 0.04 on a small query set, so treat 0.35 as provisional: it is sensitive to re-chunking, re-embedding and new queries. Re-derive it (`scripts/threshold_score.py`) after any change that moves similarity scores: chunking, embedding model, corpus, or retrieval/distance logic. Prompt changes don't affect the score. Validate on a larger labelled set that measures both false escalations and unanswerable questions that pass the gate.

**Eval update.** The 41-case run shows answerable and unanswerable queries overlapping in the 0.34-0.37 band (after the R3 chunker fix, P05 at 0.342 is now below A02 at 0.343), so lowering the threshold to save one case would break another. See section 11.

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
                            │ tools=[answer_query, escalate_to_human] │    │ then ValueError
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

**Failure behaviour today:** after 3 failed attempts `ValueError` propagates out of `answer_or_escalate` and `/ask` returns a 500. Retries improve the odds of a valid call; they do not guarantee success. Planned: custom `LLMToolCallError`, caught in the service, which escalates with a ticket instead.

**Caveat on that fallback:** a ticket fallback only helps if ticket creation succeeds. `create_ticket` rolls back and re-raises, so a DB failure would still surface as a 500. Needs an explicit policy (log with request context, return a clear error) rather than assuming escalation always works.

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


## 11. Known limitations

- **The threshold is a rough filter, not a precise one.** 0.35 is a single cutoff I picked from this corpus's own scores, and the eval shows it can't cleanly tell answerable questions from unanswerable ones. A valid Hinglish question scored 0.342 and got escalated by mistake (P05), while an adversarial question scored *higher*, 0.343, and was blocked by only 0.007 (A02). No single cutoff can pass the first and block the second. That second pass was luck, so I don't treat the threshold as a security control.
- **Grounding helps but isn't guaranteed.** Pydantic checks that the tool arguments have the right shape, not that the answer is actually supported by the documents. The answer/escalate rules are prompt-based and were tuned on eval cases, so they reduce mistakes in both directions but can't rule them out.
- **The model chooses which chunks to cite.** Source names come from chunk metadata, so they can't be malformed. A chunk the answer used can still be left out.
- **Non-English queries score lower.** The corpus is English only, so questions in other languages match less well.
- **Failure handling is incomplete.** If the LLM can't produce a valid tool call after 3 tries, `/ask` returns a 500 (I plan to escalate with a ticket instead). If creating the ticket also fails, there is no fallback yet (see section 6).
- **Gate 1 tickets are thin.** They don't store the retrieved sources yet.
- **Not built yet:** user document upload, background processing (Celery), caching (Redis), conversation memory, reranking, hybrid search, streaming, and auth.