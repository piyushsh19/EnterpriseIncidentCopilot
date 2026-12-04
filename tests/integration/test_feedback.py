"""Answer feedback: rate, re-rate, list, history matching, validation."""
import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage, HumanMessage

from app.api import chat as chat_api
from app.main import app
from tests.integration.test_api import fake_result


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def answered(client, monkeypatch):
    inc = client.post("/api/incidents", json={"title": "Feedback test", "severity": "Sev3"}).json()
    monkeypatch.setattr(chat_api, "run_incident_query", lambda i, m: fake_result())
    body = client.post("/api/chat", json={"incident_id": inc["id"], "message": "RDS CPU at 98%"},
                       headers={"X-User": "alice"}).json()
    return inc, body


def test_chat_returns_audit_id_and_stores_answer(client, answered):
    _, body = answered
    assert isinstance(body["audit_id"], int)
    r = client.post("/api/feedback", json={"audit_id": body["audit_id"], "rating": "up"},
                    headers={"X-User": "alice"})
    assert r.status_code == 200 and r.json()["rating"] == "up"


def test_second_vote_replaces_first_and_list_shows_details(client, answered):
    inc, body = answered
    aid = body["audit_id"]
    client.post("/api/feedback", json={"audit_id": aid, "rating": "up"}, headers={"X-User": "bob"})
    client.post("/api/feedback", json={"audit_id": aid, "rating": "down", "comment": " missed the replica "},
                headers={"X-User": "bob"})
    down = client.get("/api/feedback?rating=down").json()
    mine = [i for i in down["items"] if i["audit_id"] == aid and i["user"] == "bob"]
    assert len(mine) == 1
    item = mine[0]
    assert item["comment"] == "missed the replica"
    assert item["question"] == "RDS CPU at 98%" and item["answer"].startswith("**Probable cause**")
    assert item["sources"][0]["title"] == "runbook_rds_high_cpu"
    assert item["route_trace"][-1] == "finalize" and item["incident_id"] == inc["id"]
    assert down["down"] >= 1 and 0 <= (down["helpful_rate"] or 0) <= 1

    audit = client.get(f"/api/audit?incident_id={inc['id']}&action=feedback").json()
    assert [a["status"] for a in audit][:2] == ["down", "up"]


def test_feedback_validation(client, answered):
    _, body = answered
    assert client.post("/api/feedback", json={"audit_id": body["audit_id"], "rating": "meh"}).status_code == 422
    assert client.post("/api/feedback", json={"audit_id": 999999, "rating": "up"}).status_code == 404
    long = "x" * 1001
    assert client.post("/api/feedback", json={"audit_id": body["audit_id"], "rating": "down",
                                              "comment": long}).status_code == 422


def test_history_carries_audit_id_and_my_rating(client, answered, monkeypatch):
    inc, body = answered
    client.post("/api/feedback", json={"audit_id": body["audit_id"], "rating": "down"},
                headers={"X-User": "carol"})

    class Snap:
        values = {"messages": [HumanMessage(content="RDS CPU at 98%"), AIMessage(content="answer")]}

    class Graph:
        def get_state(self, config):
            return Snap()

    monkeypatch.setattr(chat_api, "get_graph", lambda: Graph())
    hist = client.get(f"/api/chat/{inc['id']}/history", headers={"X-User": "carol"}).json()
    assert hist[1]["audit_id"] == body["audit_id"] and hist[1]["rating"] == "down"
    other = client.get(f"/api/chat/{inc['id']}/history", headers={"X-User": "dave"}).json()
    assert other[1]["rating"] is None


def test_feedback_to_eval_script(client, answered, tmp_path):
    import importlib.util
    import json
    import sqlite3

    from app.config import get_settings
    inc, body = answered
    client.post("/api/feedback", json={"audit_id": body["audit_id"], "rating": "down",
                                       "comment": "wrong runbook"}, headers={"X-User": "erin"})
    spec = importlib.util.spec_from_file_location("fte", "scripts/feedback_to_eval.py")
    fte = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fte)
    conn = sqlite3.connect(get_settings().app_db)
    conn.row_factory = sqlite3.Row
    items = {i["id"]: i for i in fte.candidates(conn, include_up=False)}
    item = items[f"fb-{body['audit_id']}"]
    assert item["question"] == "RDS CPU at 98%" and item["expect_docs"] == []
    assert item["_review"]["comment"] == "wrong runbook"
    assert item["_review"]["answer_sources"] == ["runbook_rds_high_cpu"]
    json.dumps(item)
