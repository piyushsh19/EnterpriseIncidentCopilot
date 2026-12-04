"""Turn answers rated 👎 into draft evaluation questions.

    python scripts/feedback_to_eval.py            # writes data/eval/candidates.jsonl
    python scripts/feedback_to_eval.py --all      # include 👍 answers too

Each line has the question, the earlier questions in the same incident (`history`, so
follow-ups make sense), the responder's comment and the sources the answer used. Fill in
`expect_docs` (the runbook that should have been cited) or set `expect_web: true`, drop the
`_review` field, and move the line into data/eval/questions.jsonl. Then `make eval` keeps
checking that the problem stays fixed.
"""
import argparse
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import get_settings  # noqa: E402

OUT = ROOT / "data" / "eval" / "candidates.jsonl"
QUESTIONS = ROOT / "data" / "eval" / "questions.jsonl"


def candidates(conn: sqlite3.Connection, include_up: bool) -> list[dict]:
    where = "" if include_up else "WHERE f.rating = 'down'"
    rows = conn.execute(
        "SELECT f.audit_id, f.rating, f.comment, f.user, a.incident_id, a.question, ans.sources "
        "FROM feedback f JOIN audit_log a ON a.id = f.audit_id "
        f"JOIN answers ans ON ans.audit_id = f.audit_id {where} ORDER BY f.audit_id").fetchall()
    out, seen = [], set()
    for r in rows:
        if r["audit_id"] in seen:          # several people rated the same answer
            continue
        seen.add(r["audit_id"])
        history = [h[0] for h in conn.execute(
            "SELECT question FROM audit_log WHERE incident_id = ? AND action = 'chat' "
            "AND id < ? AND status != 'error' ORDER BY id", (r["incident_id"], r["audit_id"]))]
        sources = sorted({s.get("title") or s.get("source") for s in json.loads(r["sources"] or "[]")})
        item = {"id": f"fb-{r['audit_id']}", "question": r["question"]}
        if history:
            item["history"] = history
        item["expect_docs"] = []
        item["_review"] = {"rating": r["rating"], "comment": r["comment"], "rated_by": r["user"],
                           "incident": r["incident_id"], "answer_sources": sources}
        out.append(item)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--all", action="store_true", help="include answers rated helpful")
    ap.add_argument("--out", type=Path, default=OUT)
    args = ap.parse_args()

    conn = sqlite3.connect(get_settings().app_db)
    conn.row_factory = sqlite3.Row
    items = candidates(conn, args.all)
    existing = {json.loads(line)["id"] for line in QUESTIONS.read_text().splitlines() if line.strip()} \
        if QUESTIONS.exists() else set()
    items = [i for i in items if i["id"] not in existing]
    if not items:
        print("No new rated answers to turn into questions.")
        return 0
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("".join(json.dumps(i, ensure_ascii=False) + "\n" for i in items))
    print(f"Wrote {len(items)} draft questions to {args.out}")
    for i in items:
        print(f"  {i['id']}: {i['question'][:70]}  ({i['_review']['comment'] or 'no comment'})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
