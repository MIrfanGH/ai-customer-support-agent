"""
Retrieval metrics for the golden set: pure logic, no app imports.

Relevance is document-level: a retrieved chunk is relevant if its document is in the
case's sources_any. Rank is the 1-based position of the first relevant CHUNK, so repeated
chunks from the same document each take a position.

Fact-level relevance: a chunk is relevant if it contains a labelled quote (eval/retrieval_evidence.json).
Each case has a list of facts; each fact is a list of alternative {doc, quote}, and any one is enough.
"""
import re

from eval.grading import norm_source  # "data/documents/roles.md" -> "roles"


def normalize_text(text: str) -> str:
    """Words only: lowercase, punctuation and markdown become spaces, so 'page. Card' == 'page\\nCard'."""
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text.lower()).split())


def contains_quote(text: str, quote: str) -> bool:
    """True if quote appears in text as whole words, after normalising both."""
    return f" {normalize_text(quote)} " in f" {normalize_text(text)} "  # padding stops 'role' matching 'roles'


def fact_found(text: str, fact: list[dict]) -> bool:
    """True if text contains any alternative quote of this fact."""
    return any(contains_quote(text, alt["quote"]) for alt in fact)


def first_evidence_rank(chunk_texts: list[str], facts: list[list[dict]]) -> int | None:
    """1-based rank of the first chunk holding any of the case's facts; None if none does."""
    for rank, text in enumerate(chunk_texts, start=1):  # same chunk-position rule as first_relevant_rank
        if any(fact_found(text, fact) for fact in facts):
            return rank
    return None


def facts_found(chunk_texts: list[str], facts: list[list[dict]]) -> int:
    """How many of the case's facts appear in at least one of the given chunks."""
    return sum(any(fact_found(text, fact) for text in chunk_texts) for fact in facts)  # each True counts as 1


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
