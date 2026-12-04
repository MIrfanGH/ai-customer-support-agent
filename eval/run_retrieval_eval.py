"""Retrieval-only eval: hit@k and MRR for the golden set's answerable cases.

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

from sqlalchemy import func

from app.config import settings
from app.db.models import Chunk
from app.db.session import SessionLocal
from app.retrieval.vector_store import VectorStore
from eval.grading import norm_source
from eval.retrieval_metrics import first_relevant_rank, summarize
from eval.run_golden_set import RESULTS_DIR, TOP_K, load_cases  # same cases, folder and top_k as the golden eval


def run_case(vs: VectorStore, case: dict) -> dict:
    """Retrieve top_k chunks for one case and record where the first relevant one ranks."""
    chunks = vs.search(case["query"], top_k=TOP_K)  # sorted by similarity, no threshold applied
    retrieved = [norm_source(c["source"]) for c in chunks]  # full paths -> doc names, in rank order
    return {
        "id": case["id"], "cat": case["cat"], "query": case["query"],
        "relevant": case["sources_any"], "retrieved": retrieved,
        "rank": first_relevant_rank(retrieved, case["sources_any"]),  # None = no relevant doc in top_k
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

    db = SessionLocal()
    try:
        chunks_in_db = db.query(func.count(Chunk.id)).scalar()  # SELECT count(id) FROM doc_chunks
        vs = VectorStore(db)
        rows = [run_case(vs, case) for case in cases]
    finally:
        db.close()  # release the connection even if a search fails

    # Strict subset: cases with exactly one relevant doc, where a chance hit is least likely.
    metrics = {
        "all": summarize([r["rank"] for r in rows]),
        "single_doc": summarize([r["rank"] for r in rows if len(r["relevant"]) == 1]),
    }

    # Show every case not ranked first, so misses can be inspected without opening the file.
    for r in rows:
        if r["rank"] != 1:  # includes misses (rank None)
            print(r["id"], f"rank={r['rank']}", f"top={r['top_score']}", r["retrieved"])
    for name, m in metrics.items():
        print(f"{name:<10}", "  ".join(f"{k} {v}" for k, v in m.items()))  # one summary line per case set

    out = save_results(rows, metrics, chunks_in_db)
    print(f"top_k={TOP_K}, chunks_in_db={chunks_in_db} -> {out}")


if __name__ == "__main__":
    main()
