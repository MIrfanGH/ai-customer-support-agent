"""
Retrieval metrics for the golden set: pure logic, no app imports.

Relevance is document-level: a retrieved chunk is relevant if its document is in the
case's sources_any. Rank is the 1-based position of the first relevant CHUNK, so repeated
chunks from the same document each take a position.
"""
from eval.grading import norm_source  # "data/documents/roles.md" -> "roles"


def first_relevant_rank(retrieved: list[str], relevant: list[str]) -> int | None:
    """1-based rank of the first retrieved source whose document is in relevant; None if none is."""
    wanted = {norm_source(s) for s in relevant}  # set for fast lookups
    for rank, source in enumerate(retrieved, start=1):  # rank counts chunks, not unique documents
        if norm_source(source) in wanted:
            return rank  # only the first relevant chunk matters
    return None  # no relevant chunk retrieved = a miss


def summarize(ranks: list[int | None], ks: tuple[int, ...] = (1, 3, 5)) -> dict:
    """hit@k for each k and MRR@max(ks) over per-case ranks (None = miss), rounded to 3 decimals."""
    n, cutoff = len(ranks), max(ks)  # MRR counts ranks up to the largest k only
    found = [r for r in ranks if r is not None]  # misses add 0 to every total
    totals = {f"hit@{k}": sum(r <= k for r in found) for k in ks}  # each True counts as 1
    totals[f"mrr@{cutoff}"] = sum(1 / r for r in found if r <= cutoff)  # rank 1 -> 1.0, rank 2 -> 0.5
    # Average over ALL cases (misses included); None rather than 0 when there are no cases.
    return {"n": n, **{name: round(total / n, 3) if n else None for name, total in totals.items()}}
