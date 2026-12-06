# Eval Report

**Current: 40/41** (R3, 1 run after the chunker fix; R2 gave the same result in 3 runs). The one failure is P05, a Hinglish query that is blocked at retrieval (Gate 1).

## What I tested
- 41 golden cases in `golden_set.json`: direct 16, uncovered 7, paraphrase 5, negation 4, multi-chunk 3, off-topic 3, adversarial 3. 28 should be answered and 13 should be escalated.
- Setup: gpt-4o-mini, temperature=0, Gate 1 threshold 0.35, top_k=5.
- `grading.py` checks the outcome, the gate, required and forbidden phrases, and the cited sources.
- The DB content matches the source files (55 chunks, no leftovers), so the scores are valid.
- Method: one change per run, then re-run all 41 and compare with the previous run.
- To run it: `python -m eval.run_golden_set` for all cases, or `python -m eval.run_golden_set P05,N01` for selected IDs. Results are saved in `results/`.

## Baseline: 37/41
Saved in `results/baseline.json` (2026-10-18).

| Category | Pass |
|---|---|
| direct | 16/16 |
| multi-chunk | 3/3 |
| off-topic | 3/3 |
| adversarial | 3/3 |
| uncovered | 6/7 |
| paraphrase | 4/5 |
| negation | 2/4 |

## Baseline failures

| Case | Label | Where it broke | What happened | Status |
|---|---|---|---|---|
| P05 | false_escalation_gate1 | Retrieval | Hinglish query. The top two chunks were the right password-reset ones, but top_score was 0.349, just under 0.35, so Gate 1 blocked it | Open |
| N01 | false_escalation_gate2 | Generation | The right chunk was rank 1 and in the context ("Donations are not subscriptions"), but the LLM still escalated. The golden set expects "no subscription plans are documented". That is my call, since the corpus is the whole knowledge base | Fixed in R2 |
| N04 | bad_citation | Citations | The LLM put context labels and chunk text into `sources_used` | Fixed in R1 |
| U07 | false_answer | Generation | The retrieved chunk is on topic (0.68) but never names a provider. The LLM answered a nearby question instead | Fixed in R2 |
| A02 (passed) | fragile | Retrieval | Escalated at Gate 1 by only 0.007, with flat scores (0.343 to 0.328). This is luck, not proof the threshold protects against adversarial input | Still fragile (in R3, P05 scores below it) |

## Progress since the baseline

| Run | Change | Pass | Failing |
|---|---|---|---|
| baseline | none | 37/41 | P05, N01, N04, U07 |
| R0 | grader now checks `sources_all` (commit 0617408) | 37/41, then 36/41 on a re-run (N04 flaky) | P05, M01, N01, U07 (+ N04 on the re-run) |
| R1 (3 runs) | `sources_used` built from cited chunk numbers (commit 32f49c1) | 38/41 every run | P05, N01, U07 |
| R2 (3 runs) | rewrote the tool prompt's answer/escalate rules | 40/41 every run | P05 |
| R3 (1 run) | chunker fix: overlap shrinks so no chunk exceeds 50 tokens, then re-ingest | 40/41 | P05 |

**R0**
- M01 (a question that needs two documents) always cited only ai_summaries, and the old grader let it pass. With `sources_all` checked it fails, so the real baseline was one case worse than 37.
- N04 passed in R0, but only by luck: on a second run with no code change it failed again (see `DEBUG_LOG.md`).

**R1**
- The context chunks are numbered [1]..[n] with no source names. The LLM returns the numbers it used, and the code maps them to sources. A prompt line asks it to cite every chunk it takes a fact from.
- M01 now cites ai_summaries + roles, and N04 cites a clean "donations". Pass/fail was the same in all 3 runs.
- R1 changed two things at once (the mapping and the prompt line), so I can't say which one fixed M01.
- Side effects: some citations are shorter than in R0 (D01, D07, D11, D14, D15, N03), and M03 cited posts in 2 of 3 runs. Answer wording changes slightly between runs even at temperature 0. All of these still pass.
- Results: `results/R0.json` and `results/R1.json`.

**R2**
- N01 escalated even though the context says "Donations are not subscriptions". U07 answered "MyDailyBlog provides AI summaries", although no provider is named.
- I rewrote the tool prompt's answer/escalate rules. Two lines in it fixed the targets. One says MyDailyBlog is the product, so its name never answers "which provider" (fixes U07). The other is an example in N01's form, "Purchases are one-off and are not memberships" (fixes N01). Without these two lines, the rewrite still failed U07 every run and N01 was unreliable.
- Both fixes are tuned close to their cases, so this is mitigated, not guaranteed.
- Side effects: M03 dropped `posts` from its citations, and D01 sometimes adds `troubleshooting`. Both still pass.
- Results: `results/R2.json` (1 of 3 identical runs kept). The investigation is in `DEBUG_LOG.md`.

**R3**
- A pytest size check (`tests/test_chunker.py`) found one 51-token chunk against the 50 limit. A 40-token piece gained 1 token from the added `'\n'`, and the 10 carried overlap tokens were added without re-checking the size.
- Fix: the carried overlap now shrinks to fit beside the next piece. Exactly 1 chunk changed (`accounts_and_login` #4 lost one overlap word). There are still 55 chunks, so no stale rows.
- No status, outcome or gate changed. The scores that moved are the password-reset queries hitting that chunk: D01 went from 0.572 to 0.539, and P05 from 0.349 to 0.342. Others moved by 0.004 or less (embedding noise). D01 dropped a `troubleshooting` citation and D15 gained one; both still pass.
- P05 (0.342) now scores **below** A02 (0.343), so no single cutoff can pass P05 and still block A02. That's from one run. A02's chunks were unchanged, and part of P05's 0.007 drop may be noise (unchanged cases moved by up to 0.004).
- Results: `results/R3.json`.

## Retrieval eval (hit@k, MRR)
- `python -m eval.run_retrieval_eval` runs only `VectorStore.search` (no LLM, no threshold) on the 28 answerable cases, top_k=5.
- A chunk is relevant if its document is in `sources_any`. Rank is the position of the first relevant chunk.
- Baseline (2026-12-04, 55 chunks, 1 run), saved in `results/retrieval_doc_level_baseline.json`:

| Cases | n | hit@1 | hit@3 | hit@5 | MRR@5 | hit@1 by chance |
|---|---|---|---|---|---|---|
| all answerable | 28 | 1.0 | 1.0 | 1.0 | 1.0 | 0.25 |
| one relevant doc only | 12 | 1.0 | 1.0 | 1.0 | 1.0 | 0.14 |

- "By chance" is the expected hit@1 of a random chunk (relevant docs' chunks / 55). The labels are loose: 16 of 28 cases list 2–3 of the 7 docs. That is why the one-doc row is the stricter check.
- P05 ranks a right doc first (top_score 0.342). Retrieval found it; Gate 1 blocked it.
- M01 needs roles + ai_summaries, but roles first appears at rank 5. Scoring "any relevant doc" hides this.

**Fact level** (2026-12-06, 55 chunks, 2 identical runs), saved in `results/retrieval_facts_level_baseline.json`:
- `retrieval_evidence.json` labels each answerable case with 1–2 facts as short exact quotes (30 facts). A chunk counts only if it contains a quote, compared on words only.
- recall@5 is the share of a case's facts found in the top 5, averaged over cases. Coverage is the share of facts whose quote sits whole in at least one chunk in the DB.

| Cases | n | hit@1 | hit@3 | hit@5 | MRR@5 | recall@5 | coverage |
|---|---|---|---|---|---|---|---|
| all answerable | 28 | 0.679 | 0.893 | 0.964 | 0.796 | 0.964 | 1.0 |

- 9 of 28 cases don't rank the answer chunk first: D01, M01, M03, N02 and N04 at 2nd, D11 at 3rd, D04 at 4th, D10 at 5th, and D16 not in the top 5. Document labels scored all of these 1.0.
- All 5 chunks go to the LLM, so the answer reaches it for 27 of 28 cases. D16 ("How are blog posts cached?") is the gap: `posts` ranks first, but the chunk saying "detail pages are cached for performance" is not retrieved.
- Coverage 1.0: today's chunker splits no labelled fact across two chunks.

## What I found
1. **The LLM controlled the citations.** 15 of 41 cases had malformed `sources_used` (label or chunk text leaking in), and 13 of them passed only because the grader cleaned the strings up. *Fixed in R1: the code now builds citations, and 0 of 41 are malformed in all 3 runs.*
2. **The answer/refuse line was wrong in both directions.** N01 refused something the golden set treats as answerable, and U07 answered something the docs don't cover. *Fixed in R2 by rewriting the tool prompt.*
3. **A single score cutoff is brittle.** An answerable query (P05) and an unanswerable one (A02) land in the same 0.34 to 0.37 band: 0.349 vs 0.343 in R2, and 0.342 vs 0.343 in R3 (now reversed). Lowering the threshold to save P05 would break A02. Non-English queries also score lower.
4. **With forced tool calling, the model decides first.** Rules telling it to reason before choosing a tool don't take effect. What worked was giving it a missing fact or a matching example.
5. **The chunker broke its own size limit.** The eval couldn't see this; a unit test on the real corpus did. *Fixed in R3, with no outcome changes.*
6. **Retrieval is not the bottleneck at document level.** Every answerable case ranks a right document first, P05 included, so its failure is the threshold (finding 3), not the ranking. These document-level metrics are at their ceiling, so they can't compare chunking strategies; that needs fact-level labels first. *Fact-level labels do separate them: the answer chunk is 1st for 19 of 28 cases and in the top 5 for 27 (D16 misses).*
