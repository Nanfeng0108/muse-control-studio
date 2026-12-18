from __future__ import annotations

import json
import mimetypes
import secrets
import time
import urllib.parse
from pathlib import Path

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel

from ..auth import require_admin, require_node
from ..config import DATA_DIR
from ..events import event_bus

router = APIRouter(prefix="/api/storage/gdrive", tags=["storage"])

CONFIG_FILE = DATA_DIR / "gdrive_config.json"
_PENDING_STATES: dict[str, tuple[str, float]] = {}  # state -> (redirect_uri, expires_ts)


def _load_cfg() -> dict:
    if not CONFIG_FILE.exists():
        return {}
    try:
        return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_cfg(cfg: dict) -> None:
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def _make_client(cfg: dict, timeout: float = 30.0) -> httpx.Client:
    proxy_url = (cfg.get("proxy_url") or "").strip() or None
    return httpx.Client(proxy=proxy_url, timeout=timeout, follow_redirects=True)


def is_gdrive_authorized() -> bool:
    cfg = _load_cfg()
    return bool(cfg.get("client_id") and cfg.get("client_secret") and cfg.get("refresh_token"))


def _post_form(url: str, data: dict, cfg: dict) -> dict:
    with _make_client(cfg, timeout=30.0) as client:
        resp = client.post(url, data=data)
        if resp.status_code >= 400:
            raise RuntimeError(f"Google OAuth HTTP {resp.status_code}: {resp.text[:300]}")
        return resp.json()


def _get_valid_access_token() -> tuple[str, dict]:
    cfg = _load_cfg()
    if not (cfg.get("client_id") and cfg.get("client_secret") and cfg.get("refresh_token")):
        raise RuntimeError("Google Drive 尚未完成 OAuth 授权")
    now = time.time()
    if cfg.get("access_token") and float(cfg.get("expires_at") or 0) > now + 60:
        return cfg["access_token"], cfg

    tok = _post_form(
        "https://oauth2.googleapis.com/token",
        {
            "client_id": cfg["client_id"],
            "client_secret": cfg["client_secret"],
            "refresh_token": cfg["refresh_token"],
            "grant_type": "refresh_token",
        },
        cfg,
    )
    access_token = tok.get("access_token")
    if not access_token:
        raise RuntimeError(f"刷新 Access Token 失败: {tok}")
    cfg["access_token"] = access_token
    cfg["expires_at"] = now + int(tok.get("expires_in", 3600))
    _save_cfg(cfg)
    return access_token, cfg


def upload_file_to_gdrive(local_path: Path, filename: str) -> dict:
    """Uploads a local file to Google Drive via Resumable Upload API (8MB chunks, supports SOCKS5/HTTP proxy)."""
    access_token, cfg = _get_valid_access_token()
    mime_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    total_size = local_path.stat().st_size

    meta: dict = {"name": filename}
    folder_id = (cfg.get("folder_id") or "").strip()
    if folder_id:
        meta["parents"] = [folder_id]

    with _make_client(cfg, timeout=120.0) as client:
        init_resp = client.post(
            "https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable&fields=id,name,webViewLink",
            json=meta,
            headers={
                "Authorization": f"Bearer {access_token}",
                "X-Upload-Content-Type": mime_type,
                "X-Upload-Content-Length": str(total_size),
            },
        )
        if init_resp.status_code >= 400:
            raise RuntimeError(f"Drive 初始化上传失败 ({init_resp.status_code}): {init_resp.text[:300]}")

        upload_url = init_resp.headers.get("Location")
        if not upload_url:
            raise RuntimeError("Drive 未返回 resumable upload Location")

        chunk_size = 8 * 1024 * 1024
        file_meta = None
        with local_path.open("rb") as fp:
            offset = 0
            while offset < total_size or total_size == 0:
                chunk = fp.read(chunk_size) if total_size > 0 else b""
                end = offset + len(chunk) - 1
                headers = {"Content-Type": mime_type, "Content-Length": str(len(chunk))}
                if total_size > 0:
                    headers["Content-Range"] = f"bytes {offset}-{end}/{total_size}"
                put_resp = client.put(upload_url, content=chunk, headers=headers)
                if put_resp.status_code in (200, 201):
                    file_meta = put_resp.json()
                    break
                if put_resp.status_code == 308:
                    offset += len(chunk)
                    continue
                raise RuntimeError(f"Drive 分片上传失败 ({put_resp.status_code}): {put_resp.text[:300]}")

        if not file_meta or not file_meta.get("id"):
            raise RuntimeError("Drive 上传完成但未返回 file_id")

        file_id = file_meta["id"]
        try:
            client.post(
                f"https://www.googleapis.com/drive/v3/files/{file_id}/permissions",
                json={"role": "reader", "type": "anyone"},
                headers={"Authorization": f"Bearer {access_token}"},
                timeout=15.0,
            )
        except Exception:
            pass

    drive_url = file_meta.get("webViewLink") or f"https://drive.google.com/file/d/{file_id}/view"
    return {"file_id": file_id, "drive_url": drive_url}


@router.get("/config")
def get_gdrive_config(_admin=Depends(require_admin)):
    cfg = _load_cfg()
    return {
        "configured": bool(cfg.get("client_id") and cfg.get("client_secret")),
        "authorized": is_gdrive_authorized(),
        "client_id": cfg.get("client_id", ""),
        "has_secret": bool(cfg.get("client_secret")),
        "has_refresh_token": bool(cfg.get("refresh_token")),
        "folder_id": cfg.get("folder_id", ""),
        "proxy_url": cfg.get("proxy_url", ""),
        "account_email": cfg.get("account_email", ""),
    }


class SaveGDriveConfigRequest(BaseModel):
    client_id: str
    client_secret: str | None = None
    folder_id: str = ""
    proxy_url: str = ""
    refresh_token: str | None = None
    account_email: str | None = None


@router.put("/config")
def save_gdrive_config(body: SaveGDriveConfigRequest, _admin=Depends(require_admin)):
    cfg = _load_cfg()
    cfg["client_id"] = body.client_id.strip()
    if body.client_secret is not None and body.client_secret.strip():
        cfg["client_secret"] = body.client_secret.strip()
    cfg["folder_id"] = body.folder_id.strip()
    cfg["proxy_url"] = body.proxy_url.strip()
    if body.refresh_token is not None:
        cfg["refresh_token"] = body.refresh_token.strip()
    if body.account_email is not None:
        cfg["account_email"] = body.account_email.strip()
    _save_cfg(cfg)
    event_bus.publish("state_changed", {"reason": "gdrive_config_saved"})
    return {
        "ok": True,
        "configured": bool(cfg.get("client_id") and cfg.get("client_secret")),
        "authorized": is_gdrive_authorized(),
    }


@router.get("/edge-credentials")
def edge_get_gdrive_credentials_decommissioned():
    """Security hardening (v1.2.3): decommissioned — never expose Google Drive OAuth secrets to edge nodes."""
    raise HTTPException(
        status_code=410,
        detail="ENDPOINT_DECOMMISSIONED: 该凭证下发接口已出于安全策略永久下线，节点请使用各自授权的 Drive 连接器",
    )


@router.get("/auth-url")
def get_gdrive_auth_url(request: Request, _admin=Depends(require_admin)):
    cfg = _load_cfg()
    if not (cfg.get("client_id") and cfg.get("client_secret")):
        raise HTTPException(status_code=400, detail="请先保存 Client ID 和 Client Secret")

    scheme = request.headers.get("x-forwarded-proto") or request.url.scheme or "http"
    host = request.headers.get("host") or request.url.netloc
    redirect_uri = f"{scheme}://{host}/api/storage/gdrive/callback"

    state = secrets.token_urlsafe(24)
    _PENDING_STATES[state] = (redirect_uri, time.time() + 600)

    params = urllib.parse.urlencode(
        {
            "client_id": cfg["client_id"],
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "https://www.googleapis.com/auth/drive.file https://www.googleapis.com/auth/userinfo.email",
            "access_type": "offline",
            "prompt": "consent",
            "state": state,
        }
    )
    return {"auth_url": f"https://accounts.google.com/o/oauth2/v2/auth?{params}", "redirect_uri": redirect_uri}


@router.get("/callback")
def gdrive_oauth_callback(
    code: str | None = Query(default=None),
    state: str | None = Query(default=None),
    error: str | None = Query(default=None),
):
    if error:
        return RedirectResponse(url=f"/?gdrive_error={urllib.parse.quote(error)}")
    if not code or not state or state not in _PENDING_STATES:
        return RedirectResponse(url="/?gdrive_error=invalid_state")

    redirect_uri, exp = _PENDING_STATES.pop(state)
    if time.time() > exp:
        return RedirectResponse(url="/?gdrive_error=state_expired")

    cfg = _load_cfg()
    # If server has no proxy configured, delegate token exchange to the user's browser (which has local proxy!)
    if not (cfg.get("proxy_url") or "").strip():
        qs = urllib.parse.urlencode({"gdrive_code": code, "gdrive_redirect_uri": redirect_uri})
        return RedirectResponse(url=f"/?{qs}")

    try:
        tok = _post_form(
            "https://oauth2.googleapis.com/token",
            {
                "code": code,
                "client_id": cfg["client_id"],
                "client_secret": cfg["client_secret"],
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            },
            cfg,
        )
        access_token = tok.get("access_token")
        refresh_token = tok.get("refresh_token") or cfg.get("refresh_token")
        if not access_token or not refresh_token:
            return RedirectResponse(url="/?gdrive_error=missing_refresh_token")

        email = cfg.get("account_email", "")
        try:
            with _make_client(cfg, timeout=15.0) as client:
                u_resp = client.get(
                    "https://www.googleapis.com/oauth2/v2/userinfo",
                    headers={"Authorization": f"Bearer {access_token}"},
                )
                if u_resp.status_code == 200:
                    email = u_resp.json().get("email", email)
        except Exception:
            pass

        cfg["access_token"] = access_token
        cfg["refresh_token"] = refresh_token
        cfg["expires_at"] = time.time() + int(tok.get("expires_in", 3600))
        cfg["account_email"] = email
        _save_cfg(cfg)
        event_bus.publish("state_changed", {"reason": "gdrive_authorized", "email": email})
        return RedirectResponse(url="/?gdrive=ok")
    except Exception:
        # Fallback to browser-side exchange if server proxy fails/times out
        qs = urllib.parse.urlencode({"gdrive_code": code, "gdrive_redirect_uri": redirect_uri})
        return RedirectResponse(url=f"/?{qs}")


@router.post("/test")
def test_gdrive_connection(_admin=Depends(require_admin)):
    """Uploads a 20-byte test file to Google Drive and immediately deletes it to prove end-to-end write access."""
    tmp_file = DATA_DIR / f"_gdrive_test_{secrets.token_hex(4)}.txt"
    tmp_file.write_text("muse-control-gdrive-ok\n", encoding="utf-8")
    try:
        res = upload_file_to_gdrive(tmp_file, tmp_file.name)
        access_token, cfg = _get_valid_access_token()
        try:
            with _make_client(cfg, timeout=15.0) as client:
                client.delete(
                    f"https://www.googleapis.com/drive/v3/files/{res['file_id']}",
                    headers={"Authorization": f"Bearer {access_token}"},
                )
        except Exception:
            pass
        return {
            "ok": True,
            "account_email": cfg.get("account_email", ""),
            "folder_id": cfg.get("folder_id", "") or "我的云端硬盘根目录",
            "file_id": res["file_id"],
        }
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    finally:
        tmp_file.unlink(missing_ok=True)
