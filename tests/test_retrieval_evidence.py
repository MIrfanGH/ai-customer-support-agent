"""Offline data checks on eval/retrieval_evidence.json (fact-level quote labels): no DB, no API."""
import json
import re
from pathlib import Path

import pytest

from eval.retrieval_metrics import contains_quote, normalize_text

ROOT = Path(__file__).resolve().parent.parent
DOCS = {p.stem: p.read_text(encoding="utf-8") for p in (ROOT / "data/documents").glob("*.md")}
CASES = {c["id"]: c for c in json.loads((ROOT / "eval/golden_set.json").read_text(encoding="utf-8"))}
LABELS = json.loads((ROOT / "eval/retrieval_evidence.json").read_text(encoding="utf-8"))

# One test per fact: (case id, fact = list of alternative {doc, quote}).
FACTS = [(cid, fact) for cid, facts in LABELS.items() for fact in facts]
FACT_IDS = [f"{cid}-F{n}" for cid, facts in LABELS.items() for n in range(1, len(facts) + 1)]


def test_every_answerable_case_is_labelled_and_no_unknown_ids():
    answerable = {cid for cid, case in CASES.items() if case["sources_any"]}
    assert LABELS.keys() == answerable


@pytest.mark.parametrize("cid, fact", FACTS, ids=FACT_IDS)
def test_each_quote_is_3_to_8_words_inside_one_sentence_of_a_relevant_doc(cid, fact):
    for alt in fact:
        quote, doc = alt["quote"], alt["doc"]
        assert doc in CASES[cid]["sources_any"], quote
        assert 3 <= len(normalize_text(quote).split()) <= 8, quote
        assert quote.lower() in DOCS[doc].lower(), quote  # copied verbatim, so it sits inside one line
        assert not re.search(r"[.!?]\s", quote), quote  # no sentence break inside the quote


@pytest.mark.parametrize("cid, fact", FACTS, ids=FACT_IDS)
def test_each_quote_appears_only_in_docs_listed_for_its_fact(cid, fact):
    # A quote may repeat across docs only if every doc holding it is an alternative for this fact;
    # otherwise a chunk without the fact could count as a hit.
    listed = {alt["doc"] for alt in fact}
    for alt in fact:
        found_in = {doc for doc, text in DOCS.items() if contains_quote(text, alt["quote"])}
        assert found_in and found_in <= listed, (alt["quote"], found_in)
