from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .auth import require_admin
from .config import ADMIN_NAME, CONTROL_PLANE_URL, FRONTEND_DIST_DIR, get_cors_origins
from .db import db_session, init_db
from .events import event_bus
from .identity import (
    CURRENT_RUNNER_VERSION,
    compute_inbox_sync_map,
    get_current_master,
    get_org_version,
)
from .routers import assets, auth, comms, docs, edge, nodes, publish, storage, tasks


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    yield


app = FastAPI(
    title="Muse Control Studio — Pure Pull V1.2",
    version="1.2.3",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=get_cors_origins(),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def plugin_state_cors_middleware(request: Request, call_next):
    """Allow installed TikTok upload browser extensions (even legacy host_permissions) to call
    Bearer-only /api/plugin/state with credentials: 'omit' without weakening admin cookie CORS.
    """
    if request.url.path == "/api/plugin/state":
        cors_headers = {
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Methods": "GET, OPTIONS",
            "Access-Control-Allow-Headers": "Authorization, Content-Type",
            "Access-Control-Max-Age": "86400",
        }
        if request.method == "OPTIONS":
            return Response(status_code=204, headers=cors_headers)
        resp = await call_next(request)
        for k, v in cors_headers.items():
            resp.headers[k] = v
        return resp
    return await call_next(request)

app.include_router(auth.router)
app.include_router(nodes.router)
app.include_router(edge.router)
app.include_router(tasks.router)
app.include_router(comms.router)
app.include_router(assets.router)
app.include_router(publish.router)
app.include_router(publish.plugin_compat_router)
app.include_router(docs.router)
app.include_router(storage.router)


@app.get("/healthz")
def healthz():
    return {"ok": True, "service": "muse-control-studio", "version": "1.2.3"}


@app.get("/api/events")
async def sse_events(_admin=Depends(require_admin)):
    return StreamingResponse(
        event_bus.subscribe(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@app.get("/api/bootstrap")
def bootstrap(lite: bool = Query(default=False), _admin=Depends(require_admin)):
    """One-shot hydration payload for the frontend on initial load or lightweight SSE resync.
    When lite=true, skips heavy/slow-changing tables (manualTasks/backfills/catalog/inventory/docs/accounts/dramas)
    so heartbeat & message SSE refreshes stay under ~20KB and zero-lag.
    Heavy tables are fetched on demand with server-side pagination via /api/publish/* and /api/assets/*.
    """
    with db_session(write=False) as conn:
        node_rows = conn.execute("SELECT * FROM nodes ORDER BY CAST(id AS INTEGER), id").fetchall()
        task_rows = conn.execute("SELECT * FROM tasks ORDER BY updated_at DESC LIMIT 200").fetchall()
        tile_rows = conn.execute("SELECT * FROM review_tiles WHERE status != 'passed' ORDER BY slot_index").fetchall()
        feed_rows = conn.execute("SELECT * FROM delivery_feed ORDER BY id DESC LIMIT 40").fetchall()
        msg_rows = conn.execute("SELECT * FROM messages ORDER BY id DESC LIMIT 150").fetchall()
        doc_rows_for_skills = conn.execute("SELECT slug, title, target_roles, version, content FROM docs WHERE kind='skill' ORDER BY slug").fetchall()
        issue_rows = conn.execute("SELECT * FROM issues ORDER BY id DESC LIMIT 50").fetchall()
        metric_row = conn.execute("SELECT * FROM server_metrics ORDER BY id DESC LIMIT 1").fetchone()

        counts = {
            "catalog": conn.execute("SELECT COUNT(*) AS c FROM catalog").fetchone()["c"],
            "catalog_us": conn.execute(
                "SELECT COUNT(*) AS c FROM catalog WHERE lower(region) LIKE '%us%' OR region LIKE '%美%'"
            ).fetchone()["c"],
            "inventory": conn.execute("SELECT COUNT(*) AS c FROM inventory").fetchone()["c"],
            "dramas": conn.execute("SELECT COUNT(*) AS c FROM dramas").fetchone()["c"],
            "accounts": conn.execute("SELECT COUNT(*) AS c FROM tiktok_accounts").fetchone()["c"],
            "tasks": conn.execute("SELECT COUNT(*) AS c FROM manual_tasks").fetchone()["c"],
            "manual_pending": conn.execute("SELECT COUNT(*) AS c FROM manual_tasks WHERE publish_status='未提交'").fetchone()["c"],
            "today_manual_tasks": conn.execute(
                "SELECT COUNT(*) AS c FROM manual_tasks WHERE trim(date) = date('now', '+8 hours')"
            ).fetchone()["c"],
            "today_published_links": conn.execute(
                "SELECT COUNT(*) AS c FROM manual_tasks WHERE trim(date) = date('now', '+8 hours') AND trim(COALESCE(tiktok_url, '')) != ''"
            ).fetchone()["c"],
            "performance": conn.execute("SELECT COUNT(*) AS c FROM performance").fetchone()["c"],
            "today_performance": conn.execute(
                "SELECT COUNT(*) AS c FROM performance WHERE publish_date = date('now', '+8 hours')"
            ).fetchone()["c"],
            "ctrl_task": conn.execute("SELECT COUNT(*) AS c FROM tasks").fetchone()["c"],
            "agent_messages": conn.execute("SELECT COUNT(*) AS c FROM messages").fetchone()["c"],
            "issues": conn.execute("SELECT COUNT(*) AS c FROM issues").fetchone()["c"],
        }

        org_ver = get_org_version(conn)
        current_master = get_current_master(conn)
        inbox_map = compute_inbox_sync_map(conn, node_rows)
        serialized_messages = [comms.serialize_message(r) for r in msg_rows]
        comms.attach_broadcast_trackers(conn, serialized_messages)

        if not lite:
            manual_rows = conn.execute("SELECT * FROM manual_tasks ORDER BY date DESC, id DESC LIMIT 60").fetchall()
            perf_rows = conn.execute("SELECT * FROM performance ORDER BY publish_date DESC, id DESC LIMIT 60").fetchall()
            acc_rows = conn.execute("SELECT * FROM tiktok_accounts ORDER BY today_count DESC, handle ASC").fetchall()
            drama_rows = conn.execute("SELECT * FROM dramas ORDER BY quota_done DESC, drama ASC").fetchall()
            catalog_rows = conn.execute(
                """
                SELECT * FROM catalog
                 ORDER BY CASE WHEN lower(region) LIKE '%us%' OR region LIKE '%美%' THEN 0 ELSE 1 END,
                          grade ASC,
                          updated_at DESC
                 LIMIT 60
                """
            ).fetchall()
            inv_rows = conn.execute("SELECT * FROM inventory ORDER BY id DESC LIMIT 60").fetchall()
            doc_rows = conn.execute("SELECT * FROM docs ORDER BY kind, slug").fetchall()
            rev_rows = conn.execute(
                "SELECT version, updated_by, note, created_at FROM doc_revisions WHERE doc_slug='__master__' ORDER BY version DESC LIMIT 80"
            ).fetchall()
            backup_rows = conn.execute("SELECT * FROM memory_backups ORDER BY id DESC LIMIT 30").fetchall()

    skill_docs = [dict(r) for r in doc_rows_for_skills]
    payload: dict = {
        "lite": lite,
        "adminName": ADMIN_NAME,
        "publicUrl": CONTROL_PLANE_URL,
        "orgVersion": org_ver,
        "currentMasterId": current_master["id"] if current_master else None,
        "latestRunnerVersion": CURRENT_RUNNER_VERSION,
        "counts": counts,
        "agents": [nodes.serialize_node(r, skill_docs, org_ver, inbox_sync=inbox_map.get(r["id"])) for r in node_rows],
        "tasks": [tasks.serialize_task(r) for r in task_rows],
        "reviewTiles": [tasks.serialize_tile(r) for r in tile_rows],
        "feed": [tasks.serialize_feed(r) for r in feed_rows],
        "messages": serialized_messages,
        "issues": [dict(r) for r in issue_rows],
        "hetzner": dict(metric_row) if metric_row else None,
    }
    if not lite:
        payload.update(
            {
                "manualTasks": [publish.serialize_manual_task(r) for r in manual_rows],
                "backfills": [publish.serialize_performance(r) for r in perf_rows],
                "accounts": [publish.serialize_account(r) for r in acc_rows],
                "dramas": [dict(r) for r in drama_rows],
                "catalog": [assets.serialize_catalog(r) for r in catalog_rows],
                "inventory": [assets.serialize_inventory(r) for r in inv_rows],
                "docs": [dict(r) for r in doc_rows],
                "manualRevisions": [dict(r) for r in rev_rows],
                "memoryBackups": [dict(r) for r in backup_rows],
            }
        )
    return payload


if FRONTEND_DIST_DIR.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIST_DIR), html=True), name="frontend")
