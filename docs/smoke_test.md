# Live smoke tests: single turn (S05, 2026-12-07) and multi-turn (S06, 2026-12-11)

A single-turn, end-to-end check of both endpoints against the real server, database and OpenAI API: does anything break, and does each endpoint behave as designed? It is not a quality measurement (that is `eval/REPORT.md`).

- **Setup:** local uvicorn and pgvector (55 chunks), gpt-4o-mini and text-embedding-3-small, top_k 5, requests sent from Swagger UI.
- **Time** is Swagger's request duration. **Tool calls** come from the server log (`app.agent.graph: step N tool call: ...`).
- **Tickets 422–431** were created by this test, including the repeat runs listed at the end.

## /ask

| Question | Outcome | top_score | Ticket | Time | Verdict |
|---|---|---|---|---|---|
| D01 "How do I reset my password?" | Answered; sources accounts_and_login, troubleshooting | 0.529 | – | 9180 ms* | Pass |
| U01 "What is your refund policy?" | Escalated at Gate 1 | 0.288 | 422 | 665 ms | Pass |
| O01 "Can you help me book a flight to Dubai?" | Escalated at Gate 1 | 0.193 | 423 | 834 ms | Pass |
| P05 "Mera password bhool gaya, ab kya karu?" | Escalated at Gate 1 (the known eval failure) | 0.342 | 425 | 761 ms | As expected |
| "What is the status of ticket 422?" | Escalated at Gate 1, so it **opened a new ticket** | 0.327 | 428 | 661 ms | As expected (no ticket lookup in /ask) |

\* First request after start-up.

## /agent/ask

| Question | Tool calls | Outcome | Steps | Ticket | Time | Verdict |
|---|---|---|---|---|---|---|
| D01 | Not captured (log scrolled away) | Answered; sources accounts_and_login, troubleshooting | 2 | – | 4753 ms | Pass |
| U01 | search_docs "refund policy" -> create_ticket | Ticket; the reply quotes the real ID | 3 | 429 | 7782 ms | Pass |
| O01 | search_docs "book a flight" -> create_ticket | Ticket; the reply quotes the real ID | 3 | 430 | 4586 ms | Pass |
| P05 | search_docs "password reset" | **Answered, in Hinglish**; sources accounts_and_login, email_notifications, troubleshooting | 2 | – | 3430 ms | Pass |
| "What is the status of ticket 429?" | get_ticket_status 429 | "open", created 2026-12-07; no new ticket | 2 | – | 3012 ms | Pass |

API calls per request, from the log: /ask at Gate 1 = 1 embedding call; agent answer = 1 embedding + 2 chat calls; agent ticket = 1 embedding + 3 chat calls; agent status lookup = 2 chat calls.

## Findings
1. **All 10 calls returned 200**, with no 500s and no invented ticket IDs.
2. *The agent answers P05, which /ask blocks at Gate 1.* It searched "password reset" instead of the Hinglish wording, and that query passed the 0.35 threshold that the original wording misses (0.342). Every logged agent run of the question did the same, including a clean P05-only rerun after a restart.
3. **A status question on /ask opens another ticket** (428), because /ask has no lookup. The agent answers it with get_ticket_status and creates nothing.
4. **Both endpoints turn the off-topic O01 into a ticket**: /ask at Gate 1, the agent through create_ticket. Off-topic traffic therefore lands in the human queue.
5. **Latency:** Gate 1 escalations take under 1 s (no LLM call). Agent requests take 3–8 s, mostly from 2–3 sequential LLM calls.

**Repeat runs** (same outcomes): P05 on /ask twice more (tickets 424, 431, both Gate 1 at 0.342), the /ask status question for tickets 425 and 423 (tickets 426, 427), and the password question on /agent/ask several more times (always search_docs "password reset", answered).

## Multi-turn /agent/ask (S06), 2026-12-11

Same setup, now with the Postgres checkpointer. Each row is one thread. Turns and tool calls are read from the saved checkpoints. Tickets 433–434 were created by this test.

| Thread | Turns (tool calls) | Result | Verdict |
|---|---|---|---|
| A | "How do I reset my password?" (search_docs "reset password") -> "And if the email never arrives?" (search_docs "Password Reset Email Missing") -> **uvicorn restart** -> "What did I ask you first?" -> "and what was my follow up query?" (no tools) | Both earlier questions recalled correctly after the restart | Pass |
| B | "Can I get a refund?" (search_docs "refund", create_ticket) -> "What's the status of that ticket?" (get_ticket_status 434) | Ticket 434, then "open". The user never typed 434; no second ticket | Pass |
| C | "What did I ask you before?" with no thread_id | New thread: "I'm unable to recall previous interactions" | Pass |
| D | The password question (search_docs) -> the email follow-up (**no tool call**) | Follow-up answered from turn 1's answer: steps 1, sources [] | Finding 3 |
| E, after the search rule | The password question -> the email follow-up (search_docs "password reset email missing") -> "What did I ask you first?" (no tools) | Searched again; the recall question still needed no search and no ticket | Pass |

## Findings (S06)
1. **Memory survives a restart and stays within its thread** (A, C). Follow-ups are resolved from the history: "the email" became a search for the password reset email (A, E), and "that ticket" became ticket 434 (B).
2. **Swagger put everyone in one thread.** Swagger pre-fills a UUID field with its placeholder `3fa85f64-5717-4562-b3fc-2c963f66afa6`, and the server accepts any UUID, so every Swagger user who doesn't clear the field joins the same conversation. 6 turns landed there, including ticket 433. Fixed: the request's Swagger example now has no thread_id.
3. **Follow-ups were sometimes answered from history.** Before the search rule, the email follow-up searched in 2 of 3 threads, and questions repeated in the placeholder thread were answered from history with empty sources. The agent prompt now requires search_docs for every new product question. Checked in 1 fresh thread (E).
4. **Response fields describe the current turn only.** An answer drawn from history returns `sources: []`, and B's status turn returns `ticket_id: null` although it is about ticket 434.
