# Debug Log

## Bug: the grader let multi-source answers pass with only one source (2026-11-20)
Symptom: M01 asks two things: can a Reader request AI summaries, and is there a limit?
  The answer needs two documents (roles and ai_summaries), but it only cited ai_summaries,
  and still passed.
Hypothesis: the grader only checked that at least one expected source was cited. It never read
  the `sources_all` list, so a half-cited answer looked fine.
Evidence: grading.py had no code for `sources_all`, and the baseline shows M01 citing only ai_summaries.
Fix: Done, if a case lists `sources_all`, every one of those documents must now be cited,
  or the case fails as bad_citation (commit 0617408).
Result: M01 now correctly fails (fixed in R1, see below). The real baseline was one case worse than it looked.


## Finding: the LLM's citations change between runs, even with no code change (2026-11-20)
Symptom: N04 ("Does the app store my card details?") failed in the baseline because the LLM
  put raw chunk text into its citations. In R0 it passed with a clean "donations" citation.
Hypothesis: the LLM writes the citations itself, so the format can change from run to run,
  even at temperature 0.
Evidence: I re-ran the same code with no changes. N04 passed in the first R0 run and failed
  again in the second (37/41, then 36/41). M01 failed the same way both times.
Fix: Done (R1), the chunks in the context are now numbered [1], [2]... with no source names,
  and the LLM returns the numbers of the chunks it used (used_chunks) instead of source names.
  The code turns each number into that chunk's source from metadata (no duplicates, keeps order,
  drops numbers that don't exist).
Result: Before R1: N04 was flaky because the LLM formats citations differently each run; M01 was a real,
  consistent failure. After R1, N04 passed in all 3 runs (38/41 every time) and now cites a clean
  "donations". It can't break this way anymore: the LLM no longer writes citation text, so chunk
  text can't end up in the citations.
  Lesson: run important comparisons more than once, and compare case by case.

## Finding: M01 fails because the LLM leaves out a source it used (2026-11-21)
Symptom: with the fixed grader, M01 fails as bad_citation: it cites ai_summaries but not roles.
Hypothesis: either the 1000-token context limit cuts off the roles chunk, or the chunk reaches
  the LLM and the LLM doesn't cite it.

Evidence: debug_pipeline shows roles retrieved at rank 5 (0.482) and present in the context.
  The context is 252 tokens, so the 1000-token context limit never applies at top_k=5 (re-measured
  2026-12-12 with tiktoken cl100k_base; the whole prompt, system 516 + user message 269, is 785 tokens).
  The answer says "a Reader can request AI summaries", a fact found only in the roles chunk.
Fix: Done (R1), same chunk-number citations as above, plus one prompt line: "When calling
  answer_query, set used_chunks to the [n] of every chunk your answer takes a fact from, even a
  single fact."

Result: R1 fixed citations in both directions. Missing sources are now cited (M01 cites roles),
  bad citation text can't happen (N04), and extra sources are gone (D01, D07, D15). No case
  lost a source its answer still uses. Citations now follow what the answer says.
  The cost: an answer that drops a fact also drops its source (D11), so some useful advice can go.
  Caveat: R1 shipped the number mapping and the prompt line together, so I can't say which
  one did this. N04 is the exception, since only the mapping can fix that one.

Note (R1 run-to-run): pass/fail stayed the same across 4 runs (38/41). Citations still vary
  slightly, because the answer's content varies. Answer wording also changes a little between runs.

## Finding: prompt rules don't change the LLM's answer/escalate choice (2026-11-22)
Symptom: N01 escalates despite "Donations are not subscriptions". U07 answers "MyDailyBlog provides
  AI summaries" when no provider is named. Several rewrites of the rules didn't fix them: U07 never passed,
  and N01 passed at most 4 of 7 runs.
Hypothesis: with forced tool calling the model writes the tool name first, so it decides before it
  can apply the rules.
Evidence: a test version made the model write its evidence before deciding, and N01 passed 6/6. Its
  trace showed U07's cause: it quoted the MyDailyBlog sentence as the provider, because the prompt
  never says MyDailyBlog is the product.
Fix: Done (R2), prompt only. Added a line saying MyDailyBlog is the product (U07), and rewrote the
  assumption example in N01's form, "Purchases are one-off and are not memberships" (N01).
  The evidence-first version was reverted, because it broke D12 by dropping a required field.
Result: 40/41 in 3 full runs, and only N01 and U07 changed. Tested separately: U07 passed in every run
  with the product line and never without it, and N01 went from 0/3 to 7/7 with the new example.
