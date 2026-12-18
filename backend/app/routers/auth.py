from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel

from ..auth import (
    create_admin_session,
    require_admin,
    revoke_admin_session,
    verify_admin_password,
)
from ..config import ADMIN_NAME, SESSION_TTL_DAYS

router = APIRouter(prefix="/api/auth", tags=["auth"])


class LoginRequest(BaseModel):
    password: str
    remember: bool = True


@router.post("/login")
def login(body: LoginRequest, response: Response):
    if not verify_admin_password(body.password):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="访问密码错误，请重试")
    token, expires_at = create_admin_session(ADMIN_NAME)
    max_age = SESSION_TTL_DAYS * 86400 if body.remember else None
    response.set_cookie(
        key="muse_session",
        value=token,
        httponly=True,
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
