"""Retrieval-only eval: how well does search alone find the answer for the 28 answerable golden cases?

For each question it takes the top 5 chunks (no LLM, no threshold) and grades them three ways:
    all         a chunk from a correct document is in the results (all 28 cases)
    single_doc  the same, but only the 12 cases with exactly one correct document (harder to hit by luck)
    fact        the chunk holding the answer, i.e. a labelled quote from eval/retrieval_evidence.json

Columns: n = cases graded; hit@k = share of cases with a match in the first k results;
mrr@5 = average of 1/rank (1st = 1, 2nd = 0.5, not found = 0); recall@5 = share of a case's facts
in the top 5; coverage = share of facts whose quote sits whole in some chunk (1.0 = chunking splits none).
Each printed row is a case not ranked 1st at doc or fact level: doc_rank, fact_rank, facts found, top score.

Usage:
    python -m eval.run_retrieval_eval            # all answerable cases
    python -m eval.run_retrieval_eval D01,P05    # selected case IDs

Calls only VectorStore.search (one embedding call per case): no LLM calls, no tickets,
no threshold. Needs the DB running and OPENAI_API_KEY set.
Results go to eval/results/run_retrieval_<timestamp>.json.
"""
import json
import sys
from datetime import datetime
from pathlib import Path

from app.config import settings
from app.db.models import Chunk
from app.db.session import SessionLocal
from app.retrieval.vector_store import VectorStore
from eval.grading import norm_source
from eval.retrieval_metrics import facts_found, first_evidence_rank, first_relevant_rank, summarize
from eval.run_golden_set import RESULTS_DIR, TOP_K, load_cases  # same cases, folder and top_k as the golden eval

EVIDENCE = Path("eval/retrieval_evidence.json")  # case id -> facts -> alternative {doc, quote}


def run_case(vs: VectorStore, case: dict, facts: list[list[dict]]) -> dict:
    """Retrieve top_k chunks for one case and record where the first relevant one ranks, by doc and by fact."""
    chunks = vs.search(case["query"], top_k=TOP_K)  # sorted by similarity, no threshold applied
    retrieved = [norm_source(c["source"]) for c in chunks]  # full paths -> doc names, in rank order
    texts = [c["content"] for c in chunks]  # chunk text, for quote matching
    return {
        "id": case["id"], "cat": case["cat"], "query": case["query"],
        "relevant": case["sources_any"], "retrieved": retrieved,
        "rank": first_relevant_rank(retrieved, case["sources_any"]),  # None = no relevant doc in top_k
        "evidence_rank": first_evidence_rank(texts, facts),  # None = no top_k chunk holds a fact
        "facts_found": facts_found(texts, facts), "n_facts": len(facts),
        "top_score": round(chunks[0]["score"], 3) if chunks else None,  # shows Gate 1 blocks next to retrieval hits
    }


def save_results(rows: list[dict], metrics: dict, chunks_in_db: int) -> Path:
    """Save a timestamped JSON report for comparing retrieval runs."""
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    out = RESULTS_DIR / f"run_retrieval_{datetime.now():%Y%m%d_%H%M%S}.json"  # run_*.json is gitignored
    out.write_text(json.dumps({
        "timestamp": datetime.now().isoformat(timespec="seconds"),
        "embedding_model": settings.embedding_model,  # a different model makes runs incomparable
        "top_k": TOP_K,
        # Re-ingesting never deletes old high-index rows; a changed count flags leftovers.
        "chunks_in_db": chunks_in_db,
        "metrics": metrics, "rows": rows,
    }, indent=2, ensure_ascii=False), encoding="utf-8")  # ensure_ascii=False keeps Hinglish readable
    return out


def main() -> None:
    # Only cases with relevant docs can be scored; escalate cases have none.
    cases = [c for c in load_cases(sys.argv) if c["sources_any"]]
    if not cases:
        sys.exit("No answerable cases selected")  # e.g. only escalate IDs were given

    labels = json.loads(EVIDENCE.read_text(encoding="utf-8"))  # every answerable case is labelled (tested)

    db = SessionLocal()
    try:
        all_texts = [text for (text,) in db.query(Chunk.content).all()]  # every chunk in the DB, for coverage
        vs = VectorStore(db)
        rows = [run_case(vs, case, labels[case["id"]]) for case in cases]
    finally:
        db.close()  # release the connection even if a search fails

    covered = sum(facts_found(all_texts, labels[r["id"]]) for r in rows)  # facts whole in at least one chunk
    metrics = {
        "all": summarize([r["rank"] for r in rows]),
        # Strict subset: cases with exactly one relevant doc, where a chance hit is least likely.
        "single_doc": summarize([r["rank"] for r in rows if len(r["relevant"]) == 1]),
        # Fact level: rank of the chunk that holds the answer, not just a chunk from the right doc.
        "fact": {
            **summarize([r["evidence_rank"] for r in rows]),
            f"recall@{TOP_K}": round(sum(r["facts_found"] / r["n_facts"] for r in rows) / len(rows), 3),  # per case, then averaged
            "coverage": round(covered / sum(r["n_facts"] for r in rows), 3),  # chunker's ceiling, independent of search
        },
    }

    # Show every case not ranked first at either level, so misses can be inspected without opening the file.
    for r in rows:
        if r["rank"] != 1 or r["evidence_rank"] != 1:  # includes misses (rank None)
            print(r["id"], f"doc_rank={r['rank']}", f"fact_rank={r['evidence_rank']}",
                  f"facts={r['facts_found']}/{r['n_facts']}", f"top={r['top_score']}", r["retrieved"])
    for name, m in metrics.items():
        print(f"{name:<10}", "  ".join(f"{k} {v}" for k, v in m.items()))  # one summary line per case set

    out = save_results(rows, metrics, len(all_texts))
    print(f"top_k={TOP_K}, chunks_in_db={len(all_texts)} -> {out}")


if __name__ == "__main__":
    main()
