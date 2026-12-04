"""Login, logout, who am I, and admin-only user management."""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field

from app import auth
from app.config import get_settings
from app.services.audit import write_audit

router = APIRouter(tags=["auth"])


class LoginIn(BaseModel):
    username: str = Field(min_length=1, max_length=40)
    password: str = Field(min_length=1, max_length=200)


class UserIn(BaseModel):
    username: str = Field(min_length=1, max_length=40)
    password: str = Field(min_length=10, max_length=200)
    role: Literal["responder", "admin"] = "responder"


class PasswordIn(BaseModel):
    password: str = Field(min_length=10, max_length=200)


@router.post("/auth/login")
def login(body: LoginIn, response: Response) -> dict:
    s = get_settings()
    if not s.auth_enabled:
        return {"username": body.username, "role": "admin", "auth_enabled": False}
    name = body.username.strip().lower()
    if auth.is_locked(name):
        write_audit(user=name, action="login", status="locked")
        raise HTTPException(429, f"Too many failed attempts. Try again in {auth.LOCK_MINUTES} minutes.")
    user = auth.authenticate(name, body.password)
    if not user:
        write_audit(user=name, action="login", status="failed")
        raise HTTPException(401, "Wrong username or password")
    token = auth.start_session(user["username"])
    response.set_cookie(auth.COOKIE, token, httponly=True, samesite="lax", secure=s.cookie_secure,
                        max_age=s.session_hours * 3600, path="/")
    write_audit(user=user["username"], action="login", status="ok")
    return {**user, "auth_enabled": True}


@router.post("/auth/logout")
def logout(request: Request, response: Response) -> dict:
    token = request.cookies.get(auth.COOKIE)
    user = auth.session_user(token)
    auth.end_session(token)
    response.delete_cookie(auth.COOKIE, path="/")
    if user:
        write_audit(user=user["username"], action="logout", status="ok")
    return {"status": "logged_out"}


@router.get("/auth/me")
def me(user: dict = Depends(auth.current_user)) -> dict:
    return {**user, "auth_enabled": get_settings().auth_enabled}


@router.post("/auth/password")
def change_password(body: PasswordIn, request: Request, response: Response,
                    user: dict = Depends(auth.current_user)) -> dict:
    try:
        auth.set_password(user["username"], body.password)   # also ends all sessions
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    token = auth.start_session(user["username"])
    s = get_settings()
    response.set_cookie(auth.COOKIE, token, httponly=True, samesite="lax", secure=s.cookie_secure,
                        max_age=s.session_hours * 3600, path="/")
    write_audit(user=user["username"], action="password_change", status="ok")
    return {"status": "changed"}


@router.get("/users")
def users(_: dict = Depends(auth.require_admin)) -> list:
    return auth.list_users()


@router.post("/users", status_code=201)
def add_user(body: UserIn, admin: dict = Depends(auth.require_admin)) -> dict:
    try:
        created = auth.create_user(body.username, body.password, body.role)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    write_audit(user=admin["username"], action="user_create", question=created["username"],
                status="ok")
    return created
