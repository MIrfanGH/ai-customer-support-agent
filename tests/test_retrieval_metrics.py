"""Unit tests for eval/retrieval_metrics.py: pure functions, so no fakes are needed."""
from eval.retrieval_metrics import first_relevant_rank, summarize


def test_rank_is_position_of_first_relevant_chunk_with_paths_normalised():
    # Search returns full paths; labels are file stems. Both must match after normalising.
    retrieved = ["data/documents/roles.md", "data/documents/posts.md", "data/documents/donations.md"]
    assert first_relevant_rank(retrieved, ["donations"]) == 3


def test_rank_counts_chunk_positions_not_unique_documents():
    # Two roles chunks take positions 1 and 2, so posts is at position 3.
    assert first_relevant_rank(["roles", "roles", "posts"], ["posts"]) == 3  # not 2


def test_rank_is_none_when_no_relevant_chunk():
    assert first_relevant_rank(["roles", "posts"], ["donations"]) is None  # None = miss


def test_summarize_hand_checked():
    # hit@1 = 1/3, hit@3 = hit@5 = 2/3, MRR = (1 + 1/2 + 0) / 3
    assert summarize([1, 2, None]) == {"n": 3, "hit@1": 0.333, "hit@3": 0.667, "hit@5": 0.667, "mrr@5": 0.5}


def test_summarize_empty_has_no_division_by_zero():
    # No cases selected: report None, not a misleading 0.
    assert summarize([]) == {"n": 0, "hit@1": None, "hit@3": None, "hit@5": None, "mrr@5": None}
