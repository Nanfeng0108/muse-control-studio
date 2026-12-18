from __future__ import annotations

import hmac
import json
import os
import re

from fastapi import APIRouter, Depends, Header, HTTPException, Query
from pydantic import BaseModel

from ..auth import require_admin
from ..db import db_session, local_now_str
from ..events import event_bus

router = APIRouter(prefix="/api/publish", tags=["publish"])
plugin_compat_router = APIRouter(tags=["plugin-compat"])

def get_plugin_key() -> str:
    """Read plugin Bearer key strictly from environment variable (no hardcoded default)."""
    return os.environ.get("MUSE_PLUGIN_KEY", "").strip()


def serialize_manual_task(row) -> dict:
    d = dict(row)
    return {
        "id": d["id"],
        "date": d["date"],
        "account": d["account"],
        "region": d["region"],
        "dramaTitle": d["drama_title"],
        "hasCover": bool(d["has_cover"]),
        "hasCopy": bool(d["has_copy"]),
        "pluginStatus": d["plugin_status"],
        "publishStatus": d["publish_status"],
        "videoStatus": d["video_status"],
        "tiktokUrl": d["tiktok_url"],
        "note": d["note"],
        "driveFileId": d["drive_file_id"],
        "driveLink": d["drive_link"],
        "coverLink": d["cover_link"],
    }


def serialize_performance(row) -> dict:
    d = dict(row)
    return {
        "id": f"bf-{d['id']}",
        "drama": d["drama"],
        "account": d["account"],
        "publishDate": d["publish_date"],
        "cleanUrl": d["clean_url"],
        "hasOrder": bool(d["has_order"]),
        "views": d["views"],
        "downloads": d["downloads"],
        "retention": d["retention"],
        "revenue": d["revenue"],
        "backfilled": d["backfilled"],
    }


def serialize_account(row) -> dict:
    d = dict(row)
    try:
        published = json.loads(d["published_dramas_json"] or "[]")
    except Exception:
        published = []
    return {
        "handle": d["handle"],
        "region": d["region"],
        "nickname": d["nickname"],
        "whitelisted": bool(d["whitelisted"]),
        "todayCount": d["today_count"],
        "dailyLimit": d["daily_limit"],
        "publishedDramas": published,
    }


@router.get("/manual-tasks")
def list_manual_tasks(
    account: str | None = Query(default=None),
    date: str | None = Query(default=None),
    publish_status: str | None = Query(default=None),
    video_status: str | None = Query(default=None),
    q: str | None = Query(default=None),
    limit: int = Query(default=80, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    _admin=Depends(require_admin),
):
    clauses = []
    params: list = []
    if account:
        clauses.append("account = ?")
        params.append(account)
    if date:
        clauses.append("date = ?")
        params.append(date)
    if publish_status:
        clauses.append("publish_status = ?")
        params.append(publish_status)
    if video_status:
        clauses.append("video_status = ?")
        params.append(video_status)
    if q:
        clauses.append("(drama_title LIKE ? OR account LIKE ? OR note LIKE ? OR tiktok_url LIKE ? OR CAST(id AS TEXT) LIKE ?)")
        params.extend([f"%{q}%", f"%{q}%", f"%{q}%", f"%{q}%", f"%{q}%"])
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with db_session(write=False) as conn:
        total = int(conn.execute(f"SELECT COUNT(*) AS c FROM manual_tasks {where}", params).fetchone()["c"])
        pending_total = int(conn.execute("SELECT COUNT(*) AS c FROM manual_tasks WHERE publish_status='未提交'").fetchone()["c"])
        dates = [r["date"] for r in conn.execute("SELECT DISTINCT date FROM manual_tasks WHERE date != '' ORDER BY date DESC").fetchall()]
        accounts = [r["account"] for r in conn.execute("SELECT DISTINCT account FROM manual_tasks WHERE account != '' ORDER BY account ASC").fetchall()]
        rows = conn.execute(
            f"SELECT * FROM manual_tasks {where} ORDER BY date DESC, id DESC LIMIT ? OFFSET ?",
            (*params, limit, offset),
        ).fetchall()
    return {
        "tasks": [serialize_manual_task(r) for r in rows],
        "total": total,
        "pending_total": pending_total,
        "dates": dates,
        "accounts": accounts,
        "limit": limit,
        "offset": offset,
    }


class BackfillUrlRequest(BaseModel):
    raw_url: str


@router.post("/manual-tasks/{task_id}/backfill")
def backfill_manual_task(task_id: int, body: BackfillUrlRequest, _admin=Depends(require_admin)):
    """Closed-loop backfill (create OR update): validates real TikTok URL, strips ? query params, deduplicates clean_url, syncs performance + tiktok_accounts."""
    raw = body.raw_url.strip()
    clean_url = raw.split("?", 1)[0].strip()
    if not clean_url or not re.match(r"^https://(?:www\.|vm\.|vt\.|m\.)?tiktok\.com/.+", clean_url, re.I):
        raise HTTPException(status_code=400, detail="请提交有效的 TikTok 视频链接（https://www.tiktok.com/...）")
    stripped = "?" in raw
    now_local = local_now_str()

    with db_session(write=True) as conn:
        target = conn.execute("SELECT * FROM manual_tasks WHERE id=?", (task_id,)).fetchone()
        if not target:
            raise HTTPException(status_code=404, detail="人工任务不存在")

        old_url = (target["tiktok_url"] or "").strip()
        is_edit = bool(old_url) or (target["publish_status"] == "已提交")

        # Duplicate check: block if clean_url is already used in performance or another manual_task (allow keeping/updating own old_url)
        if clean_url != old_url:
            dup_perf = conn.execute("SELECT 1 FROM performance WHERE clean_url=?", (clean_url,)).fetchone()
            dup_task = conn.execute(
                "SELECT id FROM manual_tasks WHERE id != ? AND tiktok_url = ? LIMIT 1",
                (task_id, clean_url),
            ).fetchone()
            if dup_perf or dup_task:
                return {"ok": False, "cleanUrl": clean_url, "stripped": stripped, "duplicate": True}
        elif old_url:
            # Submitting the exact same URL already recorded on this task -> report duplicate=True on non-edit retry?
            # Preserve legacy duplicate-check contract: if clean_url already exists in performance and caller didn't change it, return duplicate=True
            dup_perf = conn.execute("SELECT 1 FROM performance WHERE clean_url=?", (clean_url,)).fetchone()
            if dup_perf:
                return {"ok": False, "cleanUrl": clean_url, "stripped": stripped, "duplicate": True}

        clean_drama = re.sub(r"^\s*发布\s+", "", str(target["drama_title"] or "").strip())
        conn.execute(
            """
            UPDATE manual_tasks
               SET tiktok_url=?, plugin_status='published', publish_status='已提交',
                   video_status='正常', updated_at=?
             WHERE id=?
            """,
            (clean_url, now_local, task_id),
        )

        if old_url:
            upd_perf = conn.execute(
                "UPDATE performance SET clean_url=?, drama=?, account=?, publish_date=?, updated_at=? WHERE clean_url=?",
                (clean_url, clean_drama, target["account"], target["date"], now_local, old_url),
            )
            if upd_perf.rowcount == 0:
                conn.execute(
                    """
                    INSERT INTO performance(drama, account, publish_date, clean_url, has_order, views, downloads, retention, revenue, backfilled, updated_at)
                    VALUES (?,?,?,?,0,0,0,0,0,'是',?)
                    """,
                    (clean_drama, target["account"], target["date"], clean_url, now_local),
                )
        else:
            conn.execute(
                """
                INSERT INTO performance(drama, account, publish_date, clean_url, has_order, views, downloads, retention, revenue, backfilled, updated_at)
                VALUES (?,?,?,?,0,0,0,0,0,'是',?)
                """,
                (clean_drama, target["account"], target["date"], clean_url, now_local),
            )

        # Only increment account counters when transitioning from non-backfilled -> backfilled (not when editing an existing URL)
        if not is_edit:
            acc = conn.execute("SELECT * FROM tiktok_accounts WHERE handle=?", (target["account"],)).fetchone()
            if acc:
                try:
                    published = json.loads(acc["published_dramas_json"] or "[]")
                except Exception:
                    published = []
                short_drama = target["drama_title"].split(" EP")[0]
                found = False
                for item in published:
                    if item.get("drama") == short_drama:
                        item["count"] = int(item.get("count", 0)) + 1
                        found = True
                        break
                if not found:
                    published.insert(0, {"drama": short_drama, "count": 1})
                conn.execute(
                    "UPDATE tiktok_accounts SET today_count=today_count+1, published_dramas_json=?, updated_at=? WHERE handle=?",
                    (json.dumps(published, ensure_ascii=False), now_local, target["account"]),
                )

        conn.execute(
            """
            INSERT INTO delivery_feed(dot_color, title, subtitle, tag, tag_color, tag_bg, category, created_at)
            VALUES (?,?,?,?,?,?,?,?)
            """,
            (
                "#3B82F6" if is_edit else "#10B981",
                f"{target['drama_title']} · {'已修改链接' if is_edit else '已回填'}",
                f"@{target['account']} {'已更正发布链接并同步回填表' if is_edit else '发布完成 · 已去参同步回填表'}",
                "已改链" if is_edit else "已回填",
                "#1D4ED8" if is_edit else "#059669",
                "#DBEAFE" if is_edit else "#D1FAE5",
                "done",
                now_local,
            ),
        )
        updated_row = conn.execute("SELECT * FROM manual_tasks WHERE id=?", (task_id,)).fetchone()

    event_bus.publish("state_changed", {"reason": "backfill", "task_id": task_id, "updated": is_edit})
    return {
        "ok": True,
        "cleanUrl": clean_url,
        "stripped": stripped,
        "duplicate": False,
        "updated": is_edit,
        "previousUrl": old_url,
        "task": serialize_manual_task(updated_row),
    }


@router.delete("/manual-tasks/{task_id}/backfill")
def clear_manual_task_backfill(task_id: int, _admin=Depends(require_admin)):
    """Clear/revert a wrongly backfilled TikTok URL: resets manual_task to 未提交, frees clean_url in performance, and rolls back account counter."""
    now_local = local_now_str()
    with db_session(write=True) as conn:
        target = conn.execute("SELECT * FROM manual_tasks WHERE id=?", (task_id,)).fetchone()
        if not target:
            raise HTTPException(status_code=404, detail="人工任务不存在")

        old_url = (target["tiktok_url"] or "").strip()
        was_submitted = (target["publish_status"] == "已提交") or bool(old_url)

        conn.execute(
            """
            UPDATE manual_tasks
               SET tiktok_url='', plugin_status='waiting_plugin', publish_status='未提交',
                   video_status='待检', updated_at=?
             WHERE id=?
            """,
            (now_local, task_id),
        )

        if old_url:
            conn.execute("DELETE FROM performance WHERE clean_url=?", (old_url,))

        if was_submitted:
            acc = conn.execute("SELECT * FROM tiktok_accounts WHERE handle=?", (target["account"],)).fetchone()
            if acc:
                try:
                    published = json.loads(acc["published_dramas_json"] or "[]")
                except Exception:
                    published = []
                short_drama = target["drama_title"].split(" EP")[0]
                next_published = []
                decremented = False
                for item in published:
                    if not decremented and item.get("drama") == short_drama:
                        cnt = int(item.get("count", 1)) - 1
                        decremented = True
                        if cnt > 0:
                            next_published.append({**item, "count": cnt})
                    else:
                        next_published.append(item)
                conn.execute(
                    "UPDATE tiktok_accounts SET today_count=MAX(0, today_count-1), published_dramas_json=?, updated_at=? WHERE handle=?",
                    (json.dumps(next_published, ensure_ascii=False), now_local, target["account"]),
                )

            conn.execute(
                """
                INSERT INTO delivery_feed(dot_color, title, subtitle, tag, tag_color, tag_bg, category, created_at)
                VALUES (?,?,?,?,?,?,?,?)
                """,
                (
                    "#F59E0B",
                    f"{target['drama_title']} · 已撤回链接",
                    f"@{target['account']} 已清空错误链接并退回未提交，原链接已释放",
                    "已撤回",
                    "#B45309",
                    "#FEF3C7",
                    "done",
                    now_local,
                ),
            )

        updated_row = conn.execute("SELECT * FROM manual_tasks WHERE id=?", (task_id,)).fetchone()

    event_bus.publish("state_changed", {"reason": "backfill_cleared", "task_id": task_id})
    return {
        "ok": True,
        "clearedUrl": old_url,
        "task": serialize_manual_task(updated_row),
    }


class UpdateManualTaskRequest(BaseModel):
    date: str | None = None
    account: str | None = None
    region: str | None = None
    drama_title: str | None = None
    drive_link: str | None = None
    cover_link: str | None = None
    note: str | None = None


@router.patch("/manual-tasks/{task_id}")
def update_manual_task(task_id: int, body: UpdateManualTaskRequest, _admin=Depends(require_admin)):
    """Update scheduled date/account/title/cover of a manual task and immediately notify Delivery Center via SSE."""
    now_local = local_now_str()
    with db_session(write=True) as conn:
        row = conn.execute("SELECT * FROM manual_tasks WHERE id=?", (task_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="人工任务不存在")
        next_date = (body.date.strip() if body.date is not None else row["date"])
        next_acc = (body.account.strip().lstrip("@") if body.account is not None else row["account"])
        next_region = (body.region.strip() if body.region is not None else row["region"])
        next_title = (body.drama_title.strip() if body.drama_title is not None else row["drama_title"])
        next_drive = (body.drive_link.strip() if body.drive_link is not None else row["drive_link"])
        next_cover = (body.cover_link.strip() if body.cover_link is not None else row["cover_link"])
        next_note = (body.note.strip() if body.note is not None else row["note"])
        conn.execute(
            """
            UPDATE manual_tasks
               SET date=?, account=?, region=?, drama_title=?, drive_link=?, cover_link=?,
                   has_cover=?, note=?, updated_at=?
             WHERE id=?
            """,
            (
                next_date, next_acc, next_region, next_title, next_drive, next_cover,
                1 if next_cover else int(row["has_cover"] or 0), next_note, now_local, task_id,
            ),
        )
        updated = conn.execute("SELECT * FROM manual_tasks WHERE id=?", (task_id,)).fetchone()
    event_bus.publish("state_changed", {"reason": "manual_task_updated", "task_id": task_id, "date": next_date})
    return {"ok": True, "task": serialize_manual_task(updated)}


@router.patch("/manual-tasks/{task_id}/video-status")
def toggle_video_status(task_id: int, _admin=Depends(require_admin)):
    with db_session(write=True) as conn:
        row = conn.execute("SELECT video_status FROM manual_tasks WHERE id=?", (task_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="人工任务不存在")
        cur = row["video_status"]
        nxt = "异常" if cur == "正常" else ("待检" if cur == "异常" else "正常")
        conn.execute(
            "UPDATE manual_tasks SET video_status=?, updated_at=? WHERE id=?",
            (nxt, local_now_str(), task_id),
        )
    event_bus.publish("state_changed", {"reason": "video_status", "task_id": task_id})
    return {"ok": True, "videoStatus": nxt}


@router.get("/plugin/next")
def plugin_fetch_next(account: str | None = Query(default=None)):
    """Endpoint for the browser auto-upload plugin to fetch pending publish tasks."""
    with db_session(write=False) as conn:
        if account:
            rows = conn.execute(
                "SELECT * FROM manual_tasks WHERE publish_status='未提交' AND account=? ORDER BY id ASC LIMIT 20",
                (account,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM manual_tasks WHERE publish_status='未提交' ORDER BY id ASC LIMIT 20"
            ).fetchall()
    return {"tasks": [serialize_manual_task(r) for r in rows]}


@router.post("/plugin/{task_id}/draft-uploaded")
def plugin_mark_draft_uploaded(task_id: int):
    with db_session(write=True) as conn:
        row = conn.execute("SELECT 1 FROM manual_tasks WHERE id=?", (task_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="人工任务不存在")
        conn.execute(
            "UPDATE manual_tasks SET plugin_status='draft_uploaded', note='插件已自动上传草稿，待人工检查点击发布', updated_at=? WHERE id=?",
            (local_now_str(), task_id),
        )
    event_bus.publish("state_changed", {"reason": "plugin_draft", "task_id": task_id})
    return {"ok": True}


@router.get("/performance")
def list_performance(
    account: str | None = Query(default=None),
    date: str | None = Query(default=None),
    q: str | None = Query(default=None),
    limit: int = Query(default=80, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    _admin=Depends(require_admin),
):
    clauses = []
    params: list = []
    if account:
        clauses.append("account = ?")
        params.append(account)
    if date:
        clauses.append("publish_date = ?")
        params.append(date)
    if q:
        clauses.append("(drama LIKE ? OR account LIKE ? OR clean_url LIKE ?)")
        params.extend([f"%{q}%", f"%{q}%", f"%{q}%"])
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with db_session(write=False) as conn:
        total = int(conn.execute(f"SELECT COUNT(*) AS c FROM performance {where}", params).fetchone()["c"])
        all_total = int(conn.execute("SELECT COUNT(*) AS c FROM performance").fetchone()["c"])
        dates = [r["publish_date"] for r in conn.execute("SELECT DISTINCT publish_date FROM performance WHERE publish_date != '' ORDER BY publish_date DESC").fetchall()]
        accounts = [r["account"] for r in conn.execute("SELECT DISTINCT account FROM performance WHERE account != '' ORDER BY account ASC").fetchall()]
        rows = conn.execute(
            f"SELECT * FROM performance {where} ORDER BY publish_date DESC, id DESC LIMIT ? OFFSET ?",
            (*params, limit, offset),
        ).fetchall()
    return {
        "records": [serialize_performance(r) for r in rows],
        "total": total,
        "all_total": all_total,
        "dates": dates,
        "accounts": accounts,
        "limit": limit,
        "offset": offset,
    }


@router.get("/accounts")
def list_accounts(_admin=Depends(require_admin)):
    with db_session(write=False) as conn:
        rows = conn.execute("SELECT * FROM tiktok_accounts ORDER BY today_count DESC, handle ASC").fetchall()
    return {"accounts": [serialize_account(r) for r in rows]}


class CreateAccountRequest(BaseModel):
    handle: str
    region: str = "美国"
    nickname: str = ""
    daily_limit: int = 2
    whitelisted: bool = True


@router.post("/accounts")
def create_account(body: CreateAccountRequest, _admin=Depends(require_admin)):
    handle = body.handle.strip().lstrip("@")
    if not handle:
        raise HTTPException(status_code=400, detail="账号 Handle 不能为空")
    now_local = local_now_str()
    with db_session(write=True) as conn:
        conn.execute(
            """
            INSERT OR REPLACE INTO tiktok_accounts(
                handle, region, nickname, whitelisted, today_count, daily_limit, published_dramas_json, updated_at
            ) VALUES (?,?,?,?,0,?,'[]',?)
            """,
            (handle, body.region.strip() or "美国", body.nickname.strip(), 1 if body.whitelisted else 0, max(1, body.daily_limit), now_local),
        )
        row = conn.execute("SELECT * FROM tiktok_accounts WHERE handle=?", (handle,)).fetchone()
    acc = serialize_account(row)
    event_bus.publish("state_changed", {"reason": "account_created", "handle": handle})
    return {"ok": True, "account": acc}


@router.delete("/accounts/{handle}")
def delete_account(handle: str, _admin=Depends(require_admin)):
    with db_session(write=True) as conn:
        conn.execute("DELETE FROM tiktok_accounts WHERE handle=?", (handle,))
    event_bus.publish("state_changed", {"reason": "account_deleted", "handle": handle})
    return {"ok": True, "handle": handle}


@plugin_compat_router.get("/api/plugin/state")
def plugin_compat_state(
    account: str = Query(default=""),
    nickname: str = Query(default=""),
    authorization: str | None = Header(default=None),
):
    """100% drop-in compatible endpoint for the TikTok Upload Browser Extension (src/lib/pd.ts)."""
    token = ""
    if authorization:
        parts = authorization.strip().split(" ", 1)
        if len(parts) == 2 and parts[0].lower() == "bearer":
            token = parts[1].strip()
    expected_key = get_plugin_key()
    if not expected_key:
        raise HTTPException(status_code=503, detail="MUSE_PLUGIN_KEY 未在服务端环境变量中配置")
    if not token or not hmac.compare_digest(token, expected_key):
        raise HTTPException(status_code=401, detail="Invalid plugin Bearer token")

    handle = account.strip().lstrip("@").strip()
    display = nickname.strip()
    if not handle and not display:
        raise HTTPException(status_code=400, detail="Missing account or nickname")

    with db_session(write=False) as conn:
        canonical = ""
        acc_rows = conn.execute("SELECT handle, nickname FROM tiktok_accounts").fetchall()
        for a in acc_rows:
            an = (a["handle"] or "").strip()
            nn = (a["nickname"] or "").strip()
            if (
                (handle and an.lower() == handle.lower())
                or (display and nn and nn.lower() == display.lower())
                or (handle and nn and nn.lower() == handle.lower())
            ):
                canonical = an
                break
        if not canonical and handle:
            canonical = handle
        if not canonical:
            raise HTTPException(status_code=404, detail="Account not found")

        task_rows = conn.execute(
            "SELECT * FROM manual_tasks WHERE lower(account) = lower(?) ORDER BY date DESC, id DESC LIMIT 500",
            (canonical,),
        ).fetchall()

        # Filter inventory to only dramas, drive_links, & drive_file_ids referenced by this account's tasks
        dramas: set[str] = set()
        drive_links: set[str] = set()
        drive_fids: set[str] = set()
        for r in task_rows:
            t = (r["drama_title"] or "").strip()
            if t.startswith("发布"):
                t = t[2:].strip()
            cut = t.find(" EP")
            if cut > 0:
                dramas.add(t[:cut].strip())
            elif t:
                dramas.add(t)
            dl = (r["drive_link"] or "").strip()
            if dl:
                drive_links.add(dl)
            dfid = (r["drive_file_id"] or "").strip()
            if dfid:
                drive_fids.add(dfid)

        all_inv_rows = conn.execute("SELECT * FROM inventory ORDER BY id ASC").fetchall()
        inv_rows = []
        seen_ids: set[int] = set()
        for r in all_inv_rows:
            if (r["drama"] or "").strip() in dramas:
                inv_rows.append(r)
                seen_ids.add(int(r["id"]))
        if drive_links or drive_fids:
            for r in all_inv_rows:
                rid = int(r["id"])
                if rid not in seen_ids and (
                    ((r["drive_url"] or "").strip() in drive_links)
                    or ((r["drive_file_id"] or "").strip() in drive_fids)
                ):
                    inv_rows.append(r)
                    seen_ids.add(rid)

    tasks_payload = [
        {
            "id": int(r["id"]),
            "date": r["date"] or "",
            "account": r["account"] or canonical,
            "title": r["drama_title"] or "",
            "detail": r["note"] or "",
            "status": "已完成" if r["publish_status"] == "已提交" else "待执行",
            "note": r["tiktok_url"] or r["note"] or "",
            "tiktok_url": r["tiktok_url"] or "",
            "drive_link": r["drive_link"] or "",
            "cover_link": r["cover_link"] or "",
            "video_status": r["video_status"] or "待检",
        }
        for r in task_rows
    ]
    inventory_payload = [
        {
            "id": int(r["id"]),
            "drama": r["drama"] or "",
            "name": r["title"] or "",
            "type": r["type"] or "",
            "episodes": r["episode_range"] or "",
            "duration": r["duration"] or "",
            "status": r["status"] or "",
            "cover": "有" if r["cover_url"] else "—",
            "caption": "有" if (r["caption"] or r["caption_text"]) else "—",
            "caption_text": r["caption_text"] or "",
            "res_link": r["drive_url"] or "",
        }
        for r in inv_rows
    ]
    return {
        "account": canonical,
        "tasks": tasks_payload,
        "inventory": inventory_payload,
    }
