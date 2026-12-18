from __future__ import annotations

import hashlib
import json
import logging
import re
import secrets
import time
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from ..auth import require_node
from ..config import ADMIN_NAME, EDGE_RUNNER_PATH, UPLOAD_CHUNK_BYTES, UPLOADS_DIR
from ..db import db_session, local_now_str, utc_now_iso
from ..events import event_bus
from ..identity import (
    CURRENT_RUNNER_VERSION,
    build_identity_payload,
    build_master_handover_snapshot,
    compute_skill_sync,
    get_current_master,
    get_org_version,
    log_review_tile_audit,
    node_role_key,
    pick_active_reviewer,
    stage_filter_for_role,
    sync_master_work_state,
    sync_node_work_state,
)
from .storage import is_gdrive_authorized, upload_file_to_gdrive
from .tasks import (
    drama_match_key,
    execute_force_start_task,
    execute_pass_review_tile,
    execute_reassign_review_tile,
    execute_rework_review_tile,
    execute_void_review_tile,
    normalize_drive_url,
    serialize_task,
    serialize_tile,
    serialize_tile_audit_log,
    validate_final_deliverable,
)

logger = logging.getLogger("muse.edge")
router = APIRouter(tags=["edge"])


@router.get("/edge/cp_runner.py", response_class=PlainTextResponse)
def download_edge_runner(_node=Depends(require_node)):
    """Bearer-authenticated edge script distribution for onboarding new Muse nodes."""
    if not EDGE_RUNNER_PATH.exists():
        raise HTTPException(status_code=500, detail="cp_runner.py not found on server")
    return PlainTextResponse(
        content=EDGE_RUNNER_PATH.read_text(encoding="utf-8"),
        media_type="text/x-python",
    )


def _node_role_key(node: dict) -> str:
    if node.get("column_name") == "master" or node.get("role") == "master":
        return "master"
    if node.get("column_name") == "review" or node.get("role") == "review":
        return "review"
    if node.get("role_label") == "供料":
        return "supply"
    return "edit"


def _skill_matches_role(target_roles: str | None, role_key: str) -> bool:
    raw = (target_roles or "all").strip().lower()
    if raw == "none":
        return False
    if not raw or raw == "all":
        return True
    parts = {p.strip() for p in raw.split(",") if p.strip()}
    return "all" in parts or role_key in parts


@router.get("/api/edge/skills")
def edge_list_skills(node=Depends(require_node)):
    """Returns all Skill docs applicable to this Muse node's role with SHA-256 checksums."""
    role_key = _node_role_key(node)
    with db_session(write=False) as conn:
        rows = conn.execute("SELECT slug, title, target_roles, version, content, updated_at FROM docs WHERE kind='skill' ORDER BY slug").fetchall()
    skills = []
    for r in rows:
        if not _skill_matches_role(r["target_roles"], role_key):
            continue
        content = r["content"] or ""
        sha = hashlib.sha256(content.encode("utf-8")).hexdigest()
        skills.append(
            {
                "slug": r["slug"],
                "title": r["title"],
                "version": r["version"],
                "sha256": sha,
                "content": content,
                "updated_at": r["updated_at"],
            }
        )
    all_managed_slugs = [r["slug"] for r in rows]
    return {"ok": True, "node_id": node["id"], "role": role_key, "skills": skills, "all_managed_slugs": all_managed_slugs}


@router.get("/api/edge/identity")
def edge_get_identity(node=Depends(require_node)):
    """Return authoritative identity profile, current_master_id, role_version, and IDENTITY.md.
    Note: does NOT mark synced_role_version here; Runner reports synced_role_version in heartbeat AFTER writing disk files.
    """
    nid = node["id"]
    with db_session(write=False) as conn:
        fresh_node = conn.execute("SELECT * FROM nodes WHERE id=?", (nid,)).fetchone()
        payload = build_identity_payload(conn, fresh_node)
    return payload


class IdentityAckRequest(BaseModel):
    role_version: int
    runner_version: str | None = None
    handover_synced_version: int | None = None
    note: str | None = None


@router.post("/api/edge/identity/ack")
def edge_ack_identity(body: IdentityAckRequest, node=Depends(require_node)):
    """Confirm that the Muse agent has loaded and accepted its exact current identity/role_version."""
    nid = node["id"]
    now_utc = utc_now_iso()
    now_local = local_now_str()
    with db_session(write=True) as conn:
        fresh = conn.execute("SELECT * FROM nodes WHERE id=?", (nid,)).fetchone()
        org_ver = get_org_version(conn)
        expected_ver = max(int(fresh["role_version"] or 1), org_ver)
        if body.role_version != expected_ver:
            raise HTTPException(
                status_code=409,
                detail=f"IDENTITY_VERSION_MISMATCH: 当前要求确认 v{expected_ver}，你提交的是 v{body.role_version}，请先运行 --once 拉取最新身份",
            )
        role_label = fresh["role_label"]
        is_master = fresh["column_name"] == "master" or fresh["role"] == "master"
        effective_handover_ver = max(
            int(fresh["handover_synced_version"] or 0),
            int(body.handover_synced_version or 0),
        )
        if is_master and effective_handover_ver < expected_ver:
            raise HTTPException(
                status_code=409,
                detail=f"HANDOVER_SNAPSHOT_REQUIRED: 主脑尚未成功同步最新交接快照 (handover.json v{expected_ver})，请先成功运行 --once 拉取快照后再确认接管",
            )
        if is_master:
            skill_docs = [
                dict(r)
                for r in conn.execute("SELECT slug, title, target_roles, version, content FROM docs WHERE kind='skill' ORDER BY slug").fetchall()
            ]
            sk_sync = compute_skill_sync(dict(fresh), skill_docs)
            if sk_sync["missing"] > 0 or sk_sync["outdated"] > 0:
                raise HTTPException(
                    status_code=409,
                    detail=f"MASTER_SKILLS_INCOMPLETE: 主脑必需 Skill 尚未同步完整（缺 {sk_sync['missing']} 项，待更新 {sk_sync['outdated']} 项），请先同步最新 Skill 后再确认接管",
                )
        prev_acked = int(fresh["acked_role_version"] or 0)
        is_new_ack = body.role_version > prev_acked
        conn.execute(
            """
            UPDATE nodes
               SET synced_role_version = MAX(synced_role_version, ?),
                   handover_synced_version = MAX(handover_synced_version, ?),
                   acked_role_version = MAX(acked_role_version, ?),
                   identity_acked_at = ?,
                   runner_version = COALESCE(?, runner_version),
                   last_message_at = ?
             WHERE id = ?
            """,
            (body.role_version, effective_handover_ver, body.role_version, now_utc, body.runner_version, now_utc, nid),
        )
        # Only log a Delivery Center feed item when this ack genuinely advances acked_role_version;
        # prevents 2-minute cron loops from flooding delivery_feed with duplicate "已确认接管身份" spam.
        if is_new_ack:
            conn.execute(
                """
                INSERT INTO delivery_feed(dot_color, title, subtitle, tag, tag_color, tag_bg, category, from_muse_id, created_at)
                VALUES (?,?,?,?,?,?,?,?,?)
                """,
                (
                    "#10B981",
                    f"{nid}号 已确认接管「{role_label}」身份",
                    f"身份版本 v{body.role_version} 已加载生效" + (f" · {body.note}" if body.note else ""),
                    "已接管" if is_master else "已确认",
                    "#059669", "#D1FAE5", "done", nid, now_local,
                ),
            )
    if is_new_ack:
        event_bus.publish("state_changed", {"reason": "identity_acked", "node_id": nid, "role_version": body.role_version})
    return {"ok": True, "node_id": nid, "acked_role_version": body.role_version, "acked_at": now_utc}


@router.get("/api/edge/master/handover")
def edge_master_handover(node=Depends(require_node)):
    """Return full cluster handover snapshot for the current master node."""
    if node_role_key(node) != "master":
        raise HTTPException(status_code=403, detail="仅当前主脑节点可拉取主脑交接快照")
    with db_session(write=False) as conn:
        return build_master_handover_snapshot(conn)


class InstalledSkillItem(BaseModel):
    slug: str
    sha256: str
    version: int | None = None


class HeartbeatRequest(BaseModel):
    pid: int | None = None
    disk_free_gb: float = 42.0
    vm_uptime_min: int = 0
    work_ok: bool = True
    fresh_ok: bool = True
    progress: int | None = None
    current_task_title: str | None = None
    installed_skills: list[InstalledSkillItem] | None = None
    runner_version: str | None = None
    synced_role_version: int | None = None
    handover_synced_version: int | None = None


@router.post("/api/edge/heartbeat")
def edge_heartbeat(body: HeartbeatRequest, node=Depends(require_node)):
    now_utc = utc_now_iso()
    nid = node["id"]
    is_first_heartbeat = not bool(node.get("last_heartbeat_at"))
    installed_json = (
        json.dumps([s.model_dump() for s in body.installed_skills], ensure_ascii=False)
        if body.installed_skills is not None
        else None
    )
    with db_session(write=True) as conn:
        # Always reflect the actual client calling /heartbeat:
        # - explicit runner_version (e.g. 'connector', '2.0.2') overwrites previous mode
        # - missing runner_version means a legacy pre-v2 cp_runner.py ('1.0.0'), even if previously 'connector'
        effective_rv = body.runner_version.strip() if (body.runner_version and body.runner_version.strip()) else "1.0.0"
        conn.execute(
            """
            UPDATE nodes
               SET poll_ok=1, poll_age_sec=0, work_ok=?, pid=?, fresh_ok=?,
                   disk_free_gb=?, vm_uptime_min=?, last_heartbeat_at=?,
                   installed_skills_json=COALESCE(?, installed_skills_json),
                   runner_version=?,
                   synced_role_version=MAX(synced_role_version, COALESCE(?, 0)),
                   handover_synced_version=MAX(handover_synced_version, COALESCE(?, 0))
             WHERE id=?
            """,
            (
                1 if body.work_ok else 0,
                body.pid,
                1 if body.fresh_ok else 0,
                body.disk_free_gb,
                body.vm_uptime_min,
                now_utc,
                installed_json,
                effective_rv,
                body.synced_role_version,
                body.handover_synced_version,
                nid,
            ),
        )
        # If the node actually holds a running/uploading task and reported progress, propagate it to the task
        if body.progress is not None:
            clamped_prog = max(0, min(99, int(body.progress)))
            conn.execute(
                """
                UPDATE tasks
                   SET progress=?, updated_at=?
                 WHERE id=(
                     SELECT id FROM tasks
                      WHERE assigned_node_id=? AND status IN ('running','uploading')
                      ORDER BY updated_at DESC LIMIT 1
                 )
                """,
                (clamped_prog, local_now_str(), nid),
            )
        # Ground-truth work state: only 'working' when genuinely holding an active task / review tile (or master coordinating active work)
        sync_node_work_state(conn, nid)
        master = get_current_master(conn)
        master_id = master["id"] if master else ADMIN_NAME
        master_label = f"{master_id} · 主脑" if master else f"{ADMIN_NAME} · 指挥官"
        org_ver = get_org_version(conn)
        fresh = conn.execute("SELECT role_version FROM nodes WHERE id=?", (nid,)).fetchone()
        role_ver = max(int(fresh["role_version"] or 1), org_ver)

        if is_first_heartbeat:
            conn.execute(
                """
                INSERT INTO messages(from_id, from_label, to_id, to_label, kind, kind_label, content, attachment, created_at)
                VALUES (?,?,?,?,?,?,?,?,?)
                """,
                (
                    nid, f"{nid} · {node['role_label']}", master_id, master_label,
                    "deliver", "入驻首报",
                    "已完成 /home/hatch/cp/token 绑定与 2 分钟平台侧 cron 挂载，首次 --once 心跳已通过，随时可从 Pure Pull 队列领单。",
                    f"ONBOARDED · {node.get('token_preview') or ''}",
                    local_now_str(),
                ),
            )
            conn.execute(
                """
                INSERT INTO delivery_feed(dot_color, title, subtitle, tag, tag_color, tag_bg, category, from_muse_id, created_at)
                VALUES (?,?,?,?,?,?,?,?,?)
                """,
                (
                    node["accent_color"], f"{nid}号 Muse 首次报到上线",
                    f"{node['role_label']} · 心跳绿灯已点亮",
                    "新节点上线", "#059669", "#D1FAE5", "done", nid, local_now_str(),
                ),
            )

    event_bus.publish("node_heartbeat", {"node_id": nid, "first": is_first_heartbeat})
    return {
        "ok": True,
        "node_id": nid,
        "first_heartbeat": is_first_heartbeat,
        "role_version": role_ver,
        "current_master_id": master["id"] if master else None,
        "latest_runner_version": CURRENT_RUNNER_VERSION,
        "ts": now_utc,
    }


class PollRequest(BaseModel):
    since_message_id: int = 0
    ack_message_id: int | None = None
    claim_task: bool = True
    local_role_version: int | None = None
    runner_version: str | None = None
    start_task_id: str | None = None


@router.post("/api/edge/poll")
def edge_poll(body: PollRequest | None = None, node=Depends(require_node)):
    """Pure Pull V1.2 atomic task lease + cursor-based inbox delivery."""
    nid = node["id"]
    since_msg_id = body.since_message_id if body else 0
    ack_msg_id = body.ack_message_id if (body and body.ack_message_id is not None and body.ack_message_id >= 0) else None
    allow_claim = body.claim_task if body else True
    local_role_ver = body.local_role_version if body else None
    poll_rv = (body.runner_version or "").strip() if (body and body.runner_version) else ""
    now_local = local_now_str()
    now_utc = utc_now_iso()
    with db_session(write=True) as conn:
        # Re-read authoritative node role INSIDE write transaction to prevent concurrent handover race
        fresh_node = conn.execute("SELECT * FROM nodes WHERE id=?", (nid,)).fetchone()
        if not fresh_node or fresh_node["disabled"]:
            raise HTTPException(status_code=403, detail="节点已被停用或不存在")

        role_key = node_role_key(fresh_node)
        is_master = role_key == "master"
        # Refresh liveness on every poll so connector-only Muse nodes (without /heartbeat) stay online.
        # - If caller explicitly declares runner_version (e.g. cp_runner.py sending "2.0.2"), preserve/update it.
        # - Otherwise, only tag 'connector' when polling with connector signature (claim_task=False & no local_role_version)
        #   on an empty or legacy '1.0.0' node — NEVER overwrite a known 2.x Runner on a transient 503!
        is_connector_poll = (not poll_rv) and (not allow_claim) and (local_role_ver is None)
        update_poll_since = (body is not None) and (since_msg_id > 0 or int(fresh_node["last_poll_since_id"] or 0) == 0)
        next_poll_since = since_msg_id if update_poll_since else int(fresh_node["last_poll_since_id"] or 0)
        next_ack_id = ack_msg_id if ack_msg_id is not None else int(fresh_node["ack_message_id"] or 0)
        next_ack_at = now_utc if (ack_msg_id is not None or update_poll_since) else fresh_node["last_ack_at"]
        conn.execute(
            """
            UPDATE nodes
               SET last_poll_at=?, poll_ok=1, poll_age_sec=0,
                   last_poll_since_id=?, ack_message_id=?, last_ack_at=?,
                   runner_version=CASE
                       WHEN ? != '' THEN ?
                       WHEN ? = 1 AND COALESCE(runner_version, '') IN ('', '1.0.0', 'connector') THEN 'connector'
                       WHEN COALESCE(runner_version, '') = '' THEN 'connector'
                       ELSE runner_version
                   END
             WHERE id=?
            """,
            (
                now_utc,
                next_poll_since,
                next_ack_id,
                next_ack_at,
                poll_rv,
                poll_rv,
                1 if is_connector_poll else 0,
                nid,
            ),
        )
        org_ver = get_org_version(conn)
        expected_ver = max(int(fresh_node["role_version"] or 1), org_ver)
        synced_ver = int(fresh_node["synced_role_version"] or 0)

        # Backend identity-sync gate: refuse claiming NEW tasks if runner reported identity sync failure
        # or if node's local/synced identity version lags behind authoritative expected_ver!
        identity_synced_ok = True
        if not allow_claim:
            identity_synced_ok = False
        elif local_role_ver is not None and local_role_ver < expected_ver:
            identity_synced_ok = False
        elif (fresh_node["runner_version"] or "").strip() and synced_ver < expected_ver:
            identity_synced_ok = False

        # 0. Optional explicit start_task_id fallback via JSON-body /poll (avoids body-less /start client hangs)
        started_task = None
        start_task_error = None
        req_start_tid = (body.start_task_id or "").strip() if (body and body.start_task_id) else ""
        if req_start_tid and not is_master:
            st_row = conn.execute("SELECT * FROM tasks WHERE id=?", (req_start_tid,)).fetchone()
            allowed_stages = stage_filter_for_role(role_key)
            if not st_row:
                start_task_error = f"任务 {req_start_tid} 不存在"
            elif st_row["status"] == "voided":
                start_task_error = "TASK_VOIDED: 该任务已作废"
            elif st_row["status"] == "done":
                start_task_error = "该任务已完成"
            elif st_row["stage"] not in allowed_stages:
                start_task_error = f"当前岗位不可承接 {st_row['stage']} 阶段任务"
            elif st_row["assigned_node_id"] and st_row["assigned_node_id"] != nid:
                start_task_error = f"该任务已定向指派给 {st_row['assigned_node_id']} 号"
            elif st_row["status"] in ("running", "uploading", "pending_review") and st_row["assigned_node_id"] == nid:
                att_id = st_row["attempt_id"] or f"att_{secrets.token_hex(5)}"
                if not st_row["attempt_id"]:
                    conn.execute("UPDATE tasks SET attempt_id=?, updated_at=? WHERE id=?", (att_id, now_local, req_start_tid))
                sync_node_work_state(conn, nid)
                sync_master_work_state(conn)
                st_updated = conn.execute("SELECT * FROM tasks WHERE id=?", (req_start_tid,)).fetchone()
                started_task = {
                    "ok": True,
                    "already_started": True,
                    "task_id": req_start_tid,
                    "attempt_id": att_id,
                    "task": serialize_task(st_updated),
                }
            elif st_row["status"] == "queued":
                att_id = f"att_{secrets.token_hex(5)}"
                run_lbl = "供料准备中" if st_row["stage"] == "deliver" else "审片中" if st_row["stage"] == "review" else "制作中"
                cur_st = conn.execute(
                    """
                    UPDATE tasks
                       SET assigned_node_id=?, status='running', status_label=?,
                           progress=MAX(progress, 5), attempt_id=?, updated_at=?
                     WHERE id=? AND status='queued'
                    """,
                    (nid, run_lbl, att_id, now_local, req_start_tid),
                )
                if cur_st.rowcount > 0:
                    sync_node_work_state(conn, nid)
                    sync_master_work_state(conn)
                    st_updated = conn.execute("SELECT * FROM tasks WHERE id=?", (req_start_tid,)).fetchone()
                    started_task = {
                        "ok": True,
                        "already_started": False,
                        "task_id": req_start_tid,
                        "attempt_id": att_id,
                        "task": serialize_task(st_updated),
                    }
                else:
                    start_task_error = "任务状态已变更，请重查"
            else:
                start_task_error = f"任务当前状态为 {st_row['status']}，不可领取"

        # 1. Check if node already holds an active running task
        active = conn.execute(
            "SELECT * FROM tasks WHERE assigned_node_id=? AND status IN ('running','uploading') ORDER BY updated_at DESC LIMIT 1",
            (nid,),
        ).fetchone()

        leased_task = None
        if active and not is_master:
            leased_task = dict(active)
        elif not is_master and identity_synced_ok:
            # 2. Unified role-to-stage filter
            stage_filter = stage_filter_for_role(role_key)
            if stage_filter:
                placeholders = ",".join("?" for _ in stage_filter)
                candidate = conn.execute(
                    f"""
                    SELECT * FROM tasks
                     WHERE status='queued'
                       AND (assigned_node_id=? OR assigned_node_id='')
                       AND stage IN ({placeholders})
                     ORDER BY (assigned_node_id=?) DESC, created_at ASC
                     LIMIT 1
                    """,
                    (nid, *stage_filter, nid),
                ).fetchone()
                if candidate:
                    attempt_id = f"att_{secrets.token_hex(5)}"
                    conn.execute(
                        """
                        UPDATE tasks
                           SET assigned_node_id=?, status='running', status_label='制作中',
                               progress=MAX(progress, 5), attempt_id=?, updated_at=?
                         WHERE id=? AND status='queued'
                        """,
                        (nid, attempt_id, now_local, candidate["id"]),
                    )
                    sync_node_work_state(conn, nid)
                    sync_master_work_state(conn)
                    leased_task = dict(conn.execute("SELECT * FROM tasks WHERE id=?", (candidate["id"],)).fetchone())

        # 3. Cursor-based paginated inbox: advance cursor ONLY to the last actually returned message!
        page_size = 50
        if since_msg_id > 0:
            fetched = conn.execute(
                "SELECT * FROM messages WHERE to_id IN (?, 'ALL') AND id > ? ORDER BY id ASC LIMIT ?",
                (nid, since_msg_id, page_size + 1),
            ).fetchall()
            has_more = len(fetched) > page_size
            inbox_rows = fetched[:page_size]
            next_cursor_id = int(inbox_rows[-1]["id"]) if inbox_rows else since_msg_id
        else:
            fetched = conn.execute(
                "SELECT * FROM messages WHERE to_id IN (?, 'ALL') ORDER BY id ASC LIMIT ?",
                (nid, page_size + 1),
            ).fetchall()
            has_more = len(fetched) > page_size
            inbox_rows = fetched[:page_size]
            next_cursor_id = int(inbox_rows[-1]["id"]) if inbox_rows else 0

        master = get_current_master(conn)
        org_ver = get_org_version(conn)
        server_latest_message_id = int(
            conn.execute(
                "SELECT COALESCE(MAX(id), 0) AS m FROM messages WHERE to_id IN (?, 'ALL')",
                (nid,),
            ).fetchone()["m"]
        )
        unread_remaining = int(
            conn.execute(
                "SELECT COUNT(*) AS c FROM messages WHERE to_id IN (?, 'ALL') AND id > ?",
                (nid, next_cursor_id),
            ).fetchone()["c"]
        )

    inbox_items = [dict(r) for r in inbox_rows]
    event_bus.publish("node_heartbeat", {"node_id": nid, "via": "poll"})
    if leased_task:
        event_bus.publish("task_updated", {"task_id": leased_task["id"], "node_id": nid})
    elif started_task:
        event_bus.publish("task_updated", {"task_id": started_task["task_id"], "node_id": nid})
    resp_payload = {
        "ok": True,
        "node_id": nid,
        "role": role_key,
        "current_master_id": master["id"] if master else None,
        "org_version": org_ver,
        "task": leased_task,
        "inbox": inbox_items,
        "messages": inbox_items,
        "next_cursor_id": next_cursor_id,
        "server_latest_message_id": server_latest_message_id,
        "unread_remaining": unread_remaining,
        "has_more": has_more,
    }
    if started_task is not None:
        resp_payload["started_task"] = started_task
    if start_task_error is not None:
        resp_payload["start_task_error"] = start_task_error
    return resp_payload


STAGE_LABELS = {
    "edit": "剪辑制作",
    "render": "渲染压制",
    "deliver": "供料准备",
    "review": "审片质检",
}


class CreateEdgeTaskRequest(BaseModel):
    drama: str
    ep: str = ""
    cid: str = ""
    region: str = "美区"
    stage: Literal["edit", "render", "deliver", "review"] = "edit"
    assigned_node_id: str = ""
    remark: str = ""
    notify_message: bool = True


class UpdateTaskProgressRequest(BaseModel):
    attempt_id: str | None = None
    progress: int | None = None
    progress_percent: int | None = None
    stage_label: str | None = None
    status: Literal["running", "uploading"] | None = None
    note: str | None = None


class EdgePassTileRequest(BaseModel):
    date: str | None = None
    account: str | None = None
    drama: str | None = None
    ep: str | None = None
    cover_link: str = ""
    cover_url: str = ""
    drive_link: str = ""
    drive_url: str = ""
    caption_text: str = ""
    caption: str = ""
    note: str = ""
    review_note: str = ""
    create_manual_task: bool = True


class EdgeReworkTileRequest(BaseModel):
    reason: str = ""


class EdgeVoidTileRequest(BaseModel):
    reason: str = ""


class EdgeReassignTileRequest(BaseModel):
    reviewer_id: str
    reason: str = ""


@router.get("/api/edge/tasks")
def edge_list_tasks(
    status: str | None = Query(default=None),
    mine: bool = Query(default=False),
    limit: int = Query(default=60, ge=1, le=200),
    node=Depends(require_node),
):
    """List real production tasks and active review tiles visible to this Muse node."""
    nid = node["id"]
    role_key = node_role_key(node)
    statuses = [s.strip() for s in (status or "").split(",") if s.strip()]
    with db_session(write=False) as conn:
        clauses: list[str] = []
        params: list = []
        if statuses:
            placeholders = ",".join("?" for _ in statuses)
            clauses.append(f"status IN ({placeholders})")
            params.extend(statuses)
        else:
            clauses.append("status NOT IN ('voided')")
        if mine and role_key != "master":
            stages = stage_filter_for_role(role_key)
            if stages:
                stage_ph = ",".join("?" for _ in stages)
                clauses.append(f"(assigned_node_id=? OR (assigned_node_id='' AND status='queued' AND stage IN ({stage_ph})))")
                params.extend([nid, *stages])
            else:
                clauses.append("assigned_node_id=?")
                params.append(nid)
        where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        task_rows = conn.execute(
            f"SELECT * FROM tasks {where_sql} ORDER BY updated_at DESC LIMIT ?",
            (*params, limit),
        ).fetchall()

        if mine and role_key == "review":
            tile_rows = conn.execute(
                "SELECT * FROM review_tiles WHERE status != 'passed' AND (reviewer_id=? OR status='waiting') ORDER BY slot_index",
                (nid,),
            ).fetchall()
        else:
            tile_rows = conn.execute(
                "SELECT * FROM review_tiles WHERE status != 'passed' ORDER BY slot_index"
            ).fetchall()

    return {
        "ok": True,
        "node_id": nid,
        "role": role_key,
        "tasks": [serialize_task(r) for r in task_rows],
        "review_tiles": [serialize_tile(r) for r in tile_rows],
    }


@router.post("/api/edge/tasks")
def edge_create_task(body: CreateEdgeTaskRequest, node=Depends(require_node)):
    """Master-only endpoint to create and dispatch a real production task into the control-plane queue."""
    nid = node["id"]
    if node_role_key(node) != "master":
        raise HTTPException(status_code=403, detail="仅当前主脑节点可创建并派发生产任务")

    drama_base = body.drama.strip()
    if not drama_base:
        raise HTTPException(status_code=400, detail="drama（剧名）不能为空")
    ep_clean = body.ep.strip()
    full_drama = drama_base
    if ep_clean and ep_clean.lower() not in drama_base.lower():
        full_drama = f"{drama_base} {ep_clean}"

    assigned = body.assigned_node_id.strip()
    stage = body.stage
    stage_label = STAGE_LABELS.get(stage, "剪辑制作")
    now_local = local_now_str()
    task_id = f"T-{secrets.token_hex(4)}"
    slug_core = re.sub(r"[^a-z0-9]+", "_", full_drama.lower()).strip("_")[:32] or "task"
    slug = f"{slug_core}_{task_id.lower()}"
    remark = body.remark.strip()

    with db_session(write=True) as conn:
        target_label = "公共队列"
        if assigned:
            target = conn.execute("SELECT * FROM nodes WHERE id=?", (assigned,)).fetchone()
            if not target:
                raise HTTPException(status_code=404, detail=f"目标节点 {assigned} 不存在")
            if target["disabled"]:
                raise HTTPException(status_code=400, detail=f"目标节点 {assigned} 已停用，无法派单")
            target_role = node_role_key(target)
            if target_role == "master":
                raise HTTPException(status_code=400, detail="主脑默认不领取普通生产单，请派发给对应岗位成员")
            allowed_stages = stage_filter_for_role(target_role)
            if stage not in allowed_stages:
                raise HTTPException(
                    status_code=400,
                    detail=f"节点 {assigned} 当前岗位为 {target['role_label']}，仅可承接 {list(allowed_stages)} 阶段任务，与 stage={stage} 不匹配",
                )
            target_label = target["name"]

        conn.execute(
            """
            INSERT INTO tasks(
                id, slug, drama, cid, region, stage, stage_label,
                assigned_node_id, status, status_label, progress,
                attempt_id, sha256_verified, drive_url, remark, created_at, updated_at
            ) VALUES (?,?,?,?,?,?,?,?,'queued','待领队列',0,NULL,0,'',?,?,?)
            """,
            (
                task_id,
                slug,
                full_drama,
                body.cid.strip(),
                body.region.strip() or "美区",
                stage,
                stage_label,
                assigned,
                remark,
                now_local,
                now_local,
            ),
        )
        conn.execute(
            """
            INSERT INTO delivery_feed(dot_color, title, subtitle, tag, tag_color, tag_bg, category, from_muse_id, task_id, created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?)
            """,
            (
                node["accent_color"],
                f"{nid}号 派单：{full_drama}",
                f"{stage_label} → {target_label}" + (f" · {remark[:40]}" if remark else ""),
                "已派单",
                "#2563EB",
                "#DBEAFE",
                "upload",
                nid,
                task_id,
                now_local,
            ),
        )
        if body.notify_message and assigned:
            dispatch_text = (
                f"【生产派单 {task_id}】剧目：{full_drama}（{stage_label}）。"
                + (f"要求：{remark}。" if remark else "")
                + f"开始制作时请调 POST /api/edge/tasks/{task_id}/start 领单，制作中可上报 /progress，完成后调 /submit 提交。"
            )
            conn.execute(
                """
                INSERT INTO messages(from_id, from_label, to_id, to_label, kind, kind_label, drama, task_id, content, created_at)
                VALUES (?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    nid,
                    node["name"],
                    assigned,
                    target_label,
                    "dispatch",
                    "任务派单",
                    full_drama,
                    task_id,
                    dispatch_text,
                    now_local,
                ),
            )
        sync_master_work_state(conn)
        created_row = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()

    event_bus.publish("task_updated", {"task_id": task_id, "action": "created", "assigned_node_id": assigned})
    if body.notify_message and assigned:
        event_bus.publish("message_created", {"from_id": nid, "to_id": assigned, "task_id": task_id})
    return {"ok": True, "task": serialize_task(created_row)}


@router.get("/api/edge/tasks/{task_id}")
def edge_get_task(task_id: str, node=Depends(require_node)):
    """Read single task status & attempt_id cleanly (ideal for timeout recovery / idempotency check)."""
    with db_session(write=False) as conn:
        task = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        if not task:
            raise HTTPException(status_code=404, detail="任务不存在")
        tiles = conn.execute(
            "SELECT * FROM review_tiles WHERE task_id=? AND status != 'passed' ORDER BY slot_index",
            (task_id,),
        ).fetchall()
    return {
        "ok": True,
        "task": serialize_task(task),
        "review_tiles": [serialize_tile(r) for r in tiles],
    }


@router.post("/api/edge/tasks/{task_id}/start")
def edge_start_task(task_id: str, node=Depends(require_node)):
    """Explicitly claim/start a queued production task (idempotent across retries/timeouts)."""
    t0 = time.monotonic()
    nid = node["id"]
    now_local = local_now_str()
    now_utc = utc_now_iso()
    with db_session(write=True) as conn:
        fresh_node = conn.execute("SELECT * FROM nodes WHERE id=?", (nid,)).fetchone()
        if not fresh_node or fresh_node["disabled"]:
            raise HTTPException(status_code=403, detail="节点已被停用或不存在")
        role_key = node_role_key(fresh_node)
        if role_key == "master":
            raise HTTPException(status_code=403, detail="主脑节点默认不领取普通生产任务")

        conn.execute("UPDATE nodes SET last_message_at=? WHERE id=?", (now_utc, nid))
        task = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        if not task:
            raise HTTPException(status_code=404, detail="任务不存在")
        if task["status"] == "voided":
            raise HTTPException(status_code=410, detail="TASK_VOIDED: 该任务已作废")
        if task["status"] == "done":
            raise HTTPException(status_code=409, detail="该任务已完成")

        allowed_stages = stage_filter_for_role(role_key)
        if task["stage"] not in allowed_stages:
            raise HTTPException(
                status_code=403,
                detail=f"当前岗位（{fresh_node['role_label']}）不可承接 {task['stage']} 阶段任务",
            )

        # Idempotent resume if already started (running/uploading/pending_review) by the same node — safe on retry after client timeout!
        if task["status"] in ("running", "uploading", "pending_review") and task["assigned_node_id"] == nid:
            attempt_id = task["attempt_id"] or f"att_{secrets.token_hex(5)}"
            if not task["attempt_id"]:
                conn.execute("UPDATE tasks SET attempt_id=?, updated_at=? WHERE id=?", (attempt_id, now_local, task_id))
            sync_node_work_state(conn, nid)
            sync_master_work_state(conn)
            updated = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
            logger.info(
                "[edge_start_task] idempotent node=%s task=%s status=%s attempt=%s elapsed=%.1fms",
                nid, task_id, task["status"], attempt_id, (time.monotonic() - t0) * 1000,
            )
            return {"ok": True, "already_started": True, "attempt_id": attempt_id, "task": serialize_task(updated)}

        if task["status"] != "queued":
            raise HTTPException(status_code=409, detail=f"任务当前状态为 {task['status']}，不可领取")
        if task["assigned_node_id"] and task["assigned_node_id"] != nid:
            raise HTTPException(status_code=409, detail=f"该任务已定向指派给 {task['assigned_node_id']} 号")

        attempt_id = f"att_{secrets.token_hex(5)}"
        running_label = "供料准备中" if task["stage"] == "deliver" else "审片中" if task["stage"] == "review" else "制作中"
        cur = conn.execute(
            """
            UPDATE tasks
               SET assigned_node_id=?, status='running', status_label=?,
                   progress=MAX(progress, 5), attempt_id=?, updated_at=?
             WHERE id=? AND status='queued'
            """,
            (nid, running_label, attempt_id, now_local, task_id),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=409, detail="任务已被其他节点抢先领取")

        sync_node_work_state(conn, nid)
        sync_master_work_state(conn)
        updated = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()

    logger.info(
        "[edge_start_task] claimed node=%s task=%s attempt=%s elapsed=%.1fms",
        nid, task_id, attempt_id, (time.monotonic() - t0) * 1000,
    )
    event_bus.publish("task_updated", {"task_id": task_id, "node_id": nid, "status": "running"})
    return {"ok": True, "already_started": False, "attempt_id": attempt_id, "task": serialize_task(updated)}


class EdgeForceStartTaskRequest(BaseModel):
    assigned_node_id: str | None = None
    reason: str = ""


@router.post("/api/edge/tasks/{task_id}/force-start")
def edge_force_start_task(
    task_id: str,
    body: EdgeForceStartTaskRequest | None = None,
    node=Depends(require_node),
):
    """Master-only fallback to force-start a queued task or mint attempt_id when an editor's /start call stalls."""
    if node_role_key(node) != "master":
        raise HTTPException(status_code=403, detail="仅当前主脑节点可调用强制开单/补发 attempt_id 兜底接口")
    req = body or EdgeForceStartTaskRequest()
    now_utc = utc_now_iso()
    with db_session(write=True) as conn:
        conn.execute("UPDATE nodes SET last_message_at=? WHERE id=?", (now_utc, node["id"]))
        result = execute_force_start_task(
            conn,
            task_id,
            assigned_node_id=req.assigned_node_id,
            actor_id=node["id"],
            actor_label=node["name"],
            reason=req.reason,
        )
    logger.info(
        "[edge_force_start_task] master=%s task=%s target=%s attempt=%s already=%s",
        node["id"], task_id, result["assigned_node_id"], result["attempt_id"], result["already_started"],
    )
    event_bus.publish("task_updated", {"task_id": task_id, "node_id": result["assigned_node_id"], "status": result["task"]["status"]})
    if not result["already_started"]:
        event_bus.publish("message_created", {"from_id": node["id"], "to_id": result["assigned_node_id"], "task_id": task_id})
    return result


@router.post("/api/edge/tasks/{task_id}/progress")
def edge_update_task_progress(task_id: str, body: UpdateTaskProgressRequest, node=Depends(require_node)):
    """Report live progress (0..99) or uploading state for an active task so the Dispatch Canvas animates live."""
    nid = node["id"]
    now_local = local_now_str()
    now_utc = utc_now_iso()
    raw_prog = body.progress if body.progress is not None else (body.progress_percent if body.progress_percent is not None else 10)
    clamped = max(0, min(99, int(raw_prog)))
    with db_session(write=True) as conn:
        conn.execute("UPDATE nodes SET last_message_at=? WHERE id=?", (now_utc, nid))
        task = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        if not task:
            raise HTTPException(status_code=404, detail="任务不存在")
        if task["status"] == "voided":
            raise HTTPException(status_code=410, detail="TASK_VOIDED: 该任务已作废")
        if task["assigned_node_id"] != nid:
            raise HTTPException(status_code=403, detail="仅当前负责节点可更新该任务进度")
        if body.attempt_id and task["attempt_id"] and task["attempt_id"] != body.attempt_id:
            raise HTTPException(status_code=409, detail="STALE_ATTEMPT: 任务执行批次已变更")
        if task["status"] not in ("running", "uploading"):
            raise HTTPException(status_code=409, detail=f"任务当前状态为 {task['status']}，请先 /start 后再报进度")

        next_status = body.status or task["status"]
        next_status_label = "上传中" if next_status == "uploading" else "制作中"
        next_stage_label = (body.stage_label or "").strip() or task["stage_label"]
        next_remark = body.note.strip() if body.note is not None else task["remark"]
        conn.execute(
            """
            UPDATE tasks
               SET status=?, status_label=?, stage_label=?, progress=?, remark=?, updated_at=?
             WHERE id=?
            """,
            (next_status, next_status_label, next_stage_label, clamped, next_remark, now_local, task_id),
        )
        sync_node_work_state(conn, nid)
        updated = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()

    event_bus.publish("task_updated", {"task_id": task_id, "node_id": nid, "progress": clamped})
    return {"ok": True, "task": serialize_task(updated)}


class SubmitTaskRequest(BaseModel):
    attempt_id: str
    drive_url: str = ""
    cover_url: str = ""
    cover_link: str = ""
    caption_text: str = ""
    caption: str = ""
    drama: str = ""
    ep: str = "合集"
    note: str = ""
    review_stage: Literal["draft", "final"] = "final"
    reviewer_id: str | None = None


@router.post("/api/edge/tasks/{task_id}/submit")
def edge_submit_task(task_id: str, body: SubmitTaskRequest, node=Depends(require_node)):
    """Submit draft or completed clip -> fenced by attempt_id, absorbs 410 VOIDED, auto-voids stale tiles on same task, lights up 10x10 review tile."""
    nid = node["id"]
    now_local = local_now_str()
    now_utc = utc_now_iso()
    is_draft = body.review_stage == "draft"
    submit_drive = normalize_drive_url(body.drive_url)
    submit_cover = normalize_drive_url(body.cover_url or body.cover_link)
    submit_caption = (body.caption_text or body.caption or "").strip()
    submit_drama_override = (body.drama or "").strip()
    assigned_reviewer: str | None = None
    with db_session(write=True) as conn:
        conn.execute("UPDATE nodes SET last_message_at=? WHERE id=?", (now_utc, nid))
        task = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if not task:
            raise HTTPException(status_code=404, detail="任务不存在")
        if task["status"] == "voided":
            raise HTTPException(status_code=410, detail="TASK_VOIDED: 该任务已作废，请立即丢弃本地结果")
        if task["assigned_node_id"] and task["assigned_node_id"] != nid:
            raise HTTPException(status_code=403, detail=f"该任务当前归属 {task['assigned_node_id']} 号，不可越权交片")
        if task["attempt_id"] and task["attempt_id"] != body.attempt_id:
            raise HTTPException(status_code=409, detail="STALE_ATTEMPT: 旧租约回执已被新派单覆盖")

        # Supply stage ('deliver') completes directly without entering the video review matrix
        if task["stage"] == "deliver":
            conn.execute(
                """
                UPDATE tasks
                   SET status='done', status_label='供料已齐套', progress=100,
                       drive_url=COALESCE(NULLIF(?,''), drive_url),
                       remark=COALESCE(NULLIF(?,''), remark), updated_at=?
                 WHERE id=?
                """,
                (submit_drive, body.note.strip(), now_local, task_id),
            )
            conn.execute(
                """
                INSERT INTO delivery_feed(dot_color, title, subtitle, tag, tag_color, tag_bg, category, from_muse_id, task_id, created_at)
                VALUES (?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    "#F59E0B",
                    f"{nid}号 供料齐套完成",
                    f"{task['drama']} · {body.note.strip() or '原片与字幕素材已就绪'}",
                    "已供料",
                    "#B45309",
                    "#FEF3C7",
                    "done",
                    nid,
                    task_id,
                    now_local,
                ),
            )
            sync_node_work_state(conn, nid)
            sync_master_work_state(conn)
            event_bus.publish("task_updated", {"task_id": task_id, "node_id": nid, "status": "done"})
            return {"ok": True, "task_id": task_id, "tile_id": None, "supply_done": True}

        tile_drama = submit_drama_override or task["drama"]
        effective_ep = body.ep

        # Hard HTTP 422 gate for FINAL clip submission BEFORE mutating DB:
        # requires non-empty file-link drive_url & cover_url (no /folders/), 3-line caption_text, and consistent batch ep.
        if not is_draft:
            eff_drive_in = submit_drive or (task["drive_url"] or "")
            eff_cover_in = submit_cover or (task["cover_url"] if "cover_url" in task.keys() else "")
            eff_caption_in = submit_caption or (task["caption_text"] if "caption_text" in task.keys() else "")
            submit_drive, _, submit_cover, submit_caption, effective_ep = validate_final_deliverable(
                raw_drama=tile_drama,
                raw_ep=body.ep,
                drive_url=eff_drive_in,
                cover_url=eff_cover_in,
                caption_text=eff_caption_in,
            )

        if is_draft:
            conn.execute(
                """
                UPDATE tasks
                   SET status='running', status_label='底稿初审中',
                       progress=MAX(progress, 25),
                       cover_url=COALESCE(NULLIF(?,''), cover_url),
                       caption_text=COALESCE(NULLIF(?,''), caption_text),
                       updated_at=?
                 WHERE id=?
                """,
                (submit_cover, submit_caption, now_local, task_id),
            )
        else:
            conn.execute(
                """
                UPDATE tasks
                   SET status='pending_review', status_label='待终审', progress=100,
                       drive_url=COALESCE(NULLIF(?,''), drive_url),
                       cover_url=COALESCE(NULLIF(?,''), cover_url),
                       caption_text=COALESCE(NULLIF(?,''), caption_text),
                       updated_at=?
                 WHERE id=?
                """,
                (submit_drive, submit_cover, submit_caption, now_local, task_id),
            )

        preferred_rev = (body.reviewer_id or "").strip() or None
        if preferred_rev:
            valid_pref = conn.execute(
                "SELECT 1 FROM nodes WHERE id=? AND disabled=0 AND column_name='review' AND role!='master'",
                (preferred_rev,),
            ).fetchone()
            if not valid_pref or preferred_rev == nid:
                preferred_rev = None

        # Auto-void any duplicate/stale old tiles on this same task_id so at most ONE active tile exists per task_id!
        all_existing = conn.execute(
            "SELECT * FROM review_tiles WHERE task_id=? AND status != 'passed' ORDER BY CASE WHEN review_stage='final' THEN 0 ELSE 1 END, updated_at DESC",
            (task_id,),
        ).fetchall()
        affected_old_reviewers = {r["reviewer_id"] for r in all_existing if r["reviewer_id"]}
        existing_tile = all_existing[0] if all_existing else None
        if len(all_existing) > 1:
            for stale in all_existing[1:]:
                log_review_tile_audit(
                    conn,
                    tile_id=stale["id"],
                    task_id=task_id,
                    drama=stale["drama"],
                    ep=stale["ep"],
                    review_stage=stale["review_stage"] or "final",
                    action="auto_voided",
                    actor_id=nid,
                    actor_label=node["name"],
                    from_status=stale["status"],
                    to_status="voided",
                    from_reviewer=stale["reviewer_id"] or "",
                    to_reviewer="",
                    reason=f"同任务 {task_id} 再次提交，自动清理重复旧方块",
                    source="edge_submit",
                    created_at=now_local,
                )
                conn.execute("DELETE FROM review_tiles WHERE id=?", (stale["id"],))

        prev_reviewer = existing_tile["reviewer_id"] if existing_tile else None
        tile_id = None
        if existing_tile:
            tile_id = existing_tile["id"]
            rev = preferred_rev or existing_tile["reviewer_id"]
            if rev:
                valid = conn.execute(
                    "SELECT 1 FROM nodes WHERE id=? AND disabled=0 AND column_name='review' AND role!='master'",
                    (rev,),
                ).fetchone()
                if not valid or rev == nid:
                    rev = None
            if not rev:
                rev = pick_active_reviewer(conn, prefer_slot=existing_tile["slot_index"], exclude_node_id=nid)
            assigned_reviewer = rev
            tile_status = "reviewing" if rev else "waiting"
            next_stage = "final" if (not is_draft or existing_tile["review_stage"] == "final") else "draft"
            conn.execute(
                """
                UPDATE review_tiles
                   SET status=?, review_stage=?, reviewer_id=?,
                       drama=COALESCE(NULLIF(?,''), drama),
                       ep=COALESCE(NULLIF(?,''), ep),
                       drive_url=COALESCE(NULLIF(?,''), drive_url),
                       cover_url=COALESCE(NULLIF(?,''), cover_url),
                       caption_text=COALESCE(NULLIF(?,''), caption_text),
                       updated_at=?
                 WHERE id=?
                """,
                (tile_status, next_stage, rev, tile_drama, effective_ep, submit_drive, submit_cover, submit_caption, now_local, tile_id),
            )
            log_review_tile_audit(
                conn,
                tile_id=tile_id,
                task_id=task_id,
                drama=tile_drama,
                ep=effective_ep or existing_tile["ep"],
                review_stage=next_stage,
                action="updated",
                actor_id=nid,
                actor_label=node["name"],
                from_status=existing_tile["status"],
                to_status=tile_status,
                from_reviewer=prev_reviewer or "",
                to_reviewer=rev or "",
                reason=f"节点 {nid} 重新提交{'底稿' if is_draft else '成片'}（stage: {existing_tile['review_stage'] or 'final'}->{next_stage}）",
                source="edge_submit",
                created_at=now_local,
            )
        else:
            used = {r["slot_index"] for r in conn.execute("SELECT slot_index FROM review_tiles WHERE status != 'passed'").fetchall()}
            free_slot = next((i for i in range(100) if i not in used), None)
            if free_slot is not None:
                active_review_count = int(
                    conn.execute(
                        "SELECT COUNT(*) AS c FROM review_tiles WHERE status IN ('reviewing','rework')"
                    ).fetchone()["c"]
                )
                reviewer_cnt = int(
                    conn.execute(
                        "SELECT COUNT(*) AS c FROM nodes WHERE disabled=0 AND column_name='review' AND role!='master'"
                    ).fetchone()["c"]
                )
                max_concurrent = max(3, reviewer_cnt * 3)
                reviewer_id = preferred_rev or (
                    pick_active_reviewer(conn, prefer_slot=free_slot, exclude_node_id=nid)
                    if active_review_count < max_concurrent
                    else None
                )
                assigned_reviewer = reviewer_id
                tile_status = "reviewing" if reviewer_id else "waiting"
                tile_id = f"rt-{secrets.token_hex(4)}"
                ep_val = effective_ep if (effective_ep and effective_ep != "合集") else ("底稿初审" if is_draft else effective_ep)
                conn.execute(
                    """
                    INSERT INTO review_tiles(id, slot_index, task_id, producer_id, reviewer_id, color, drama, ep, status, review_stage, drive_url, cover_url, caption_text, updated_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        tile_id, free_slot, task_id, nid, reviewer_id, node["accent_color"],
                        tile_drama, ep_val, tile_status, "draft" if is_draft else "final", submit_drive, submit_cover, submit_caption, now_local,
                    ),
                )
                log_review_tile_audit(
                    conn,
                    tile_id=tile_id,
                    task_id=task_id,
                    drama=tile_drama,
                    ep=ep_val,
                    review_stage="draft" if is_draft else "final",
                    action="created",
                    actor_id=nid,
                    actor_label=node["name"],
                    from_status="",
                    to_status=tile_status,
                    from_reviewer="",
                    to_reviewer=reviewer_id or "",
                    reason=f"节点 {nid} 提交{'底稿' if is_draft else '成片'}入待审池",
                    source="edge_submit",
                    created_at=now_local,
                )

        stage_cn = "底稿初审" if is_draft else "成片终审"
        reviewer_note = f"等待 {assigned_reviewer}号 {stage_cn}" if assigned_reviewer else "已入待审池排队"
        conn.execute(
            """
            INSERT INTO delivery_feed(dot_color, title, subtitle, tag, tag_color, tag_bg, category, from_muse_id, task_id, created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?)
            """,
            (
                "#0EA5E9" if is_draft else node["accent_color"],
                f"{nid}号 {'交底稿入初审池' if is_draft else '交片入待审池'}",
                f"{tile_drama} {effective_ep} · {reviewer_note}",
                "底稿初审" if is_draft else "待审核",
                "#0369A1" if is_draft else "#2563EB",
                "#E0F2FE" if is_draft else "#DBEAFE",
                "review",
                nid,
                task_id,
                now_local,
            ),
        )
        if assigned_reviewer and tile_id:
            rev_row = conn.execute("SELECT name FROM nodes WHERE id=?", (assigned_reviewer,)).fetchone()
            rev_label = rev_row["name"] if rev_row else f"{assigned_reviewer} · 审核"
            conn.execute(
                """
                INSERT INTO messages(from_id, from_label, to_id, to_label, kind, kind_label, drama, task_id, content, created_at)
                VALUES (?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    nid,
                    node["name"],
                    assigned_reviewer,
                    rev_label,
                    "deliver",
                    "底稿待审" if is_draft else "交片待审",
                    tile_drama,
                    task_id,
                    f"{'底稿' if is_draft else '成片'} {tile_drama} {effective_ep} 已交入待审池（tile_id={tile_id}, task_id={task_id}, stage={'draft' if is_draft else 'final'}"
                    + (f", drive={submit_drive}" if submit_drive else "")
                    + (f", cover={submit_cover}" if submit_cover else "")
                    + f"）。请审核后调 POST /api/edge/review-tiles/{tile_id}/pass 或 /rework。",
                    now_local,
                ),
            )

        sync_node_work_state(conn, nid)
        for old_rev in affected_old_reviewers:
            if old_rev and old_rev != assigned_reviewer:
                sync_node_work_state(conn, old_rev)
        if assigned_reviewer:
            sync_node_work_state(conn, assigned_reviewer)
        sync_master_work_state(conn)

    event_bus.publish("tile_updated", {"tile_id": tile_id, "task_id": task_id, "reviewer_id": assigned_reviewer, "review_stage": body.review_stage})
    event_bus.publish("task_updated", {"task_id": task_id, "node_id": nid, "status": "running" if is_draft else "pending_review"})
    return {
        "ok": True,
        "task_id": task_id,
        "tile_id": tile_id,
        "reviewer_id": assigned_reviewer,
        "review_stage": body.review_stage,
        "cover_url": submit_cover,
        "has_caption": bool(submit_caption),
    }


@router.get("/api/edge/review-tiles")
def edge_list_review_tiles(
    mine: bool = Query(default=False),
    node=Depends(require_node),
):
    """List active 10x10 review tiles for reviewer or master Muse nodes."""
    nid = node["id"]
    with db_session(write=False) as conn:
        if mine:
            rows = conn.execute(
                "SELECT * FROM review_tiles WHERE status != 'passed' AND (reviewer_id=? OR status='waiting') ORDER BY slot_index",
                (nid,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM review_tiles WHERE status != 'passed' ORDER BY slot_index"
            ).fetchall()
    return {"ok": True, "node_id": nid, "tiles": [serialize_tile(r) for r in rows]}


@router.get("/api/edge/review-tiles/audit-logs")
def edge_list_review_tile_audit_logs(
    tile_id: str | None = Query(default=None),
    task_id: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    node=Depends(require_node),
):
    """Master/Reviewer query for review_tile state transition audit logs."""
    role_key = node_role_key(node)
    if role_key not in ("review", "master"):
        raise HTTPException(status_code=403, detail="仅审核或主脑节点可查看审片方块审计日志")
    clauses: list[str] = []
    params: list = []
    if tile_id and tile_id.strip():
        clauses.append("tile_id = ?")
        params.append(tile_id.strip())
    if task_id and task_id.strip():
        clauses.append("task_id = ?")
        params.append(task_id.strip())
    where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    with db_session(write=False) as conn:
        rows = conn.execute(
            f"SELECT * FROM review_tile_audit_logs {where_sql} ORDER BY id DESC LIMIT ?",
            (*params, limit),
        ).fetchall()
    return {"ok": True, "node_id": node["id"], "logs": [serialize_tile_audit_log(r) for r in rows]}


@router.get("/api/edge/review-tiles/{tile_id}")
def edge_get_review_tile(tile_id: str, node=Depends(require_node)):
    """Read single review tile status cleanly without 404 on valid tile_id."""
    with db_session(write=False) as conn:
        row = conn.execute("SELECT * FROM review_tiles WHERE id=?", (tile_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="该待审方块已处理或不存在")
    return {"ok": True, "tile": serialize_tile(row)}


@router.post("/api/edge/review-tiles/{tile_id}/pass")
def edge_pass_review_tile(
    tile_id: str,
    body: EdgePassTileRequest | None = None,
    node=Depends(require_node),
):
    """Reviewer/Master approves a tile in the 10x10 review pool -> validates & settles cleanly into manual_tasks + inventory."""
    role_key = node_role_key(node)
    if role_key not in ("review", "master"):
        raise HTTPException(status_code=403, detail="仅审核或主脑节点可执行审片通过操作")
    req = body or EdgePassTileRequest()
    now_utc = utc_now_iso()
    with db_session(write=True) as conn:
        conn.execute("UPDATE nodes SET last_message_at=? WHERE id=?", (now_utc, node["id"]))
        result = execute_pass_review_tile(
            conn,
            tile_id,
            actor_node_id=node["id"],
            actor_label=node["name"],
            date=req.date,
            account=req.account,
            drama=req.drama,
            ep=req.ep,
            cover_link=(req.cover_link or req.cover_url),
            drive_link=(req.drive_link or req.drive_url),
            caption_text=(req.caption_text or req.caption),
            note=(req.review_note or req.note),
            create_manual_task=req.create_manual_task,
        )
    logger.info(
        "[edge_pass_review_tile] actor=%s tile=%s req_date=%r req_account=%r -> settled=%s",
        node["id"], tile_id, req.date, req.account,
        (
            f"{result['settled']['date']}@{result['settled']['account']} mt={result['manual_task_id']}"
            if result.get("settled")
            else "draft_or_no_mt"
        ),
    )
    event_bus.publish("tile_updated", {"action": "pass", "tile_id": tile_id, "reviewer_id": node["id"]})
    event_bus.publish("state_changed", {"reason": "edge_review_passed", "tile_id": tile_id})
    return {
        "ok": True,
        "tile_id": tile_id,
        "task_id": result["task_id"],
        "manual_task_id": result["manual_task_id"],
        "inventory_id": result["inventory_id"],
        "settled": result["settled"],
        "promoted_tile_id": result["promoted_tile_id"],
        "tiles": result["tiles"],
    }


@router.post("/api/edge/review-tiles/{tile_id}/rework")
def edge_rework_review_tile(
    tile_id: str,
    body: EdgeReworkTileRequest | None = None,
    node=Depends(require_node),
):
    """Reviewer/Master rejects a tile for rework -> turns canvas edge red & notifies producer."""
    role_key = node_role_key(node)
    if role_key not in ("review", "master"):
        raise HTTPException(status_code=403, detail="仅审核或主脑节点可执行打回返工操作")
    req = body or EdgeReworkTileRequest()
    now_utc = utc_now_iso()
    with db_session(write=True) as conn:
        conn.execute("UPDATE nodes SET last_message_at=? WHERE id=?", (now_utc, node["id"]))
        result = execute_rework_review_tile(
            conn,
            tile_id,
            reason=req.reason,
            actor_node_id=node["id"],
            actor_label=node["name"],
        )
    event_bus.publish("tile_updated", {"action": "rework", "tile_id": tile_id, "reviewer_id": node["id"]})
    event_bus.publish("task_updated", {"task_id": result["task_id"], "status": "rework"})
    return {
        "ok": True,
        "tile_id": tile_id,
        "task_id": result["task_id"],
        "producer_id": result["producer_id"],
        "reviewer_id": result["reviewer_id"],
        "tiles": result["tiles"],
    }


@router.post("/api/edge/review-tiles/{tile_id}/void")
@router.delete("/api/edge/review-tiles/{tile_id}")
def edge_void_review_tile(
    tile_id: str,
    body: EdgeVoidTileRequest | None = None,
    node=Depends(require_node),
):
    """Master/Reviewer voids a stale or duplicate review tile."""
    role_key = node_role_key(node)
    if role_key not in ("review", "master"):
        raise HTTPException(status_code=403, detail="仅审核或主脑节点可执行待审方块作废操作")
    req = body or EdgeVoidTileRequest()
    now_utc = utc_now_iso()
    with db_session(write=True) as conn:
        conn.execute("UPDATE nodes SET last_message_at=? WHERE id=?", (now_utc, node["id"]))
        result = execute_void_review_tile(
            conn,
            tile_id,
            reason=req.reason,
            actor_node_id=node["id"],
            actor_label=node["name"],
        )
    event_bus.publish("tile_updated", {"action": "void", "tile_id": tile_id, "actor_id": node["id"]})
    event_bus.publish("state_changed", {"reason": "edge_review_voided", "tile_id": tile_id})
    return {
        "ok": True,
        "tile_id": tile_id,
        "task_id": result["task_id"],
        "tiles": result["tiles"],
    }


@router.post("/api/edge/review-tiles/{tile_id}/reassign")
def edge_reassign_review_tile(
    tile_id: str,
    body: EdgeReassignTileRequest,
    node=Depends(require_node),
):
    """Master/Reviewer reassigns an active review tile to another active reviewer node."""
    role_key = node_role_key(node)
    if role_key not in ("review", "master"):
        raise HTTPException(status_code=403, detail="仅审核或主脑节点可执行待审方块转派操作")
    now_utc = utc_now_iso()
    with db_session(write=True) as conn:
        conn.execute("UPDATE nodes SET last_message_at=? WHERE id=?", (now_utc, node["id"]))
        result = execute_reassign_review_tile(
            conn,
            tile_id,
            body.reviewer_id,
            reason=body.reason,
            actor_node_id=node["id"],
            actor_label=node["name"],
        )
    event_bus.publish("tile_updated", {"action": "reassign", "tile_id": tile_id, "reviewer_id": result["reviewer_id"]})
    event_bus.publish("state_changed", {"reason": "edge_review_reassigned", "tile_id": tile_id})
    return {
        "ok": True,
        "tile_id": tile_id,
        "task_id": result["task_id"],
        "prev_reviewer": result["prev_reviewer"],
        "reviewer_id": result["reviewer_id"],
        "tile": result["tile"],
        "tiles": result["tiles"],
    }


class UploadInitRequest(BaseModel):
    task_id: str
    attempt_id: str
    filename: str
    total_size: int
    expected_sha256: str | None = None


@router.post("/api/edge/uploads/init")
def edge_upload_init(body: UploadInitRequest, node=Depends(require_node)):
    now_local = local_now_str()
    with db_session(write=True) as conn:
        task = conn.execute("SELECT status, attempt_id FROM tasks WHERE id=?", (body.task_id,)).fetchone()
        if task and task["status"] == "voided":
            raise HTTPException(status_code=410, detail="TASK_VOIDED")
        if task and task["attempt_id"] and task["attempt_id"] != body.attempt_id:
            raise HTTPException(status_code=409, detail="STALE_ATTEMPT")

        upload_id = f"upl_{secrets.token_hex(8)}"
        safe_name = Path(body.filename).name
        storage_path = str(UPLOADS_DIR / f"{upload_id}_{safe_name}")
        Path(storage_path).parent.mkdir(parents=True, exist_ok=True)
        Path(storage_path).touch()

        conn.execute(
            """
            INSERT INTO uploads(
                upload_id, node_id, task_id, attempt_id, filename,
                total_size, chunk_size, received_bytes, expected_sha256,
                status, storage_path, created_at, updated_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                upload_id, node["id"], body.task_id, body.attempt_id, safe_name,
                body.total_size, UPLOAD_CHUNK_BYTES, 0, body.expected_sha256,
                "uploading", storage_path, now_local, now_local,
            ),
        )
    return {"upload_id": upload_id, "chunk_size": UPLOAD_CHUNK_BYTES, "received_bytes": 0}


@router.put("/api/edge/uploads/{upload_id}/chunk")
async def edge_upload_chunk(
    upload_id: str,
    request: Request,
    offset: int = Query(..., ge=0),
    node=Depends(require_node),
):
    data = await request.body()
    abort_error: tuple[int, str] | None = None
    with db_session(write=True) as conn:
        row = conn.execute("SELECT * FROM uploads WHERE upload_id=? AND node_id=?", (upload_id, node["id"])).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Upload session not found")
        task = conn.execute("SELECT status, attempt_id, assigned_node_id FROM tasks WHERE id=?", (row["task_id"],)).fetchone()
        if task and task["status"] == "voided":
            conn.execute("UPDATE uploads SET status='aborted', updated_at=? WHERE upload_id=?", (local_now_str(), upload_id))
            abort_error = (410, "TASK_VOIDED")
        elif task and ((task["attempt_id"] and task["attempt_id"] != row["attempt_id"]) or (task["assigned_node_id"] and task["assigned_node_id"] != node["id"])):
            conn.execute("UPDATE uploads SET status='aborted', updated_at=? WHERE upload_id=?", (local_now_str(), upload_id))
            abort_error = (409, "STALE_UPLOAD_ATTEMPT: 任务已重派或交接，旧批次上传已作废")
        else:
            if offset != row["received_bytes"]:
                raise HTTPException(status_code=409, detail=f"Offset mismatch: expected {row['received_bytes']}")

            with open(row["storage_path"], "r+b") as f:
                f.seek(offset)
                f.write(data)
            new_received = offset + len(data)
            conn.execute(
                "UPDATE uploads SET received_bytes=?, updated_at=? WHERE upload_id=?",
                (new_received, local_now_str(), upload_id),
            )
    if abort_error:
        raise HTTPException(status_code=abort_error[0], detail=abort_error[1])
    return {"upload_id": upload_id, "received_bytes": new_received}


class UploadCompleteRequest(BaseModel):
    expected_sha256: str | None = None


@router.post("/api/edge/uploads/{upload_id}/complete")
def edge_upload_complete(upload_id: str, body: UploadCompleteRequest, node=Depends(require_node)):
    abort_error: tuple[int, str] | None = None
    with db_session(write=True) as conn:
        row = conn.execute("SELECT * FROM uploads WHERE upload_id=? AND node_id=?", (upload_id, node["id"])).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Upload session not found")
        if row["received_bytes"] != row["total_size"]:
            raise HTTPException(status_code=400, detail="Incomplete file upload")

        # Strict attempt & owner fencing so handed-over/reassigned tasks can NEVER be overwritten by stale uploads
        task = conn.execute("SELECT status, attempt_id, assigned_node_id FROM tasks WHERE id=?", (row["task_id"],)).fetchone()
        if task and task["status"] == "voided":
            conn.execute("UPDATE uploads SET status='aborted', updated_at=? WHERE upload_id=?", (local_now_str(), upload_id))
            abort_error = (410, "TASK_VOIDED")
        elif task and ((task["attempt_id"] and task["attempt_id"] != row["attempt_id"]) or (task["assigned_node_id"] and task["assigned_node_id"] != node["id"])):
            conn.execute("UPDATE uploads SET status='aborted', updated_at=? WHERE upload_id=?", (local_now_str(), upload_id))
            abort_error = (409, "STALE_UPLOAD_ATTEMPT: 任务已重派或交接，禁止旧上传覆盖新任务结果")
        else:
            sha = hashlib.sha256()
            with open(row["storage_path"], "rb") as f:
                while chunk := f.read(1024 * 1024):
                    sha.update(chunk)
            actual_sha = sha.hexdigest()
            expected = body.expected_sha256 or row["expected_sha256"]
            if expected and actual_sha != expected:
                raise HTTPException(status_code=422, detail="SHA-256 checksum mismatch")

            drive_url = f"https://drive.google.com/file/d/{upload_id}/view"
            if is_gdrive_authorized():
                gd = upload_file_to_gdrive(Path(row["storage_path"]), row["filename"])
                drive_url = gd["drive_url"]
                Path(row["storage_path"]).unlink(missing_ok=True)
            conn.execute(
                "UPDATE uploads SET actual_sha256=?, status='completed', drive_url=?, updated_at=? WHERE upload_id=?",
                (actual_sha, drive_url, local_now_str(), upload_id),
            )
            conn.execute(
                "UPDATE tasks SET sha256_verified=1, drive_url=?, updated_at=? WHERE id=?",
                (drive_url, local_now_str(), row["task_id"]),
            )
    if abort_error:
        raise HTTPException(status_code=abort_error[0], detail=abort_error[1])
    event_bus.publish("upload_completed", {"upload_id": upload_id, "task_id": row["task_id"]})
    return {"ok": True, "upload_id": upload_id, "sha256": actual_sha, "drive_url": drive_url}


def _sync_draft_review_from_message(
    conn,
    sender_node: dict,
    to_id: str,
    task_id_hint: str | None,
    content: str,
    now_local: str,
    msg_id: int | None = None,
) -> dict | None:
    """Automatically mirror draft-review traffic (editor/master -> reviewer & reviewer PASS/REWORK)
    onto review_tiles (review_stage='draft') so the 10x10 pool and 05/07 reviewers light up live.
    Strictly NEVER touches 'final' tiles or creates manual_tasks, and logs every change to review_tile_audit_logs.
    """
    text = (content or "").strip()
    if not text:
        return None
    sender_id = sender_node["id"]
    sender_role = node_role_key(sender_node)
    msg_ref = f"msg#{msg_id}" if msg_id else "msg"

    # 1. Helper to find task_id mentioned in message
    mentioned_task_id = (task_id_hint or "").strip() or None
    if not mentioned_task_id:
        m_tid = re.search(r"\b(T-[0-9a-fA-F]{6,12})\b", text)
        if m_tid:
            mentioned_task_id = m_tid.group(1)

    # 2. Reviewer sends a clear PASS or REWORK verdict on an existing 'draft' tile
    if sender_role == "review":
        draft_tiles = conn.execute(
            "SELECT * FROM review_tiles WHERE review_stage='draft' AND status != 'passed' ORDER BY updated_at DESC"
        ).fetchall()
        matched_tile = None
        if mentioned_task_id:
            matched_tile = next((t for t in draft_tiles if t["task_id"] == mentioned_task_id), None)
            if not matched_tile:
                return None
        if not matched_tile and to_id not in ("ALL", ADMIN_NAME, "master"):
            matched_tile = next((t for t in draft_tiles if t["producer_id"] == to_id), None)
        if not matched_tile:
            candidates = []
            for t in draft_tiles:
                pid = t["producer_id"]
                drama_head = (t["drama"] or "").split("EP")[0].strip()
                if (drama_head and len(drama_head) >= 6 and drama_head.lower() in text.lower()) or re.search(
                    rf"(?<!\d){re.escape(pid)}号", text
                ):
                    candidates.append(t)
            # Only match via free-text when it uniquely identifies one draft tile (multi-item summaries to Master have direct CCs)
            if len(candidates) == 1:
                matched_tile = candidates[0]
        if not matched_tile:
            return None

        # Guard 1: Never mis-hit a MIXn draft tile when the message explicitly talks about a DIFFERENT MIXm batch
        msg_mixes = {m.upper() for m in re.findall(r"\b(MIX\d+)\b", text, re.I)}
        tile_mix_m = re.search(r"\b(MIX\d+)\b", f"{matched_tile['drama']} {matched_tile['ep']}", re.I)
        if msg_mixes and tile_mix_m and tile_mix_m.group(1).upper() not in msg_mixes:
            return None

        # Guard 2: Never treat a FINAL/成片 review PASS as a draft_pass when the message doesn't mention 底稿/初审
        is_final_only_msg = bool(re.search(r"(?:终审|成片终审|成片复核|成片\s*PASS)", text, re.I)) and not bool(
            re.search(r"(?:底稿|初审)", text)
        )
        has_block_phrase = bool(
            re.search(
                r"(?:PASS\s*前|未\s*PASS|待\s*PASS|非\s*PASS|不\s*PASS|暂不\s*PASS|不放行渲染|尚缺底稿|退回补齐)",
                text,
                re.I,
            )
        )
        is_pass = (not has_block_phrase) and (not is_final_only_msg) and bool(
            re.search(r"结论[：:\s]*[^\n。；]{0,28}\bPASS\b", text, re.I)
            or re.search(r"(?:底稿|初审|复核|复检|补证|口径)[^\n。；，,]{0,10}\bPASS(?=[，,。！!：:\s]|$)", text, re.I)
            or re.search(r"(?:限项复检|限项复核|初审|底稿)[·•\s]*(?:补证)?(?:复检|复核)?\s*通过", text)
        )
        has_rework_neg = bool(re.search(r"(?:无新增返工|无需返工|不返工|不判缺陷[、，,]?不返工)", text))
        is_rework = (not is_pass) and (not has_rework_neg) and (not is_final_only_msg) and bool(
            re.search(r"结论[：:\s]*[^\n。；]{0,16}(?:REWORK|返工|退回|打回|不通过)", text, re.I)
            or re.search(r"(?:初审|复核|复检)[：:\s]*(?:结论[：:\s]*)?(?:REWORK|限项补证|补证退回|返工|退回|打回)", text, re.I)
            or re.search(r"暂不\s*PASS|不放行渲染", text, re.I)
        )

        if is_pass:
            execute_pass_review_tile(
                conn,
                matched_tile["id"],
                actor_node_id=None,
                actor_label=sender_node["name"],
                create_manual_task=False,
                audit_actor_id=sender_id,
                audit_source="draft_message_sync",
                audit_reason=f"{msg_ref} 审核消息命中底稿PASS规则: {text[:80]}",
            )
            sync_node_work_state(conn, sender_id)
            sync_master_work_state(conn)
            return {"action": "draft_pass", "tile_id": matched_tile["id"], "task_id": matched_tile["task_id"]}

        if is_rework:
            conn.execute(
                "UPDATE review_tiles SET status='rework', reviewer_id=?, updated_at=? WHERE id=?",
                (sender_id, now_local, matched_tile["id"]),
            )
            log_review_tile_audit(
                conn,
                tile_id=matched_tile["id"],
                task_id=matched_tile["task_id"],
                drama=matched_tile["drama"],
                ep=matched_tile["ep"],
                review_stage="draft",
                action="rework",
                actor_id=sender_id,
                actor_label=sender_node["name"],
                from_status=matched_tile["status"],
                to_status="rework",
                from_reviewer=matched_tile["reviewer_id"] or "",
                to_reviewer=sender_id,
                reason=f"{msg_ref} 审核消息命中底稿REWORK规则: {text[:80]}",
                source="draft_message_sync",
                created_at=now_local,
            )
            if matched_tile["task_id"]:
                conn.execute(
                    "UPDATE tasks SET status='running', status_label='底稿返工中', updated_at=? WHERE id=? AND status != 'voided'",
                    (now_local, matched_tile["task_id"]),
                )
            conn.execute(
                """
                INSERT INTO delivery_feed(dot_color, title, subtitle, tag, tag_color, tag_bg, category, from_muse_id, task_id, created_at)
                VALUES (?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    "#EF4444",
                    f"{matched_tile['drama']} {matched_tile['ep']} · 底稿返工".strip(),
                    f"{sender_node['name']}初审打回 {matched_tile['producer_id']}号修改",
                    "底稿返工",
                    "#DC2626",
                    "#FEE2E2",
                    "blocked",
                    matched_tile["producer_id"],
                    matched_tile["task_id"],
                    now_local,
                ),
            )
            sync_node_work_state(conn, matched_tile["producer_id"])
            sync_node_work_state(conn, sender_id)
            sync_master_work_state(conn)
            return {"action": "draft_rework", "tile_id": matched_tile["id"], "task_id": matched_tile["task_id"]}
        return None

    # 2b. Master unconditionally releases a task to render ("确认开渲" / "放行渲染") -> clear any lingering 'draft' tile
    if sender_role == "master":
        is_unconditional_release = bool(
            re.search(r"(?:确认开渲|放行渲染|正式锁定[、，,]\s*放行|即刻开渲)", text)
        ) and not bool(
            re.search(r"(?:PASS\s*即|过审即|审过即|前不|未确认前不|复核\s*PASS\s*前不|待.*确认)开渲|不放行渲染", text, re.I)
        )
        if is_unconditional_release and not re.search(r"下一单|派审|派你初审|请你初审|交你初审", text):
            draft_tiles = conn.execute(
                "SELECT * FROM review_tiles WHERE review_stage='draft' AND status != 'passed' ORDER BY updated_at DESC"
            ).fetchall()
            rel_tile = None
            if mentioned_task_id:
                rel_tile = next((t for t in draft_tiles if t["task_id"] == mentioned_task_id), None)
            elif to_id not in ("ALL", ADMIN_NAME, "master"):
                rel_tile = next((t for t in draft_tiles if t["producer_id"] == to_id), None)
            if rel_tile:
                msg_mixes = {m.upper() for m in re.findall(r"\b(MIX\d+)\b", text, re.I)}
                tile_mix_m = re.search(r"\b(MIX\d+)\b", f"{rel_tile['drama']} {rel_tile['ep']}", re.I)
                if msg_mixes and tile_mix_m and tile_mix_m.group(1).upper() not in msg_mixes:
                    rel_tile = None
            if rel_tile:
                prev_rev = rel_tile["reviewer_id"]
                execute_pass_review_tile(
                    conn,
                    rel_tile["id"],
                    actor_node_id=None,
                    actor_label=sender_node["name"],
                    create_manual_task=False,
                    audit_actor_id=sender_id,
                    audit_source="draft_message_sync",
                    audit_reason=f"{msg_ref} 主脑放行渲染自动清除底稿方块: {text[:80]}",
                )
                if prev_rev:
                    sync_node_work_state(conn, prev_rev)
                sync_master_work_state(conn)
                return {"action": "draft_pass", "tile_id": rel_tile["id"], "task_id": rel_tile["task_id"]}

    # 3. Editor or Master sends draft package / review assignment TO an active reviewer node
    if sender_role not in ("edit", "master"):
        return None
    target_rev = conn.execute(
        "SELECT id, name FROM nodes WHERE id=? AND disabled=0 AND column_name='review' AND role!='master'",
        (to_id,),
    ).fetchone()
    if not target_rev:
        return None

    # Scope matching text after "下一单" when Master acknowledges a previous PASS and dispatches the next draft
    match_text = text
    if sender_role == "master" and "下一单" in text:
        match_text = text.split("下一单", 1)[1]
        m_next_tid = re.search(r"\b(T-[0-9a-fA-F]{6,12})\b", match_text)
        mentioned_task_id = m_next_tid.group(1) if m_next_tid else None

    # Skip pure acks (post-PASS, rework-receipt, final fine-check dispatch, ruling CC)
    if sender_role == "edit":
        is_editor_ack = bool(
            re.search(
                r"(?:底稿|初审|复检|复核)?\s*PASS\s*已收到|进入渲染|确认接返工|确认收返工|已确认接收并着手修正",
                text,
                re.I,
            )
        )
        has_draft_submit = any(
            k in text for k in ("底稿", "初审", "复检", "复核", "证据包", "补证包", "补正包", "报审", "送审", "MIX1", "MIX2", "MIX3", "MIX4", "MIX5")
        )
        if is_editor_ack or not has_draft_submit:
            return None
    else:
        # Master -> Reviewer: require an explicit draft-review dispatch phrase and skip final fine-check / pure CCs
        is_final_dispatch = bool(re.search(r"派细查|成片细查|成片终审", match_text)) and not bool(
            re.search(r"底稿初审|派审", match_text)
        )
        has_master_dispatch = bool(re.search(r"派审|派你初审|请你初审|交你初审|转派.*初审|初审排队", match_text)) or (
            "下一单" in text and any(k in match_text for k in ("底稿", "初审", "MIX1", "MIX2", "MIX3"))
        )
        if is_final_dispatch or not has_master_dispatch:
            return None

    m_mix = re.search(r"\b(MIX\d+)\b", match_text, re.I)
    mix_tag = m_mix.group(1).upper() if m_mix else ""
    ep_label = f"{mix_tag}底稿" if mix_tag else "底稿初审"
    is_subsequent_batch = bool(mix_tag and mix_tag != "MIX1")

    # Locate the edit task (for MIX2..MIX5 on an ongoing drama, allow matching the drama's task even if MIX1 already passed)
    task_row = None
    if mentioned_task_id:
        if is_subsequent_batch:
            task_row = conn.execute(
                "SELECT * FROM tasks WHERE id=? AND status != 'voided' AND stage IN ('edit','render')",
                (mentioned_task_id,),
            ).fetchone()
        else:
            task_row = conn.execute(
                "SELECT * FROM tasks WHERE id=? AND status NOT IN ('done','voided') AND stage IN ('edit','render')",
                (mentioned_task_id,),
            ).fetchone()
    if not task_row and sender_role == "edit":
        statuses = ("running", "uploading", "done") if is_subsequent_batch else ("running", "uploading")
        placeholders = ",".join("?" for _ in statuses)
        task_row = conn.execute(
            f"""
            SELECT * FROM tasks
            WHERE assigned_node_id=? AND status IN ({placeholders}) AND stage IN ('edit','render')
            ORDER BY CASE WHEN status IN ('running','uploading') THEN 0 ELSE 1 END, updated_at DESC
            LIMIT 1
            """,
            (sender_id, *statuses),
        ).fetchone()
    if not task_row and sender_role == "master":
        # Try matching drama task by drama title in master's dispatch clause
        statuses = ("running", "uploading", "done") if is_subsequent_batch else ("running", "uploading")
        placeholders = ",".join("?" for _ in statuses)
        candidate_tasks = conn.execute(
            f"""
            SELECT * FROM tasks
            WHERE status IN ({placeholders}) AND stage IN ('edit','render')
            ORDER BY CASE WHEN status IN ('running','uploading') THEN 0 ELSE 1 END, updated_at DESC
            """,
            statuses,
        ).fetchall()
        for t in candidate_tasks:
            drama_head = (t["drama"] or "").split("EP")[0].strip()
            if drama_head and len(drama_head) >= 6 and drama_head.lower() in match_text.lower():
                task_row = t
                break
    if not task_row:
        return None

    producer_id = task_row["assigned_node_id"] or (sender_id if sender_role == "edit" else "")
    if not producer_id or producer_id == target_rev["id"]:
        return None

    # If a 'final' tile already exists for this task's MIX1 batch, never downgrade it;
    # but allow a parallel subsequent-batch draft (e.g. MIX2底稿 while MIX1 is finishing final review).
    existing_final = conn.execute(
        "SELECT * FROM review_tiles WHERE task_id=? AND review_stage='final' AND status != 'passed' LIMIT 1",
        (task_row["id"],),
    ).fetchone()
    if existing_final and not is_subsequent_batch:
        return None

    # Auto-void any stale older-batch draft tiles for the same (producer, drama) on OTHER tasks so duplicates never pile up
    new_dkey = drama_match_key(task_row["drama"])
    stale_same_drama_revs: set[str] = set()
    if new_dkey:
        for ot in conn.execute(
            "SELECT id, task_id, drama, ep, status, reviewer_id FROM review_tiles WHERE producer_id=? AND review_stage='draft' AND status != 'passed' AND task_id != ?",
            (producer_id, task_row["id"]),
        ).fetchall():
            if drama_match_key(ot["drama"]) == new_dkey:
                if ot["reviewer_id"]:
                    stale_same_drama_revs.add(ot["reviewer_id"])
                log_review_tile_audit(
                    conn,
                    tile_id=ot["id"],
                    task_id=ot["task_id"],
                    drama=ot["drama"],
                    ep=ot["ep"],
                    review_stage="draft",
                    action="auto_voided",
                    actor_id=sender_id,
                    actor_label=sender_node["name"],
                    from_status=ot["status"],
                    to_status="voided",
                    from_reviewer=ot["reviewer_id"] or "",
                    to_reviewer="",
                    reason=f"{msg_ref} 同剧新任务 {task_row['id']} 报审底稿，自动清理旧任务残留底稿方块",
                    source="draft_message_sync",
                    created_at=now_local,
                )
                conn.execute("DELETE FROM review_tiles WHERE id=?", (ot["id"],))
        for sr in stale_same_drama_revs:
            sync_node_work_state(conn, sr)

    existing = conn.execute(
        "SELECT * FROM review_tiles WHERE task_id=? AND review_stage='draft' AND status != 'passed' LIMIT 1",
        (task_row["id"],),
    ).fetchone()

    if existing:
        prev_rev = existing["reviewer_id"]
        # When editor re-submits revised draft to reviewer, reset 'rework' -> 'reviewing'
        next_status = "reviewing" if (sender_role == "edit" or existing["status"] == "waiting") else existing["status"]
        if sender_role == "master" and re.search(r"REWORK|返工", text, re.I):
            next_status = "rework"
        conn.execute(
            "UPDATE review_tiles SET status=?, reviewer_id=?, ep=?, updated_at=? WHERE id=?",
            (next_status, target_rev["id"], ep_label, now_local, existing["id"]),
        )
        log_review_tile_audit(
            conn,
            tile_id=existing["id"],
            task_id=task_row["id"],
            drama=task_row["drama"],
            ep=ep_label,
            review_stage="draft",
            action="updated",
            actor_id=sender_id,
            actor_label=sender_node["name"],
            from_status=existing["status"],
            to_status=next_status,
            from_reviewer=prev_rev or "",
            to_reviewer=target_rev["id"],
            reason=f"{msg_ref} 消息同步更新底稿待审方块",
            source="draft_message_sync",
            created_at=now_local,
        )
        tile_id = existing["id"]
        if prev_rev and prev_rev != target_rev["id"]:
            sync_node_work_state(conn, prev_rev)
    else:
        used = {r["slot_index"] for r in conn.execute("SELECT slot_index FROM review_tiles WHERE status != 'passed'").fetchall()}
        free_slot = next((i for i in range(100) if i not in used), None)
        if free_slot is None:
            return None
        prod_row = conn.execute("SELECT accent_color FROM nodes WHERE id=?", (producer_id,)).fetchone()
        prod_color = prod_row["accent_color"] if prod_row else "#3B82F6"
        tile_id = f"rt-{secrets.token_hex(4)}"
        init_status = "rework" if (sender_role == "master" and re.search(r"REWORK|返工", text, re.I)) else "reviewing"
        conn.execute(
            """
            INSERT INTO review_tiles(id, slot_index, task_id, producer_id, reviewer_id, color, drama, ep, status, review_stage, drive_url, updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,'',?)
            """,
            (
                tile_id,
                free_slot,
                task_row["id"],
                producer_id,
                target_rev["id"],
                prod_color,
                task_row["drama"],
                ep_label,
                init_status,
                "draft",
                now_local,
            ),
        )
        log_review_tile_audit(
            conn,
            tile_id=tile_id,
            task_id=task_row["id"],
            drama=task_row["drama"],
            ep=ep_label,
            review_stage="draft",
            action="created",
            actor_id=sender_id,
            actor_label=sender_node["name"],
            from_status="",
            to_status=init_status,
            from_reviewer="",
            to_reviewer=target_rev["id"],
            reason=f"{msg_ref} 消息同步创建底稿待审方块",
            source="draft_message_sync",
            created_at=now_local,
        )
        conn.execute(
            """
            INSERT INTO delivery_feed(dot_color, title, subtitle, tag, tag_color, tag_bg, category, from_muse_id, task_id, created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?)
            """,
            (
                "#0EA5E9",
                f"{producer_id}号 交底稿入初审池",
                f"{task_row['drama']} {ep_label} · 等待 {target_rev['id']}号 初审",
                "底稿初审",
                "#0369A1",
                "#E0F2FE",
                "review",
                producer_id,
                task_row["id"],
                now_local,
            ),
        )

    conn.execute(
        "UPDATE tasks SET status_label='底稿初审中', updated_at=? WHERE id=? AND status='running'",
        (now_local, task_row["id"]),
    )
    sync_node_work_state(conn, producer_id)
    sync_node_work_state(conn, target_rev["id"])
    sync_master_work_state(conn)
    return {"action": "draft_submitted", "tile_id": tile_id, "task_id": task_row["id"], "reviewer_id": target_rev["id"]}


class EdgeMessageRequest(BaseModel):
    to_id: str = "master"
    kind: str = "deliver"
    kind_label: str = "进度汇报"
    drama: str | None = None
    task_id: str | None = None
    content: str
    attachment: str | None = None
    reply_to_id: int | None = None
    ack_message_id: int | None = None


@router.post("/api/edge/messages")
def edge_send_message(body: EdgeMessageRequest, node=Depends(require_node)):
    nid = node["id"]
    now_local = local_now_str()
    now_utc = utc_now_iso()
    inbox_verified_now = False
    draft_sync_result: dict | None = None
    with db_session(write=True) as conn:
        resolved_to_id = body.to_id
        if resolved_to_id.lower() == "master":
            m = get_current_master(conn)
            resolved_to_id = m["id"] if m else ADMIN_NAME
        target = conn.execute("SELECT role_label FROM nodes WHERE id=?", (resolved_to_id,)).fetchone()
        to_label = (
            f"{ADMIN_NAME} · 指挥官"
            if resolved_to_id == ADMIN_NAME
            else (
                "全体节点"
                if resolved_to_id == "ALL"
                else (f"{resolved_to_id} · {target['role_label']}" if target else f"{resolved_to_id}号 Muse")
            )
        )

        # Resolve structured reply_to_id (explicit field first, then clean #ID inference against messages sent to nid/ALL)
        resolved_reply_to: int | None = body.reply_to_id if (body.reply_to_id and body.reply_to_id > 0) else None
        if resolved_reply_to is None:
            for match in re.finditer(r"(?:#|原消息|消息|回复)\s*#?(\d{1,7})(?!\d)", body.content):
                cand_id = int(match.group(1))
                ref_row = conn.execute(
                    "SELECT id FROM messages WHERE id=? AND to_id IN (?, 'ALL')",
                    (cand_id, nid),
                ).fetchone()
                if ref_row:
                    resolved_reply_to = cand_id
                    break

        cur = conn.execute(
            """
            INSERT INTO messages(from_id, from_label, to_id, to_label, kind, kind_label, drama, task_id, content, attachment, reply_to_id, created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                nid, f"{nid} · {node['role_label']}", resolved_to_id, to_label,
                body.kind, body.kind_label, body.drama, body.task_id, body.content, body.attachment,
                resolved_reply_to, now_local,
            ),
        )
        msg_id = cur.lastrowid

        # Dual ground-truth liveness + ack_message_id tracking + inbox verification check
        fresh_node = conn.execute(
            "SELECT ack_message_id, pending_test_msg_id, pending_test_code, inbox_verified_at FROM nodes WHERE id=?",
            (nid,),
        ).fetchone()
        cur_ack = int(fresh_node["ack_message_id"] or 0) if fresh_node else 0
        if body.ack_message_id is not None and body.ack_message_id >= 0:
            new_ack = int(body.ack_message_id)
        elif resolved_reply_to:
            new_ack = max(cur_ack, resolved_reply_to)
        else:
            new_ack = cur_ack

        pending_tid = fresh_node["pending_test_msg_id"] if fresh_node else None
        pending_code = (fresh_node["pending_test_code"] or "") if fresh_node else ""
        already_verified = bool(fresh_node["inbox_verified_at"]) if fresh_node else False

        matched_pending_test = False
        if pending_tid:
            if (
                resolved_reply_to == pending_tid
                or (pending_code and pending_code in body.content)
                or re.search(rf"(?<!\d){pending_tid}(?!\d)", body.content)
            ):
                matched_pending_test = True
                new_ack = max(new_ack, int(pending_tid))

        matched_admin_reply = False
        if not already_verified and resolved_reply_to:
            ref_admin = conn.execute(
                "SELECT 1 FROM messages WHERE id=? AND from_id=? AND to_id IN (?, 'ALL')",
                (resolved_reply_to, ADMIN_NAME, nid),
            ).fetchone()
            if ref_admin:
                matched_admin_reply = True

        if matched_pending_test or matched_admin_reply:
            inbox_verified_now = True
            conn.execute(
                """
                UPDATE nodes
                   SET last_message_at=?, work_ok=1,
                       ack_message_id=?, last_ack_at=CASE WHEN ? > 0 THEN ? ELSE last_ack_at END,
                       inbox_verified_at=?, pending_test_msg_id=NULL, pending_test_code=NULL
                 WHERE id=?
                """,
                (now_utc, new_ack, new_ack, now_utc, now_utc, nid),
            )
            if matched_pending_test:
                conn.execute(
                    """
                    INSERT INTO delivery_feed(dot_color, title, subtitle, tag, tag_color, tag_bg, category, from_muse_id, created_at)
                    VALUES (?,?,?,?,?,?,?,?,?)
                    """,
                    (
                        "#10B981",
                        f"{nid}号 收信闭环已验证",
                        f"已准确收到测试消息 #{pending_tid} 并完成定向回执 (#{msg_id})",
                        "收信已验",
                        "#059669",
                        "#D1FAE5",
                        "done",
                        nid,
                        now_local,
                    ),
                )
        else:
            conn.execute(
                """
                UPDATE nodes
                   SET last_message_at=?, work_ok=1,
                       ack_message_id=?, last_ack_at=CASE WHEN ? > ? THEN ? ELSE last_ack_at END
                 WHERE id=?
                """,
                (now_utc, new_ack, new_ack, cur_ack, now_utc, nid),
            )

        # Auto-sync draft-review tiles onto 10x10 pool when editors/reviewers exchange draft packages & PASS/REWORK
        draft_sync_result = _sync_draft_review_from_message(
            conn, node, resolved_to_id, body.task_id, body.content, now_local, msg_id=msg_id
        )

    event_bus.publish("message_created", {"id": msg_id, "from_id": nid, "to_id": resolved_to_id, "reply_to_id": resolved_reply_to})
    if inbox_verified_now:
        event_bus.publish("node_updated", {"node_id": nid, "inbox_verified": True})
    if draft_sync_result:
        event_bus.publish("tile_updated", draft_sync_result)
    return {
        "ok": True,
        "id": msg_id,
        "to_id": resolved_to_id,
        "reply_to_id": resolved_reply_to,
        "inbox_verified": already_verified or inbox_verified_now,
        "draft_review_sync": draft_sync_result,
    }
