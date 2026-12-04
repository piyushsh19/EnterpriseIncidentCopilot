"""Login: sessions, protection of every API route, roles, lockout, audit."""
import pytest
from fastapi.testclient import TestClient

from app import auth
from app.config import get_settings
from app.main import app

PASSWORD = "correct-horse-battery"


@pytest.fixture
def auth_on(monkeypatch):
    monkeypatch.setattr(get_settings(), "auth_enabled", True)
    auth._failed.clear()
    with TestClient(app) as c:
        for name, role in (("admin1", "admin"), ("resp1", "responder")):
            if not any(u["username"] == name for u in auth.list_users()):
                auth.create_user(name, PASSWORD, role)
        yield c


def login(c, name="resp1", password=PASSWORD):
    return c.post("/api/auth/login", json={"username": name, "password": password})


PROTECTED = [("get", "/api/incidents"), ("post", "/api/incidents"), ("get", "/api/documents"),
             ("get", "/api/audit"), ("post", "/api/chat"), ("post", "/api/chat/stream"),
             ("post", "/api/ingest"), ("get", "/api/auth/me"), ("get", "/api/users")]


@pytest.mark.parametrize("method,path", PROTECTED)
def test_every_api_route_needs_login(auth_on, method, path):
    assert getattr(auth_on, method)(path).status_code == 401


def test_public_routes_stay_open(auth_on):
    assert auth_on.get("/health").status_code == 200
    assert auth_on.get("/").status_code == 200        # the page itself shows the login form


def test_login_sets_http_only_cookie_and_audits(auth_on):
    r = login(auth_on)
    assert r.status_code == 200 and r.json()["username"] == "resp1"
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie
    assert auth_on.get("/api/auth/me").json()["role"] == "responder"
    rows = auth_on.get("/api/audit", params={"action": "login"}).json()
    assert rows[0]["user"] == "resp1" and rows[0]["status"] == "ok"


def test_actions_are_audited_as_the_logged_in_user(auth_on):
    login(auth_on)
    inc = auth_on.post("/api/incidents", json={"title": "Auth test incident"},
                       headers={"X-User": "someone-else"}).json()     # header is ignored
    row = auth_on.get("/api/audit", params={"incident_id": inc["id"]}).json()[0]
    assert row["user"] == "resp1"


def test_wrong_password_and_unknown_user(auth_on):
    assert login(auth_on, password="nope-nope-nope").status_code == 401
    assert login(auth_on, name="ghost").status_code == 401
    login(auth_on)
    failed = auth_on.get("/api/audit", params={"action": "login", "status": "failed"}).json()
    assert {r["user"] for r in failed} >= {"resp1", "ghost"}


def test_lockout_after_five_failures(auth_on):
    for _ in range(auth.MAX_FAILED):
        assert login(auth_on, password="wrong-password").status_code == 401
    assert login(auth_on).status_code == 429             # even the right password is refused


def test_logout_ends_the_session(auth_on):
    login(auth_on)
    assert auth_on.post("/api/auth/logout").status_code == 200
    assert auth_on.get("/api/incidents").status_code == 401


def test_only_admins_manage_users(auth_on):
    login(auth_on)                                        # responder
    assert auth_on.get("/api/users").status_code == 403
    login(auth_on, "admin1")
    r = auth_on.post("/api/users", json={"username": "newbie", "password": "a-long-password"})
    assert r.status_code == 201 and r.json()["role"] == "responder"
    assert auth_on.post("/api/users", json={"username": "newbie", "password": "a-long-password"}).status_code == 400
    assert auth_on.post("/api/users", json={"username": "short", "password": "tiny"}).status_code == 422
    assert "newbie" in {u["username"] for u in auth_on.get("/api/users").json()}


def test_change_password_keeps_you_logged_in_and_ends_other_sessions(auth_on):
    other = TestClient(app)
    assert login(other, "admin1").status_code == 200
    login(auth_on, "admin1")
    assert auth_on.post("/api/auth/password", json={"password": "another-long-pass"}).status_code == 200
    assert auth_on.get("/api/auth/me").status_code == 200       # this browser stays in
    assert other.get("/api/auth/me").status_code == 401         # the other one is logged out
    assert login(auth_on, "admin1", "another-long-pass").status_code == 200
    auth.set_password("admin1", PASSWORD)                       # restore for other tests


def test_passwords_are_hashed():
    stored = auth.hash_password("correct-horse-battery")
    assert stored.startswith("scrypt$") and "correct-horse" not in stored
    assert auth.verify_password("correct-horse-battery", stored)
    assert not auth.verify_password("wrong", stored)
