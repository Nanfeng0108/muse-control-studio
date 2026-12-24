PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;
PRAGMA busy_timeout = 5000;

CREATE TABLE IF NOT EXISTS admin_sessions (
    token_hash TEXT PRIMARY KEY,
    username   TEXT NOT NULL DEFAULT 'Admin',
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS app_settings (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS deleted_node_tokens (
    token_hash TEXT PRIMARY KEY,
    node_id    TEXT NOT NULL,
    deleted_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS nodes (
    id                 TEXT PRIMARY KEY,
    name               TEXT NOT NULL,
    role               TEXT NOT NULL CHECK (role IN ('master','edit','cover','render','upload','review')),
    role_label         TEXT NOT NULL,
    column_name        TEXT NOT NULL CHECK (column_name IN ('master','exec_left','exec_right','review')),
    accent_color       TEXT NOT NULL,
    token_hash         TEXT UNIQUE,
    token_preview      TEXT,
    state              TEXT NOT NULL DEFAULT 'idle' CHECK (state IN ('working','idle','auth_blocked','rebooting')),
    progress           INTEGER NOT NULL DEFAULT 0,
    current_task_id    TEXT,
    current_task_title TEXT,
    attempt_id         TEXT,
    elapsed_min        INTEGER NOT NULL DEFAULT 0,
    blocker_note       TEXT,
    disabled           INTEGER NOT NULL DEFAULT 0,
    poll_ok            INTEGER NOT NULL DEFAULT 0,
    poll_age_sec       INTEGER NOT NULL DEFAULT 999,
    work_ok            INTEGER NOT NULL DEFAULT 0,
    pid                INTEGER,
    fresh_ok           INTEGER NOT NULL DEFAULT 1,
    disk_free_gb          REAL NOT NULL DEFAULT 42.0,
    vm_uptime_min         INTEGER NOT NULL DEFAULT 0,
    installed_skills_json TEXT NOT NULL DEFAULT '[]',
    role_version          INTEGER NOT NULL DEFAULT 1,
    synced_role_version   INTEGER NOT NULL DEFAULT 0,
    handover_synced_version INTEGER NOT NULL DEFAULT 0,
    acked_role_version    INTEGER NOT NULL DEFAULT 0,
    identity_acked_at     TEXT,
    runner_version        TEXT NOT NULL DEFAULT '',
    ack_message_id        INTEGER NOT NULL DEFAULT 0,
    last_poll_since_id    INTEGER NOT NULL DEFAULT 0,
    last_ack_at           TEXT,
    inbox_verified_at     TEXT,
    pending_test_msg_id   INTEGER,
    pending_test_code     TEXT,
    last_heartbeat_at     TEXT,
    last_message_at    TEXT,
    created_at         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cluster_meta (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
    id               TEXT PRIMARY KEY,
    slug             TEXT NOT NULL,
    drama            TEXT NOT NULL,
    cid              TEXT NOT NULL DEFAULT '',
    region           TEXT NOT NULL DEFAULT '美区',
    stage            TEXT NOT NULL CHECK (stage IN ('edit','render','review','deliver','gate')),
    stage_label      TEXT NOT NULL,
    assigned_node_id TEXT NOT NULL,
    status           TEXT NOT NULL CHECK (status IN (
        'queued','running','uploading','pending_review','done','voided',
        'blocked_exclusive','auth_blocked','reboot_recover'
    )),
    status_label     TEXT NOT NULL,
    progress         INTEGER NOT NULL DEFAULT 0,
    attempt_id       TEXT,
    sha256_verified  INTEGER NOT NULL DEFAULT 0,
    drive_url        TEXT,
    remark           TEXT NOT NULL DEFAULT '',
    voided_at        TEXT,
    created_at       TEXT NOT NULL,
    updated_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_tasks_status_node ON tasks(status, assigned_node_id);

CREATE TABLE IF NOT EXISTS review_tiles (
    id          TEXT PRIMARY KEY,
    slot_index  INTEGER NOT NULL UNIQUE,
    task_id     TEXT,
    producer_id TEXT NOT NULL,
    reviewer_id TEXT,
    color       TEXT NOT NULL,
    drama       TEXT NOT NULL,
    ep          TEXT NOT NULL,
    status      TEXT NOT NULL CHECK (status IN ('waiting','reviewing','rework','passed')),
    review_stage TEXT NOT NULL DEFAULT 'final' CHECK (review_stage IN ('draft','final')),
    drive_url   TEXT,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS uploads (
    upload_id       TEXT PRIMARY KEY,
    node_id         TEXT NOT NULL,
    task_id         TEXT NOT NULL,
    attempt_id      TEXT NOT NULL,
    filename        TEXT NOT NULL,
    total_size      INTEGER NOT NULL,
    chunk_size      INTEGER NOT NULL,
    received_bytes  INTEGER NOT NULL DEFAULT 0,
    expected_sha256 TEXT,
    actual_sha256   TEXT,
    status          TEXT NOT NULL CHECK (status IN ('uploading','verifying','completed','aborted')),
    storage_path    TEXT NOT NULL,
    drive_url       TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    from_id    TEXT NOT NULL,
    from_label TEXT NOT NULL,
    to_id      TEXT NOT NULL,
    to_label   TEXT NOT NULL,
    kind       TEXT NOT NULL CHECK (kind IN ('dispatch','deliver','review_pass','review_fail','alert','broadcast')),
    kind_label TEXT NOT NULL,
    drama      TEXT,
    task_id    TEXT,
    content    TEXT NOT NULL,
    attachment TEXT,
    reply_to_id INTEGER,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_pair ON messages(from_id, to_id, id DESC);

CREATE TABLE IF NOT EXISTS delivery_feed (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    dot_color    TEXT NOT NULL,
    title        TEXT NOT NULL,
    subtitle     TEXT NOT NULL,
    tag          TEXT NOT NULL,
    tag_color    TEXT NOT NULL,
    tag_bg       TEXT NOT NULL,
    category     TEXT NOT NULL CHECK (category IN ('done','review','upload','blocked')),
    from_muse_id TEXT,
    task_id      TEXT,
    created_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS catalog (
    cid        TEXT PRIMARY KEY,
    title      TEXT NOT NULL,
    region     TEXT NOT NULL DEFAULT 'US',
    grade      TEXT NOT NULL DEFAULT 'B',
    episodes   INTEGER NOT NULL DEFAULT 0,
    status     TEXT NOT NULL DEFAULT '待剪',
    tags       TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_catalog_region_grade ON catalog(region, grade);

CREATE TABLE IF NOT EXISTS inventory (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    cid           TEXT NOT NULL DEFAULT '',
    drama         TEXT NOT NULL,
    title         TEXT NOT NULL,
    type          TEXT NOT NULL DEFAULT '',
    episode_range TEXT NOT NULL DEFAULT '',
    duration      TEXT NOT NULL DEFAULT '',
    status        TEXT NOT NULL DEFAULT '',
    drive_file_id TEXT NOT NULL DEFAULT '',
    drive_url     TEXT NOT NULL DEFAULT '',
    cover_url     TEXT NOT NULL DEFAULT '',
    caption       TEXT NOT NULL DEFAULT '',
    caption_text  TEXT NOT NULL DEFAULT '',
    producer_id   TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS dramas (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    drama        TEXT NOT NULL UNIQUE,
    cid          TEXT NOT NULL DEFAULT '',
    region       TEXT NOT NULL DEFAULT '美区',
    quota_target INTEGER NOT NULL DEFAULT 10,
    quota_done   INTEGER NOT NULL DEFAULT 0,
    status       TEXT NOT NULL DEFAULT '推进中',
    updated_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS manual_tasks (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    date           TEXT NOT NULL,
    account        TEXT NOT NULL,
    region         TEXT NOT NULL DEFAULT '美国',
    drama_title    TEXT NOT NULL,
    has_cover      INTEGER NOT NULL DEFAULT 1,
    has_copy       INTEGER NOT NULL DEFAULT 1,
    drive_file_id  TEXT NOT NULL DEFAULT '',
    drive_link     TEXT NOT NULL DEFAULT '',
    cover_link     TEXT NOT NULL DEFAULT '',
    plugin_status  TEXT NOT NULL DEFAULT 'waiting_plugin' CHECK (plugin_status IN ('waiting_plugin','draft_uploaded','published')),
    publish_status TEXT NOT NULL DEFAULT '未提交' CHECK (publish_status IN ('未提交','已提交')),
    video_status   TEXT NOT NULL DEFAULT '待检' CHECK (video_status IN ('正常','待检','异常')),
    tiktok_url     TEXT NOT NULL DEFAULT '',
    note           TEXT NOT NULL DEFAULT '',
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_manual_tasks_filter ON manual_tasks(date, account, publish_status, video_status);

CREATE TABLE IF NOT EXISTS performance (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    drama        TEXT NOT NULL,
    account      TEXT NOT NULL,
    publish_date TEXT NOT NULL,
    clean_url    TEXT NOT NULL UNIQUE,
    has_order    INTEGER NOT NULL DEFAULT 0,
    views        INTEGER NOT NULL DEFAULT 0,
    downloads    INTEGER NOT NULL DEFAULT 0,
    retention    REAL NOT NULL DEFAULT 0,
    revenue      REAL NOT NULL DEFAULT 0,
    backfilled   TEXT NOT NULL DEFAULT '是',
    updated_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tiktok_accounts (
    handle                TEXT PRIMARY KEY,
    region                TEXT NOT NULL DEFAULT '美国',
    nickname              TEXT NOT NULL DEFAULT '',
    whitelisted           INTEGER NOT NULL DEFAULT 1,
    today_count           INTEGER NOT NULL DEFAULT 0,
    daily_limit           INTEGER NOT NULL DEFAULT 2,
    published_dramas_json TEXT NOT NULL DEFAULT '[]',
    updated_at            TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS docs (
    slug         TEXT PRIMARY KEY,
    kind         TEXT NOT NULL CHECK (kind IN ('manual','skill','rule')),
    title        TEXT NOT NULL,
    tag          TEXT NOT NULL DEFAULT '',
    target_roles TEXT NOT NULL DEFAULT 'all',
    version      INTEGER NOT NULL DEFAULT 1,
    content      TEXT NOT NULL DEFAULT '',
    updated_by   TEXT NOT NULL DEFAULT 'Admin',
    updated_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS doc_revisions (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_slug   TEXT NOT NULL,
    version    INTEGER NOT NULL,
    updated_by TEXT NOT NULL DEFAULT 'Admin',
    note       TEXT NOT NULL DEFAULT '',
    content    TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_doc_revisions_slug ON doc_revisions(doc_slug, version DESC);

CREATE TABLE IF NOT EXISTS issues (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    title      TEXT NOT NULL,
    severity   TEXT NOT NULL DEFAULT 'medium',
    status     TEXT NOT NULL DEFAULT 'open',
    node_id    TEXT NOT NULL DEFAULT '',
    detail     TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS server_metrics (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    host          TEXT NOT NULL DEFAULT 'hetzner',
    cpu_pct       REAL NOT NULL DEFAULT 0,
    ffmpeg_count  INTEGER NOT NULL DEFAULT 0,
    mem_used_gb   REAL NOT NULL DEFAULT 0,
    mem_total_gb  REAL NOT NULL DEFAULT 64,
    disk_used_gb  REAL NOT NULL DEFAULT 0,
    disk_total_gb REAL NOT NULL DEFAULT 468,
    load1         REAL NOT NULL DEFAULT 0,
    recorded_at   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS memory_backups (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    filename   TEXT NOT NULL,
    file_count INTEGER NOT NULL DEFAULT 0,
    size       INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
