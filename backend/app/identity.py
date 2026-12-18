from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
from datetime import datetime, timezone
from typing import Any

from .config import ADMIN_NAME
from .db import local_now_str, utc_now_iso

CURRENT_RUNNER_VERSION = "2.0.2"
MIN_IDENTITY_RUNNER_VERSION = "2.0.0"
MIN_MASTER_RUNNER_VERSION = "2.0.1"

ROLE_LABELS = {
    "master": "主脑",
    "edit": "剪辑",
    "supply": "供料",
    "review": "审核",
}

ROLE_RESPONSIBILITIES = {
    "master": "统筹全群排班、任务分配、进度盯控、异常协调与交接落实。默认不直接领取普通剪辑/渲染生产单，专注调度与巡检。",
    "edit": "按 /home/hatch/cp/skills/INDEX.md 中的剪辑类 Skill 执行素材剪辑、渲染与交片入待审池，并按审核意见返工。",
    "supply": "负责下载原片、字幕转写校对、片库齐套入仓与供料准备，保障下游剪辑节点不断料。",
    "review": "负责终裁待审池成片质量，达标放行进入交付队列，不达标给出明确返工意见打回重制。",
}


def node_role_key(node: dict[str, Any] | sqlite3.Row) -> str:
    d = dict(node)
    if d.get("column_name") == "master" or d.get("role") == "master":
        return "master"
    if d.get("column_name") == "review" or d.get("role") == "review":
        return "review"
    if d.get("role_label") == "供料":
        return "supply"
    return "edit"


def get_current_master(conn: sqlite3.Connection) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM nodes WHERE column_name='master' ORDER BY CAST(id AS INTEGER), id LIMIT 1"
    ).fetchone()
    return dict(row) if row else None


def log_review_tile_audit(
    conn: sqlite3.Connection,
    *,
    tile_id: str,
    task_id: str | None = None,
    drama: str = "",
    ep: str = "",
    review_stage: str = "",
    action: str,
    actor_id: str = "",
    actor_label: str = "",
    from_status: str = "",
    to_status: str = "",
    from_reviewer: str = "",
    to_reviewer: str = "",
    reason: str = "",
    source: str = "",
    created_at: str | None = None,
) -> None:
    """Append an immutable audit log record for every review_tile creation, mutation, pass, rework, reassign, or deletion."""
    ts = created_at or local_now_str()
    conn.execute(
        """
        INSERT INTO review_tile_audit_logs(
            tile_id, task_id, drama, ep, review_stage, action,
            actor_id, actor_label, from_status, to_status,
            from_reviewer, to_reviewer, reason, source, created_at
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            tile_id or "",
            task_id,
            drama or "",
            ep or "",
            review_stage or "",
            action or "",
            actor_id or "",
            actor_label or "",
            from_status or "",
            to_status or "",
            from_reviewer or "",
            to_reviewer or "",
            (reason or "")[:500],
            source or "",
            ts,
        ),
    )


def get_meta(conn: sqlite3.Connection, key: str, default: str = "") -> str:
    row = conn.execute("SELECT value FROM cluster_meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        """
        INSERT INTO cluster_meta(key, value, updated_at) VALUES (?, ?, ?)
        ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
        """,
        (key, value, utc_now_iso()),
    )


def get_org_version(conn: sqlite3.Connection) -> int:
    raw = get_meta(conn, "org_version", "1")
    try:
        return max(1, int(raw))
    except Exception:
        return 1


def get_next_monotonic_version(conn: sqlite3.Connection) -> int:
    """Strictly monotonic identity version across both single-node role changes and global master handovers."""
    org_ver = get_org_version(conn)
    row = conn.execute(
        "SELECT COALESCE(MAX(MAX(role_version, synced_role_version, acked_role_version)), 1) AS mv FROM nodes"
    ).fetchone()
    max_node_ver = int(row["mv"] or 1) if row else 1
    return max(org_ver, max_node_ver) + 1


def bump_org_version(conn: sqlite3.Connection, handover_notice: str | None = None) -> int:
    next_ver = get_next_monotonic_version(conn)
    set_meta(conn, "org_version", str(next_ver))
    if handover_notice is not None:
        set_meta(conn, "last_handover_notice", handover_notice)
    return next_ver


def _version_tuple(v: str) -> tuple[int, ...]:
    parts = []
    for p in (v or "").strip().split("."):
        try:
            parts.append(int(p))
        except Exception:
            parts.append(0)
    return tuple(parts) if parts else (0,)


NODE_ONLINE_THRESHOLD_SEC = 900          # 15 minutes (tolerant of long renders/reviews/downloads)
NODE_LONG_OFFLINE_THRESHOLD_SEC = 3600   # 60 minutes


def age_seconds(ts_str: str | None) -> int | None:
    if not ts_str:
        return None
    try:
        dt = datetime.strptime(ts_str[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        return max(0, int((datetime.now(timezone.utc) - dt).total_seconds()))
    except Exception:
        return None


def node_liveness(node: dict[str, Any] | sqlite3.Row) -> tuple[bool, bool, int]:
    """Return (is_online, is_long_offline, effective_age_sec) across independent heartbeat/poll/message channels."""
    d = dict(node)
    if d.get("disabled"):
        return False, True, 999999
    hb_age = age_seconds(d.get("last_heartbeat_at"))
    poll_age = age_seconds(d.get("last_poll_at"))
    msg_age = age_seconds(d.get("last_message_at"))
    ages = [a for a in (hb_age, poll_age, msg_age) if a is not None]
    eff_age = min(ages) if ages else int(d.get("poll_age_sec") or 999999)
    is_online = bool(ages) and eff_age <= NODE_ONLINE_THRESHOLD_SEC
    is_long_offline = (not is_online) and (eff_age > NODE_LONG_OFFLINE_THRESHOLD_SEC or not ages)
    return is_online, is_long_offline, eff_age


def stage_filter_for_role(role_key: str) -> tuple[str, ...]:
    """Single source of truth for which task stages each role can claim or be reassigned."""
    if role_key == "master":
        return ()
    if role_key == "review":
        return ("review",)
    if role_key == "supply":
        return ("deliver",)
    return ("edit", "render")


def compute_skill_sync(d: dict[str, Any], skill_docs: list[dict[str, Any]] | None) -> dict[str, Any]:
    if skill_docs is None:
        return {"total": 0, "synced": 0, "outdated": 0, "missing": 0, "items": []}
    role_key = node_role_key(d)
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
        items.append({"slug": sk["slug"], "title": sk["title"], "version": sk["version"], "status": st})
    return {"total": len(items), "synced": synced, "outdated": outdated, "missing": missing, "items": items}


def runner_needs_upgrade(runner_version: str | None, has_heartbeat: bool) -> bool:
    if not has_heartbeat:
        return False
    rv = (runner_version or "").strip()
    if rv.lower() == "connector":
        return False
    if not rv:
        return True
    return _version_tuple(rv) < _version_tuple(MIN_IDENTITY_RUNNER_VERSION)


def runner_can_be_master(runner_version: str | None, has_heartbeat: bool) -> bool:
    if not has_heartbeat:
        return True
    rv = (runner_version or "").strip()
    if rv.lower() == "connector":
        return True
    if not rv:
        return False
    return _version_tuple(rv) >= _version_tuple(MIN_MASTER_RUNNER_VERSION)


def runner_has_update(runner_version: str | None, has_heartbeat: bool) -> bool:
    if not has_heartbeat:
        return False
    rv = (runner_version or "").strip()
    if rv.lower() == "connector":
        return False
    if not rv:
        return True
    return _version_tuple(rv) < _version_tuple(CURRENT_RUNNER_VERSION)


def pick_active_reviewer(
    conn: sqlite3.Connection,
    prefer_slot: int = 0,
    exclude_node_id: str | None = None,
) -> str | None:
    """Priority reviewer selection:
    1. Online & idle
    2. Online & working (lowest active review load)
    3. Briefly offline (<=30m) & enabled (fallback)
    Never picks disabled, non-review, master, or long-offline (>30m) nodes.
    """
    if exclude_node_id:
        rows = conn.execute(
            "SELECT * FROM nodes WHERE disabled=0 AND column_name='review' AND role!='master' AND id != ? "
            "ORDER BY CAST(id AS INTEGER), id",
            (exclude_node_id,),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM nodes WHERE disabled=0 AND column_name='review' AND role!='master' "
            "ORDER BY CAST(id AS INTEGER), id"
        ).fetchall()
    if not rows:
        return None

    load_rows = conn.execute(
        "SELECT reviewer_id, COUNT(*) AS c FROM review_tiles WHERE status IN ('reviewing','rework') AND reviewer_id IS NOT NULL GROUP BY reviewer_id"
    ).fetchall()
    loads = {r["reviewer_id"]: int(r["c"]) for r in load_rows}

    ranked: list[tuple[int, int, int, str]] = []
    for idx, r in enumerate(rows):
        d = dict(r)
        is_online, is_long_offline, _ = node_liveness(d)
        # Never assign to long-offline (>30m) reviewers when they have previously heartbeated
        if is_long_offline and d.get("last_heartbeat_at"):
            continue
        if is_online and d.get("state") == "idle":
            tier = 0
        elif is_online:
            tier = 1
        else:
            tier = 2  # briefly offline or newly onboarded fallback
        ranked.append((tier, loads.get(d["id"], 0), (idx - prefer_slot) % max(1, len(rows)), d["id"]))

    if not ranked:
        return None
    ranked.sort()
    return ranked[0][3]


def sync_node_work_state(conn: sqlite3.Connection, node_id: str | None) -> None:
    """Keep nodes.state / current_task_* / progress strictly synchronized with ground-truth tasks & review_tiles."""
    if not node_id:
        return
    row = conn.execute(
        "SELECT id, disabled, state, column_name FROM nodes WHERE id=?",
        (node_id,),
    ).fetchone()
    if not row:
        return
    if row["disabled"]:
        conn.execute(
            "UPDATE nodes SET state='idle', progress=0, current_task_id=NULL, current_task_title=NULL, attempt_id=NULL WHERE id=?",
            (node_id,),
        )
        return
    if row["state"] in ("auth_blocked", "rebooting"):
        return

    if row["column_name"] == "review":
        active_tile = conn.execute(
            """
            SELECT id, task_id, drama, ep, status, review_stage
              FROM review_tiles
             WHERE reviewer_id=? AND status IN ('reviewing', 'rework')
             ORDER BY updated_at ASC
             LIMIT 1
            """,
            (node_id,),
        ).fetchone()
        if active_tile:
            is_draft = (active_tile["review_stage"] or "final") == "draft"
            if active_tile["status"] == "rework":
                title_prefix = "底稿返工复审" if is_draft else "成片返工复审"
            else:
                title_prefix = "底稿初审" if is_draft else "成片终审"
            conn.execute(
                """
                UPDATE nodes
                   SET state='working',
                       progress=?,
                       current_task_id=?,
                       current_task_title=?,
                       attempt_id=NULL
                 WHERE id=?
                """,
                (
                    25 if active_tile["status"] == "rework" else 50,
                    active_tile["task_id"] or active_tile["id"],
                    f"{title_prefix}：{active_tile['drama']} {active_tile['ep']}".strip(),
                    node_id,
                ),
            )
            return
        conn.execute(
            "UPDATE nodes SET state='idle', progress=0, current_task_id=NULL, current_task_title=NULL, attempt_id=NULL WHERE id=?",
            (node_id,),
        )
        return

    active_task = conn.execute(
        """
        SELECT id, drama, stage_label, progress, attempt_id
          FROM tasks
         WHERE assigned_node_id=? AND status IN ('running', 'uploading')
         ORDER BY updated_at DESC
         LIMIT 1
        """,
        (node_id,),
    ).fetchone()
    if active_task:
        conn.execute(
            """
            UPDATE nodes
               SET state='working',
                   progress=?,
                   current_task_id=?,
                   current_task_title=?,
                   attempt_id=?
             WHERE id=?
            """,
            (
                int(active_task["progress"] or 0),
                active_task["id"],
                f"{active_task['drama']} · {active_task['stage_label']}",
                active_task["attempt_id"],
                node_id,
            ),
        )
        return

    if row["column_name"] == "master":
        active_cluster_tasks = int(
            conn.execute(
                "SELECT COUNT(*) AS c FROM tasks WHERE status IN ('queued','running','uploading','pending_review')"
            ).fetchone()["c"]
        )
        active_cluster_tiles = int(
            conn.execute(
                "SELECT COUNT(*) AS c FROM review_tiles WHERE status != 'passed'"
            ).fetchone()["c"]
        )
        if active_cluster_tasks + active_cluster_tiles > 0:
            conn.execute(
                """
                UPDATE nodes
                   SET state='working',
                       progress=100,
                       current_task_id=NULL,
                       current_task_title=?,
                       attempt_id=NULL
                 WHERE id=?
                """,
                (f"统筹中 · {active_cluster_tasks} 项任务 / {active_cluster_tiles} 待审", node_id),
            )
            return

    conn.execute(
        """
        UPDATE nodes
           SET state='idle',
               progress=0,
               current_task_id=NULL,
               current_task_title=NULL,
               attempt_id=NULL
         WHERE id=?
        """,
        (node_id,),
    )


def sync_master_work_state(conn: sqlite3.Connection) -> None:
    master = get_current_master(conn)
    if master:
        sync_node_work_state(conn, master["id"])


def assign_waiting_review_tiles(conn: sqlite3.Connection, now_local: str) -> list[str]:
    """Promote unassigned waiting review_tiles when an eligible reviewer becomes available."""
    active_count = conn.execute(
        "SELECT COUNT(*) AS c FROM review_tiles WHERE status IN ('reviewing','rework')"
    ).fetchone()["c"]
    reviewer_cnt = int(
        conn.execute("SELECT COUNT(*) AS c FROM nodes WHERE disabled=0 AND column_name='review' AND role!='master'").fetchone()["c"]
    )
    max_concurrent = max(3, reviewer_cnt * 3)
    capacity = max(0, max_concurrent - int(active_count))
    if capacity <= 0:
        return []
    waiting = conn.execute(
        "SELECT id, slot_index, producer_id, task_id, drama, ep, review_stage FROM review_tiles WHERE status='waiting' AND (reviewer_id IS NULL OR reviewer_id='') "
        "ORDER BY updated_at ASC LIMIT ?",
        (capacity,),
    ).fetchall()
    assigned: list[str] = []
    for idx, w in enumerate(waiting):
        rev = pick_active_reviewer(conn, prefer_slot=w["slot_index"] + idx, exclude_node_id=w["producer_id"])
        if not rev:
            break
        conn.execute(
            "UPDATE review_tiles SET status='reviewing', reviewer_id=?, updated_at=? WHERE id=?",
            (rev, now_local, w["id"]),
        )
        log_review_tile_audit(
            conn,
            tile_id=w["id"],
            task_id=w["task_id"],
            drama=w["drama"],
            ep=w["ep"],
            review_stage=w["review_stage"] or "final",
            action="promoted",
            actor_id="system",
            actor_label="系统调度",
            from_status="waiting",
            to_status="reviewing",
            from_reviewer="",
            to_reviewer=rev,
            reason="审核工位空出自动递补",
            source="assign_waiting",
            created_at=now_local,
        )
        sync_node_work_state(conn, rev)
        assigned.append(w["id"])
    return assigned


def release_node_tasks(
    conn: sqlite3.Connection,
    node_id: str,
    status_label: str,
    now_local: str,
) -> list[str]:
    """Release all queued/running/uploading/blocked tasks owned by node_id back to public queue."""
    requeued_tasks: list[str] = []
    rows = conn.execute(
        """
        SELECT id FROM tasks
         WHERE assigned_node_id=?
           AND status IN ('queued','running','uploading','blocked_exclusive','auth_blocked','reboot_recover')
        """,
        (node_id,),
    ).fetchall()
    for t in rows:
        new_att = f"att_{secrets.token_hex(4)}"
        conn.execute(
            """
            UPDATE tasks
               SET assigned_node_id='', status='queued', status_label=?,
                   attempt_id=?, updated_at=?
             WHERE id=?
            """,
            (status_label, new_att, now_local, t["id"]),
        )
        requeued_tasks.append(t["id"])
    sync_node_work_state(conn, node_id)
    return requeued_tasks


def reassign_node_review_tiles(
    conn: sqlite3.Connection,
    node_id: str,
    now_local: str,
) -> list[str]:
    """Reassign all active review_tiles owned by node_id against the CURRENT org chart."""
    reassigned_tiles: list[str] = []
    tile_rows = conn.execute(
        "SELECT id, slot_index, producer_id, task_id, drama, ep, status, review_stage FROM review_tiles WHERE reviewer_id=? AND status != 'passed' ORDER BY slot_index",
        (node_id,),
    ).fetchall()
    for idx, tr in enumerate(tile_rows):
        new_rev = pick_active_reviewer(conn, prefer_slot=tr["slot_index"] + idx, exclude_node_id=node_id)
        if new_rev and new_rev == tr["producer_id"]:
            new_rev = pick_active_reviewer(conn, prefer_slot=tr["slot_index"] + idx + 1, exclude_node_id=tr["producer_id"])
        if new_rev and new_rev != node_id:
            conn.execute(
                "UPDATE review_tiles SET status='reviewing', reviewer_id=?, updated_at=? WHERE id=?",
                (new_rev, now_local, tr["id"]),
            )
            log_review_tile_audit(
                conn,
                tile_id=tr["id"],
                task_id=tr["task_id"],
                drama=tr["drama"],
                ep=tr["ep"],
                review_stage=tr["review_stage"] or "final",
                action="handover_reassigned",
                actor_id="system",
                actor_label="岗位交接",
                from_status=tr["status"],
                to_status="reviewing",
                from_reviewer=node_id,
                to_reviewer=new_rev,
                reason=f"{node_id}号岗位变更自动转派",
                source="handover",
                created_at=now_local,
            )
            sync_node_work_state(conn, new_rev)
        else:
            conn.execute(
                "UPDATE review_tiles SET status='waiting', reviewer_id=NULL, updated_at=? WHERE id=?",
                (now_local, tr["id"]),
            )
            log_review_tile_audit(
                conn,
                tile_id=tr["id"],
                task_id=tr["task_id"],
                drama=tr["drama"],
                ep=tr["ep"],
                review_stage=tr["review_stage"] or "final",
                action="handover_reassigned",
                actor_id="system",
                actor_label="岗位交接",
                from_status=tr["status"],
                to_status="waiting",
                from_reviewer=node_id,
                to_reviewer="",
                reason=f"{node_id}号岗位变更且暂无其他审核员，退回待审队列",
                source="handover",
                created_at=now_local,
            )
        reassigned_tiles.append(tr["id"])
    sync_node_work_state(conn, node_id)
    return reassigned_tiles


def handover_node_workload(
    conn: sqlite3.Connection,
    node_id: str,
    status_label: str,
    now_local: str,
) -> tuple[list[str], list[str]]:
    """Release all tasks AND reassign active review_tiles owned by node_id."""
    return (
        release_node_tasks(conn, node_id, status_label, now_local),
        reassign_node_review_tiles(conn, node_id, now_local),
    )


def compute_identity_sync(node: dict[str, Any], org_version: int) -> dict[str, Any]:
    target_ver = max(int(node.get("role_version") or 1), org_version)
    synced_ver = int(node.get("synced_role_version") or 0)
    handover_ver = int(node.get("handover_synced_version") or 0)
    acked_ver = int(node.get("acked_role_version") or 0)
    rv = (node.get("runner_version") or "").strip()
    has_hb = bool(node.get("last_heartbeat_at") or node.get("last_poll_at"))
    needs_upgrade = runner_needs_upgrade(rv, has_hb)
    can_be_master = runner_can_be_master(rv, has_hb)
    update_available = runner_has_update(rv, has_hb)
    is_master = node_role_key(node) == "master"
    handover_ready = (handover_ver >= target_ver) if is_master else True

    if needs_upgrade:
        status = "legacy_runner"
    elif acked_ver >= target_ver and handover_ready:
        status = "acked"
    elif synced_ver >= target_ver and handover_ready:
        status = "synced"
    else:
        status = "pending"

    return {
        "roleVersion": target_ver,
        "syncedRoleVersion": synced_ver,
        "handoverSyncedVersion": handover_ver,
        "handoverReady": handover_ready,
        "ackedRoleVersion": acked_ver,
        "identityAckedAt": node.get("identity_acked_at"),
        "runnerVersion": rv or None,
        "minRunnerVersion": MIN_IDENTITY_RUNNER_VERSION,
        "minMasterRunnerVersion": MIN_MASTER_RUNNER_VERSION,
        "latestRunnerVersion": CURRENT_RUNNER_VERSION,
        "needsRunnerUpgrade": needs_upgrade,
        "canBeMaster": can_be_master,
        "runnerUpdateAvailable": update_available,
        "status": status,
    }


def build_identity_payload(conn: sqlite3.Connection, node: dict[str, Any] | sqlite3.Row) -> dict[str, Any]:
    d = dict(node)
    nid = d["id"]
    role_key = node_role_key(d)
    role_label = ROLE_LABELS.get(role_key, d.get("role_label") or "剪辑")
    master = get_current_master(conn)
    master_id = master["id"] if master else ""
    master_label = f"{master_id} · 主脑" if master_id else "未指定主脑"
    org_ver = get_org_version(conn)
    role_ver = max(int(d.get("role_version") or 1), org_ver)
    handover_notice = get_meta(conn, "last_handover_notice", "")
    responsibilities = ROLE_RESPONSIBILITIES.get(role_key, ROLE_RESPONSIBILITIES["edit"])

    if role_key == "master":
        collab_rule = (
            f"你当前就是全群唯一主脑（{nid} 号）。请先阅读 /home/hatch/cp/handover.json 接管在途排班与队列，"
            "向全员传达协调指令并盯控执行；普通剪辑/渲染生产单由执行节点完成，你不再领取普通生产任务。"
        )
    elif master_id:
        collab_rule = (
            f"日常排班、具体生产任务与优先级调整，统一听从当前主脑 {master_id} 号（{master_label}）统筹调度。"
            "若此前记忆中曾绑定其他编号主脑，请立即以本文件为准覆盖旧记忆。"
        )
    else:
        collab_rule = f"当前集群暂未指定主脑，请等待管理员（{ADMIN_NAME}）或调度台指派任务。"

    md_lines = [
        f"# Muse 身份配置（自动同步 · v{role_ver}）",
        "",
        f"- **节点编号**: `{nid}`",
        f"- **当前岗位**: `{role_label}` (`{role_key}`)",
        f"- **当前全群主脑**: `{master_label}`" + ("（就是你）" if role_key == "master" else ""),
        f"- **身份版本**: `v{role_ver}`（全局组织版本 `v{org_ver}`）",
        "",
        "## 岗位职责",
        responsibilities,
        "",
        "## 团队协作规则",
        collab_rule,
        "",
        "## 技能加载要求",
        "- 仅加载 `/home/hatch/cp/skills/INDEX.md` 中列出的当前有效 Skill。",
        "- 已归档到 `/home/hatch/cp/skills/_archived/` 的旧岗位技能严禁再执行。",
        "",
        "## 确认接管命令",
        f"阅读并确认本身份后，请执行：`python3 /home/hatch/cp/cp_runner.py --ack-identity {role_ver}`",
    ]
    if handover_notice:
        md_lines.extend(["", "## 最新组织变更公告", handover_notice])

    return {
        "ok": True,
        "node_id": nid,
        "role": role_key,
        "role_label": role_label,
        "column": d.get("column_name"),
        "current_master_id": master_id,
        "current_master_label": master_label,
        "org_version": org_ver,
        "role_version": role_ver,
        "responsibilities": responsibilities,
        "collaboration_rule": collab_rule,
        "handover_notice": handover_notice,
        "runner_version_required": MIN_IDENTITY_RUNNER_VERSION,
        "latest_runner_version": CURRENT_RUNNER_VERSION,
        "contract": {
            "poll_endpoint": "POST /api/edge/poll",
            "poll_messages_field": "inbox",
            "poll_messages_alias": "messages",
            "poll_cursor_request_field": "since_message_id",
            "poll_ack_request_field": "ack_message_id",
            "poll_cursor_response_field": "next_cursor_id",
            "poll_server_max_field": "server_latest_message_id",
            "poll_pagination_field": "has_more",
            "send_message_endpoint": "POST /api/edge/messages",
            "send_reply_to_field": "reply_to_id",
            "task_get_endpoint": "GET /api/edge/tasks/{task_id}",
            "task_start_endpoint": "POST /api/edge/tasks/{task_id}/start",
            "task_force_start_endpoint": "POST /api/edge/tasks/{task_id}/force-start",
            "poll_start_task_field": "start_task_id",
            "task_progress_fields": ["progress", "progress_percent"],
            "task_submit_fields": ["attempt_id", "drive_url", "cover_url", "caption_text", "ep", "review_stage", "reviewer_id", "note"],
            "review_tile_get_endpoint": "GET /api/edge/review-tiles/{tile_id}",
            "review_tile_audit_logs_endpoint": "GET /api/edge/review-tiles/audit-logs",
            "review_tile_pass_fields": ["date", "account", "drama", "ep", "drive_link", "cover_link", "caption_text", "note"],
            "review_tile_void_endpoint": "POST /api/edge/review-tiles/{tile_id}/void",
            "review_tile_reassign_endpoint": "POST /api/edge/review-tiles/{tile_id}/reassign",
            "online_threshold_sec": NODE_ONLINE_THRESHOLD_SEC,
        },
        "identity_md": "\n".join(md_lines) + "\n",
    }


def _local_age_seconds(ts_str: str | None) -> int | None:
    if not ts_str:
        return None
    try:
        dt = datetime.strptime(ts_str[:19], "%Y-%m-%d %H:%M:%S")
        return max(0, int((datetime.now() - dt).total_seconds()))
    except Exception:
        return None


def compute_inbox_sync_map(
    conn: sqlite3.Connection,
    node_rows: list[Any],
) -> dict[str, dict[str, Any]]:
    """Compute per-node message cursor lag, server latest deliverable ID, and inbox verification status."""
    node_dicts = [dict(r) for r in node_rows]
    if not node_dicts:
        return {}
    node_ids = {d["id"] for d in node_dicts}

    # Single lightweight scan of message metadata (id, to_id, created_at)
    msg_rows = conn.execute("SELECT id, to_id, created_at FROM messages ORDER BY id ASC").fetchall()
    all_msgs: list[tuple[int, str]] = []
    per_node_msgs: dict[str, list[tuple[int, str]]] = {nid: [] for nid in node_ids}
    global_latest_id = 0
    for mr in msg_rows:
        mid = int(mr["id"])
        if mid > global_latest_id:
            global_latest_id = mid
        to_id = mr["to_id"]
        created_at = mr["created_at"] or ""
        if to_id == "ALL":
            all_msgs.append((mid, created_at))
        elif to_id in per_node_msgs:
            per_node_msgs[to_id].append((mid, created_at))

    result: dict[str, dict[str, Any]] = {}
    for d in node_dicts:
        nid = d["id"]
        disabled = bool(d.get("disabled"))
        ack_id = int(d.get("ack_message_id") or 0)
        poll_cursor_id = int(d.get("last_poll_since_id") or 0)
        ack_reported = ack_id > 0
        effective_cursor_id = ack_id if ack_reported else poll_cursor_id

        # Merge ALL + direct messages for this node
        direct = per_node_msgs.get(nid, [])
        latest_deliverable_id = 0
        if all_msgs:
            latest_deliverable_id = max(latest_deliverable_id, all_msgs[-1][0])
        if direct:
            latest_deliverable_id = max(latest_deliverable_id, direct[-1][0])

        lag_count = 0
        oldest_unread_ts: str | None = None
        oldest_unread_id: int | None = None
        for seq in (all_msgs, direct):
            for mid, cts in seq:
                if mid > effective_cursor_id:
                    lag_count += 1
                    if oldest_unread_id is None or mid < oldest_unread_id:
                        oldest_unread_id = mid
                        oldest_unread_ts = cts

        oldest_unread_age_sec = _local_age_seconds(oldest_unread_ts) if oldest_unread_ts else 0
        lag_alert = (not disabled) and (
            lag_count > 5 or (lag_count > 0 and (oldest_unread_age_sec or 0) > 600)
        )
        result[nid] = {
            "ackMessageId": ack_id,
            "pollCursorId": poll_cursor_id,
            "effectiveCursorId": effective_cursor_id,
            "ackReported": ack_reported,
            "latestMessageId": latest_deliverable_id,
            "globalLatestMessageId": global_latest_id,
            "lagCount": lag_count,
            "oldestUnreadAgeSec": oldest_unread_age_sec or 0,
            "lagAlert": lag_alert,
            "lastAckAt": d.get("last_ack_at"),
            "inboxVerified": bool(d.get("inbox_verified_at")),
            "inboxVerifiedAt": d.get("inbox_verified_at"),
            "pendingTestMsgId": d.get("pending_test_msg_id"),
        }
    return result


def build_master_handover_snapshot(conn: sqlite3.Connection) -> dict[str, Any]:
    master = get_current_master(conn)
    org_ver = get_org_version(conn)
    handover_notice = get_meta(conn, "last_handover_notice", "")

    nodes_rows = conn.execute(
        "SELECT id, name, role, role_label, column_name, state, disabled, current_task_id, current_task_title, "
        "role_version, synced_role_version, handover_synced_version, acked_role_version, runner_version, last_heartbeat_at, last_poll_at "
        "FROM nodes ORDER BY CAST(id AS INTEGER), id"
    ).fetchall()
    team = []
    blocked_nodes = []
    for r in nodes_rows:
        d = dict(r)
        sync_info = compute_identity_sync(d, org_ver)
        item = {
            "id": d["id"],
            "role": node_role_key(d),
            "role_label": d["role_label"],
            "state": "disabled" if d["disabled"] else d["state"],
            "current_task_id": d["current_task_id"],
            "current_task_title": d["current_task_title"],
            "identity_status": sync_info["status"],
        }
        team.append(item)
        if not d["disabled"] and d["state"] in ("auth_blocked", "rebooting"):
            blocked_nodes.append(item)

    in_progress = [
        dict(r)
        for r in conn.execute(
            "SELECT id, drama, stage, stage_label, assigned_node_id, status, status_label, progress, updated_at "
            "FROM tasks WHERE status IN ('queued','running','uploading') ORDER BY updated_at DESC LIMIT 80"
        ).fetchall()
    ]
    pending_review = [
        dict(r)
        for r in conn.execute(
            "SELECT id, drama, stage, stage_label, assigned_node_id, status, status_label, drive_url, updated_at "
            "FROM tasks WHERE status = 'pending_review' ORDER BY updated_at DESC LIMIT 50"
        ).fetchall()
    ]
    review_tiles = [
        dict(r)
        for r in conn.execute(
            "SELECT id, task_id, drama, ep, status, producer_id, reviewer_id, drive_url, updated_at "
            "FROM review_tiles WHERE status != 'passed' ORDER BY slot_index LIMIT 50"
        ).fetchall()
    ]
    blocked_tasks = [
        dict(r)
        for r in conn.execute(
            "SELECT id, drama, assigned_node_id, status, status_label, remark, updated_at "
            "FROM tasks WHERE status IN ('blocked_exclusive','auth_blocked','reboot_recover') "
            "ORDER BY updated_at DESC LIMIT 30"
        ).fetchall()
    ]
    open_issues = [
        dict(r)
        for r in conn.execute(
            "SELECT id, title, severity, status, detail, created_at FROM issues ORDER BY id DESC LIMIT 20"
        ).fetchall()
    ]
    dramas = [
        dict(r)
        for r in conn.execute(
            "SELECT drama, cid, region, quota_done, quota_target, status FROM dramas ORDER BY quota_done DESC LIMIT 30"
        ).fetchall()
    ]
    admin_directives = [
        dict(r)
        for r in conn.execute(
            "SELECT id, from_id, to_id, kind_label, content, created_at FROM messages "
            "WHERE from_id = ? ORDER BY id DESC LIMIT 15",
            (ADMIN_NAME,),
        ).fetchall()
    ]
    member_reports = [
        dict(r)
        for r in conn.execute(
            "SELECT id, from_id, from_label, to_id, kind, kind_label, drama, task_id, content, created_at "
            "FROM messages WHERE from_id != ? ORDER BY id DESC LIMIT 25",
            (ADMIN_NAME,),
        ).fetchall()
    ]

    return {
        "ok": True,
        "generated_at": local_now_str(),
        "org_version": org_ver,
        "current_master_id": master["id"] if master else None,
        "handover_notice": handover_notice,
        "team_roster": team,
        "production_targets": dramas,
        "in_progress_tasks": in_progress,
        "pending_review_tasks": pending_review,
        "pending_review_tiles": review_tiles,
        "blocked_nodes": blocked_nodes,
        "blocked_tasks": blocked_tasks,
        "open_issues": open_issues,
        "recent_admin_directives": admin_directives,
        "recent_member_reports": member_reports,
    }
