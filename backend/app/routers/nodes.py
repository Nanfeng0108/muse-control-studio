from __future__ import annotations

import hashlib
import json
import secrets
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..auth import generate_node_token, require_admin
from ..config import ADMIN_NAME
from ..db import db_session, local_now_str, utc_now_iso
from ..events import event_bus
from ..identity import (
    CURRENT_RUNNER_VERSION,
    MIN_MASTER_RUNNER_VERSION,
    NODE_ONLINE_THRESHOLD_SEC,
    ROLE_LABELS,
    assign_waiting_review_tiles,
    bump_org_version,
    compute_identity_sync,
    compute_inbox_sync_map,
    compute_skill_sync,
    get_current_master,
    get_next_monotonic_version,
    get_org_version,
    handover_node_workload,
    node_liveness,
    node_role_key,
    reassign_node_review_tiles,
    release_node_tasks,
    runner_can_be_master,
    stage_filter_for_role,
)

router = APIRouter(prefix="/api/nodes", tags=["nodes"])

ROLE_PALETTE = [
    "#3B82F6", "#06B6D4", "#6366F1", "#10B981",
    "#EC4899", "#F97316", "#14B8A6", "#8B5CF6",
]


def _age_seconds(ts_str: str | None) -> int | None:
    if not ts_str:
        return None
    try:
        dt = datetime.strptime(ts_str[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        return max(0, int((datetime.now(timezone.utc) - dt).total_seconds()))
    except Exception:
        return None


def _compute_skill_sync(d: dict, skill_docs: list[dict] | None) -> dict:
    if skill_docs is None:
        return {"total": 0, "synced": 0, "outdated": 0, "missing": 0, "items": []}
    role_key = (
        "master"
        if d.get("column_name") == "master" or d.get("role") == "master"
        else ("review" if d.get("column_name") == "review" or d.get("role") == "review" else ("supply" if d.get("role_label") == "供料" else "edit"))
    )
    try:
        installed_list = json.loads(d.get("installed_skills_json") or "[]")
    except Exception:
        installed_list = []
    installed_map = {item.get("slug"): item for item in installed_list if isinstance(item, dict) and item.get("slug")}

    items = []
    synced = outdated = missing = 0
    for sk in skill_docs:
        raw_roles = (sk.get("target_roles") or "all").strip().lower()
        if raw_roles == "none":
            continue
        parts = {p.strip() for p in raw_roles.split(",") if p.strip()}
        if raw_roles and raw_roles != "all" and "all" not in parts and role_key not in parts:
            continue
        expected_sha = hashlib.sha256((sk.get("content") or "").encode("utf-8")).hexdigest()
        inst = installed_map.get(sk["slug"])
        if not inst:
            st = "missing"
            missing += 1
        elif inst.get("sha256") == expected_sha:
            st = "synced"
            synced += 1
        else:
            st = "outdated"
            outdated += 1
        items.append(
            {
                "slug": sk["slug"],
                "title": sk["title"],
                "version": sk["version"],
                "status": st,
            }
        )
    return {
        "total": len(items),
        "synced": synced,
        "outdated": outdated,
        "missing": missing,
        "items": items,
    }


def _utc_to_bj_hm(ts_str: str | None) -> str | None:
    if not ts_str:
        return None
    try:
        dt = datetime.strptime(ts_str[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        bj = dt + timedelta(hours=8)
        return bj.strftime("%H:%M:%S")
    except Exception:
        return ts_str[11:19] if len(ts_str) >= 19 else ts_str


def serialize_node(
    row,
    skill_docs: list[dict] | None = None,
    org_version: int = 1,
    inbox_sync: dict | None = None,
) -> dict:
    d = dict(row)
    hb_age = _age_seconds(d.get("last_heartbeat_at"))
    poll_age = _age_seconds(d.get("last_poll_at"))
    msg_age = _age_seconds(d.get("last_message_at"))
    # Unified 15-min liveness across independent heartbeat / poll / message channels
    is_online, _is_long_offline, effective_age = node_liveness(d)
    if bool(d["disabled"]):
        poll_ok = False
        work_ok = False
    else:
        poll_ok = is_online
        work_ok = (bool(d["work_ok"]) and poll_ok) or (msg_age is not None and msg_age <= NODE_ONLINE_THRESHOLD_SEC)

    resolved_inbox_sync = inbox_sync if inbox_sync is not None else {
        "ackMessageId": int(d.get("ack_message_id") or 0),
        "pollCursorId": int(d.get("last_poll_since_id") or 0),
        "effectiveCursorId": int(d.get("ack_message_id") or 0) or int(d.get("last_poll_since_id") or 0),
        "ackReported": int(d.get("ack_message_id") or 0) > 0,
        "latestMessageId": 0,
        "globalLatestMessageId": 0,
        "lagCount": 0,
        "oldestUnreadAgeSec": 0,
        "lagAlert": False,
        "lastAckAt": d.get("last_ack_at"),
        "inboxVerified": bool(d.get("inbox_verified_at")),
        "inboxVerifiedAt": d.get("inbox_verified_at"),
        "pendingTestMsgId": d.get("pending_test_msg_id"),
    }

    return {
        "id": d["id"],
        "name": d["name"],
        "role": d["role"],
        "roleLabel": d["role_label"],
        "column": d["column_name"],
        "state": "idle" if d["disabled"] else d["state"],
        "progress": d["progress"],
        "accentColor": d["accent_color"],
        "currentTaskId": d["current_task_id"],
        "currentTaskTitle": d["current_task_title"],
        "attemptId": d["attempt_id"],
        "elapsedMin": d["elapsed_min"],
        "blockerNote": d["blocker_note"],
        "disabled": bool(d["disabled"]),
        "tokenPreview": d["token_preview"],
        "skillSync": _compute_skill_sync(d, skill_docs),
        "identitySync": compute_identity_sync(d, org_version),
        "inboxSync": resolved_inbox_sync,
        "health": {
            "pollOk": poll_ok,
            "pollAgeSec": effective_age,
            "heartbeatAgeSec": hb_age,
            "pollOnlyAgeSec": poll_age,
            "messageAgeSec": msg_age,
            "lastHeartbeatAt": _utc_to_bj_hm(d.get("last_heartbeat_at")),
            "lastPollAt": _utc_to_bj_hm(d.get("last_poll_at")),
            "lastMessageAt": _utc_to_bj_hm(d.get("last_message_at")),
            "onlineThresholdSec": NODE_ONLINE_THRESHOLD_SEC,
            "workOk": work_ok,
            "pid": d["pid"],
            "freshOk": bool(d["fresh_ok"]),
            "diskFreeGb": d["disk_free_gb"],
            "vmUptimeMin": d["vm_uptime_min"],
        },
    }


@router.get("")
def list_nodes(_admin=Depends(require_admin)):
    with db_session(write=False) as conn:
        rows = conn.execute("SELECT * FROM nodes ORDER BY CAST(id AS INTEGER), id").fetchall()
        skill_docs = [dict(r) for r in conn.execute("SELECT slug, title, target_roles, version, content FROM docs WHERE kind='skill' ORDER BY slug").fetchall()]
        org_ver = get_org_version(conn)
        inbox_map = compute_inbox_sync_map(conn, rows)
    return {
        "nodes": [serialize_node(r, skill_docs, org_ver, inbox_sync=inbox_map.get(r["id"])) for r in rows],
        "org_version": org_ver,
    }


class OnboardNodeRequest(BaseModel):
    node_id: str | None = None
    role_key: Literal["master", "edit", "supply", "review"] = "edit"
    accent_color: str | None = None


@router.post("/onboard")
def onboard_node(body: OnboardNodeRequest, _admin=Depends(require_admin)):
    now = utc_now_iso()
    with db_session(write=True) as conn:
        if body.node_id:
            nid = body.node_id.zfill(2)
            exists = conn.execute("SELECT 1 FROM nodes WHERE id = ?", (nid,)).fetchone()
            if exists:
                raise HTTPException(status_code=409, detail=f"节点 {nid} 已存在")
        else:
            existing_ids = {
                int(r["id"])
                for r in conn.execute("SELECT id FROM nodes").fetchall()
                if r["id"].isdigit()
            }
            next_num = max(existing_ids, default=0) + 1
            nid = f"{next_num:02d}"

        if body.role_key == "master":
            existing_master = get_current_master(conn)
            if existing_master:
                raise HTTPException(
                    status_code=409,
                    detail=f"集群已存在主脑（{existing_master['id']}号），请先以普通岗位接入再通过「设为主脑」完成交接",
                )

        org_ver = get_org_version(conn)
        has_other_nodes = conn.execute("SELECT COUNT(*) AS c FROM nodes").fetchone()["c"] > 0
        if body.role_key == "master" and has_other_nodes:
            first_master_notice = (
                f"经管理员（{ADMIN_NAME}）授权，{nid}号 Muse 已作为全群主脑正式入驻。"
                f"请所有已接入成员刷新本地 IDENTITY.md，后续统一接受 {nid}号 主脑调度并执行 --ack-identity 确认。"
            )
            org_ver = bump_org_version(conn, handover_notice=first_master_notice)
            conn.execute("UPDATE nodes SET role_version = MAX(role_version, ?)", (org_ver,))
            conn.execute(
                """
                INSERT INTO messages(from_id, from_label, to_id, to_label, kind, kind_label, content, attachment, created_at)
                VALUES (?,?,?,?,?,?,?,?,?)
                """,
                (
                    ADMIN_NAME, f"{ADMIN_NAME} · 指挥官", "ALL", "全体节点",
                    "broadcast", "主脑上线公告", first_master_notice,
                    f"ORG_V{org_ver} · MASTER={nid}", local_now_str(),
                ),
            )
        role_label = (
            "主脑"
            if body.role_key == "master"
            else ("审核" if body.role_key == "review" else ("供料" if body.role_key == "supply" else "剪辑"))
        )
        mapped_role = (
            "master"
            if body.role_key == "master"
            else ("review" if body.role_key == "review" else "edit")
        )
        col = (
            "master"
            if body.role_key == "master"
            else ("review" if body.role_key == "review" else ("exec_left" if int(nid) % 2 == 0 else "exec_right"))
        )
        color = body.accent_color or (
            "#EF4444"
            if body.role_key == "master"
            else (
                "#8B5CF6"
                if body.role_key == "review"
                else ("#F59E0B" if body.role_key == "supply" else ROLE_PALETTE[int(nid) % len(ROLE_PALETTE)])
            )
        )
        raw_token, token_hash, token_preview = generate_node_token(nid)

        conn.execute(
            """
            INSERT INTO nodes(
                id, name, role, role_label, column_name, accent_color,
                token_hash, token_preview, state, progress, current_task_title,
                poll_ok, poll_age_sec, work_ok, fresh_ok, disk_free_gb, role_version, created_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                nid, f"{nid} · {role_label}", mapped_role, role_label, col, color,
                token_hash, token_preview, "idle", 0, None,
                0, 999, 0, 1, 45.0, org_ver, now,
            ),
        )
        conn.execute(
            """
            INSERT INTO delivery_feed(dot_color, title, subtitle, tag, tag_color, tag_bg, category, from_muse_id, created_at)
            VALUES (?,?,?,?,?,?,?,?,?)
            """,
            (
                color, f"{nid}号 Muse 已签发入驻凭证",
                f"{role_label} · Token {token_preview} · 等待首次心跳",
                "待报到", "#2563EB", "#DBEAFE", "done", nid, local_now_str(),
            ),
        )
        if body.role_key == "review":
            assign_waiting_review_tiles(conn, local_now_str())
        row = conn.execute("SELECT * FROM nodes WHERE id = ?", (nid,)).fetchone()

    node_data = serialize_node(row, org_version=org_ver)
    event_bus.publish("node_updated", {"node": node_data})
    return {"node": node_data, "token": raw_token, "token_preview": token_preview}


class ChangeRoleRequest(BaseModel):
    role_key: Literal["edit", "supply", "review"]


def _role_fields(node_id: str, role_key: str) -> tuple[str, str, str, str]:
    role_label = ROLE_LABELS.get(role_key, "剪辑")
    if role_key == "master":
        return "master", "主脑", "master", "#EF4444"
    mapped_role = "review" if role_key == "review" else "edit"
    is_even = (int(node_id) % 2 == 0) if node_id.isdigit() else True
    col = "review" if role_key == "review" else ("exec_left" if is_even else "exec_right")
    color = "#8B5CF6" if role_key == "review" else ("#F59E0B" if role_key == "supply" else "#3B82F6")
    return mapped_role, role_label, col, color


@router.patch("/{node_id}/role")
def change_node_role(node_id: str, body: ChangeRoleRequest, _admin=Depends(require_admin)):
    mapped_role, role_label, col, color = _role_fields(node_id, body.role_key)

    with db_session(write=True) as conn:
        row = conn.execute("SELECT * FROM nodes WHERE id = ?", (node_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="节点不存在")
        if row["column_name"] == "master" or row["role"] == "master":
            raise HTTPException(
                status_code=400,
                detail=f"{node_id}号 当前为主脑节点，不可直接降级，请对目标新节点点击「设为主脑」完成交接",
            )
        org_ver = get_org_version(conn)
        # Idempotent: if node already has this exact role, do NOT bump version or release tasks!
        if node_role_key(row) == body.role_key:
            skill_docs = [dict(r) for r in conn.execute("SELECT slug, title, target_roles, version, content FROM docs WHERE kind='skill' ORDER BY slug").fetchall()]
            return {
                "node": serialize_node(row, skill_docs, org_ver),
                "requeued_tasks": [],
                "reassigned_tiles": [],
                "idempotent": True,
            }
        next_role_ver = get_next_monotonic_version(conn)
        now_local = local_now_str()
        requeued_tasks = release_node_tasks(conn, node_id, "换岗待重领", now_local)
        reassigned_tiles = reassign_node_review_tiles(conn, node_id, now_local)
        has_handover = bool(requeued_tasks or reassigned_tiles)
        name = f"{node_id} · {role_label}" + (f" {row['progress']}%" if (row["state"] == "working" and not has_handover) else "")
        conn.execute(
            """
            UPDATE nodes
               SET role=?, role_label=?, column_name=?, accent_color=?, name=?, role_version=?,
                   current_task_id=CASE WHEN ? THEN NULL ELSE current_task_id END,
                   current_task_title=CASE WHEN ? THEN '岗位已调整 · 原岗位任务已交接' ELSE current_task_title END,
                   attempt_id=CASE WHEN ? THEN NULL ELSE attempt_id END,
                   progress=CASE WHEN ? THEN 0 ELSE progress END
             WHERE id=?
            """,
            (mapped_role, role_label, col, color, name, next_role_ver, has_handover, has_handover, has_handover, has_handover, node_id),
        )
        if body.role_key == "review":
            assign_waiting_review_tiles(conn, now_local)
        conn.execute(
            """
            INSERT INTO delivery_feed(dot_color, title, subtitle, tag, tag_color, tag_bg, category, from_muse_id, created_at)
            VALUES (?,?,?,?,?,?,?,?,?)
            """,
            (
                color, f"{node_id}号 岗位调整为「{role_label}」",
                f"身份版本升级至 v{next_role_ver} · 等待节点拉取确认并归档旧 Skill"
                + (f" · 已交接任务 {len(requeued_tasks)} 条" if requeued_tasks else "")
                + (f" · 已移交审核 {len(reassigned_tiles)} 条" if reassigned_tiles else ""),
                "已换岗", "#2563EB", "#DBEAFE", "done", node_id, now_local,
            ),
        )
        updated = conn.execute("SELECT * FROM nodes WHERE id = ?", (node_id,)).fetchone()

    node_data = serialize_node(updated, org_version=org_ver)
    event_bus.publish("node_updated", {"node": node_data})
    return {"node": node_data, "requeued_tasks": requeued_tasks, "reassigned_tiles": reassigned_tiles}


class PromoteMasterRequest(BaseModel):
    demote_old_master_to: Literal["edit", "supply", "review"] = "edit"
    in_flight_action: Literal["requeue", "abort"] = "requeue"
    force_offline: bool = False


@router.post("/{node_id}/promote-master")
def promote_master(node_id: str, body: PromoteMasterRequest, _admin=Depends(require_admin)):
    """Atomically transfer cluster master authority to node_id and bump global org_version for all members."""
    now_local = local_now_str()
    requeued_task_ids: list[str] = []

    with db_session(write=True) as conn:
        target = conn.execute("SELECT * FROM nodes WHERE id = ?", (node_id,)).fetchone()
        if not target:
            raise HTTPException(status_code=404, detail="目标节点不存在")
        if target["disabled"]:
            raise HTTPException(status_code=400, detail=f"{node_id}号 已被停用，不能设为新主脑")
        if target["column_name"] == "master" or target["role"] == "master":
            raise HTTPException(status_code=400, detail=f"{node_id}号 已经是当前主脑")

        is_online, _is_long_offline, _eff_age = node_liveness(target)
        if not is_online and not body.force_offline:
            raise HTTPException(
                status_code=400,
                detail=f"{node_id}号 当前离线（超过 {NODE_ONLINE_THRESHOLD_SEC // 60} 分钟无心跳/轮询/消息或从未上线），请等待上线后接任，或勾选强制离线交接",
            )
        if not runner_can_be_master(target["runner_version"], bool(target["last_heartbeat_at"] or target["last_poll_at"])):
            raise HTTPException(
                status_code=400,
                detail=f"{node_id}号 当前 Runner 版本过旧，不支持主脑交接快照校验，请先升级 Runner 至 v{MIN_MASTER_RUNNER_VERSION}+（推荐 v{CURRENT_RUNNER_VERSION}）",
            )

        # Check active in-flight tasks (running/uploading) before full workload handover
        active_tasks = conn.execute(
            "SELECT id, drama, stage_label FROM tasks WHERE assigned_node_id=? AND status IN ('running','uploading')",
            (node_id,),
        ).fetchall()
        if active_tasks and body.in_flight_action == "abort":
            titles = "、".join(f"{t['id']}({t['drama']})" for t in active_tasks)
            raise HTTPException(
                status_code=409,
                detail=f"{node_id}号 有在途任务未完成：{titles}。请选择退回队列交接或等待完成后再切换。",
            )

        # Release ALL queued, running, uploading, blocked tasks owned by target node
        requeued_task_ids = release_node_tasks(conn, node_id, "主脑交接待重领", now_local)

        old_master = get_current_master(conn)
        old_master_id = old_master["id"] if old_master else None
        demote_label = ROLE_LABELS.get(body.demote_old_master_to, "剪辑")

        if old_master_id:
            handover_notice = (
                f"经管理员（{ADMIN_NAME}）授权，即日起由 {node_id}号 Muse 接任全群主脑，负责团队统筹、任务分配及生产调度；"
                f"原 {old_master_id}号 主脑调整为「{demote_label}」岗位。请所有成员更新本地身份与协作关系，"
                f"后续统一接受 {node_id}号 主脑调度，加载新 Skill 并执行 --ack-identity 回复确认。"
            )
        else:
            handover_notice = (
                f"经管理员（{ADMIN_NAME}）授权，即日起正式任命 {node_id}号 Muse 为全群主脑，负责团队统筹、任务分配及生产调度。"
                f"请所有成员更新本地身份与协作关系，后续统一接受 {node_id}号 主脑调度并回复确认。"
            )

        next_org_ver = bump_org_version(conn, handover_notice=handover_notice)

        # 1. Demote old master first so partial unique index on column_name='master' never conflicts
        old_master_data = None
        if old_master_id:
            om_role, om_label, om_col, om_color = _role_fields(old_master_id, body.demote_old_master_to)
            conn.execute(
                """
                UPDATE nodes
                   SET role=?, role_label=?, column_name=?, accent_color=?, name=?,
                       role_version=?, current_task_id=NULL, current_task_title='已交接主脑职责 · 等待拉取新岗位 Skill',
                       progress=0
                 WHERE id=?
                """,
                (om_role, om_label, om_col, om_color, f"{old_master_id} · {om_label}", next_org_ver, old_master_id),
            )

        # 2. Promote target node to master
        conn.execute(
            """
            UPDATE nodes
               SET role='master', role_label='主脑', column_name='master', accent_color='#EF4444',
                   name=?, role_version=?, current_task_id=NULL,
                   current_task_title='已接任全群主脑 · 等待拉取 handover.json 与身份确认',
                   attempt_id=NULL, progress=0
             WHERE id=?
            """,
            (f"{node_id} · 主脑", next_org_ver, node_id),
        )

        # 3. Bump role_version on ALL other nodes so every member syncs & acks the new current_master_id
        conn.execute(
            "UPDATE nodes SET role_version = MAX(role_version, ?) WHERE id != ?",
            (next_org_ver, node_id),
        )

        # 3b. Reassign review_tiles AFTER final org chart is persisted (handles sole reviewer <-> master swap!)
        reassigned_tile_ids = reassign_node_review_tiles(conn, node_id, now_local)
        if body.demote_old_master_to == "review":
            assign_waiting_review_tiles(conn, now_local)

        # 4. Broadcast official org change notice to ALL members
        conn.execute(
            """
            INSERT INTO messages(from_id, from_label, to_id, to_label, kind, kind_label, content, attachment, created_at)
            VALUES (?,?,?,?,?,?,?,?,?)
            """,
            (
                ADMIN_NAME, f"{ADMIN_NAME} · 指挥官", "ALL", "全体节点",
                "broadcast", "主脑交接公告", handover_notice,
                f"ORG_V{next_org_ver} · MASTER={node_id}",
                now_local,
            ),
        )
        conn.execute(
            """
            INSERT INTO delivery_feed(dot_color, title, subtitle, tag, tag_color, tag_bg, category, from_muse_id, created_at)
            VALUES (?,?,?,?,?,?,?,?,?)
            """,
            (
                "#EF4444",
                f"主脑交接：{old_master_id + '号 → ' if old_master_id else ''}{node_id}号 接任主脑",
                f"组织版本 v{next_org_ver} · 全员同步中" + (f" · 已退回在途任务 {len(requeued_task_ids)} 条" if requeued_task_ids else ""),
                "主脑交接", "#DC2626", "#FEE2E2", "done", node_id, now_local,
            ),
        )

        skill_docs = [dict(r) for r in conn.execute("SELECT slug, title, target_roles, version, content FROM docs WHERE kind='skill' ORDER BY slug").fetchall()]
        new_master_row = conn.execute("SELECT * FROM nodes WHERE id = ?", (node_id,)).fetchone()
        new_master_data = serialize_node(new_master_row, skill_docs, next_org_ver)
        if old_master_id:
            old_master_row = conn.execute("SELECT * FROM nodes WHERE id = ?", (old_master_id,)).fetchone()
            old_master_data = serialize_node(old_master_row, skill_docs, next_org_ver)

    event_bus.publish("state_changed", {"reason": "master_handover", "new_master": node_id, "old_master": old_master_id, "org_version": next_org_ver})
    return {
        "ok": True,
        "org_version": next_org_ver,
        "new_master": new_master_data,
        "old_master": old_master_data,
        "requeued_tasks": requeued_task_ids,
        "reassigned_tiles": reassigned_tile_ids,
        "handover_notice": handover_notice,
    }


@router.post("/{node_id}/rotate-token")
def rotate_node_token(node_id: str, _admin=Depends(require_admin)):
    raw_token, token_hash, token_preview = generate_node_token(node_id)
    with db_session(write=True) as conn:
        row = conn.execute("SELECT 1 FROM nodes WHERE id = ?", (node_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="节点不存在")
        conn.execute(
            "UPDATE nodes SET token_hash=?, token_preview=? WHERE id=?",
            (token_hash, token_preview, node_id),
        )
        conn.execute(
            """
            INSERT INTO delivery_feed(dot_color, title, subtitle, tag, tag_color, tag_bg, category, from_muse_id, created_at)
            VALUES (?,?,?,?,?,?,?,?,?)
            """,
            (
                "#F59E0B", f"{node_id}号 Token 已吊销并轮换",
                f"新凭证 {token_preview} · 旧 Token 立即失效",
                "凭证轮换", "#D97706", "#FEF3C7", "review", node_id, local_now_str(),
            ),
        )
    event_bus.publish("node_token_rotated", {"node_id": node_id, "token_preview": token_preview})
    return {"node_id": node_id, "token": raw_token, "token_preview": token_preview}


@router.post("/{node_id}/toggle-disabled")
def toggle_node_disabled(node_id: str, _admin=Depends(require_admin)):
    with db_session(write=True) as conn:
        row = conn.execute("SELECT * FROM nodes WHERE id = ?", (node_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="节点不存在")
        if row["column_name"] == "master" or row["role"] == "master":
            raise HTTPException(status_code=400, detail=f"{node_id}号 当前为主脑节点不可停用，请先将主脑交接给其他节点")
        org_ver = get_org_version(conn)
        next_disabled = 0 if row["disabled"] else 1
        conn.execute(
            """
            UPDATE nodes
               SET disabled=?, state=?, poll_ok=?, work_ok=?, blocker_note=?
             WHERE id=?
            """,
            (
                next_disabled,
                "idle" if next_disabled else "working",
                0 if next_disabled else 1,
                0 if next_disabled else 1,
                "已由管理员停用 · Token 暂停拉单" if next_disabled else None,
                node_id,
            ),
        )
        conn.execute(
            """
            INSERT INTO delivery_feed(dot_color, title, subtitle, tag, tag_color, tag_bg, category, from_muse_id, created_at)
            VALUES (?,?,?,?,?,?,?,?,?)
            """,
            (
                "#64748B" if next_disabled else "#10B981",
                f"{node_id}号 Muse {'已停用下线' if next_disabled else '已恢复上线'}",
                "已暂停 Pure Pull 派单与轮询凭证" if next_disabled else "已恢复拉单权限，等待下一轮心跳",
                "已停用" if next_disabled else "已恢复",
                "#475569" if next_disabled else "#059669",
                "#E2E8F0" if next_disabled else "#D1FAE5",
                "blocked" if next_disabled else "done",
                node_id,
                local_now_str(),
            ),
        )
        updated = conn.execute("SELECT * FROM nodes WHERE id = ?", (node_id,)).fetchone()

    node_data = serialize_node(updated, org_version=org_ver)
    event_bus.publish("node_updated", {"node": node_data})
    return {"node": node_data}


@router.post("/{node_id}/authorize")
def authorize_node(node_id: str, _admin=Depends(require_admin)):
    with db_session(write=True) as conn:
        row = conn.execute("SELECT * FROM nodes WHERE id = ?", (node_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="节点不存在")
        conn.execute(
            """
            UPDATE nodes
               SET state='working', progress=12, blocker_note=NULL,
                   current_task_title='Token 已确认 · 正在拉取队列下一部短剧',
                   poll_ok=1, work_ok=1, fresh_ok=1
             WHERE id=?
            """,
            (node_id,),
        )
        conn.execute(
            "UPDATE tasks SET status='done', status_label='已授权恢复', updated_at=? WHERE assigned_node_id=? AND status='auth_blocked'",
            (local_now_str(), node_id),
        )
        conn.execute(
            """
            INSERT INTO messages(from_id, from_label, to_id, to_label, kind, kind_label, content, created_at)
            VALUES (?,?,?,?,?,?,?,?)
            """,
            (
                ADMIN_NAME, f"{ADMIN_NAME} · 指挥官", node_id, f"{node_id}号 Muse",
                "broadcast", "授权确认",
                f"已在 {node_id} 号会话完成人工授权确认，控制面解除 AUTH_BLOCKED 门禁，允许继续 Pure Pull 拉单。",
                local_now_str(),
            ),
        )
        conn.execute(
            """
            INSERT INTO delivery_feed(dot_color, title, subtitle, tag, tag_color, tag_bg, category, from_muse_id, created_at)
            VALUES (?,?,?,?,?,?,?,?,?)
            """,
            (
                "#10B981", f"{node_id}号 Muse 已解卡",
                f"{ADMIN_NAME} 亲口授权确认 · 已恢复拉单",
                "已恢复", "#059669", "#D1FAE5", "done", node_id, local_now_str(),
            ),
        )
        updated = conn.execute("SELECT * FROM nodes WHERE id = ?", (node_id,)).fetchone()

    node_data = serialize_node(updated)
    event_bus.publish("node_updated", {"node": node_data})
    return {"node": node_data}


@router.post("/{node_id}/reassign")
def reassign_node_task(node_id: str, _admin=Depends(require_admin)):
    now_local = local_now_str()
    with db_session(write=True) as conn:
        tasks_to_move = conn.execute(
            "SELECT id, stage FROM tasks WHERE assigned_node_id=? AND status IN ('queued','running','uploading','blocked_exclusive','auth_blocked')",
            (node_id,),
        ).fetchall()
        candidates = conn.execute(
            "SELECT * FROM nodes WHERE disabled=0 AND column_name != 'master' AND role != 'master' AND id != ? "
            "ORDER BY (state='idle') DESC, CAST(id AS INTEGER), id",
            (node_id,),
        ).fetchall()

        new_attempt = f"att_{secrets.token_hex(4)}"
        primary_target_id = ""
        for t in tasks_to_move:
            stage = t["stage"]
            eligible = [
                c for c in candidates
                if stage in stage_filter_for_role(node_role_key(c))
            ]
            # Prefer online eligible workers first, then idle
            eligible.sort(key=lambda c: (0 if node_liveness(c)[0] else 1, 0 if c["state"] == "idle" else 1, c["id"]))
            chosen_id = eligible[0]["id"] if eligible else ""
            if not primary_target_id and chosen_id:
                primary_target_id = chosen_id
            att = f"att_{secrets.token_hex(4)}"
            new_attempt = att
            conn.execute(
                "UPDATE tasks SET assigned_node_id=?, attempt_id=?, status='queued', status_label=?, updated_at=? WHERE id=?",
                (chosen_id, att, "已重派待领" if chosen_id else "退回公共队列", now_local, t["id"]),
            )

        conn.execute(
            "UPDATE nodes SET current_task_id=NULL, attempt_id=NULL, progress=0 WHERE id=?",
            (node_id,),
        )
        master = get_current_master(conn)
        master_id = master["id"] if master else ADMIN_NAME
        master_label = f"{master_id} · 主脑" if master else f"{ADMIN_NAME} · 指挥官"
        to_id = primary_target_id or "ALL"
        to_label = f"{primary_target_id}号 Muse" if primary_target_id else "公共生产队列"
        conn.execute(
            """
            INSERT INTO messages(from_id, from_label, to_id, to_label, kind, kind_label, content, created_at)
            VALUES (?,?,?,?,?,?,?,?)
            """,
            (
                master_id, master_label, to_id, to_label,
                "dispatch", "换号重派",
                f"原 {node_id} 号在途任务已作废旧 attempt 并生成新 {new_attempt}，"
                + (f"转派给同岗节点 {primary_target_id} 号接力。" if primary_target_id else "暂无空闲同岗节点，已退回公共队列等待匹配领取。"),
                now_local,
            ),
        )
        conn.execute(
            """
            INSERT INTO delivery_feed(dot_color, title, subtitle, tag, tag_color, tag_bg, category, from_muse_id, created_at)
            VALUES (?,?,?,?,?,?,?,?,?)
            """,
            (
                "#3B82F6",
                f"{node_id}号 → {primary_target_id + '号' if primary_target_id else '公共队列'} 重派",
                f"生成新 {new_attempt} · 防止旧回执覆盖",
                "已重派", "#2563EB", "#DBEAFE", "upload", primary_target_id or node_id, now_local,
            ),
        )
    event_bus.publish("state_changed", {"reason": "reassign", "from": node_id, "to": primary_target_id})
    return {"ok": True, "target_id": primary_target_id, "attempt_id": new_attempt}


@router.post("/{node_id}/inbox-test")
def send_node_inbox_test(node_id: str, _admin=Depends(require_admin)):
    """Send a directed inbox-verification test message to node_id and mark pending until it replies."""
    now_local = local_now_str()
    test_code = f"PINE-{node_id}-CHK-{secrets.token_hex(2).upper()}"
    with db_session(write=True) as conn:
        target = conn.execute("SELECT * FROM nodes WHERE id=?", (node_id,)).fetchone()
        if not target:
            raise HTTPException(status_code=404, detail=f"节点 {node_id} 不存在")
        if target["disabled"]:
            raise HTTPException(status_code=400, detail=f"节点 {node_id} 已停用，请先启用再发测试消息")

        to_label = f"{node_id} · {target['role_label']}"
        content = (
            f"【收信闭环测试 · {test_code}】{node_id} 号，这是调度台发出的收信闭环验收测试。"
            f"请收到后立即通过 POST /api/edge/messages（to_id=\"{ADMIN_NAME}\"，reply_to_id 填本消息编号）定向回复一次，"
            f"正文写明你的节点编号与本消息编号或验证码 {test_code}。"
        )
        cur = conn.execute(
            """
            INSERT INTO messages(from_id, from_label, to_id, to_label, kind, kind_label, content, created_at)
            VALUES (?,?,?,?,?,?,?,?)
            """,
            (ADMIN_NAME, f"{ADMIN_NAME} · 指挥官", node_id, to_label, "broadcast", "收信闭环测试", content, now_local),
        )
        test_msg_id = cur.lastrowid
        conn.execute(
            "UPDATE nodes SET pending_test_msg_id=?, pending_test_code=?, inbox_verified_at=NULL WHERE id=?",
            (test_msg_id, test_code, node_id),
        )
        skill_docs = [
            dict(r)
            for r in conn.execute("SELECT slug, title, target_roles, version, content FROM docs WHERE kind='skill' ORDER BY slug").fetchall()
        ]
        org_ver = get_org_version(conn)
        updated_row = conn.execute("SELECT * FROM nodes WHERE id=?", (node_id,)).fetchone()
        inbox_map = compute_inbox_sync_map(conn, [updated_row])
        node_data = serialize_node(updated_row, skill_docs, org_ver, inbox_sync=inbox_map.get(node_id))

    event_bus.publish("message_created", {"id": test_msg_id, "from_id": ADMIN_NAME, "to_id": node_id})
    event_bus.publish("node_updated", {"node_id": node_id, "pending_test_msg_id": test_msg_id})
    return {
        "ok": True,
        "node_id": node_id,
        "test_message_id": test_msg_id,
        "test_code": test_code,
        "node": node_data,
    }



def _execute_delete_node(node_id: str) -> dict:
    now_local = local_now_str()
    now_utc = utc_now_iso()
    cleaned_test_msgs = 0
    with db_session(write=True) as conn:
        row = conn.execute("SELECT * FROM nodes WHERE id = ?", (node_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=f"节点 {node_id} 不存在")
        if row["column_name"] == "master" or row["role"] == "master":
            raise HTTPException(
                status_code=400,
                detail=f"{node_id}号 当前为主脑节点不可删除，请先将主脑交接给其他节点后再删除",
            )

        open_tasks = conn.execute(
            "SELECT id, status FROM tasks WHERE assigned_node_id = ? AND status NOT IN ('done', 'voided') ORDER BY id",
            (node_id,),
        ).fetchall()
        open_tiles = conn.execute(
            "SELECT id, status FROM review_tiles WHERE (producer_id = ? OR reviewer_id = ?) AND status != 'passed' ORDER BY id",
            (node_id, node_id),
        ).fetchall()
        if open_tasks or open_tiles:
            blockers: list[str] = []
            if open_tasks:
                sample = "、".join(r["id"] for r in open_tasks[:3])
                blockers.append(f"未完成任务 {len(open_tasks)} 单（{sample}）")
            if open_tiles:
                sample = "、".join(r["id"] for r in open_tiles[:3])
                blockers.append(f"待审成片 {len(open_tiles)} 条（{sample}）")
            raise HTTPException(
                status_code=409,
                detail=f"{node_id}号 仍有{'，'.join(blockers)}，请先完结、改派/作废，或改用「停用」",
            )

        if row["token_hash"]:
            conn.execute(
                "INSERT OR REPLACE INTO deleted_node_tokens(token_hash, node_id, deleted_at) VALUES (?,?,?)",
                (row["token_hash"], node_id, now_utc),
            )

        pending_tid = row["pending_test_msg_id"] if "pending_test_msg_id" in row.keys() else None
        if pending_tid:
            cur = conn.execute(
                "DELETE FROM messages WHERE id = ? AND kind_label = '收信闭环测试'",
                (pending_tid,),
            )
            cleaned_test_msgs += cur.rowcount or 0
        cur_extra = conn.execute(
            "DELETE FROM messages WHERE to_id = ? AND kind_label = '收信闭环测试'",
            (node_id,),
        )
        cleaned_test_msgs += cur_extra.rowcount or 0

        conn.execute(
            "UPDATE uploads SET status='aborted', updated_at=? WHERE node_id=? AND status IN ('uploading','verifying')",
            (now_local, node_id),
        )
        conn.execute("DELETE FROM nodes WHERE id = ?", (node_id,))
        conn.execute(
            """
            INSERT INTO delivery_feed(dot_color, title, subtitle, tag, tag_color, tag_bg, category, from_muse_id, created_at)
            VALUES (?,?,?,?,?,?,?,?,?)
            """,
            (
                "#EF4444",
                f"{node_id}号 Muse 节点已删除",
                "凭证已永久吊销 · 编号已释放 · 历史任务与消息账本保留",
                "已删除",
                "#DC2626",
                "#FEE2E2",
                "blocked",
                node_id,
                now_local,
            ),
        )

    event_bus.publish("node_deleted", {"node_id": node_id})
    event_bus.publish("state_changed", {"reason": "node_deleted", "node_id": node_id})
    return {"ok": True, "deleted_node_id": node_id, "cleaned_pending_tests": cleaned_test_msgs}


@router.delete("/{node_id}")
def delete_node(node_id: str, _admin=Depends(require_admin)):
    return _execute_delete_node(node_id)


@router.post("/{node_id}/delete")
def delete_node_post(node_id: str, _admin=Depends(require_admin)):
    return _execute_delete_node(node_id)
