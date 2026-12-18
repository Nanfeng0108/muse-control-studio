from __future__ import annotations

import re
import secrets
from typing import Any
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ..auth import require_admin, require_infra_reporter
from ..config import ADMIN_NAME
from ..db import db_session, local_now_str
from ..events import event_bus

router = APIRouter(tags=["docs"])


@router.get("/api/docs")
def list_docs(_admin=Depends(require_admin)):
    with db_session(write=False) as conn:
        docs = [dict(r) for r in conn.execute("SELECT * FROM docs ORDER BY kind, slug").fetchall()]
        revs = [
            dict(r)
            for r in conn.execute(
                "SELECT version, updated_by, note, created_at FROM doc_revisions WHERE doc_slug='__master__' ORDER BY version DESC LIMIT 80"
            ).fetchall()
        ]
    return {"docs": docs, "manual_revisions": revs}


class CreateDocRequest(BaseModel):
    slug: str = ""
    kind: str = "skill"  # skill | rule | manual
    title: str
    target_roles: str = "none"  # "none", "all", or comma-separated: master,edit,supply,review
    content: str = ""
    note: str = "新建文档"


@router.post("/api/docs")
def create_doc(body: CreateDocRequest, _admin=Depends(require_admin)):
    raw_slug = re.sub(r"[^a-zA-Z0-9_-]", "_", (body.slug or "").strip()).strip("_").lower()
    if not raw_slug:
        # Auto-generate a clean ASCII slug from title + random suffix so Chinese titles never fail
        ascii_prefix = re.sub(r"[^a-z0-9]+", "_", (body.title or "").lower()).strip("_")[:24]
        base_prefix = ascii_prefix or ("skill" if body.kind == "skill" else "doc")
        raw_slug = f"{base_prefix}_{secrets.token_hex(3)}"
    slug = raw_slug
    kind = body.kind if body.kind in ("skill", "rule", "manual") else "skill"
    tag = "主手册" if kind == "manual" else ("Skill 技能" if kind == "skill" else "成员规则")
    target_roles = (body.target_roles or "none").strip() or "none"
    now_local = local_now_str()

    with db_session(write=True) as conn:
        exists = conn.execute("SELECT 1 FROM docs WHERE slug=?", (slug,)).fetchone()
        if exists:
            if not (body.slug or "").strip():
                slug = f"{slug}_{secrets.token_hex(2)}"
            else:
                raise HTTPException(status_code=409, detail=f"Slug '{slug}' 已存在，请换一个标识")
        conn.execute(
            """
            INSERT INTO docs(slug, kind, title, tag, target_roles, version, content, updated_by, updated_at)
            VALUES (?,?,?,?,?,1,?,?,?)
            """,
            (slug, kind, body.title.strip() or slug, tag, target_roles, body.content, ADMIN_NAME, now_local),
        )
        conn.execute(
            "INSERT INTO doc_revisions(doc_slug, version, updated_by, note, content, created_at) VALUES (?,1,?,?,?,?)",
            (slug, ADMIN_NAME, body.note.strip() or "创建初始版本", body.content, now_local),
        )
        created = dict(conn.execute("SELECT * FROM docs WHERE slug=?", (slug,)).fetchone())
    event_bus.publish("doc_updated", {"slug": slug, "action": "created", "version": 1})
    return {"ok": True, "doc": created}


class UpdateDocRequest(BaseModel):
    content: str
    note: str = ""
    title: str | None = None
    kind: str | None = None
    target_roles: str | None = None


@router.put("/api/docs/{slug}")
def update_doc(slug: str, body: UpdateDocRequest, _admin=Depends(require_admin)):
    now_local = local_now_str()
    with db_session(write=True) as conn:
        existing = conn.execute("SELECT * FROM docs WHERE slug=?", (slug,)).fetchone()
        if not existing:
            kind = body.kind or ("manual" if slug == "__master__" else "skill")
            title = body.title or ("集群手册正文" if slug == "__master__" else slug)
            tag = "主手册" if kind == "manual" else ("Skill 技能" if kind == "skill" else "成员规则")
            target_roles = body.target_roles or "all"
            next_ver = 1
            conn.execute(
                "INSERT INTO docs(slug, kind, title, tag, target_roles, version, content, updated_by, updated_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (slug, kind, title, tag, target_roles, next_ver, body.content, ADMIN_NAME, now_local),
            )
        else:
            next_ver = int(existing["version"]) + 1
            conn.execute(
                """
                UPDATE docs
                   SET content=?, version=?, title=COALESCE(?, title),
                       target_roles=COALESCE(?, target_roles), updated_by=?, updated_at=?
                 WHERE slug=?
                """,
                (body.content, next_ver, body.title, body.target_roles, ADMIN_NAME, now_local, slug),
            )
        conn.execute(
            "INSERT INTO doc_revisions(doc_slug, version, updated_by, note, content, created_at) VALUES (?,?,?,?,?,?)",
            (slug, next_ver, ADMIN_NAME, body.note.strip() or ("创建初始版本" if not existing else "在线编辑发布新版本"), body.content, now_local),
        )
        updated = dict(conn.execute("SELECT * FROM docs WHERE slug=?", (slug,)).fetchone())
    event_bus.publish("doc_updated", {"slug": slug, "version": next_ver})
    return {"ok": True, "doc": updated}


@router.delete("/api/docs/{slug}")
def delete_doc(slug: str, _admin=Depends(require_admin)):
    if slug == "__master__":
        raise HTTPException(status_code=400, detail="集群主手册不可删除")
    with db_session(write=True) as conn:
        row = conn.execute("SELECT 1 FROM docs WHERE slug=?", (slug,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="文档不存在")
        conn.execute("DELETE FROM docs WHERE slug=?", (slug,))
        conn.execute("DELETE FROM doc_revisions WHERE doc_slug=?", (slug,))
    event_bus.publish("doc_updated", {"slug": slug, "action": "deleted"})
    return {"ok": True, "slug": slug}


@router.get("/api/infra")
def get_infra(_admin=Depends(require_admin)):
    with db_session(write=False) as conn:
        metric = conn.execute("SELECT * FROM server_metrics ORDER BY id DESC LIMIT 1").fetchone()
        backups = [dict(r) for r in conn.execute("SELECT * FROM memory_backups ORDER BY id DESC LIMIT 30").fetchall()]
        issues = [dict(r) for r in conn.execute("SELECT * FROM issues ORDER BY id DESC LIMIT 50").fetchall()]
    return {
        "hetzner": dict(metric) if metric else None,
        "memory_backups": backups,
        "issues": issues,
    }


class InfraMetricRequest(BaseModel):
    host: str = "render-node"
    cpu_pct: float = 0.0
    ffmpeg_count: int = 0
    mem_used_gb: float = 0.0
    mem_total_gb: float = 64.0
    disk_used_gb: float = 0.0
    disk_total_gb: float = 468.0
    load1: float = 0.0


def _record_server_metric(
    host: str,
    cpu_pct: float,
    ffmpeg_count: int,
    mem_used_gb: float,
    mem_total_gb: float,
    disk_used_gb: float,
    disk_total_gb: float,
    load1: float,
) -> str:
    now_local = local_now_str()
    with db_session(write=True) as conn:
        conn.execute(
            """
            INSERT INTO server_metrics(host, cpu_pct, ffmpeg_count, mem_used_gb, mem_total_gb, disk_used_gb, disk_total_gb, load1, recorded_at)
            VALUES (?,?,?,?,?,?,?,?,?)
            """,
            (
                host,
                cpu_pct,
                ffmpeg_count,
                mem_used_gb,
                mem_total_gb,
                disk_used_gb,
                disk_total_gb,
                load1,
                now_local,
            ),
        )
        conn.execute(
            """
            DELETE FROM server_metrics
             WHERE id NOT IN (SELECT id FROM server_metrics ORDER BY id DESC LIMIT 500)
            """
        )
    event_bus.publish("state_changed", {"reason": "infra_metrics"})
    return now_local


@router.post("/api/infra/metrics")
def report_infra_metrics(body: InfraMetricRequest, _reporter=Depends(require_infra_reporter)):
    now_local = _record_server_metric(
        host=body.host,
        cpu_pct=body.cpu_pct,
        ffmpeg_count=body.ffmpeg_count,
        mem_used_gb=body.mem_used_gb,
        mem_total_gb=body.mem_total_gb,
        disk_used_gb=body.disk_used_gb,
        disk_total_gb=body.disk_total_gb,
        load1=body.load1,
    )
    return {"ok": True, "recorded_at": now_local}


class LegacyServerStatsRequest(BaseModel):
    node: str = "hetzner"
    stats: dict[str, Any]


@router.post("/api/agent/server-stats")
def report_legacy_server_stats(body: LegacyServerStatsRequest, _reporter=Depends(require_infra_reporter)):
    """Drop-in compatibility endpoint for legacy Hetzner reporter payloads (mem_used_mb/mem_total_mb -> GB)."""
    st = body.stats or {}
    host = str(body.node or st.get("hostname") or "hetzner").strip() or "hetzner"
    mem_used_gb = round(float(st.get("mem_used_gb") if st.get("mem_used_gb") is not None else float(st.get("mem_used_mb") or 0.0) / 1024.0), 2)
    mem_total_gb = round(float(st.get("mem_total_gb") if st.get("mem_total_gb") is not None else float(st.get("mem_total_mb") or 65536.0) / 1024.0), 2)
    now_local = _record_server_metric(
        host=host,
        cpu_pct=float(st.get("cpu_pct") or 0.0),
        ffmpeg_count=int(st.get("ffmpeg_count") or 0),
        mem_used_gb=mem_used_gb,
        mem_total_gb=mem_total_gb,
        disk_used_gb=float(st.get("disk_used_gb") or 0.0),
        disk_total_gb=float(st.get("disk_total_gb") or 468.0),
        load1=float(st.get("load1") or 0.0),
    )
    return {"ok": True, "recorded_at": now_local}


@router.get("/api/agent/server-stats")
def get_legacy_server_stats(_reporter=Depends(require_infra_reporter)):
    with db_session(write=False) as conn:
        row = conn.execute("SELECT * FROM server_metrics ORDER BY id DESC LIMIT 1").fetchone()
    if not row:
        return {"latest": None}
    d = dict(row)
    return {
        "latest": {
            "ts": d["recorded_at"],
            "node": d["host"],
            "stats": {
                "cpu_pct": d["cpu_pct"],
                "ffmpeg_count": d["ffmpeg_count"],
                "mem_used_gb": d["mem_used_gb"],
                "mem_total_gb": d["mem_total_gb"],
                "disk_used_gb": d["disk_used_gb"],
                "disk_total_gb": d["disk_total_gb"],
                "load1": d["load1"],
            },
        }
    }
