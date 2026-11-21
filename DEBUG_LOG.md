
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
Result: M01 now correctly fails. The real baseline was one case worse than it looked.


## Finding: the LLM's citations change between runs, even with no code change (2026-11-20)
Symptom: N04 ("Does the app store my card details?") failed in the baseline because the LLM
  put raw chunk text into its citations. In R0 it passed with a clean "donations" citation.
Hypothesis: the LLM writes the citations itself, so the format can change from run to run,
  even at temperature 0.
Fix: Not yet,  R1 will build citations from the retrieved chunks' metadata,
  so the LLM no longer writes source names.
Evidence: I re-ran the same code with no changes. N04 passed in the first R0 run and failed
  again in the second (37/41, then 36/41). M01 failed the same way both times.
Result: N04 is flaky because the LLM formats citations differently each run; M01 is a real,
  consistent failure. Lesson: run important comparisons more than once, and compare case by case.

## Finding: M01 fails because the LLM leaves out a source it used (2026-11-21)
Symptom: with the fixed grader, M01 fails as bad_citation: it cites ai_summaries but not roles.
Hypothesis: either the 1000-token context limit cuts off the roles chunk, or the chunk reaches
  the LLM and the LLM doesn't cite it.
Evidence: debug_pipeline shows roles retrieved at rank 5 (0.482) and present in the context.
  The whole prompt is 550 tokens, so the 1000-token limit never applies at top_k=5.
  The answer says "a Reader can request AI summaries", a fact found only in the roles chunk.
Fix: not yet, R1 will take source citations from the chunks' metadata instead of the LLM's
  generated sources_used.
Result: not retrieval or context. The LLM used the roles chunk and didn't cite it.
