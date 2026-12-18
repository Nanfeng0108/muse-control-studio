#!/usr/bin/env python3
"""
Muse Control Studio — Pure Pull V1.2 Edge Runner (stdlib-only, zero pip deps).
Installed on Muse VMs at /home/hatch/cp/cp_runner.py.

Features:
- Single-instance flock (/tmp/muse_cp_runner.lock) to prevent cron overlap
- Reads Bearer token from /home/hatch/cp/token (chmod 600)
- Sends 3-dim health heartbeat (PID, disk free, uptime)
- Pure Pull task polling + inbox messages check
- 20MB chunked resumable upload with SHA-256 integrity verification
- Strict 410 VOIDED terminal absorption (never retries voided tasks)
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import mimetypes
import os
import re
import shutil
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

DEFAULT_CP_DIR = Path("/home/hatch/cp")
DEFAULT_LOCK_FILE = Path("/tmp/muse_cp_runner.lock")
CHUNK_SIZE = 20 * 1024 * 1024  # 20 MB
RUNNER_VERSION = "2.0.2"


def read_token(cp_dir: Path) -> str:
    token_file = cp_dir / "token"
    if not token_file.exists():
        raise RuntimeError(f"Token file missing: {token_file}")
    token = token_file.read_text(encoding="utf-8").strip()
    if not token:
        raise RuntimeError("Token file is empty")
    return token


def read_base_url(cp_dir: Path, cli_url: str | None) -> str:
    if cli_url:
        return cli_url.rstrip("/")
    env_url = os.environ.get("MUSE_CP_URL")
    if env_url:
        return env_url.rstrip("/")
    url_file = cp_dir / "url"
    if url_file.exists():
        return url_file.read_text(encoding="utf-8").strip().rstrip("/")
    return "http://localhost:18300"


def http_json(
    method: str,
    url: str,
    token: str,
    payload: dict | None = None,
    timeout: int = 20,
) -> tuple[int, dict]:
    body = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {
        "Authorization": f"Bearer {token}",
        "User-Agent": "muse-cp-runner/1.2",
    }
    if body is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw) if raw else {}
        except Exception:
            parsed = {"detail": raw}
        return exc.code, parsed


def collect_health() -> dict:
    usage = shutil.disk_usage("/")
    disk_free_gb = round(usage.free / (1024 ** 3), 1)
    uptime_min = 0
    try:
        with open("/proc/uptime", "r", encoding="utf-8") as f:
            uptime_min = int(float(f.read().split()[0]) // 60)
    except Exception:
        uptime_min = 0
    return {
        "pid": os.getpid(),
        "disk_free_gb": disk_free_gb,
        "vm_uptime_min": uptime_min,
        "work_ok": True,
        "fresh_ok": True,
    }


def _get_gdrive_access_token(base_url: str, token: str) -> tuple[str, dict] | None:
    """Decommissioned in v1.2.3: control plane no longer distributes Google Drive OAuth secrets to edge nodes."""
    return None


def direct_upload_to_gdrive(base_url: str, token: str, file_path: Path) -> dict | None:
    """Directly upload file from overseas Muse VM to Google Drive (8MB resumable chunks)."""
    auth = _get_gdrive_access_token(base_url, token)
    if not auth:
        return None
    access_token, creds = auth
    mime_type = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
    total_size = file_path.stat().st_size
    meta: dict = {"name": file_path.name}
    if creds.get("folder_id"):
        meta["parents"] = [creds["folder_id"]]

    init_req = urllib.request.Request(
        "https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable&fields=id,name,webViewLink",
        data=json.dumps(meta).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Type": mime_type,
            "X-Upload-Content-Length": str(total_size),
        },
        method="POST",
    )
    with urllib.request.urlopen(init_req, timeout=30) as resp:
        upload_url = resp.headers.get("Location")
    if not upload_url:
        raise RuntimeError("Drive resumable upload init failed: missing Location")

    chunk_size = 8 * 1024 * 1024
    file_meta = None
    with file_path.open("rb") as fp:
        offset = 0
        while offset < total_size or total_size == 0:
            chunk = fp.read(chunk_size) if total_size > 0 else b""
            end = offset + len(chunk) - 1
            headers = {"Content-Type": mime_type, "Content-Length": str(len(chunk))}
            if total_size > 0:
                headers["Content-Range"] = f"bytes {offset}-{end}/{total_size}"
            put_req = urllib.request.Request(upload_url, data=chunk, headers=headers, method="PUT")
            try:
                with urllib.request.urlopen(put_req, timeout=120) as resp:
                    if resp.status in (200, 201):
                        file_meta = json.loads(resp.read().decode("utf-8"))
                        break
            except urllib.error.HTTPError as exc:
                if exc.code == 308:
                    offset += len(chunk)
                    continue
                raise
            if total_size == 0:
                break

    file_id = file_meta["id"]
    try:
        perm_req = urllib.request.Request(
            f"https://www.googleapis.com/drive/v3/files/{file_id}/permissions",
            data=json.dumps({"role": "reader", "type": "anyone"}).encode("utf-8"),
            headers={"Authorization": f"Bearer {access_token}", "Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(perm_req, timeout=15):
            pass
    except Exception:
        pass
    return {
        "ok": True,
        "direct_gdrive": True,
        "file_id": file_id,
        "drive_url": file_meta.get("webViewLink") or f"https://drive.google.com/file/d/{file_id}/view",
    }


def direct_download_from_gdrive(base_url: str, token: str, file_id_or_url: str, out_path: Path) -> dict:
    """Directly download private/public Google Drive file from overseas Muse VM."""
    auth = _get_gdrive_access_token(base_url, token)
    if not auth:
        raise RuntimeError("Google Drive 尚未授权，无法拉取下载凭证")
    access_token, _ = auth
    m = re.search(r"/d/([a-zA-Z0-9_-]+)", file_id_or_url) or re.search(r"id=([a-zA-Z0-9_-]+)", file_id_or_url)
    file_id = m.group(1) if m else file_id_or_url.strip()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(
        f"https://www.googleapis.com/drive/v3/files/{file_id}?alt=media",
        headers={"Authorization": f"Bearer {access_token}"},
        method="GET",
    )
    total = 0
    with urllib.request.urlopen(req, timeout=180) as resp, out_path.open("wb") as fp:
        while chunk := resp.read(1024 * 1024):
            fp.write(chunk)
            total += len(chunk)
    return {"ok": True, "file_id": file_id, "out": str(out_path), "bytes": total}


def upload_file_resumable(
    base_url: str,
    token: str,
    file_path: Path,
    task_id: str,
    attempt_id: str,
) -> dict:
    if not file_path.exists():
        raise FileNotFoundError(f"Upload file not found: {file_path}")
    # Prefer direct overseas Muse -> Google Drive upload when Drive OAuth is authorized
    try:
        direct_res = direct_upload_to_gdrive(base_url, token, file_path)
        if direct_res:
            return direct_res
    except Exception:
        pass
    total_size = file_path.stat().st_size
    sha = hashlib.sha256()
    with file_path.open("rb") as f:
        while chunk := f.read(1024 * 1024):
            sha.update(chunk)
    expected_sha256 = sha.hexdigest()

    status, init_resp = http_json(
        "POST",
        f"{base_url}/api/edge/uploads/init",
        token,
        {
            "task_id": task_id,
            "attempt_id": attempt_id,
            "filename": file_path.name,
            "total_size": total_size,
            "expected_sha256": expected_sha256,
        },
    )
    if status == 410:
        return {"voided": True, "detail": init_resp}
    if status >= 400:
        raise RuntimeError(f"Upload init failed ({status}): {init_resp}")

    upload_id = init_resp["upload_id"]
    offset = int(init_resp.get("received_bytes", 0))
    chunk_size = int(init_resp.get("chunk_size", CHUNK_SIZE))

    with file_path.open("rb") as f:
        f.seek(offset)
        while offset < total_size:
            data = f.read(chunk_size)
            if not data:
                break
            req = urllib.request.Request(
                f"{base_url}/api/edge/uploads/{upload_id}/chunk?offset={offset}",
                data=data,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/octet-stream",
                },
                method="PUT",
            )
            try:
                with urllib.request.urlopen(req, timeout=60) as resp:
                    chunk_resp = json.loads(resp.read().decode("utf-8"))
                    offset = int(chunk_resp["received_bytes"])
            except urllib.error.HTTPError as exc:
                if exc.code == 410:
                    return {"voided": True, "detail": "Task voided during upload"}
                raise RuntimeError(f"Chunk upload failed ({exc.code}): {exc.read().decode()}")

    status, done_resp = http_json(
        "POST",
        f"{base_url}/api/edge/uploads/{upload_id}/complete",
        token,
        {"expected_sha256": expected_sha256},
    )
    if status == 410:
        return {"voided": True, "detail": done_resp}
    if status >= 400:
        raise RuntimeError(f"Upload complete failed ({status}): {done_resp}")
    return done_resp


def sync_identity(base_url: str, token: str, cp_dir: Path) -> tuple[dict, bool, bool]:
    """Pull authoritative identity profile, write identity.json + IDENTITY.md, and fetch handover.json if master."""
    cp_dir.mkdir(parents=True, exist_ok=True)
    id_json_path = cp_dir / "identity.json"
    id_md_path = cp_dir / "IDENTITY.md"
    handover_path = cp_dir / "handover.json"

    prev_ver = 0
    if id_json_path.exists():
        try:
            prev_ver = int(json.loads(id_json_path.read_text(encoding="utf-8")).get("role_version") or 0)
        except Exception:
            prev_ver = 0

    status, resp = http_json("GET", f"{base_url}/api/edge/identity", token)
    if status != 200 or not isinstance(resp, dict) or not resp.get("ok"):
        return {}, False, False

    new_ver = int(resp.get("role_version") or 1)
    changed = new_ver != prev_ver

    handover_synced = False
    handover_synced_version = 0
    if resp.get("role") == "master":
        h_status, h_resp = http_json("GET", f"{base_url}/api/edge/master/handover", token)
        if h_status == 200 and isinstance(h_resp, dict) and h_resp.get("ok"):
            handover_path.write_text(json.dumps(h_resp, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            handover_synced = True
            handover_synced_version = new_ver
    elif handover_path.exists():
        # Demoted from master: archive stale handover snapshot so old master never acts on it
        archived_handover = cp_dir / "handover.archived.json"
        shutil.move(str(handover_path), str(archived_handover))

    profile = {k: v for k, v in resp.items() if k != "identity_md"}
    profile["handover_synced"] = handover_synced
    profile["handover_synced_version"] = handover_synced_version
    id_json_path.write_text(json.dumps(profile, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if isinstance(resp.get("identity_md"), str):
        id_md_path.write_text(resp["identity_md"], encoding="utf-8")

    return profile, changed, handover_synced


def ack_identity(base_url: str, token: str, cp_dir: Path, role_version: int | None = None, note: str | None = None) -> dict:
    """Confirm to control plane that Muse has loaded and accepted its current identity version."""
    id_json_path = cp_dir / "identity.json"
    profile: dict = {}
    if id_json_path.exists():
        try:
            profile = json.loads(id_json_path.read_text(encoding="utf-8"))
        except Exception:
            profile = {}
    ver = role_version or int(profile.get("role_version") or 0)
    if not ver:
        raise RuntimeError(f"Identity file missing: {id_json_path}. Run --once first.")

    handover_ver = 0
    if profile.get("role") == "master":
        handover_path = cp_dir / "handover.json"
        handover_ver = int(profile.get("handover_synced_version") or 0)
        if not handover_path.exists() or handover_ver < ver:
            raise RuntimeError(
                f"Master handover snapshot missing or stale (need v{ver}, have v{handover_ver}). Run --once until handover.json succeeds."
            )
        if profile.get("skills_sync_ok") is False:
            raise RuntimeError("Master skills sync failed on last --once. Run --once until skills sync succeeds.")

    status, resp = http_json(
        "POST",
        f"{base_url}/api/edge/identity/ack",
        token,
        {
            "role_version": ver,
            "runner_version": RUNNER_VERSION,
            "handover_synced_version": handover_ver if handover_ver > 0 else None,
            "note": note,
        },
    )
    if status >= 400:
        raise RuntimeError(f"Identity ack failed ({status}): {resp}")
    return resp


def self_update_runner(base_url: str, token: str) -> dict:
    """Download latest cp_runner.py from control plane, syntax-check it, and atomically replace self."""
    req = urllib.request.Request(
        f"{base_url}/edge/cp_runner.py",
        headers={"Authorization": f"Bearer {token}"},
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        new_src = resp.read().decode("utf-8")
    compile(new_src, "cp_runner.py", "exec")
    target = Path(__file__).resolve()
    tmp_target = target.with_suffix(".py.tmp")
    tmp_target.write_text(new_src, encoding="utf-8")
    os.chmod(tmp_target, 0o755)
    os.replace(tmp_target, target)
    return {"ok": True, "updated_path": str(target), "bytes": len(new_src.encode("utf-8"))}


def sync_skills(base_url: str, token: str, cp_dir: Path) -> tuple[list[dict], list[str], bool]:
    """Pull role-matched Skills from control plane into /home/hatch/cp/skills/, archiving revoked managed skills."""
    skills_dir = cp_dir / "skills"
    archived_dir = skills_dir / "_archived"
    managed_file = skills_dir / ".managed_skills.json"
    skills_dir.mkdir(parents=True, exist_ok=True)

    prev_managed: set[str] | None = None
    if managed_file.exists():
        try:
            prev_managed = set(json.loads(managed_file.read_text(encoding="utf-8")))
        except Exception:
            prev_managed = set()

    archived_slugs: list[str] = []
    skills_sync_ok = False
    status, resp = http_json("GET", f"{base_url}/api/edge/skills", token)
    if status == 200 and isinstance(resp.get("skills"), list):
        skills_sync_ok = True
        if prev_managed is None:
            # First upgrade from legacy runner: ONLY treat known control-plane skill slugs as managed (preserve user private .md files!)
            server_known = set(resp.get("all_managed_slugs") or [])
            disk_slugs = {fp.stem for fp in skills_dir.glob("*.md") if fp.name != "INDEX.md"}
            prev_managed = (disk_slugs & server_known) if server_known else set()
        active_slugs: set[str] = set()
        index_lines = [
            "# Muse Skills Index (Auto-Synced by cp_runner.py)",
            f"> 当前岗位: `{resp.get('role', 'edit')}` · 仅加载下方有效清单，严禁加载 `_archived/` 中的旧岗位技能。",
            "",
        ]
        for sk in resp["skills"]:
            slug = sk.get("slug")
            if not slug:
                continue
            active_slugs.add(slug)
            target_file = skills_dir / f"{slug}.md"
            content = sk.get("content", "")
            expected_sha = sk.get("sha256", "")
            need_write = True
            if target_file.exists():
                cur_sha = hashlib.sha256(target_file.read_bytes()).hexdigest()
                if cur_sha == expected_sha:
                    need_write = False
            if need_write:
                target_file.write_text(content, encoding="utf-8")
            index_lines.append(f"- `{slug}.md` — {sk.get('title', slug)} (v{sk.get('version', 1)})")

        # Archive managed skills that are no longer applicable to this node's current role
        revoked = prev_managed - active_slugs
        if revoked:
            archived_dir.mkdir(parents=True, exist_ok=True)
            for old_slug in sorted(revoked):
                old_file = skills_dir / f"{old_slug}.md"
                if old_file.exists():
                    shutil.move(str(old_file), str(archived_dir / old_file.name))
                    archived_slugs.append(old_slug)

        managed_file.write_text(json.dumps(sorted(active_slugs), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        (skills_dir / "INDEX.md").write_text("\n".join(index_lines) + "\n", encoding="utf-8")

    # Scan actual active disk files to report ground-truth installed_skills SHA-256
    installed = []
    for fp in sorted(skills_dir.glob("*.md")):
        if fp.name == "INDEX.md":
            continue
        sha = hashlib.sha256(fp.read_bytes()).hexdigest()
        installed.append({"slug": fp.stem, "sha256": sha})
    return installed, archived_slugs, skills_sync_ok


def _save_inbox_with_date_archive(cp_dir: Path, by_id: dict[int, dict], max_active: int = 500) -> list[dict]:
    """Persist all current messages without dropping any; archive overflow beyond max_active by date."""
    merged = sorted(by_id.values(), key=lambda x: x.get("id", 0), reverse=True)
    if len(merged) > max_active:
        active_msgs = merged[:max_active]
        overflow = merged[max_active:]
        archive_dir = cp_dir / "inbox" / "archive"
        archive_dir.mkdir(parents=True, exist_ok=True)
        by_day: dict[str, list[dict]] = {}
        for m in overflow:
            day = str(m.get("created_at") or "unknown")[:10] or "unknown"
            by_day.setdefault(day, []).append(m)
        for day, msgs in by_day.items():
            arch_file = archive_dir / f"{day}.json"
            existing: list[dict] = []
            if arch_file.exists():
                try:
                    existing = json.loads(arch_file.read_text(encoding="utf-8"))
                except Exception:
                    existing = []
            arch_map = {x.get("id"): x for x in existing if isinstance(x, dict) and x.get("id") is not None}
            for m in msgs:
                arch_map[m["id"]] = m
            arch_sorted = sorted(arch_map.values(), key=lambda x: x.get("id", 0), reverse=True)
            arch_file.write_text(json.dumps(arch_sorted, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    else:
        active_msgs = merged
    (cp_dir / "inbox.json").write_text(json.dumps(active_msgs, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return active_msgs


def run_once(base_url: str, token: str, cp_dir: Path) -> int:
    identity, identity_changed, handover_synced = sync_identity(base_url, token, cp_dir)
    identity_ok = bool(identity)
    installed_skills, archived_skills, skills_sync_ok = sync_skills(base_url, token, cp_dir)
    if identity_ok:
        id_json_path = cp_dir / "identity.json"
        if id_json_path.exists():
            identity["skills_sync_ok"] = skills_sync_ok
            id_json_path.write_text(json.dumps(identity, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    health = collect_health()
    health["installed_skills"] = installed_skills
    health["runner_version"] = RUNNER_VERSION
    if identity_ok and identity.get("role_version"):
        health["synced_role_version"] = int(identity["role_version"])
    if handover_synced and identity.get("handover_synced_version"):
        health["handover_synced_version"] = int(identity["handover_synced_version"])
    hb_status, hb_resp = http_json("POST", f"{base_url}/api/edge/heartbeat", token, health)
    if hb_status >= 400:
        print(json.dumps({"ok": False, "stage": "heartbeat", "status": hb_status, "resp": hb_resp}, ensure_ascii=False))
        return 1

    cursor_path = cp_dir / "inbox_cursor.json"
    since_msg_id = 0
    if cursor_path.exists():
        try:
            since_msg_id = int(json.loads(cursor_path.read_text(encoding="utf-8")).get("last_message_id") or 0)
        except Exception:
            since_msg_id = 0

    inbox_path = cp_dir / "inbox.json"
    existing_inbox: list[dict] = []
    if inbox_path.exists():
        try:
            existing_inbox = json.loads(inbox_path.read_text(encoding="utf-8"))
        except Exception:
            existing_inbox = []
    by_id = {m.get("id"): m for m in existing_inbox if isinstance(m, dict) and m.get("id") is not None}

    local_role_ver = int(identity["role_version"]) if (identity_ok and identity.get("role_version")) else None
    leased_task = None
    total_new = 0
    for _ in range(20):
        poll_payload = {
            "since_message_id": since_msg_id,
            "ack_message_id": since_msg_id,
            "claim_task": identity_ok,
            "local_role_version": local_role_ver,
            "runner_version": RUNNER_VERSION,
        }
        poll_status, poll_resp = http_json("POST", f"{base_url}/api/edge/poll", token, poll_payload)
        if poll_status == 410:
            print(json.dumps({"ok": True, "voided": True, "resp": poll_resp}, ensure_ascii=False))
            return 0
        if poll_status >= 400:
            print(json.dumps({"ok": False, "stage": "poll", "status": poll_status, "resp": poll_resp}, ensure_ascii=False))
            return 1
        if leased_task is None:
            leased_task = poll_resp.get("task")
        page_msgs = poll_resp.get("inbox", [])
        if not page_msgs:
            break
        for m in page_msgs:
            if isinstance(m, dict) and m.get("id") is not None:
                by_id[m["id"]] = m
        total_new += len(page_msgs)
        _save_inbox_with_date_archive(cp_dir, by_id)
        # Advance cursor ONLY to the last message actually received & persisted to disk!
        since_msg_id = max(since_msg_id, max(int(m.get("id") or 0) for m in page_msgs if isinstance(m, dict)))
        cursor_path.write_text(json.dumps({"last_message_id": since_msg_id}, indent=2) + "\n", encoding="utf-8")
        if not poll_resp.get("has_more"):
            break

    print(
        json.dumps(
            {
                "ok": True,
                "runner_version": RUNNER_VERSION,
                "node_id": hb_resp.get("node_id"),
                "role": identity.get("role"),
                "role_version": identity.get("role_version"),
                "current_master_id": identity.get("current_master_id"),
                "identity_ok": identity_ok,
                "identity_changed": identity_changed,
                "handover_synced": handover_synced,
                "skills_sync_ok": skills_sync_ok,
                "skills_synced": len(installed_skills),
                "skills_archived": archived_skills,
                "task": leased_task,
                "inbox_count": total_new,
                "latest_message_id": since_msg_id,
            },
            ensure_ascii=False,
        )
    )
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Muse Control Plane Pure Pull V1.2 Edge Runner")
    parser.add_argument("--once", action="store_true", help="Run a single heartbeat + poll cycle")
    parser.add_argument("--cp-dir", default=str(DEFAULT_CP_DIR), help="Control plane config dir")
    parser.add_argument("--url", default=None, help="Control plane base URL")
    parser.add_argument("--upload", default=None, help="Path to deliverable file for direct Drive or 20MB chunked upload")
    parser.add_argument("--download", default=None, help="Google Drive file_id or URL to download directly")
    parser.add_argument("--out", default=None, help="Output file path for --download")
    parser.add_argument("--task-id", default=None, help="Task ID for upload")
    parser.add_argument("--attempt-id", default=None, help="Attempt ID for upload")
    parser.add_argument("--ack-identity", nargs="?", const=0, type=int, default=None, help="Confirm identity version loaded by Muse")
    parser.add_argument("--ack-note", default=None, help="Optional note for --ack-identity")
    parser.add_argument("--self-update", action="store_true", help="Download and replace local cp_runner.py from control plane")
    args = parser.parse_args()

    cp_dir = Path(args.cp_dir)
    token = read_token(cp_dir)
    base_url = read_base_url(cp_dir, args.url)

    if args.self_update:
        res = self_update_runner(base_url, token)
        print(json.dumps(res, ensure_ascii=False))
        return 0

    if args.ack_identity is not None:
        ver = args.ack_identity if args.ack_identity > 0 else None
        res = ack_identity(base_url, token, cp_dir, ver, args.ack_note)
        print(json.dumps(res, ensure_ascii=False))
        return 0

    if args.download:
        if not args.out:
            print("ERROR: --download requires --out <path>", file=sys.stderr)
            return 2
        res = direct_download_from_gdrive(base_url, token, args.download, Path(args.out))
        print(json.dumps(res, ensure_ascii=False))
        return 0

    if args.upload:
        if not args.task_id or not args.attempt_id:
            print("ERROR: --upload requires --task-id and --attempt-id", file=sys.stderr)
            return 2
        res = upload_file_resumable(base_url, token, Path(args.upload), args.task_id, args.attempt_id)
        print(json.dumps(res, ensure_ascii=False))
        return 0

    DEFAULT_LOCK_FILE.parent.mkdir(parents=True, exist_ok=True)
    with DEFAULT_LOCK_FILE.open("w") as lock_fp:
        try:
            fcntl.flock(lock_fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print(json.dumps({"ok": True, "skipped": "another cp_runner instance is active"}))
            return 0
        return run_once(base_url, token, cp_dir)


if __name__ == "__main__":
    sys.exit(main())
