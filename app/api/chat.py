"""Phase 5: POST /api/chat runs the Self-RAG graph; history comes from the checkpointer.

Every chat call writes exactly one audit row, whether it succeeds, degrades or fails.
"""
import json
import logging
import time

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator

from app.auth import current_user
from app.db.session import get_conn
from app.graph.builder import get_graph, run_incident_query, stream_incident_query
from app.services.audit import write_audit
from app.services.retry import UpstreamError

router = APIRouter(tags=["chat"])
log = logging.getLogger("chat")


class ChatIn(BaseModel):
    incident_id: str = Field(min_length=1)
    message: str = Field(min_length=1, max_length=4000)

    @field_validator("message")
    @classmethod
    def not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("message must not be blank")
        return v.strip()


def _status(result: dict) -> str:
    """ok = grounded answer; degraded = safe fallback answer or web search failed."""
    if result.get("web_error") or "give_up" in result.get("route_trace", []):
        return "degraded"
    return "ok"


def _source(doc) -> dict:
    m = doc.metadata
    return {"title": m.get("title"), "source": m.get("source"),
            "doc_type": m.get("doc_type"), "service": m.get("service")}


def _check_incident(incident_id: str) -> None:
    with get_conn() as conn:
        if not conn.execute("SELECT 1 FROM incidents WHERE id=?", (incident_id,)).fetchone():
            raise HTTPException(404, f"Unknown incident_id '{incident_id}'")


def _audit(body: ChatIn, user: str, result: dict, status: str, error, start: float) -> None:
    docs = result.get("documents", [])
    write_audit(
        user=user, incident_id=body.incident_id, action="chat", question=body.message,
        rewritten_queries=result.get("rewritten_queries", []),
        doc_ids=[d.metadata.get("doc_id") or d.metadata.get("source") for d in docs],
        web_used=int(bool(result.get("web_used"))),
        route_trace=result.get("route_trace", []),
        grader_scores=result.get("grader_scores", {}),
        latency_ms=int((time.perf_counter() - start) * 1000),
        status=status, error=error or result.get("web_error"),
    )


def _response(result: dict, status: str) -> dict:
    return {
        "answer": result.get("generation"),
        "status": status,
        "sources": [_source(d) for d in result.get("documents", [])],
        "web_used": bool(result.get("web_used")),
        "route_trace": result.get("route_trace", []),
        "grader_scores": result.get("grader_scores", {}),
    }


@router.post("/chat")
def chat(body: ChatIn, user: dict = Depends(current_user)) -> dict:
    _check_incident(body.incident_id)
    start = time.perf_counter()
    result, status, error = {}, "error", None
    try:
        result = run_incident_query(body.incident_id, body.message)
        status = _status(result)
    except UpstreamError as exc:
        error = str(exc)
        raise HTTPException(502, f"{exc.service} is unavailable, please retry. ({exc})")
    except Exception as exc:  # unexpected bug: still audited, returned as 500
        error = f"{type(exc).__name__}: {exc}"
        log.exception("chat failed")
        raise HTTPException(500, "Internal error while answering; see audit log")
    finally:
        _audit(body, user["username"], result, status, error, start)
    return _response(result, status)


# Human-readable progress for each node, shown in the UI while the graph works.
STEP_LABELS = {
    "contextualize": "Understood the question",
    "retrieve": "Searched the runbooks",
    "grade_documents": "Checked which documents are relevant",
    "transform_query": "Rewrote the question to search again",
    "web_search": "Searched the web",
    "generate": "Wrote a draft answer",
    "check_answer": "Checked the draft against the sources",
    "give_up": "Could not verify an answer, using the safe fallback",
    "finalize": "Done",
}


def _sse(event: str, data) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


@router.post("/chat/stream")
def chat_stream(body: ChatIn, user: dict = Depends(current_user)) -> StreamingResponse:
    """Same as POST /chat, but streams server-sent events while the graph works:

    step   {"node", "label"}   a graph step finished
    token  {"text"}            a piece of the draft answer being written
    done   {...}               the final answer, same shape as POST /chat
    error  {"status", "detail"}

    A draft can be rejected by the answer checks and rewritten, so the client should treat
    tokens as a live preview and show the `done` answer as the final one.
    """
    _check_incident(body.incident_id)  # 404 before the stream starts

    def events():
        start = time.perf_counter()
        result, status, error = {}, "error", None
        try:
            for kind, value in stream_incident_query(body.incident_id, body.message):
                if kind == "token":
                    yield _sse("token", {"text": value})
                elif kind == "node":
                    yield _sse("step", {"node": value, "label": STEP_LABELS.get(value, value)})
                else:
                    result = value
            status = _status(result)
            yield _sse("done", _response(result, status))
        except UpstreamError as exc:
            error = str(exc)
            yield _sse("error", {"status": 502, "detail": f"{exc.service} is unavailable, please retry. ({exc})"})
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"
            log.exception("chat stream failed")
            yield _sse("error", {"status": 500, "detail": "Internal error while answering; see audit log"})
        finally:
            _audit(body, user["username"], result, status, error, start)

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


@router.get("/chat/{incident_id}/history")
def history(incident_id: str) -> list:
    with get_conn() as conn:
        if not conn.execute("SELECT 1 FROM incidents WHERE id=?", (incident_id,)).fetchone():
            raise HTTPException(404, f"Unknown incident_id '{incident_id}'")
    snap = get_graph().get_state({"configurable": {"thread_id": incident_id}})
    msgs = (snap.values or {}).get("messages", [])
    return [{"role": m.type, "content": m.content} for m in msgs]
