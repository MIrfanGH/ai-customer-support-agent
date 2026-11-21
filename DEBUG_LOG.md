
*This becomes my Interview Prep single most imprt to answer "One debug i did OR what broke and how i fixed it"*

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
  The whole prompt is 550 tokens, so the 1000-token limit never applies at top_k=5.
  The answer says "a Reader can request AI summaries", a fact found only in the roles chunk.
Fix: Done (R1), same chunk-number citations as above, plus one prompt line: "When calling
  answer_query, set used_chunks to the [n] of every chunk your answer takes a fact from, even a
  single fact."
Result: not retrieval or context. The LLM used the roles chunk and didn't cite it.
  After R1, M01 cites ai_summaries + roles and passes in all 3 runs.
  Caveat: R1 changed two things at once (the number mapping and the prompt line), so I can't say
  which one fixed M01. They shipped together.

Note (R1 side effects): every pass/fail stayed the same across the 3 R1 runs, but a few things
  still move. Some citations got shorter than in R0 (D01, D07, D11, D14, D15, N03 dropped a
  source: troubleshooting, roles or accounts_and_login), and M03 cited posts in 2 runs but not the third. Answer wording also
  changes a little between runs on about 11 cases. All still pass, so I left them alone.
