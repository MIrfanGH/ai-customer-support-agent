# Live smoke test (S05), 2026-12-07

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
2. **The agent answers P05, which /ask blocks at Gate 1.** It searched "password reset" instead of the Hinglish wording, and that query passed the 0.35 threshold that the original wording misses (0.342). Every logged agent run of the question did the same, including a clean P05-only rerun after a restart.
3. **A status question on /ask opens another ticket** (428), because /ask has no lookup. The agent answers it with get_ticket_status and creates nothing.
4. **Both endpoints turn the off-topic O01 into a ticket**: /ask at Gate 1, the agent through create_ticket. Off-topic traffic therefore lands in the human queue.
5. **Latency:** Gate 1 escalations take under 1 s (no LLM call). Agent requests take 3–8 s, mostly from 2–3 sequential LLM calls.

**Repeat runs** (same outcomes): P05 on /ask twice more (tickets 424, 431, both Gate 1 at 0.342), the /ask status question for tickets 425 and 423 (tickets 426, 427), and the password question on /agent/ask several more times (always search_docs "password reset", answered).
