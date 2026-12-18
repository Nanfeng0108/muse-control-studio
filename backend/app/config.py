from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = Path(os.environ.get("MUSE_DATA_DIR", str(BASE_DIR / "data")))
DB_PATH = Path(os.environ.get("MUSE_DB_PATH", str(DATA_DIR / "muse_cp.db")))
UPLOADS_DIR = Path(os.environ.get("MUSE_UPLOADS_DIR", str(DATA_DIR / "uploads")))
EDGE_RUNNER_PATH = BASE_DIR / "edge" / "cp_runner.py"
FRONTEND_DIST_DIR = BASE_DIR.parent / "frontend" / "dist"

ADMIN_NAME = os.environ.get("MUSE_ADMIN_NAME", "Admin").strip() or "Admin"
ADMIN_PASSWORD = os.environ.get("MUSE_ADMIN_PASSWORD", "").strip()
SESSION_TTL_DAYS = int(os.environ.get("MUSE_SESSION_TTL_DAYS", "7"))


def get_env_admin_password() -> str:
    return os.environ.get("MUSE_ADMIN_PASSWORD", "").strip()
UPLOAD_CHUNK_BYTES = 20 * 1024 * 1024  # 20 MB
CONTROL_PLANE_URL = os.environ.get("MUSE_PUBLIC_URL", "http://localhost:18300").rstrip("/")


def get_cors_origins() -> list[str]:
    origins = [
        CONTROL_PLANE_URL,
        "http://127.0.0.1:5175",
        "http://localhost:5175",
        "http://127.0.0.1:18300",
        "http://localhost:18300",
    ]
    extra = os.environ.get("MUSE_CORS_ORIGINS", "")
    for item in extra.split(","):
        cleaned = item.strip().rstrip("/")
        if cleaned:
            origins.append(cleaned)
    return list(dict.fromkeys(origins))
