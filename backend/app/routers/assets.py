from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from ..auth import require_admin
from ..db import db_session, local_now_str
from ..events import event_bus

router = APIRouter(prefix="/api/assets", tags=["assets"])


class CatalogItemInput(BaseModel):
    cid: str
    title: str
    region: str = "US"
    grade: str = "A"
    episodes: int = 0
    tags: str = ""


class BatchCatalogRequest(BaseModel):
    items: list[CatalogItemInput]


@router.post("/catalog")
def upsert_catalog(body: BatchCatalogRequest, _admin=Depends(require_admin)):
    if not body.items:
        raise HTTPException(status_code=400, detail="请至少提交一条原片剧单")
    now_local = local_now_str()
    inserted = 0
    with db_session(write=True) as conn:
        for item in body.items:
            cid = item.cid.strip()
            title = item.title.strip()
            if not cid or not title:
                continue
            conn.execute(
                """
                INSERT OR REPLACE INTO catalog(cid, title, region, grade, episodes, status, tags, updated_at)
                VALUES (?,?,?,?,?,'待剪',?,?)
                """,
                (cid, title, item.region.strip() or "US", item.grade.strip().upper() or "A", max(0, item.episodes), item.tags.strip(), now_local),
            )
            inserted += 1
    event_bus.publish("state_changed", {"reason": "catalog_upserted", "count": inserted})
    return {"ok": True, "inserted": inserted}


def serialize_catalog(row) -> dict:
    d = dict(row)
    return {
        **d,
        "id": d["cid"],
        "collection_id": d["cid"],
        "seq": d["episodes"],
        "entry_date": d["updated_at"],
        "theme": d["tags"],
        "cut_status": d["status"],
    }


def serialize_inventory(row) -> dict:
    d = dict(row)
    return {
        **d,
        "name": d["title"],
        "episodes": d["episode_range"],
        "res_link": d["drive_url"],
        "cover": "有" if d["cover_url"] else "—",
        "caption": "有" if (d["caption"] or d["caption_text"]) else "—",
    }


@router.get("/catalog")
def list_catalog(
    region: str | None = Query(default=None),
    grade: str | None = Query(default=None),
    q: str | None = Query(default=None),
    limit: int = Query(default=80, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    _admin=Depends(require_admin),
):
    clauses = []
    params: list = []
    if region:
        if region == "US":
            clauses.append("(lower(region) LIKE '%us%' OR region LIKE '%美%')")
        else:
            clauses.append("region = ?")
            params.append(region)
    if grade:
        clauses.append("grade = ?")
        params.append(grade)
    if q:
        clauses.append("(title LIKE ? OR cid LIKE ? OR tags LIKE ?)")
        params.extend([f"%{q}%", f"%{q}%", f"%{q}%"])
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with db_session(write=False) as conn:
        filtered_total = int(conn.execute(f"SELECT COUNT(*) AS c FROM catalog {where}", params).fetchone()["c"])
        rows = conn.execute(
            f"""
            SELECT * FROM catalog {where}
             ORDER BY CASE WHEN lower(region) LIKE '%us%' OR region LIKE '%美%' THEN 0 ELSE 1 END,
                      grade ASC,
                      updated_at DESC
             LIMIT ? OFFSET ?
            """,
            (*params, limit, offset),
        ).fetchall()
        total = int(conn.execute("SELECT COUNT(*) AS c FROM catalog").fetchone()["c"])
        us_total = int(
            conn.execute(
                "SELECT COUNT(*) AS c FROM catalog WHERE lower(region) LIKE '%us%' OR region LIKE '%美%'"
            ).fetchone()["c"]
        )
    return {
        "items": [serialize_catalog(r) for r in rows],
        "filtered_total": filtered_total,
        "total": total,
        "us_total": us_total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/inventory")
def list_inventory(
    q: str | None = Query(default=None),
    limit: int = Query(default=80, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    _admin=Depends(require_admin),
):
    clauses = []
    params: list = []
    if q:
        clauses.append("(drama LIKE ? OR title LIKE ? OR episode_range LIKE ?)")
        params.extend([f"%{q}%", f"%{q}%", f"%{q}%"])
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    with db_session(write=False) as conn:
        filtered_total = int(conn.execute(f"SELECT COUNT(*) AS c FROM inventory {where}", params).fetchone()["c"])
        rows = conn.execute(
            f"SELECT * FROM inventory {where} ORDER BY id DESC LIMIT ? OFFSET ?",
            (*params, limit, offset),
        ).fetchall()
        total = int(conn.execute("SELECT COUNT(*) AS c FROM inventory").fetchone()["c"])
    return {
        "items": [serialize_inventory(r) for r in rows],
        "filtered_total": filtered_total,
        "total": total,
        "limit": limit,
        "offset": offset,
    }


@router.get("/dramas")
def list_dramas(_admin=Depends(require_admin)):
    with db_session(write=False) as conn:
        rows = conn.execute("SELECT * FROM dramas ORDER BY quota_done DESC, drama ASC").fetchall()
    return {"items": [dict(r) for r in rows], "total": len(rows)}
