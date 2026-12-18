from __future__ import annotations

import time
from collections import defaultdict

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel

from ..auth import (
    create_admin_session,
    is_setup_required,
    require_admin,
    revoke_admin_session,
    set_initial_admin_password,
    verify_admin_password,
)
from ..config import ADMIN_NAME, SESSION_TTL_DAYS

router = APIRouter(prefix="/api/auth", tags=["auth"])

_LOGIN_WINDOW_SEC = 60.0
_LOGIN_MAX_FAILURES = 10
_FAILED_LOGINS: dict[str, list[float]] = defaultdict(list)


def _client_ip(request: Request) -> str:
    xff = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    if xff:
        return xff
    return request.client.host if request.client else "unknown"


def _is_https(request: Request) -> bool:
    proto = (request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    return proto == "https" or request.url.scheme == "https"


def _check_login_rate_limit(ip: str) -> None:
    now = time.monotonic()
    recent = [ts for ts in _FAILED_LOGINS.get(ip, []) if now - ts < _LOGIN_WINDOW_SEC]
    _FAILED_LOGINS[ip] = recent
    if len(recent) >= _LOGIN_MAX_FAILURES:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="密码错误次数过多，请 1 分钟后再试",
        )


def _record_login_failure(ip: str) -> None:
    _FAILED_LOGINS[ip].append(time.monotonic())


def _clear_login_failures(ip: str) -> None:
    _FAILED_LOGINS.pop(ip, None)


class LoginRequest(BaseModel):
    password: str
    remember: bool = True


class SetupRequest(BaseModel):
    password: str
    confirm_password: str
    remember: bool = True


@router.get("/status")
def auth_status():
    return {
        "ok": True,
        "setupRequired": is_setup_required(),
        "adminName": ADMIN_NAME,
    }


@router.post("/setup")
def setup_admin(body: SetupRequest, request: Request, response: Response):
    pwd = body.password.strip()
    if len(pwd) < 8:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="管理员密码至少需要 8 位字符")
    if pwd != body.confirm_password.strip():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="两次输入的密码不一致")
    set_initial_admin_password(pwd)
    token, expires_at = create_admin_session(ADMIN_NAME)
    max_age = SESSION_TTL_DAYS * 86400 if body.remember else None
    response.set_cookie(
        key="muse_session",
        value=token,
        httponly=True,
        secure=_is_https(request),
        samesite="lax",
        max_age=max_age,
    )
    return {"ok": True, "username": ADMIN_NAME, "token": token, "expires_at": expires_at}


@router.post("/login")
def login(body: LoginRequest, request: Request, response: Response):
    if is_setup_required():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="尚未初始化管理员密码，请先完成首次设置")
    ip = _client_ip(request)
    _check_login_rate_limit(ip)
    if not verify_admin_password(body.password):
        _record_login_failure(ip)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="访问密码错误，请重试")
    _clear_login_failures(ip)
    token, expires_at = create_admin_session(ADMIN_NAME)
    max_age = SESSION_TTL_DAYS * 86400 if body.remember else None
    response.set_cookie(
        key="muse_session",
        value=token,
        httponly=True,
        secure=_is_https(request),
        samesite="lax",
        max_age=max_age,
    )
    return {"ok": True, "username": ADMIN_NAME, "token": token, "expires_at": expires_at}


@router.post("/logout")
def logout(response: Response, admin=Depends(require_admin)):
    revoke_admin_session(admin.get("token"))
    response.delete_cookie("muse_session")
    return {"ok": True}


@router.get("/me")
def me(admin=Depends(require_admin)):
    return {"ok": True, "username": admin["username"]}
