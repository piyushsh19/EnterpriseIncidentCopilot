"""Answer feedback: responders rate answers so bad ones can be reviewed and turned into
evaluation questions (scripts/feedback_to_eval.py)."""
import json
from datetime import datetime, timezone
from typing import Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.auth import current_user
from app.db.session import get_conn
from app.services.audit import write_audit

router = APIRouter(tags=["feedback"])


class FeedbackIn(BaseModel):
    audit_id: int
    rating: Literal["up", "down"]
    comment: Optional[str] = Field(default=None, max_length=1000)


@router.post("/feedback")
def give_feedback(body: FeedbackIn, user: dict = Depends(current_user)) -> dict:
    comment = (body.comment or "").strip() or None
    with get_conn() as conn:
        row = conn.execute("SELECT incident_id FROM audit_log a JOIN answers ans ON ans.audit_id = a.id "
                           "WHERE a.id = ? AND a.action = 'chat'", (body.audit_id,)).fetchone()
        if not row:
            raise HTTPException(404, f"No answer with audit_id {body.audit_id}")
        conn.execute(
            "INSERT INTO feedback (audit_id, user, rating, comment, ts) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(audit_id, user) DO UPDATE SET rating=excluded.rating, "
            "comment=excluded.comment, ts=excluded.ts",
            (body.audit_id, user["username"], body.rating, comment,
             datetime.now(timezone.utc).isoformat()))
    write_audit(user=user["username"], incident_id=row["incident_id"], action="feedback",
                question=comment, status=body.rating, doc_ids=[body.audit_id])
    return {"audit_id": body.audit_id, "rating": body.rating, "comment": comment}


@router.get("/feedback")
def list_feedback(rating: Optional[Literal["up", "down"]] = None,
                  limit: int = Query(100, ge=1, le=1000)) -> dict:
    """Rated answers, newest first, with the question, answer, sources and route,
    plus overall counts."""
    where, args = ("WHERE f.rating = ?", [rating]) if rating else ("", [])
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT f.audit_id, f.user, f.rating, f.comment, f.ts, a.incident_id, a.question, "
            "a.route_trace, a.web_used, a.status, ans.answer, ans.sources "
            "FROM feedback f JOIN audit_log a ON a.id = f.audit_id "
            f"JOIN answers ans ON ans.audit_id = f.audit_id {where} ORDER BY f.ts DESC LIMIT ?",
            [*args, limit]).fetchall()
        counts = dict(conn.execute("SELECT rating, COUNT(*) FROM feedback GROUP BY rating").fetchall())
    items = []
    for r in rows:
        item = dict(r)
        item["route_trace"] = json.loads(item["route_trace"] or "[]")
        item["sources"] = json.loads(item["sources"] or "[]")
        item["web_used"] = bool(item["web_used"])
        items.append(item)
    up, down = counts.get("up", 0), counts.get("down", 0)
    return {"up": up, "down": down,
            "helpful_rate": round(up / (up + down), 3) if up + down else None,
            "items": items}
