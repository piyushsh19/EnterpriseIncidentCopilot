"""Measure answer quality on a labelled question set (data/eval/questions.jsonl).

Runs every question through the real Self-RAG graph (real models, Pinecone, Tavily) with an
in-memory checkpointer, so your incidents and chat history are not touched.

    python scripts/evaluate.py                 # all questions
    python scripts/evaluate.py --only rds-1 web-1
    python scripts/evaluate.py --min-hit-rate 0.9   # exit 1 if retrieval hit rate drops below

Each question has either `expect_docs` (any of these runbooks must be among the sources and
web search must not be used) or `expect_web: true` (not in the knowledge base, so the graph
should fall back to the web). Optional `history` holds earlier questions in the same incident.

A JSON report is written to data/eval/results/.
"""
import argparse
import json
import statistics
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from langchain_core.messages import HumanMessage  # noqa: E402
from langgraph.checkpoint.memory import MemorySaver  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.graph.builder import build_workflow  # noqa: E402

QUESTIONS = ROOT / "data" / "eval" / "questions.jsonl"
RESULTS = ROOT / "data" / "eval" / "results"


def ask(graph, thread: str, question: str) -> dict:
    return graph.invoke(
        {"question": question, "messages": [HumanMessage(content=question)], "route_trace": []},
        config={"configurable": {"thread_id": thread}},
    )


def score(item: dict, r: dict, seconds: float) -> dict:
    trace = r.get("route_trace", [])
    checks = r.get("grader_scores", {}).get("answer_checks", [])
    titles = sorted({d.metadata.get("title") or d.metadata.get("source") or "" for d in r.get("documents", [])})
    web = bool(r.get("web_used"))
    answered = "give_up" not in trace

    if item.get("expect_web"):
        hit = web
    else:
        hit = (not web) and any(t in titles for t in item["expect_docs"])

    return {
        "id": item["id"],
        "question": item["question"],
        "hit": hit,
        "answered": answered,
        "web_used": web,
        "first_draft_ok": bool(checks and checks[0]["grounded"] and checks[0]["useful"]),
        "drafts": trace.count("generate"),
        "rewrites": trace.count("transform_query"),
        "seconds": round(seconds, 1),
        "sources": titles,
        "route": trace,
        "standalone_question": r.get("question"),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", nargs="*", help="question ids to run")
    ap.add_argument("--min-hit-rate", type=float, default=None, help="fail if hit rate is below this (0-1)")
    args = ap.parse_args()

    items = [json.loads(line) for line in QUESTIONS.read_text().splitlines() if line.strip()]
    if args.only:
        items = [i for i in items if i["id"] in args.only]
    if not items:
        print("No questions selected.")
        return 1

    s = get_settings()
    graph = build_workflow().compile(checkpointer=MemorySaver())
    print(f"Evaluating {len(items)} questions with {s.llm_provider}:{s.llm_model} "
          f"(grader {s.grader_model}, embeddings {s.embedding_model})\n")
    print(f"{'id':<10} {'hit':<4} {'ans':<4} {'1st':<4} {'drafts':>6} {'rw':>3} {'web':<4} {'sec':>5}  sources")

    rows = []
    for item in items:
        thread = f"eval-{item['id']}-{uuid.uuid4().hex[:6]}"
        for earlier in item.get("history", []):
            ask(graph, thread, earlier)
        start = time.perf_counter()
        try:
            row = score(item, ask(graph, thread, item["question"]), time.perf_counter() - start)
        except Exception as exc:  # keep going; count as a miss
            row = {"id": item["id"], "question": item["question"], "hit": False, "answered": False,
                   "web_used": False, "first_draft_ok": False, "drafts": 0, "rewrites": 0,
                   "seconds": round(time.perf_counter() - start, 1), "sources": [], "route": [],
                   "error": f"{type(exc).__name__}: {exc}"}
        rows.append(row)
        mark = lambda b: "✓" if b else "✗"  # noqa: E731
        print(f"{row['id']:<10} {mark(row['hit']):<4} {mark(row['answered']):<4} {mark(row['first_draft_ok']):<4} "
              f"{row['drafts']:>6} {row['rewrites']:>3} {'yes' if row['web_used'] else 'no':<4} {row['seconds']:>5}  "
              f"{', '.join(row['sources'])[:70] or row.get('error', '')[:70]}")

    n = len(rows)
    summary = {
        "questions": n,
        "hit_rate": round(sum(r["hit"] for r in rows) / n, 3),
        "answered_rate": round(sum(r["answered"] for r in rows) / n, 3),
        "first_draft_ok_rate": round(sum(r["first_draft_ok"] for r in rows) / n, 3),
        "avg_drafts": round(statistics.mean(r["drafts"] for r in rows), 2),
        "median_seconds": statistics.median(r["seconds"] for r in rows),
        "max_seconds": max(r["seconds"] for r in rows),
    }
    print(f"\nRetrieval hit rate   {summary['hit_rate']:.0%}  (right runbook cited, or web used when expected)")
    print(f"Answered             {summary['answered_rate']:.0%}  (not the safe fallback)")
    print(f"First draft accepted {summary['first_draft_ok_rate']:.0%}  (grounded and useful on try 1)")
    print(f"Latency              median {summary['median_seconds']}s, max {summary['max_seconds']}s")

    RESULTS.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = RESULTS / f"eval-{stamp}.json"
    out.write_text(json.dumps({
        "run_at": stamp,
        "config": {"provider": s.llm_provider, "llm": s.llm_model, "grader": s.grader_model,
                   "embeddings": s.embedding_model, "k": s.retrieval_k,
                   "max_rewrites": s.max_rewrites, "max_generations": s.max_generations},
        "summary": summary,
        "results": rows,
    }, indent=2))
    print(f"\nReport: {out.relative_to(ROOT)}")

    if args.min_hit_rate is not None and summary["hit_rate"] < args.min_hit_rate:
        print(f"FAIL: hit rate {summary['hit_rate']:.0%} is below {args.min_hit_rate:.0%}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
