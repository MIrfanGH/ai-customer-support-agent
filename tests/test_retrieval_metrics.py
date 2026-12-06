"""Unit tests for eval/retrieval_metrics.py: pure functions, so no fakes are needed."""
from eval.retrieval_metrics import (
    contains_quote, facts_found, first_evidence_rank, first_relevant_rank, normalize_text, summarize,
)

# Two facts in the labels' shape: each fact is a list of alternative quotes, and any one is enough.
RESET = [{"doc": "accounts_and_login", "quote": "Forgot password on the login page"},
         {"doc": "troubleshooting", "quote": "use the password reset flow"}]
SPAM = [{"doc": "troubleshooting", "quote": "check spam or junk folders"}]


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


# ---------- fact level: quote matching on words only ----------

def test_normalize_text_ignores_punctuation_case_and_markdown():
    # The chunker turns "page. Card" into "page\nCard"; both must normalise the same way.
    assert normalize_text("payment page. Card") == normalize_text("payment page\nCard") == "payment page card"
    assert normalize_text("## Making a **Donation**") == "making a donation"


def test_contains_quote_matches_whole_words_only():
    assert contains_quote("Users with the Author role can create posts.", "author role can create")
    assert not contains_quote("Change user roles here", "change user role")  # 'role' is not 'roles'


def test_evidence_rank_is_first_chunk_holding_any_fact():
    chunks = ["Welcome to the blog.", "Check spam or junk folders.", "Click Forgot password on the login page."]
    assert first_evidence_rank(chunks, [RESET, SPAM]) == 2  # SPAM comes first, at chunk 2
    assert first_evidence_rank(chunks[:1], [RESET, SPAM]) is None  # no chunk holds a fact = miss


def test_any_alternative_quote_counts_as_the_fact():
    assert first_evidence_rank(["If locked out, use the password reset flow."], [RESET]) == 1  # 2nd alternative


def test_facts_found_counts_each_fact_once():
    chunks = ["Check spam or junk folders.", "Again: check spam or junk folders."]
    assert facts_found(chunks, [RESET, SPAM]) == 1  # SPAM twice is still one fact; RESET missing
