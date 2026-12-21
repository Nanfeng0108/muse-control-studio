from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator

from .config import DATA_DIR, DB_PATH, UPLOADS_DIR

SCHEMA_PATH = Path(__file__).resolve().parent / "schema.sql"


def _display_tz():
    tz_name = (os.environ.get("MUSE_TZ") or os.environ.get("TZ") or "Asia/Shanghai").strip()
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(tz_name)
    except Exception:
        return timezone(timedelta(hours=8))


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def local_now_str() -> str:
    return datetime.now(_display_tz()).strftime("%Y-%m-%d %H:%M:%S")


def get_connection(db_path: Path | None = None) -> sqlite3.Connection:
    target = db_path or DB_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), timeout=30.0, check_same_thread=False, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA busy_timeout = 30000;")
    return conn


def init_db(db_path: Path | None = None) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
    conn = get_connection(db_path)
    try:
        conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
        # Safe additive migrations for existing DBs
        node_cols = {r["name"] for r in conn.execute("PRAGMA table_info(nodes)").fetchall()}
        if "installed_skills_json" not in node_cols:
            conn.execute("ALTER TABLE nodes ADD COLUMN installed_skills_json TEXT NOT NULL DEFAULT '[]'")
        if "role_version" not in node_cols:
            conn.execute("ALTER TABLE nodes ADD COLUMN role_version INTEGER NOT NULL DEFAULT 1")
        if "synced_role_version" not in node_cols:
            conn.execute("ALTER TABLE nodes ADD COLUMN synced_role_version INTEGER NOT NULL DEFAULT 0")
        if "handover_synced_version" not in node_cols:
            conn.execute("ALTER TABLE nodes ADD COLUMN handover_synced_version INTEGER NOT NULL DEFAULT 0")
        if "acked_role_version" not in node_cols:
            conn.execute("ALTER TABLE nodes ADD COLUMN acked_role_version INTEGER NOT NULL DEFAULT 0")
        if "identity_acked_at" not in node_cols:
            conn.execute("ALTER TABLE nodes ADD COLUMN identity_acked_at TEXT")
        if "runner_version" not in node_cols:
            conn.execute("ALTER TABLE nodes ADD COLUMN runner_version TEXT NOT NULL DEFAULT ''")
        if "ack_message_id" not in node_cols:
            conn.execute("ALTER TABLE nodes ADD COLUMN ack_message_id INTEGER NOT NULL DEFAULT 0")
        if "last_poll_since_id" not in node_cols:
            conn.execute("ALTER TABLE nodes ADD COLUMN last_poll_since_id INTEGER NOT NULL DEFAULT 0")
        if "last_ack_at" not in node_cols:
            conn.execute("ALTER TABLE nodes ADD COLUMN last_ack_at TEXT")
        if "inbox_verified_at" not in node_cols:
            conn.execute("ALTER TABLE nodes ADD COLUMN inbox_verified_at TEXT")
        if "pending_test_msg_id" not in node_cols:
            conn.execute("ALTER TABLE nodes ADD COLUMN pending_test_msg_id INTEGER")
        if "pending_test_code" not in node_cols:
            conn.execute("ALTER TABLE nodes ADD COLUMN pending_test_code TEXT")
        if "last_poll_at" not in node_cols:
            conn.execute("ALTER TABLE nodes ADD COLUMN last_poll_at TEXT")
        task_cols = {r["name"] for r in conn.execute("PRAGMA table_info(tasks)").fetchall()}
        if "cover_url" not in task_cols:
            conn.execute("ALTER TABLE tasks ADD COLUMN cover_url TEXT NOT NULL DEFAULT ''")
        if "caption_text" not in task_cols:
            conn.execute("ALTER TABLE tasks ADD COLUMN caption_text TEXT NOT NULL DEFAULT ''")
        msg_cols = {r["name"] for r in conn.execute("PRAGMA table_info(messages)").fetchall()}
        if "reply_to_id" not in msg_cols:
            conn.execute("ALTER TABLE messages ADD COLUMN reply_to_id INTEGER")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_messages_reply_to ON messages(reply_to_id)")
        tile_cols = {r["name"] for r in conn.execute("PRAGMA table_info(review_tiles)").fetchall()}
        if "review_stage" not in tile_cols:
            conn.execute("ALTER TABLE review_tiles ADD COLUMN review_stage TEXT NOT NULL DEFAULT 'final'")
        if "cover_url" not in tile_cols:
            conn.execute("ALTER TABLE review_tiles ADD COLUMN cover_url TEXT NOT NULL DEFAULT ''")
        if "caption_text" not in tile_cols:
            conn.execute("ALTER TABLE review_tiles ADD COLUMN caption_text TEXT NOT NULL DEFAULT ''")
        # Ensure single-master partial unique index exists cleanly AFTER deduplicating any legacy duplicates
        masters = conn.execute(
            "SELECT id FROM nodes WHERE column_name='master' ORDER BY CAST(id AS INTEGER), id"
        ).fetchall()
        if len(masters) > 1:
            for extra in masters[1:]:
                eid = extra["id"]
                col = "exec_left" if (int(eid) % 2 == 0 if eid.isdigit() else True) else "exec_right"
                conn.execute(
                    "UPDATE nodes SET role='edit', role_label='剪辑', column_name=?, accent_color='#3B82F6', name=? WHERE id=?",
                    (col, f"{eid} · 剪辑", eid),
                )
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_nodes_single_master ON nodes(column_name) WHERE column_name = 'master'"
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS cluster_meta (
                key        TEXT PRIMARY KEY,
                value      TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "INSERT OR IGNORE INTO cluster_meta(key, value, updated_at) VALUES ('org_version', '1', ?)",
            (utc_now_iso(),),
        )
        doc_cols = {r["name"] for r in conn.execute("PRAGMA table_info(docs)").fetchall()}
        if "target_roles" not in doc_cols:
            conn.execute("ALTER TABLE docs ADD COLUMN target_roles TEXT NOT NULL DEFAULT 'all'")
        inv_cols = {r["name"] for r in conn.execute("PRAGMA table_info(inventory)").fetchall()}
        for col_name in ("type", "duration", "status", "caption", "caption_text", "review_note"):
            if col_name not in inv_cols:
                conn.execute(f"ALTER TABLE inventory ADD COLUMN {col_name} TEXT NOT NULL DEFAULT ''")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS review_tile_audit_logs (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                tile_id       TEXT NOT NULL,
                task_id       TEXT,
                drama         TEXT NOT NULL DEFAULT '',
                ep            TEXT NOT NULL DEFAULT '',
                review_stage  TEXT NOT NULL DEFAULT '',
                action        TEXT NOT NULL,
                actor_id      TEXT NOT NULL DEFAULT '',
                actor_label   TEXT NOT NULL DEFAULT '',
                from_status   TEXT NOT NULL DEFAULT '',
                to_status     TEXT NOT NULL DEFAULT '',
                from_reviewer TEXT NOT NULL DEFAULT '',
                to_reviewer   TEXT NOT NULL DEFAULT '',
                reason        TEXT NOT NULL DEFAULT '',
                source        TEXT NOT NULL DEFAULT '',
                created_at    TEXT NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tile_audit_tile_id ON review_tile_audit_logs(tile_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_tile_audit_task_id ON review_tile_audit_logs(task_id)")
    finally:
        conn.close()


@contextmanager
def db_session(write: bool = False, db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    conn = get_connection(db_path)
    try:
        if write:
            conn.execute("BEGIN IMMEDIATE;")
        yield conn
        if write:
            conn.execute("COMMIT;")
    except Exception:
        if write:
            try:
                conn.execute("ROLLBACK;")
            except Exception:
                pass
        raise
    finally:
        conn.close()
