from __future__ import annotations

import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from ..auth import require_admin
from ..config import ADMIN_NAME
from ..db import db_session, local_now_str
from ..events import event_bus
from ..identity import (
    get_current_master,
    log_review_tile_audit,
    pick_active_reviewer,
    sync_master_work_state,
    sync_node_work_state,
)

router = APIRouter(tags=["tasks"])

BJ_TZ = timezone(timedelta(hours=8))
DAILY_SETTLEMENT_CAP = 42
ACCOUNT_DAILY_CAP = 2


def extract_drive_file_id(url_or_id: str | None) -> str:
    raw = (url_or_id or "").strip()
    if not raw:
        return ""
    for pat in (
        r"/file/d/([a-zA-Z0-9_-]{10,})",
        r"[?&]id=([a-zA-Z0-9_-]{10,})",
        r"/d/([a-zA-Z0-9_-]{10,})",
    ):
        m = re.search(pat, raw)
        if m:
            return m.group(1)
    if re.fullmatch(r"[a-zA-Z0-9_-]{20,}", raw):
        return raw
    return ""


def normalize_drive_url(url_or_id: str | None) -> str:
    raw = (url_or_id or "").strip()
    if not raw:
        return ""
    if raw.startswith("http://") or raw.startswith("https://"):
        return raw
    fid = extract_drive_file_id(raw)
    if fid:
        return f"https://drive.google.com/file/d/{fid}/view"
    return raw


def strip_drama_base(raw: str | None) -> str:
    s = (raw or "").strip()
    if not s:
        return ""
    s = re.sub(r"^\s*发布\s+", "", s)
    # Iteratively strip trailing batch / episode / suffix decorations like
    # "EP001-050", "MIX3 EP021-030", "合集", "精剪", "正版", "底稿初审", "底稿"
    suffix_pat = re.compile(
        r"(?:\s+(?:MIX\d+|EP\s*\d+(?:\s*[-–~]\s*\d+)?|EPISODES?\s*\d+(?:\s*[-–~]\s*\d+)?|合集|精剪|正版|底稿初审|底稿))+\s*$",
        re.I,
    )
    prev = None
    while prev != s:
        prev = s
        s = suffix_pat.sub("", s).strip()
    return s


def drama_match_key(raw: str | None) -> str:
    base = strip_drama_base(raw)
    if not base:
        return ""
    norm = (
        base.replace("\u2019", "'")
        .replace("\u2018", "'")
        .replace("：", ":")
        .replace("，", ",")
    )
    norm = re.sub(r"\s+", " ", norm).strip().lower()
    return norm


def resolve_canonical_drama(conn, raw_drama: str | None) -> str:
    """Resolve exact canonical drama name from inventory -> catalog -> dramas (preserving exact apostrophes/punctuation)."""
    base = strip_drama_base(raw_drama)
    if not base:
        return (raw_drama or "").strip()
    key = drama_match_key(base)
    if not key:
        return base

    # 1. Exact inventory match first (prefer clean bare drama entries without EP/MIX junk)
    inv_rows = conn.execute("SELECT DISTINCT drama FROM inventory WHERE drama != '' ORDER BY id ASC").fetchall()
    fallback_inv = None
    for r in inv_rows:
        d = (r["drama"] or "").strip()
        if not d:
            continue
        if drama_match_key(d) == key:
            if not re.search(r"\b(?:EP\d|MIX\d)", d, re.I):
                return d
            if fallback_inv is None:
                fallback_inv = strip_drama_base(d)
    if fallback_inv:
        return fallback_inv

    # 2. Catalog / Dramas table fallback
    for tbl in ("catalog", "dramas"):
        try:
            rows = conn.execute(f"SELECT DISTINCT drama FROM {tbl} WHERE drama != ''").fetchall()
        except Exception:
            continue
        for r in rows:
            d = (r["drama"] or "").strip()
            if d and drama_match_key(d) == key:
                return strip_drama_base(d)
    return base


def _format_ep_nums(a: str, b: str | None = None) -> str:
    n1 = str(int(a))
    if b is not None and b != "":
        n2 = str(int(b))
        return f"EP{n1}-{n2}"
    return f"EP{n1}"


def extract_clean_episode_range(raw_ep: str | None, raw_drama: str | None = "") -> str:
    """Extract clean batch episode segment like 'EP1-10' or 'EP21-30', avoiding junk '合集' or full-drama range."""
    ep_s = (raw_ep or "").strip()
    drama_s = (raw_drama or "").strip()
    # 1. Prefer explicit episode range in raw_ep
    m = re.search(r"(?:EPISODES?|EP)\s*0*(\d+)\s*[-–~]\s*0*(\d+)", ep_s, re.I)
    if m:
        return _format_ep_nums(m.group(1), m.group(2))
    m_single = re.search(r"(?:EPISODES?|EP)\s*0*(\d+)\b", ep_s, re.I)
    if m_single:
        return _format_ep_nums(m_single.group(1))

    # 2. Extract batch EP range after MIXn in raw_drama (e.g. "EP001-050 MIX4 EP31-40" -> "EP31-40")
    mix_matches = re.findall(r"MIX\d+\s+(?:EPISODES?|EP)\s*0*(\d+)\s*[-–~]\s*0*(\d+)", drama_s, re.I)
    if mix_matches:
        return _format_ep_nums(mix_matches[-1][0], mix_matches[-1][1])

    # 3. If raw_drama has multiple EP ranges, take the last one (batch range); if only one, use it only if ep_s is empty/generic
    all_ep = re.findall(r"(?:EPISODES?|EP)\s*0*(\d+)\s*[-–~]\s*0*(\d+)", drama_s, re.I)
    if len(all_ep) >= 2:
        return _format_ep_nums(all_ep[-1][0], all_ep[-1][1])

    if ep_s and ep_s not in ("合集", "底稿初审", "底稿"):
        return ep_s
    if len(all_ep) == 1:
        return _format_ep_nums(all_ep[0][0], all_ep[0][1])
    return ""


def _region_matches(account_region: str, target_region: str) -> bool:
    ar = (account_region or "").strip().lower()
    tr = (target_region or "美国").strip().lower()
    if tr in ("us", "usa", "美国", "美区", ""):
        return ("美" in ar) or ar in ("us", "usa", "")
    if "泰" in tr or tr in ("th", "thailand"):
        return ("泰" in ar) or ar in ("th", "thailand")
    return ar == tr


REGION_ACCOUNT_PLACEHOLDERS = {
    "美区", "美国", "us", "usa", "泰区", "泰国", "th", "thailand",
    "auto", "default", "待分配", "待分配账号", "待定", "默认", "none", "null",
}


def _pick_settlement_slot(
    conn,
    canonical_drama: str,
    *,
    region: str = "美国",
    daily_cap: int = DAILY_SETTLEMENT_CAP,
    requested_date: str | None = None,
    requested_account: str | None = None,
) -> tuple[str, str, str]:
    """Select (date, account, region) honoring:
    - earliest date with < daily_cap (42) tasks
    - real account from full tiktok_accounts roster with < 2 tasks on that date
    - no same drama on the same account on the same date
    - region placeholders (e.g. account='美区') are treated as region hints + auto-select, NEVER saved as handles!
    """
    bj_today = datetime.now(BJ_TZ).date()
    dkey = drama_match_key(canonical_drama)

    req_date = (requested_date or "").strip()
    raw_acc = (requested_account or "").strip().lstrip("@")
    effective_region = (region or "美国").strip() or "美国"

    # Normalize region placeholders passed mistakenly into `account` (e.g. reviewer sending account="美区")
    req_acc = raw_acc
    if req_acc.lower() in REGION_ACCOUNT_PLACEHOLDERS or req_acc in REGION_ACCOUNT_PLACEHOLDERS:
        if "泰" in req_acc or req_acc.lower() in ("th", "thailand"):
            effective_region = "泰区"
        elif "美" in req_acc or req_acc.lower() in ("us", "usa"):
            effective_region = "美国"
        req_acc = ""

    all_accounts = conn.execute(
        "SELECT handle, region, daily_limit, whitelisted FROM tiktok_accounts WHERE whitelisted=1 ORDER BY handle ASC"
    ).fetchall()
    roster = [dict(a) for a in all_accounts if _region_matches(a["region"], effective_region)]
    if not roster:
        roster = [dict(a) for a in all_accounts]

    # Reject unknown non-roster handles so junk strings can NEVER pollute manual_tasks.account
    explicit_acc_row = None
    if req_acc:
        explicit_acc_row = next((a for a in all_accounts if a["handle"].lower() == req_acc.lower()), None)
        if all_accounts and not explicit_acc_row:
            raise HTTPException(
                status_code=400,
                detail=f"INVALID_ACCOUNT: 账号 '{req_acc}' 不在全量白名单账号名册中，请留空由系统自动选号或传入有效 TikTok 账号",
            )

    # Recent usage counts (last 7 days) so accounts rotate evenly across the full roster
    recent_rows = conn.execute(
        "SELECT lower(account) AS acc, COUNT(*) AS c FROM manual_tasks WHERE date >= ? GROUP BY lower(account)",
        ((bj_today - timedelta(days=7)).isoformat(),),
    ).fetchall()
    recent_usage = {r["acc"]: int(r["c"]) for r in recent_rows}

    # Explicit (date, real_account): enforce ALL 3 rules including daily_cap=42, account<=2, no same drama
    if req_date and req_acc:
        all_day_rows = conn.execute(
            "SELECT account, drama_title FROM manual_tasks WHERE date=?",
            (req_date,),
        ).fetchall()
        if len(all_day_rows) >= daily_cap:
            raise HTTPException(
                status_code=409,
                detail=f"DAY_QUOTA_FULL: 日期 {req_date} 已排满 {len(all_day_rows)} 条（上限 {daily_cap} 条/天）",
            )
        acc_day_rows = [r for r in all_day_rows if (r["account"] or "").strip().lower() == req_acc.lower()]
        if len(acc_day_rows) >= ACCOUNT_DAILY_CAP:
            raise HTTPException(
                status_code=409,
                detail=f"ACCOUNT_DAILY_LIMIT: 账号 {req_acc} 在 {req_date} 已排满 {len(acc_day_rows)} 条（上限 {ACCOUNT_DAILY_CAP} 条/天）",
            )
        for r in acc_day_rows:
            if dkey and drama_match_key(r["drama_title"]) == dkey:
                raise HTTPException(
                    status_code=409,
                    detail=f"ACCOUNT_SAME_DRAMA: 账号 {req_acc} 在 {req_date} 已有同剧《{canonical_drama}》",
                )
        chosen_handle = explicit_acc_row["handle"] if explicit_acc_row else req_acc
        chosen_region = explicit_acc_row["region"] if explicit_acc_row else effective_region
        return req_date, chosen_handle, chosen_region

    # Auto-scan dates starting at req_date (if specified) or Beijing today;
    # ALWAYS skip any date that is already full (>= daily_cap=42), even if caller sent today's date!
    start_date = bj_today
    if req_date:
        try:
            start_date = datetime.strptime(req_date[:10], "%Y-%m-%d").date()
        except Exception:
            start_date = bj_today

    for offset in range(180):
        d_str = (start_date + timedelta(days=offset)).isoformat()
        day_rows = conn.execute(
            "SELECT account, drama_title FROM manual_tasks WHERE date=?",
            (d_str,),
        ).fetchall()
        if len(day_rows) >= daily_cap:
            continue

        acc_counts: dict[str, int] = {}
        acc_dramas: dict[str, set[str]] = {}
        for r in day_rows:
            ah = (r["account"] or "").strip().lower()
            if not ah:
                continue
            acc_counts[ah] = acc_counts.get(ah, 0) + 1
            dk = drama_match_key(r["drama_title"])
            if dk:
                acc_dramas.setdefault(ah, set()).add(dk)

        if req_acc:
            ah = req_acc.lower()
            if acc_counts.get(ah, 0) >= ACCOUNT_DAILY_CAP:
                continue
            if dkey and dkey in acc_dramas.get(ah, set()):
                continue
            chosen_handle = explicit_acc_row["handle"] if explicit_acc_row else req_acc
            chosen_region = explicit_acc_row["region"] if explicit_acc_row else effective_region
            return d_str, chosen_handle, chosen_region

        if not roster:
            return d_str, "待分配账号", effective_region

        candidates = []
        for a in roster:
            ah = a["handle"].lower()
            limit = min(ACCOUNT_DAILY_CAP, max(1, int(a.get("daily_limit") or ACCOUNT_DAILY_CAP)))
            cnt = acc_counts.get(ah, 0)
            if cnt >= limit:
                continue
            if dkey and dkey in acc_dramas.get(ah, set()):
                continue
            candidates.append((cnt, recent_usage.get(ah, 0), a["handle"], a["region"] or "美国"))
        if candidates:
            candidates.sort(key=lambda x: (x[0], x[1], x[2]))
            return d_str, candidates[0][2], candidates[0][3]

    raise HTTPException(
        status_code=409,
        detail=f"NO_AVAILABLE_SETTLEMENT_SLOT: 无法为《{canonical_drama}》找到满足每天≤{daily_cap}条、每号≤{ACCOUNT_DAILY_CAP}条且同日不同剧的排期空位",
    )


def is_drive_folder_url(url: str | None) -> bool:
    s = (url or "").strip().lower()
    if not s:
        return False
    return bool(re.search(r"/(?:drive/(?:u/\d+/)?folders|folderview)\b", s))


def _parse_ep_bounds(ep_str: str | None) -> tuple[int, int] | None:
    s = (ep_str or "").strip()
    m = re.search(r"(?:EPISODES?|EP)\s*0*(\d+)\s*[-–~]\s*0*(\d+)", s, re.I)
    if m:
        return int(m.group(1)), int(m.group(2))
    m1 = re.search(r"(?:EPISODES?|EP)\s*0*(\d+)\b", s, re.I)
    if m1:
        n = int(m1.group(1))
        return n, n
    return None


def validate_final_deliverable(
    *,
    raw_drama: str,
    raw_ep: str,
    drive_url: str,
    cover_url: str,
    caption_text: str,
) -> tuple[str, str, str, str, str]:
    """Hard HTTP 422 validation for final submit & final settlement pass.
    Returns (final_drive, drive_file_id, final_cover, final_caption, clean_ep).
    """
    final_drive = normalize_drive_url(drive_url)
    if not final_drive:
        raise HTTPException(status_code=422, detail="MISSING_DRIVE_URL: 成片视频链接 drive_url 不能为空")
    if is_drive_folder_url(final_drive):
        raise HTTPException(
            status_code=422,
            detail="INVALID_DRIVE_URL_FOLDER: drive_url 禁止填写 Google Drive 文件夹链接，必须是具体成片文件链接（/file/d/...）",
        )
    drive_file_id = extract_drive_file_id(final_drive)
    if "drive.google.com" in final_drive.lower() and not drive_file_id:
        raise HTTPException(
            status_code=422,
            detail="INVALID_DRIVE_URL: drive_url 缺少有效 Google Drive 文件 ID（须为 /file/d/<file_id>/view）",
        )

    final_cover = normalize_drive_url(cover_url)
    if not final_cover:
        raise HTTPException(status_code=422, detail="MISSING_COVER_URL: 封面文件链接 cover_url / cover_link 不能为空")
    if is_drive_folder_url(final_cover):
        raise HTTPException(
            status_code=422,
            detail="INVALID_COVER_URL_FOLDER: cover_url 禁止填写文件夹链接，必须是具体封面图片文件链接（/file/d/...）",
        )
    if "drive.google.com" in final_cover.lower() and not extract_drive_file_id(final_cover):
        raise HTTPException(
            status_code=422,
            detail="INVALID_COVER_URL: cover_url 缺少有效 Google Drive 文件 ID（须为 /file/d/<file_id>/view）",
        )

    final_caption = (caption_text or "").strip()
    if not final_caption:
        raise HTTPException(status_code=422, detail="MISSING_CAPTION_TEXT: 发布文案三行原文 caption_text 不能为空")
    non_empty_lines = [ln.strip() for ln in final_caption.splitlines() if ln.strip()]
    if len(non_empty_lines) < 3:
        raise HTTPException(
            status_code=422,
            detail=f"INVALID_CAPTION_LINES: caption_text 必须是完整三行发布文案（简介 + 标签 + Search 引导），当前仅 {len(non_empty_lines)} 行",
        )

    ep_from_param = extract_clean_episode_range(raw_ep, "")
    clean_ep = extract_clean_episode_range(raw_ep, raw_drama)
    bounds = _parse_ep_bounds(clean_ep)
    if not clean_ep or not bounds:
        raise HTTPException(
            status_code=422,
            detail=f"INVALID_EPISODE_RANGE: 必须提供明确的批次集数段（如 EP1-10），禁止留空或填「合集」（当前为 '{raw_ep or ''}'）",
        )
    if bounds[1] < bounds[0]:
        raise HTTPException(
            status_code=422,
            detail=f"INVALID_EPISODE_RANGE: 集数段起止无效（{clean_ep}）",
        )

    # Check consistency against explicit MIXn EPx-y batch in task drama title
    mix_eps = re.findall(r"MIX\d+\s+(?:EPISODES?|EP)\s*0*(\d+)\s*[-–~]\s*0*(\d+)", raw_drama or "", re.I)
    if mix_eps and ep_from_param:
        title_batch_ep = _format_ep_nums(mix_eps[-1][0], mix_eps[-1][1])
        if ep_from_param != title_batch_ep:
            raise HTTPException(
                status_code=422,
                detail=f"EP_TITLE_MISMATCH: 提交集数段（{ep_from_param}）与任务标题批次集数（{title_batch_ep}）不一致",
            )
    elif not mix_eps and ep_from_param:
        # If title has a single EP range (e.g. "Drama EP001-050" or "Drama EP1-10"):
        # - reject if submitted ep falls outside the title's usable range
        # - if title specifies a small single-batch range (no 3-digit EP001 padding, span <= 15), require exact match
        title_all_eps = re.findall(r"(?:EPISODES?|EP)\s*0*(\d+)\s*[-–~]\s*0*(\d+)", raw_drama or "", re.I)
        if len(title_all_eps) == 1:
            t_start, t_end = int(title_all_eps[0][0]), int(title_all_eps[0][1])
            if bounds[0] < t_start or bounds[1] > t_end:
                raise HTTPException(
                    status_code=422,
                    detail=f"EP_TITLE_MISMATCH: 提交集数段（{ep_from_param}）超出任务标题集数范围（EP{t_start}-{t_end}）",
                )
            if (t_end - t_start) <= 15 and not re.search(r"EP0\d{2}", raw_drama or "", re.I):
                title_ep = _format_ep_nums(str(t_start), str(t_end))
                if ep_from_param != title_ep:
                    raise HTTPException(
                        status_code=422,
                        detail=f"EP_TITLE_MISMATCH: 提交集数段（{ep_from_param}）与任务标题集数（{title_ep}）不一致",
                    )

    # Check consistency against caption line 1 explicit EP range (e.g. "EP1-10 ｜ ..." or "Drama EP1-10")
    m_cap_ep = re.search(r"\b(?:EPISODES?|EP)\s*0*(\d+)\s*[-–~]\s*0*(\d+)\b", non_empty_lines[0], re.I)
    if m_cap_ep:
        cap_ep = _format_ep_nums(m_cap_ep.group(1), m_cap_ep.group(2))
        if cap_ep != clean_ep:
            raise HTTPException(
                status_code=422,
                detail=f"EP_CAPTION_MISMATCH: 提交集数段（{clean_ep}）与文案首行集数（{cap_ep}）不一致",
            )

    # Guard against accidentally settling full usable range (e.g. EP1-37 / EP1-50) instead of single batch (<= 24 eps)
    if (bounds[1] - bounds[0]) >= 24:
        raise HTTPException(
            status_code=422,
            detail=f"EP_FULL_RANGE_NOT_ALLOWED: 集数段（{clean_ep}）跨度达 {bounds[1] - bounds[0] + 1} 集，疑似整剧可用区而非单批成片集数（如 EP1-10）",
        )

    return final_drive, drive_file_id, final_cover, final_caption, clean_ep


def _validate_and_settle_final_clip(
    conn,
    *,
    raw_drama: str,
    raw_ep: str,
    drive_url: str,
    cover_url: str,
    caption_text: str,
    review_note: str,
    producer_id: str,
    region: str = "美国",
    requested_date: str | None = None,
    requested_account: str | None = None,
    now_local: str,
) -> dict:
    """Single source of truth for settling a passed final clip into manual_tasks + inventory with full 422/409 pre-checks."""
    final_drive, drive_file_id, final_cover, final_caption, clean_ep = validate_final_deliverable(
        raw_drama=raw_drama,
        raw_ep=raw_ep,
        drive_url=drive_url,
        cover_url=cover_url,
        caption_text=caption_text,
    )
    final_review_note = (review_note or "").strip()

    # Pre-settlement Check 1: Same Google Drive file_id must be globally unique across ALL history
    if drive_file_id:
        dup_mt = conn.execute(
            "SELECT id, date, account, drama_title FROM manual_tasks WHERE drive_file_id=? OR drive_link LIKE ? LIMIT 1",
            (drive_file_id, f"%{drive_file_id}%"),
        ).fetchone()
        if dup_mt:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"DUPLICATE_DRIVE_FILE_ID: 文件 {drive_file_id} 已在人工任务 #{dup_mt['id']}"
                    f"（{dup_mt['date']} @{dup_mt['account']} {dup_mt['drama_title']}）中落账，禁止重复落账"
                ),
            )
        dup_inv = conn.execute(
            "SELECT id, cid, title FROM inventory WHERE drive_file_id=? OR drive_url LIKE ? LIMIT 1",
            (drive_file_id, f"%{drive_file_id}%"),
        ).fetchone()
        if dup_inv:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"DUPLICATE_DRIVE_FILE_ID: 文件 {drive_file_id} 已在成片库存 #{dup_inv['id']}"
                    f"（{dup_inv['cid']} {dup_inv['title']}）中落账，禁止重复落账"
                ),
            )

    canonical_drama = resolve_canonical_drama(conn, raw_drama)
    drama_title = f"{canonical_drama} {clean_ep}".strip() if clean_ep else canonical_drama

    # Pre-settlement Check 2 & 3: Earliest unfilled date (42/day), account < 2/day, no same drama same day
    chosen_date, chosen_account, chosen_region = _pick_settlement_slot(
        conn,
        canonical_drama,
        region=region or "美国",
        requested_date=requested_date,
        requested_account=requested_account,
    )

    cur = conn.execute(
        """
        INSERT INTO manual_tasks(
            date, account, region, drama_title, has_cover, has_copy,
            drive_file_id, drive_link, cover_link, plugin_status, publish_status, video_status,
            note, created_at, updated_at
        ) VALUES (?,?,?,?,?,?,?,?,?,'waiting_plugin','未提交','待检',?,?,?)
        """,
        (
            chosen_date,
            chosen_account,
            chosen_region,
            drama_title,
            1 if final_cover else 0,
            1 if final_caption else 0,
            drive_file_id,
            final_drive,
            final_cover,
            final_review_note,
            now_local,
            now_local,
        ),
    )
    manual_task_id = int(cur.lastrowid)

    inv_cur = conn.execute(
        """
        INSERT INTO inventory(
            cid, drama, title, type, episode_range, duration, status,
            drive_file_id, drive_url, cover_url, caption, caption_text, review_note, producer_id, created_at
        ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        (
            f"CP-{manual_task_id}",
            canonical_drama,
            drama_title,
            "成片交付",
            clean_ep,
            "",
            "已过检",
            drive_file_id,
            final_drive,
            final_cover,
            "有" if final_caption else "",
            final_caption,
            final_review_note,
            producer_id or "",
            now_local,
        ),
    )
    inventory_id = int(inv_cur.lastrowid)
    return {
        "manual_task_id": manual_task_id,
        "inventory_id": inventory_id,
        "date": chosen_date,
        "account": chosen_account,
        "region": chosen_region,
        "drama": canonical_drama,
        "episode_range": clean_ep,
        "drama_title": drama_title,
        "drive_file_id": drive_file_id,
        "drive_link": final_drive,
        "cover_link": final_cover,
        "caption_text": final_caption,
        "review_note": final_review_note,
    }


def serialize_task(row) -> dict:
    d = dict(row)
    return {
        "id": d["id"],
        "slug": d["slug"],
        "drama": d["drama"],
        "cid": d["cid"],
        "region": d["region"],
        "stage": d["stage"],
        "stageLabel": d["stage_label"],
        "assignedMuseId": d["assigned_node_id"],
        "status": d["status"],
        "statusLabel": d["status_label"],
        "progress": d["progress"],
        "attemptId": d.get("attempt_id"),
        "sha256Verified": bool(d["sha256_verified"]),
        "driveUrl": d["drive_url"],
        "coverUrl": d.get("cover_url") or "",
        "captionText": d.get("caption_text") or "",
        "remark": d.get("remark") or "",
        "updatedAt": (d["updated_at"] or "")[11:16] or d["updated_at"],
    }


def serialize_tile(row) -> dict:
    d = dict(row)
    return {
        "id": d["id"],
        "slotIndex": d["slot_index"],
        "taskId": d.get("task_id"),
        "producerId": d["producer_id"],
        "color": d["color"],
        "drama": d["drama"],
        "ep": d["ep"],
        "status": d["status"],
        "reviewStage": d.get("review_stage") or "final",
        "reviewerId": d["reviewer_id"],
        "driveUrl": d.get("drive_url") or "",
        "coverUrl": d.get("cover_url") or "",
        "captionText": d.get("caption_text") or "",
    }


def serialize_tile_audit_log(row) -> dict:
    d = dict(row)
    return {
        "id": d["id"],
        "tileId": d["tile_id"],
        "taskId": d.get("task_id") or "",
        "drama": d.get("drama") or "",
        "ep": d.get("ep") or "",
        "reviewStage": d.get("review_stage") or "final",
        "action": d["action"],
        "actorId": d.get("actor_id") or "",
        "actorLabel": d.get("actor_label") or "",
        "fromStatus": d.get("from_status") or "",
        "toStatus": d.get("to_status") or "",
        "fromReviewer": d.get("from_reviewer") or "",
        "toReviewer": d.get("to_reviewer") or "",
        "reason": d.get("reason") or "",
        "source": d.get("source") or "",
        "createdAt": d.get("created_at") or "",
    }


def execute_force_start_task(
    conn,
    task_id: str,
    *,
    assigned_node_id: str | None = None,
    actor_id: str = ADMIN_NAME,
    actor_label: str = f"{ADMIN_NAME} · 管理员",
    reason: str = "",
) -> dict:
    """Master/Admin fallback to force-start a queued task or mint attempt_id when an editor's /start call hangs."""
    now_local = local_now_str()
    task = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    if task["status"] == "voided":
        raise HTTPException(status_code=410, detail="TASK_VOIDED: 该任务已作废")
    if task["status"] == "done":
        raise HTTPException(status_code=409, detail="该任务已完成，无需强制领单")

    target_nid = (assigned_node_id or "").strip() or (task["assigned_node_id"] or "").strip()
    if not target_nid:
        raise HTTPException(status_code=400, detail="任务未指派执行节点，请在请求体中传入 assigned_node_id")
    target_node = conn.execute("SELECT * FROM nodes WHERE id=?", (target_nid,)).fetchone()
    if not target_node or target_node["disabled"]:
        raise HTTPException(status_code=400, detail=f"目标节点 {target_nid} 不存在或已停用")

    already_started = False
    if task["status"] in ("running", "uploading", "pending_review") and task["assigned_node_id"] == target_nid and task["attempt_id"]:
        attempt_id = task["attempt_id"]
        already_started = True
    else:
        attempt_id = task["attempt_id"] or f"att_{secrets.token_hex(5)}"
        next_status = task["status"] if task["status"] in ("running", "uploading", "pending_review") else "running"
        running_label = (
            task["status_label"]
            if next_status in ("uploading", "pending_review")
            else ("供料准备中" if task["stage"] == "deliver" else "审片中" if task["stage"] == "review" else "制作中")
        )
        conn.execute(
            """
            UPDATE tasks
               SET assigned_node_id=?, status=?, status_label=?,
                   progress=MAX(progress, 5), attempt_id=?, updated_at=?
             WHERE id=?
            """,
            (target_nid, next_status, running_label, attempt_id, now_local, task_id),
        )

    clean_reason = (reason or "").strip() or "兜底强制领单/补发 attempt_id"
    if not already_started:
        conn.execute(
            """
            INSERT INTO delivery_feed(dot_color, title, subtitle, tag, tag_color, tag_bg, category, from_muse_id, task_id, created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?)
            """,
            (
                "#6366F1",
                f"{actor_label} 兜底开单 {task_id}",
                f"已为 {target_nid}号 补发 attempt_id={attempt_id} · {clean_reason}",
                "兜底开单",
                "#4338CA",
                "#E0E7FF",
                "upload",
                actor_id,
                task_id,
                now_local,
            ),
        )
        conn.execute(
            """
            INSERT INTO messages(from_id, from_label, to_id, to_label, kind, kind_label, drama, task_id, content, created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?)
            """,
            (
                actor_id,
                actor_label,
                target_nid,
                target_node["name"],
                "dispatch",
                "兜底开单",
                task["drama"],
                task_id,
                f"【兜底开单通知】任务 {task_id}（{task['drama']}）已由 {actor_label} 强制启动并补发 attempt_id={attempt_id}（原因：{clean_reason}）。"
                f"你可以直接用该 attempt_id 调 POST /api/edge/tasks/{task_id}/submit 提交交片，无需再调 /start。",
                now_local,
            ),
        )

    if task["assigned_node_id"] and task["assigned_node_id"] != target_nid:
        sync_node_work_state(conn, task["assigned_node_id"])
    sync_node_work_state(conn, target_nid)
    sync_master_work_state(conn)
    updated = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
    return {
        "ok": True,
        "already_started": already_started,
        "task_id": task_id,
        "assigned_node_id": target_nid,
        "attempt_id": attempt_id,
        "task": serialize_task(updated),
    }


def serialize_feed(row) -> dict:
    d = dict(row)
    return {
        "id": f"df-{d['id']}",
        "dotColor": d["dot_color"],
        "title": d["title"],
        "subtitle": d["subtitle"],
        "tag": d["tag"],
        "tagColor": d["tag_color"],
        "tagBg": d["tag_bg"],
        "timeAgo": (d["created_at"] or "")[11:16] or "刚刚",
        "category": d["category"],
        "fromMuseId": d["from_muse_id"],
        "taskId": d["task_id"],
    }


@router.get("/api/tasks")
def list_tasks(_admin=Depends(require_admin)):
    with db_session(write=False) as conn:
        rows = conn.execute("SELECT * FROM tasks ORDER BY updated_at DESC LIMIT 200").fetchall()
    return {"tasks": [serialize_task(r) for r in rows]}


@router.post("/api/tasks/{task_id}/void")
def void_task(task_id: str, _admin=Depends(require_admin)):
    """Dual-write void: sets status='voided', clears dirty remark, sets voided_at -> triggers 410 VOIDED."""
    now_local = local_now_str()
    with db_session(write=True) as conn:
        task = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        if not task:
            raise HTTPException(status_code=404, detail="任务不存在")
        tiles_to_delete = conn.execute("SELECT * FROM review_tiles WHERE task_id=?", (task_id,)).fetchall()
        affected_reviewers = [r["reviewer_id"] for r in tiles_to_delete if r["reviewer_id"]]
        conn.execute(
            "UPDATE tasks SET status='voided', status_label='已作废', remark='', voided_at=?, updated_at=? WHERE id=?",
            (now_local, now_local, task_id),
        )
        for tr in tiles_to_delete:
            log_review_tile_audit(
                conn,
                tile_id=tr["id"],
                task_id=task_id,
                drama=tr["drama"],
                ep=tr["ep"],
                review_stage=tr["review_stage"] or "final",
                action="voided",
                actor_id=ADMIN_NAME,
                actor_label=f"{ADMIN_NAME} · 管理员",
                from_status=tr["status"],
                to_status="voided",
                from_reviewer=tr["reviewer_id"] or "",
                to_reviewer="",
                reason=f"所属任务 {task_id} 已作废，联动清理待审方块",
                source="task_void",
                created_at=now_local,
            )
        conn.execute("DELETE FROM review_tiles WHERE task_id=?", (task_id,))
        conn.execute(
            """
            INSERT INTO delivery_feed(dot_color, title, subtitle, tag, tag_color, tag_bg, category, task_id, created_at)
            VALUES (?,?,?,?,?,?,?,?,?)
            """,
            (
                "#64748B", f"{task['drama']} · 已作废",
                "状态与备注已双写清干净 · 阻止镜像复活 (410 VOIDED)",
                "已作废", "#475569", "#E2E8F0", "done", task_id, now_local,
            ),
        )
        sync_node_work_state(conn, task["assigned_node_id"])
        for rev_id in affected_reviewers:
            sync_node_work_state(conn, rev_id)
        sync_master_work_state(conn)
    event_bus.publish("task_updated", {"task_id": task_id, "status": "voided"})
    return {"ok": True, "task_id": task_id}


@router.post("/api/tasks/{task_id}/pass-review")
def pass_task_review(task_id: str, _admin=Depends(require_admin)):
    """Atomic CAS review pass -> marks task done & auto-creates a pending ManualPublishTask for the browser plugin."""
    now_local = local_now_str()
    with db_session(write=True) as conn:
        task = conn.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        if not task:
            raise HTTPException(status_code=404, detail="任务不存在")
        if task["status"] == "voided":
            raise HTTPException(status_code=410, detail="任务已作废")
        tiles_for_task = conn.execute("SELECT * FROM review_tiles WHERE task_id=?", (task_id,)).fetchall()
        affected_reviewers = [r["reviewer_id"] for r in tiles_for_task if r["reviewer_id"]]
        tile_ref = next((r for r in tiles_for_task if (r["review_stage"] or "final") == "final"), tiles_for_task[0] if tiles_for_task else None)

        settled = _validate_and_settle_final_clip(
            conn,
            raw_drama=task["drama"],
            raw_ep=(tile_ref["ep"] if tile_ref else ""),
            drive_url=(task["drive_url"] or (tile_ref["drive_url"] if tile_ref else "")),
            cover_url=((tile_ref["cover_url"] if tile_ref else "") or (task["cover_url"] if "cover_url" in task.keys() else "")),
            caption_text=((tile_ref["caption_text"] if tile_ref else "") or (task["caption_text"] if "caption_text" in task.keys() else "")),
            review_note=f"由 {task_id} 过检自动生成 · 等待插件读取上传",
            producer_id=task["assigned_node_id"] or "",
            region=task["region"] or "美国",
            now_local=now_local,
        )
        manual_task_id = settled["manual_task_id"]

        conn.execute(
            "UPDATE tasks SET status='done', status_label='已生成人工任务', stage='deliver', stage_label='Drive 交付', progress=100, updated_at=? WHERE id=?",
            (now_local, task_id),
        )
        for tr in tiles_for_task:
            log_review_tile_audit(
                conn,
                tile_id=tr["id"],
                task_id=task_id,
                drama=tr["drama"],
                ep=tr["ep"],
                review_stage=tr["review_stage"] or "final",
                action="passed",
                actor_id=ADMIN_NAME,
                actor_label=f"{ADMIN_NAME} · 管理员",
                from_status=tr["status"],
                to_status="passed",
                from_reviewer=tr["reviewer_id"] or "",
                to_reviewer="",
                reason=f"任务级过检落账 #{manual_task_id}（{settled['date']} @{settled['account']}）",
                source="task_pass_review",
                created_at=now_local,
            )
        conn.execute("DELETE FROM review_tiles WHERE task_id=?", (task_id,))
        conn.execute(
            """
            INSERT INTO delivery_feed(dot_color, title, subtitle, tag, tag_color, tag_bg, category, from_muse_id, task_id, created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?)
            """,
            (
                "#10B981", f"{settled['drama_title']} · 已生成发布任务",
                f"CAS 终裁通过 · 已排期 {settled['date']} @{settled['account']}",
                "待发布", "#059669", "#D1FAE5", "done", task["assigned_node_id"], task_id, now_local,
            ),
        )
        sync_node_work_state(conn, task["assigned_node_id"])
        for rev_id in affected_reviewers:
            sync_node_work_state(conn, rev_id)
        sync_master_work_state(conn)
    event_bus.publish("state_changed", {"reason": "pass_review", "task_id": task_id, "manual_task_id": manual_task_id})
    return {"ok": True, "manual_task_id": manual_task_id, "settled": settled}


def execute_pass_review_tile(
    conn,
    tile_id: str,
    *,
    actor_node_id: str | None = None,
    actor_label: str | None = None,
    date: str | None = None,
    account: str | None = None,
    drama: str | None = None,
    ep: str | None = None,
    cover_link: str = "",
    drive_link: str = "",
    caption_text: str = "",
    note: str = "",
    create_manual_task: bool = True,
    audit_actor_id: str | None = None,
    audit_source: str | None = None,
    audit_reason: str | None = None,
) -> dict:
    """Shared transactional review-pass handler used by both Admin UI and Reviewer Muse edge API."""
    now_local = local_now_str()
    tile = conn.execute(
        "SELECT * FROM review_tiles WHERE id=? AND status != 'passed'",
        (tile_id,),
    ).fetchone()
    if not tile:
        raise HTTPException(status_code=404, detail="该成片方块已处理或不存在")
    if actor_node_id and tile["producer_id"] == actor_node_id:
        raise HTTPException(status_code=403, detail="严禁原作者自审自己的成片")

    prev_reviewer = tile["reviewer_id"]
    effective_reviewer = actor_node_id or prev_reviewer
    reviewer_label = actor_label or (f"{effective_reviewer}号" if effective_reviewer else "审核组")
    is_draft = (tile["review_stage"] or "final") == "draft"

    linked_task = (
        conn.execute("SELECT * FROM tasks WHERE id=?", (tile["task_id"],)).fetchone()
        if tile["task_id"]
        else None
    )

    manual_task_id = None
    inventory_id = None
    settled_info = None
    # Draft review PASS NEVER creates a TikTok publish manual_task — only final render PASS does!
    # Run pre-settlement validation & insert BEFORE deleting the tile so any 409 conflict rolls back cleanly.
    if create_manual_task and not is_draft:
        final_drive = (drive_link or "").strip() or (tile["drive_url"] or "") or (linked_task["drive_url"] if linked_task else "")
        final_cover = (
            (cover_link or "").strip()
            or (tile["cover_url"] if "cover_url" in tile.keys() else "")
            or (linked_task["cover_url"] if (linked_task and "cover_url" in linked_task.keys()) else "")
        )
        final_caption = (
            (caption_text or "").strip()
            or (tile["caption_text"] if "caption_text" in tile.keys() else "")
            or (linked_task["caption_text"] if (linked_task and "caption_text" in linked_task.keys()) else "")
        )
        final_review_note = (note or "").strip() or f"{tile['producer_id']}号→{reviewer_label} 审片过检自动生成"
        raw_drama = (drama or "").strip() or tile["drama"]
        raw_ep = (ep or "").strip() or tile["ep"]
        task_region = (linked_task["region"] if linked_task else "美国") or "美国"

        settled_info = _validate_and_settle_final_clip(
            conn,
            raw_drama=raw_drama,
            raw_ep=raw_ep,
            drive_url=final_drive,
            cover_url=final_cover,
            caption_text=final_caption,
            review_note=final_review_note,
            producer_id=tile["producer_id"] or "",
            region=task_region,
            requested_date=date,
            requested_account=account,
            now_local=now_local,
        )
        manual_task_id = settled_info["manual_task_id"]
        inventory_id = settled_info["inventory_id"]

    # Delete this tile; when a FINAL tile passes on a task, also clear any lingering draft tile for that same task!
    log_review_tile_audit(
        conn,
        tile_id=tile_id,
        task_id=tile["task_id"],
        drama=settled_info["drama_title"] if settled_info else tile["drama"],
        ep=settled_info["episode_range"] if settled_info else tile["ep"],
        review_stage=tile["review_stage"] or "final",
        action="passed",
        actor_id=audit_actor_id or actor_node_id or ADMIN_NAME,
        actor_label=reviewer_label,
        from_status=tile["status"],
        to_status="passed",
        from_reviewer=prev_reviewer or "",
        to_reviewer=effective_reviewer or "",
        reason=(
            audit_reason
            or (
                f"终审通过并落账 #{manual_task_id}（{settled_info['date']} @{settled_info['account']}）"
                if settled_info
                else ("底稿初审通过放行渲染" if is_draft else "成片审核通过")
            )
        ),
        source=audit_source or ("edge_pass" if actor_node_id else "admin_pass"),
        created_at=now_local,
    )
    conn.execute("DELETE FROM review_tiles WHERE id=?", (tile_id,))
    extra_cleared_reviewers: list[str] = []
    if not is_draft and tile["task_id"]:
        leftover = conn.execute(
            "SELECT * FROM review_tiles WHERE task_id=? AND review_stage='draft'",
            (tile["task_id"],),
        ).fetchall()
        extra_cleared_reviewers = [r["reviewer_id"] for r in leftover if r["reviewer_id"]]
        for lr in leftover:
            log_review_tile_audit(
                conn,
                tile_id=lr["id"],
                task_id=lr["task_id"],
                drama=lr["drama"],
                ep=lr["ep"],
                review_stage="draft",
                action="auto_voided",
                actor_id=audit_actor_id or actor_node_id or ADMIN_NAME,
                actor_label=reviewer_label,
                from_status=lr["status"],
                to_status="voided",
                from_reviewer=lr["reviewer_id"] or "",
                to_reviewer="",
                reason=f"同任务成片方块 {tile_id} 已终审通过，自动清理残留底稿方块",
                source=audit_source or ("edge_pass" if actor_node_id else "admin_pass"),
                created_at=now_local,
            )
        conn.execute("DELETE FROM review_tiles WHERE task_id=? AND review_stage='draft'", (tile["task_id"],))

    if tile["task_id"]:
        if is_draft:
            conn.execute(
                "UPDATE tasks SET status_label='底稿PASS·待渲染', progress=MAX(progress, 40), updated_at=? WHERE id=? AND status='running'",
                (now_local, tile["task_id"]),
            )
        else:
            conn.execute(
                "UPDATE tasks SET status='done', status_label='已过检交付', progress=100, updated_at=? WHERE id=? AND status != 'voided'",
                (now_local, tile["task_id"]),
            )

    promoted_tile_id = None
    promoted_reviewer = None
    next_wait = conn.execute(
        "SELECT id, slot_index, producer_id, task_id, drama, ep, review_stage FROM review_tiles WHERE status='waiting' ORDER BY updated_at ASC LIMIT 1"
    ).fetchone()
    if next_wait:
        next_reviewer = pick_active_reviewer(
            conn,
            prefer_slot=next_wait["slot_index"],
            exclude_node_id=next_wait["producer_id"],
        )
        if next_reviewer:
            conn.execute(
                "UPDATE review_tiles SET status='reviewing', reviewer_id=?, updated_at=? WHERE id=?",
                (next_reviewer, now_local, next_wait["id"]),
            )
            log_review_tile_audit(
                conn,
                tile_id=next_wait["id"],
                task_id=next_wait["task_id"],
                drama=next_wait["drama"],
                ep=next_wait["ep"],
                review_stage=next_wait["review_stage"] or "final",
                action="promoted",
                actor_id="system",
                actor_label="系统调度",
                from_status="waiting",
                to_status="reviewing",
                from_reviewer="",
                to_reviewer=next_reviewer,
                reason=f"方块 {tile_id} 通过后工位空出，自动递补待审队列",
                source="pass_promote",
                created_at=now_local,
            )
            promoted_tile_id = next_wait["id"]
            promoted_reviewer = next_reviewer

    display_title = settled_info["drama_title"] if settled_info else f"{tile['drama']} {tile['ep']}".strip()
    feed_subtitle = (
        f"{tile['producer_id']}号→{reviewer_label} 底稿初审通过·放行渲染"
        if is_draft
        else (
            f"{tile['producer_id']}号→{reviewer_label} 已排期 {settled_info['date']} @{settled_info['account']}"
            if settled_info
            else f"{tile['producer_id']}号→{reviewer_label} 成片审片通过进入交付"
        )
    )
    conn.execute(
        """
        INSERT INTO delivery_feed(dot_color, title, subtitle, tag, tag_color, tag_bg, category, from_muse_id, task_id, created_at)
        VALUES (?,?,?,?,?,?,?,?,?,?)
        """,
        (
            "#0EA5E9" if is_draft else "#10B981",
            display_title,
            feed_subtitle,
            "底稿PASS" if is_draft else "已过检",
            "#0369A1" if is_draft else "#059669",
            "#E0F2FE" if is_draft else "#D1FAE5",
            "review" if is_draft else "done",
            effective_reviewer or tile["producer_id"],
            tile["task_id"],
            now_local,
        ),
    )

    if actor_node_id:
        master = get_current_master(conn)
        to_id = master["id"] if master else ADMIN_NAME
        to_label = f"{master['id']} · 主脑" if master else f"{ADMIN_NAME} · 指挥官"
        conn.execute(
            """
            INSERT INTO messages(from_id, from_label, to_id, to_label, kind, kind_label, drama, task_id, content, created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?)
            """,
            (
                actor_node_id,
                reviewer_label,
                to_id,
                to_label,
                "review_pass",
                "底稿通过" if is_draft else "审核通过",
                settled_info["drama"] if settled_info else tile["drama"],
                tile["task_id"],
                f"{'底稿' if is_draft else '成片'} {display_title}（{tile['producer_id']}号制作）已审核通过，tile={tile_id}"
                + (
                    f"，已生成人工发布任务 #{manual_task_id}（{settled_info['date']} @{settled_info['account']}）"
                    if manual_task_id and settled_info
                    else "，可进入渲染"
                ),
                now_local,
            ),
        )

    for nid in {tile["producer_id"], prev_reviewer, actor_node_id, promoted_reviewer, *extra_cleared_reviewers}:
        if nid:
            sync_node_work_state(conn, nid)
    sync_master_work_state(conn)

    rows = conn.execute("SELECT * FROM review_tiles WHERE status != 'passed' ORDER BY slot_index").fetchall()
    return {
        "tile_id": tile_id,
        "task_id": tile["task_id"],
        "manual_task_id": manual_task_id,
        "inventory_id": inventory_id,
        "settled": settled_info,
        "promoted_tile_id": promoted_tile_id,
        "tiles": [serialize_tile(r) for r in rows],
    }


def execute_rework_review_tile(
    conn,
    tile_id: str,
    *,
    reason: str = "",
    actor_node_id: str | None = None,
    actor_label: str | None = None,
) -> dict:
    """Shared transactional rework handler used by both Admin UI and Reviewer Muse edge API."""
    now_local = local_now_str()
    tile = conn.execute(
        "SELECT * FROM review_tiles WHERE id=? AND status != 'passed'",
        (tile_id,),
    ).fetchone()
    if not tile:
        raise HTTPException(status_code=404, detail="该成片方块不存在")
    if actor_node_id and tile["producer_id"] == actor_node_id:
        raise HTTPException(status_code=403, detail="严禁原作者自审自己的成片")

    reviewer = actor_node_id or tile["reviewer_id"]
    if reviewer and not actor_node_id:
        valid = conn.execute(
            "SELECT 1 FROM nodes WHERE id=? AND disabled=0 AND column_name='review' AND role!='master'",
            (reviewer,),
        ).fetchone()
        if not valid:
            reviewer = None
    if not reviewer:
        reviewer = pick_active_reviewer(conn, prefer_slot=tile["slot_index"], exclude_node_id=tile["producer_id"])

    reviewer_label = actor_label or (f"{reviewer}号" if reviewer else "审核组")
    clean_reason = (reason or "").strip()
    is_draft = (tile["review_stage"] or "final") == "draft"

    conn.execute(
        "UPDATE review_tiles SET status='rework', reviewer_id=?, updated_at=? WHERE id=?",
        (reviewer, now_local, tile_id),
    )
    log_review_tile_audit(
        conn,
        tile_id=tile_id,
        task_id=tile["task_id"],
        drama=tile["drama"],
        ep=tile["ep"],
        review_stage=tile["review_stage"] or "final",
        action="rework",
        actor_id=actor_node_id or ADMIN_NAME,
        actor_label=reviewer_label,
        from_status=tile["status"],
        to_status="rework",
        from_reviewer=tile["reviewer_id"] or "",
        to_reviewer=reviewer or "",
        reason=clean_reason or ("底稿初审打回返工" if is_draft else "成片终审打回返工"),
        source="edge_rework" if actor_node_id else "admin_rework",
        created_at=now_local,
    )
    if tile["task_id"]:
        conn.execute(
            """
            UPDATE tasks
               SET status='running',
                   status_label=?,
                   progress=20,
                   remark=?,
                   updated_at=?
             WHERE id=? AND status != 'voided'
            """,
            (
                "底稿返工中" if is_draft else "成片返工中",
                clean_reason or ("底稿初审打回返工" if is_draft else "成片终审打回返工"),
                now_local,
                tile["task_id"],
            ),
        )

    subtitle = (
        f"{reviewer_label}打回 {tile['producer_id']}号：{clean_reason}"
        if clean_reason
        else f"{reviewer_label}打回 {tile['producer_id']}号 · 保持连线加速返工"
    )
    conn.execute(
        """
        INSERT INTO delivery_feed(dot_color, title, subtitle, tag, tag_color, tag_bg, category, from_muse_id, task_id, created_at)
        VALUES (?,?,?,?,?,?,?,?,?,?)
        """,
        (
            "#EF4444",
            f"{tile['drama']} {tile['ep']} · {'底稿返工' if is_draft else '成片返工'}".strip(),
            subtitle,
            "底稿返工" if is_draft else "返工中",
            "#DC2626",
            "#FEE2E2",
            "blocked",
            tile["producer_id"],
            tile["task_id"],
            now_local,
        ),
    )

    if tile["producer_id"]:
        prod_row = conn.execute("SELECT name FROM nodes WHERE id=?", (tile["producer_id"],)).fetchone()
        prod_label = prod_row["name"] if prod_row else f"{tile['producer_id']}号"
        conn.execute(
            """
            INSERT INTO messages(from_id, from_label, to_id, to_label, kind, kind_label, drama, task_id, content, created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?)
            """,
            (
                actor_node_id or (reviewer or ADMIN_NAME),
                reviewer_label,
                tile["producer_id"],
                prod_label,
                "review_fail",
                "打回返工",
                tile["drama"],
                tile["task_id"],
                f"成片 {tile['drama']} {tile['ep']}（tile={tile_id}"
                + (f", task={tile['task_id']}" if tile["task_id"] else "")
                + f"）审核打回返工：{clean_reason or '请按审核标准修改后重新交片'}",
                now_local,
            ),
        )

    for nid in {tile["producer_id"], tile["reviewer_id"], reviewer, actor_node_id}:
        if nid:
            sync_node_work_state(conn, nid)
    sync_master_work_state(conn)

    rows = conn.execute("SELECT * FROM review_tiles WHERE status != 'passed' ORDER BY slot_index").fetchall()
    return {
        "tile_id": tile_id,
        "task_id": tile["task_id"],
        "producer_id": tile["producer_id"],
        "reviewer_id": reviewer,
        "tiles": [serialize_tile(r) for r in rows],
    }


def execute_void_review_tile(
    conn,
    tile_id: str,
    *,
    reason: str = "",
    actor_node_id: str | None = None,
    actor_label: str | None = None,
) -> dict:
    """Void/remove a stale or duplicate review tile cleanly."""
    now_local = local_now_str()
    tile = conn.execute("SELECT * FROM review_tiles WHERE id=?", (tile_id,)).fetchone()
    if not tile:
        raise HTTPException(status_code=404, detail="该待审方块不存在或已清理")

    prev_reviewer = tile["reviewer_id"]
    producer_id = tile["producer_id"]
    clean_reason = (reason or "").strip() or "手动清理残留/重复审片方块"
    log_review_tile_audit(
        conn,
        tile_id=tile_id,
        task_id=tile["task_id"],
        drama=tile["drama"],
        ep=tile["ep"],
        review_stage=tile["review_stage"] or "final",
        action="voided",
        actor_id=actor_node_id or ADMIN_NAME,
        actor_label=actor_label or "管理员",
        from_status=tile["status"],
        to_status="voided",
        from_reviewer=prev_reviewer or "",
        to_reviewer="",
        reason=clean_reason,
        source="edge_void" if actor_node_id else "admin_void",
        created_at=now_local,
    )
    conn.execute("DELETE FROM review_tiles WHERE id=?", (tile_id,))

    conn.execute(
        """
        INSERT INTO delivery_feed(dot_color, title, subtitle, tag, tag_color, tag_bg, category, from_muse_id, task_id, created_at)
        VALUES (?,?,?,?,?,?,?,?,?,?)
        """,
        (
            "#64748B",
            f"{tile['drama']} {tile['ep']} · 方块作废".strip(),
            f"{actor_label or '管理员'}作废 tile={tile_id}：{clean_reason}",
            "已作废",
            "#475569",
            "#E2E8F0",
            "done",
            actor_node_id or prev_reviewer or producer_id,
            tile["task_id"],
            now_local,
        ),
    )

    for nid in {producer_id, prev_reviewer, actor_node_id}:
        if nid:
            sync_node_work_state(conn, nid)
    sync_master_work_state(conn)

    rows = conn.execute("SELECT * FROM review_tiles WHERE status != 'passed' ORDER BY slot_index").fetchall()
    return {
        "tile_id": tile_id,
        "task_id": tile["task_id"],
        "prev_reviewer": prev_reviewer,
        "tiles": [serialize_tile(r) for r in rows],
    }


def execute_reassign_review_tile(
    conn,
    tile_id: str,
    reviewer_id: str,
    *,
    reason: str = "",
    actor_node_id: str | None = None,
    actor_label: str | None = None,
) -> dict:
    """Reassign an active review tile to another enabled reviewer node (forbids self-review)."""
    now_local = local_now_str()
    tile = conn.execute("SELECT * FROM review_tiles WHERE id=? AND status != 'passed'", (tile_id,)).fetchone()
    if not tile:
        raise HTTPException(status_code=404, detail="该待审方块不存在或已处理")

    target_rev = (reviewer_id or "").strip()
    if not target_rev:
        raise HTTPException(status_code=400, detail="请指定目标审核节点 reviewer_id")
    if target_rev == tile["producer_id"]:
        raise HTTPException(status_code=403, detail="严禁转派给原作者自审")

    rev_row = conn.execute(
        "SELECT id, name, disabled, column_name, role FROM nodes WHERE id=?",
        (target_rev,),
    ).fetchone()
    if not rev_row or rev_row["disabled"] or rev_row["column_name"] != "review" or rev_row["role"] == "master":
        raise HTTPException(status_code=400, detail=f"节点 {target_rev} 不是在岗审核节点，无法转派")

    prev_reviewer = tile["reviewer_id"]
    next_status = "reviewing" if tile["status"] == "waiting" else tile["status"]
    conn.execute(
        "UPDATE review_tiles SET reviewer_id=?, status=?, updated_at=? WHERE id=?",
        (target_rev, next_status, now_local, tile_id),
    )

    clean_reason = (reason or "").strip()
    log_review_tile_audit(
        conn,
        tile_id=tile_id,
        task_id=tile["task_id"],
        drama=tile["drama"],
        ep=tile["ep"],
        review_stage=tile["review_stage"] or "final",
        action="reassigned",
        actor_id=actor_node_id or ADMIN_NAME,
        actor_label=actor_label or "管理员",
        from_status=tile["status"],
        to_status=next_status,
        from_reviewer=prev_reviewer or "",
        to_reviewer=target_rev,
        reason=clean_reason or f"审片方块由 {prev_reviewer or '待分配'} 转派给 {target_rev}",
        source="edge_reassign" if actor_node_id else "admin_reassign",
        created_at=now_local,
    )
    conn.execute(
        """
        INSERT INTO delivery_feed(dot_color, title, subtitle, tag, tag_color, tag_bg, category, from_muse_id, task_id, created_at)
        VALUES (?,?,?,?,?,?,?,?,?,?)
        """,
        (
            "#6366F1",
            f"{tile['drama']} {tile['ep']} · 审片转派".strip(),
            f"{actor_label or '管理员'}将 tile={tile_id} 转派给 {rev_row['name']}" + (f"：{clean_reason}" if clean_reason else ""),
            "已转派",
            "#4338CA",
            "#E0E7FF",
            "review",
            actor_node_id or target_rev,
            tile["task_id"],
            now_local,
        ),
    )

    conn.execute(
        """
        INSERT INTO messages(from_id, from_label, to_id, to_label, kind, kind_label, drama, task_id, content, created_at)
        VALUES (?,?,?,?,?,?,?,?,?,?)
        """,
        (
            actor_node_id or ADMIN_NAME,
            actor_label or f"{ADMIN_NAME} · 指挥官",
            target_rev,
            rev_row["name"],
            "dispatch",
            "审片转派",
            tile["drama"],
            tile["task_id"],
            f"审片任务转派：{tile['producer_id']}号《{tile['drama']}》{tile['ep']}（tile_id={tile_id}, stage={tile['review_stage'] or 'final'}"
            + (f", task_id={tile['task_id']}" if tile["task_id"] else "")
            + f"）已由 {prev_reviewer or '待分配'} 转派给你接审。"
            + (f"原因：{clean_reason}" if clean_reason else ""),
            now_local,
        ),
    )

    for nid in {prev_reviewer, target_rev, actor_node_id}:
        if nid:
            sync_node_work_state(conn, nid)
    sync_master_work_state(conn)

    updated = conn.execute("SELECT * FROM review_tiles WHERE id=?", (tile_id,)).fetchone()
    rows = conn.execute("SELECT * FROM review_tiles WHERE status != 'passed' ORDER BY slot_index").fetchall()
    return {
        "tile_id": tile_id,
        "task_id": tile["task_id"],
        "prev_reviewer": prev_reviewer,
        "reviewer_id": target_rev,
        "tile": serialize_tile(updated),
        "tiles": [serialize_tile(r) for r in rows],
    }


@router.get("/api/review-tiles")
def list_review_tiles(_admin=Depends(require_admin)):
    with db_session(write=False) as conn:
        rows = conn.execute("SELECT * FROM review_tiles WHERE status != 'passed' ORDER BY slot_index").fetchall()
    return {"tiles": [serialize_tile(r) for r in rows]}


class AdminPassTileRequest(BaseModel):
    date: str | None = None
    account: str | None = None
    drama: str | None = None
    ep: str | None = None
    drive_link: str = ""
    cover_link: str = ""
    caption_text: str = ""
    note: str = ""


@router.post("/api/review-tiles/{tile_id}/pass")
def pass_review_tile(tile_id: str, body: AdminPassTileRequest | None = None, _admin=Depends(require_admin)):
    """CAS pass on 10x10 tile: removes tile, promotes next waiting tile, auto-generates ManualPublishTask + inventory."""
    req = body or AdminPassTileRequest()
    with db_session(write=True) as conn:
        result = execute_pass_review_tile(
            conn,
            tile_id,
            date=req.date,
            account=req.account,
            drama=req.drama,
            ep=req.ep,
            drive_link=req.drive_link,
            cover_link=req.cover_link,
            caption_text=req.caption_text,
            note=req.note,
        )
    event_bus.publish("tile_updated", {"action": "pass", "tile_id": tile_id})
    event_bus.publish("state_changed", {"reason": "review_tile_passed", "tile_id": tile_id})
    return {
        "ok": True,
        "tiles": result["tiles"],
        "manual_task_id": result["manual_task_id"],
        "inventory_id": result["inventory_id"],
        "settled": result["settled"],
    }


@router.post("/api/review-tiles/{tile_id}/rework")
def rework_review_tile(tile_id: str, _admin=Depends(require_admin)):
    """Mark tile as rework -> keeps edge connected and accelerates pulse flow."""
    with db_session(write=True) as conn:
        result = execute_rework_review_tile(conn, tile_id)
    event_bus.publish("tile_updated", {"action": "rework", "tile_id": tile_id})
    event_bus.publish("task_updated", {"task_id": result["task_id"], "status": "rework"})
    return {"ok": True, "tiles": result["tiles"]}


class TileVoidRequest(BaseModel):
    reason: str = ""


class TileReassignRequest(BaseModel):
    reviewer_id: str
    reason: str = ""


@router.post("/api/review-tiles/{tile_id}/void")
def void_review_tile(tile_id: str, body: TileVoidRequest | None = None, _admin=Depends(require_admin)):
    req = body or TileVoidRequest()
    with db_session(write=True) as conn:
        result = execute_void_review_tile(conn, tile_id, reason=req.reason, actor_label=f"{ADMIN_NAME} · 管理员")
    event_bus.publish("tile_updated", {"action": "void", "tile_id": tile_id})
    event_bus.publish("state_changed", {"reason": "review_tile_voided", "tile_id": tile_id})
    return {"ok": True, "tile_id": tile_id, "tiles": result["tiles"]}


@router.post("/api/review-tiles/{tile_id}/reassign")
def reassign_review_tile(tile_id: str, body: TileReassignRequest, _admin=Depends(require_admin)):
    with db_session(write=True) as conn:
        result = execute_reassign_review_tile(
            conn,
            tile_id,
            body.reviewer_id,
            reason=body.reason,
            actor_label=f"{ADMIN_NAME} · 管理员",
        )
    event_bus.publish("tile_updated", {"action": "reassign", "tile_id": tile_id, "reviewer_id": result["reviewer_id"]})
    event_bus.publish("state_changed", {"reason": "review_tile_reassigned", "tile_id": tile_id})
    return {"ok": True, "tile": result["tile"], "tiles": result["tiles"]}


class ForceStartTaskRequest(BaseModel):
    assigned_node_id: str | None = None
    reason: str = ""


@router.post("/api/tasks/{task_id}/force-start")
def admin_force_start_task(
    task_id: str,
    body: ForceStartTaskRequest | None = None,
    _admin=Depends(require_admin),
):
    """Admin fallback to force-start a queued task or mint attempt_id when an editor's client hangs."""
    req = body or ForceStartTaskRequest()
    with db_session(write=True) as conn:
        result = execute_force_start_task(
            conn,
            task_id,
            assigned_node_id=req.assigned_node_id,
            actor_id=ADMIN_NAME,
            actor_label=f"{ADMIN_NAME} · 管理员",
            reason=req.reason,
        )
    event_bus.publish("task_updated", {"task_id": task_id, "node_id": result["assigned_node_id"], "status": result["task"]["status"]})
    if not result["already_started"]:
        event_bus.publish("message_created", {"from_id": ADMIN_NAME, "to_id": result["assigned_node_id"], "task_id": task_id})
    return result


@router.get("/api/review-tiles/audit-logs")
def list_review_tile_audit_logs(
    tile_id: str | None = Query(default=None),
    task_id: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    _admin=Depends(require_admin),
):
    """Immutable audit log of all review_tile creations, status transitions, reassignments, and removals."""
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
    return {"ok": True, "logs": [serialize_tile_audit_log(r) for r in rows]}


@router.get("/api/feed")
def list_feed(_admin=Depends(require_admin)):
    with db_session(write=False) as conn:
        rows = conn.execute("SELECT * FROM delivery_feed ORDER BY id DESC LIMIT 40").fetchall()
    return {"feed": [serialize_feed(r) for r in rows]}
