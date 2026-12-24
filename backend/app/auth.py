from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import Cookie, Header, HTTPException, status

from .config import ADMIN_NAME, SESSION_TTL_DAYS, get_env_admin_password
from .db import db_session, utc_now_iso

_PBKDF2_ITERATIONS = 200_000


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def hash_password(raw: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", raw.encode("utf-8"), salt, _PBKDF2_ITERATIONS)
    return f"pbkdf2_sha256${_PBKDF2_ITERATIONS}${salt.hex()}${dk.hex()}"


def verify_password_hash(raw: str, stored: str) -> bool:
    try:
        scheme, iter_s, salt_hex, hash_hex = stored.split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        dk = hashlib.pbkdf2_hmac("sha256", raw.encode("utf-8"), bytes.fromhex(salt_hex), int(iter_s))
        return hmac.compare_digest(dk.hex(), hash_hex)
    except Exception:
        return False


def _get_stored_password_hash() -> str | None:
    with db_session(write=False) as conn:
        row = conn.execute(
            "SELECT value FROM app_settings WHERE key = 'admin_password_hash'"
        ).fetchone()
    return row["value"] if row and row["value"] else None


def is_setup_required() -> bool:
    if get_env_admin_password():
        return False
    return _get_stored_password_hash() is None


def set_initial_admin_password(raw_password: str) -> None:
    if get_env_admin_password():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="管理员密码已通过环境变量配置，无需网页初始化",
        )
    pwd_hash = hash_password(raw_password)
    now_str = utc_now_iso()
    with db_session(write=True) as conn:
        existing = conn.execute(
            "SELECT value FROM app_settings WHERE key = 'admin_password_hash'"
        ).fetchone()
        if existing and existing["value"]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="管理员密码已完成初始化，请直接登录",
            )
        conn.execute(
            "INSERT OR REPLACE INTO app_settings(key, value, updated_at) VALUES ('admin_password_hash', ?, ?)",
            (pwd_hash, now_str),
        )


def verify_admin_password(candidate: str) -> bool:
    env_pwd = get_env_admin_password()
    if env_pwd:
        return hmac.compare_digest(candidate, env_pwd)
    stored = _get_stored_password_hash()
    if stored:
        return verify_password_hash(candidate, stored)
    return False


def generate_node_token(node_id: str) -> tuple[str, str, str]:
    raw = f"muse_tk_{node_id}_{secrets.token_hex(16)}"
    preview = f"{raw[:14]}...{raw[-4:]}"
    return raw, hash_token(raw), preview


def create_admin_session(username: str = ADMIN_NAME) -> tuple[str, str]:
    raw_token = f"mcs_{secrets.token_urlsafe(32)}"
    now = datetime.now(timezone.utc)
    expires = now + timedelta(days=SESSION_TTL_DAYS)
    with db_session(write=True) as conn:
        conn.execute(
            "INSERT INTO admin_sessions(token_hash, username, created_at, expires_at) VALUES(?,?,?,?)",
            (
                hash_token(raw_token),
                username,
                now.strftime("%Y-%m-%d %H:%M:%S"),
                expires.strftime("%Y-%m-%d %H:%M:%S"),
            ),
        )
    return raw_token, expires.strftime("%Y-%m-%d %H:%M:%S")


def revoke_admin_session(raw_token: str | None) -> None:
    if not raw_token:
        return
    with db_session(write=True) as conn:
        conn.execute("DELETE FROM admin_sessions WHERE token_hash = ?", (hash_token(raw_token),))


def _extract_bearer(authorization: str | None) -> str | None:
    if not authorization:
        return None
    parts = authorization.strip().split(" ", 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip()
    return None


def require_admin(
    authorization: str | None = Header(default=None),
    muse_session: str | None = Cookie(default=None),
) -> dict[str, Any]:
    raw = _extract_bearer(authorization) or muse_session
    if not raw:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="未登录或会话已过期")
    token_h = hash_token(raw)
    now_str = utc_now_iso()
    with db_session(write=False) as conn:
        row = conn.execute(
            "SELECT username, expires_at FROM admin_sessions WHERE token_hash = ?",
            (token_h,),
        ).fetchone()
    if not row or row["expires_at"] < now_str:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="会话无效或已过期")
    return {"username": row["username"], "token": raw}


def require_node(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    raw = _extract_bearer(authorization)
    if not raw:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="缺少 Muse Bearer Token")
    token_h = hash_token(raw)
    with db_session(write=False) as conn:
        row = conn.execute(
            "SELECT * FROM nodes WHERE token_hash = ?",
            (token_h,),
        ).fetchone()
        deleted_row = (
            conn.execute(
                "SELECT node_id FROM deleted_node_tokens WHERE token_hash = ?",
                (token_h,),
            ).fetchone()
            if not row
            else None
        )
    if not row:
        if deleted_row:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="节点已被删除，凭证已永久失效")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Token 无效或已被吊销")
    if row["disabled"]:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="节点已被管理员停用")
    return dict(row)


def require_infra_reporter(
    authorization: str | None = Header(default=None),
    muse_session: str | None = Cookie(default=None),
    x_agent_token: str | None = Header(default=None, alias="X-Agent-Token"),
    x_queue_token: str | None = Header(default=None, alias="X-Queue-Token"),
) -> dict[str, Any]:
    """Allow infra/render-server metrics reporting via:
    1) Optional MUSE_INFRA_TOKEN env var (Bearer / X-Agent-Token / X-Queue-Token)
    2) Active admin session (Bearer / Cookie)
    3) Active non-disabled Muse node Bearer token
    """
    infra_env = os.environ.get("MUSE_INFRA_TOKEN", "").strip()
    candidates = [
        _extract_bearer(authorization),
        (x_agent_token or "").strip() or None,
        (x_queue_token or "").strip() or None,
        muse_session,
    ]
    if infra_env:
        for cand in candidates:
            if cand and hmac.compare_digest(cand, infra_env):
                return {"kind": "infra_token", "actor": "infra"}

    raw = _extract_bearer(authorization) or muse_session
    if not raw:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="缺少监控上报凭证")

    token_h = hash_token(raw)
    now_str = utc_now_iso()
    with db_session(write=False) as conn:
        admin_row = conn.execute(
            "SELECT username, expires_at FROM admin_sessions WHERE token_hash = ?",
            (token_h,),
        ).fetchone()
        if admin_row and admin_row["expires_at"] >= now_str:
            return {"kind": "admin", "actor": admin_row["username"]}

        node_row = conn.execute(
            "SELECT id, disabled FROM nodes WHERE token_hash = ?",
            (token_h,),
        ).fetchone()
        if node_row:
            if node_row["disabled"]:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="节点已被管理员停用")
            return {"kind": "node", "actor": node_row["id"]}

        deleted_row = conn.execute(
            "SELECT node_id FROM deleted_node_tokens WHERE token_hash = ?",
            (token_h,),
        ).fetchone()
        if deleted_row:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="节点已被删除，凭证已永久失效")

    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="监控上报凭证无效或已过期")
