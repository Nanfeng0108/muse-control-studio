from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from ..auth import require_admin
from ..config import ADMIN_NAME
from ..db import db_session, local_now_str
from ..events import event_bus
from ..identity import get_current_master

router = APIRouter(prefix="/api/messages", tags=["comms"])


def serialize_message(row) -> dict:
    d = dict(row)
    return {
        "id": f"msg-{d['id']}",
        "fromId": d["from_id"],
        "fromLabel": d["from_label"],
        "toId": d["to_id"],
        "toLabel": d["to_label"],
        "kind": d["kind"],
        "kindLabel": d["kind_label"],
        "drama": d["drama"],
        "taskId": d["task_id"],
        "content": d["content"],
        "attachment": d["attachment"],
        "replyToId": d.get("reply_to_id"),
        "timestamp": (d["created_at"] or "")[11:19] or d["created_at"],
    }


def attach_broadcast_trackers(conn, serialized_messages: list[dict]) -> list[dict]:
    """Attach replied/missing node tracker onto every admin -> ALL broadcast message."""
    broadcast_items: list[tuple[int, dict]] = []
    for m in serialized_messages:
        if m.get("fromId") == ADMIN_NAME and m.get("toId") == "ALL":
            raw_id = str(m.get("id") or "").replace("msg-", "")
            if raw_id.isdigit():
                broadcast_items.append((int(raw_id), m))
    if not broadcast_items:
        return serialized_messages

    active_nodes = [
        dict(r)
        for r in conn.execute(
            "SELECT id, name, role_label FROM nodes WHERE disabled=0 ORDER BY CAST(id AS INTEGER), id"
        ).fetchall()
    ]
    if not active_nodes:
        return serialized_messages

    active_id_set = {n["id"] for n in active_nodes}
    min_bc_id = min(bid for bid, _ in broadcast_items)
    later_rows = [
        dict(r)
        for r in conn.execute(
            """
            SELECT id, from_id, reply_to_id, content, created_at
              FROM messages
             WHERE id > ? AND from_id != ?
             ORDER BY id ASC
            """,
            (min_bc_id, ADMIN_NAME),
        ).fetchall()
    ]

    for bc_id, msg_obj in broadcast_items:
        pattern = re.compile(rf"(?<!\d){bc_id}(?!\d)")
        replied_map: dict[str, dict] = {}
        for r in later_rows:
            rid = int(r["id"])
            if rid <= bc_id:
                continue
            fid = r["from_id"]
            if fid not in active_id_set or fid in replied_map:
                continue
            matched = r.get("reply_to_id") == bc_id or bool(pattern.search(r.get("content") or ""))
            if matched:
                replied_map[fid] = {
                    "id": fid,
                    "replyMsgId": rid,
                    "at": (r.get("created_at") or "")[11:16] or "",
                }

        replied_list = []
        missing_list = []
        for n in active_nodes:
            nid = n["id"]
            if nid in replied_map:
                replied_list.append(
                    {
                        "id": nid,
                        "name": n["name"],
                        "replyMsgId": replied_map[nid]["replyMsgId"],
                        "at": replied_map[nid]["at"],
                    }
                )
            else:
                missing_list.append({"id": nid, "name": n["name"]})

        msg_obj["broadcastTracker"] = {
            "total": len(active_nodes),
            "replied": replied_list,
            "missing": missing_list,
        }
    return serialized_messages


@router.get("")
def list_messages(
    node_id: str | None = Query(default=None),
    limit: int = Query(default=120, le=500),
    _admin=Depends(require_admin),
):
    with db_session(write=False) as conn:
        if node_id:
            rows = conn.execute(
                "SELECT * FROM messages WHERE from_id=? OR to_id=? OR to_id='ALL' ORDER BY id DESC LIMIT ?",
                (node_id, node_id, limit),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM messages ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        serialized = [serialize_message(r) for r in rows]
        attach_broadcast_trackers(conn, serialized)
    return {"messages": serialized}


class BroadcastRequest(BaseModel):
    target_id: str = "master"
    content: str
    reply_to_id: int | None = None


@router.post("/broadcast")
def send_broadcast(body: BroadcastRequest, _admin=Depends(require_admin)):
    now_local = local_now_str()
    reply_to = body.reply_to_id if (body.reply_to_id and body.reply_to_id > 0) else None
    with db_session(write=True) as conn:
        resolved_target_id = body.target_id
        if resolved_target_id.lower() == "master":
            m = get_current_master(conn)
            if not m:
                raise HTTPException(status_code=409, detail="当前集群尚未指定主脑，请先在节点健康墙任命主脑")
            resolved_target_id = m["id"]
        target = conn.execute("SELECT role_label FROM nodes WHERE id=?", (resolved_target_id,)).fetchone()
        to_label = (
            "全体节点"
            if resolved_target_id == "ALL"
            else (f"{resolved_target_id} · {target['role_label']}" if target else f"{resolved_target_id}号 Muse")
        )
        cur = conn.execute(
            """
            INSERT INTO messages(from_id, from_label, to_id, to_label, kind, kind_label, content, reply_to_id, created_at)
            VALUES (?,?,?,?,?,?,?,?,?)
            """,
            (
                ADMIN_NAME, f"{ADMIN_NAME} · 指挥官", resolved_target_id, to_label,
                "broadcast", "全体广播" if resolved_target_id == "ALL" else "定向指令",
                body.content.strip(), reply_to, now_local,
            ),
        )
        row = conn.execute("SELECT * FROM messages WHERE id=?", (cur.lastrowid,)).fetchone()
        msg = serialize_message(row)
        attach_broadcast_trackers(conn, [msg])

    event_bus.publish("message_created", {"message": msg})
    return {"ok": True, "message": msg}
