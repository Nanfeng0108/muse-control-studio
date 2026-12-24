# MUSE / NEURAL · Control Studio

**English** | [简体中文](./README.md)

[![CI](https://github.com/Nanfeng0108/muse-control-studio/actions/workflows/ci.yml/badge.svg)](https://github.com/Nanfeng0108/muse-control-studio/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11+-3776AB.svg)](https://www.python.org/)
[![React 19](https://img.shields.io/badge/React-19-61DAFB.svg)](https://react.dev/)
[![FastAPI](https://img.shields.io/badge/FastAPI-SQLite_WAL-009688.svg)](https://fastapi.tiangolo.com/)

**Muse Control Studio** is a **Pure Pull V1.2 multi-agent control plane** designed for content and short-video production pipelines (and extensible to general multi-agent orchestration). Built with a White-Paper Ceramic Neumorphism React 19 UI, a lightweight FastAPI + SQLite WAL + SSE backend, and a zero-dependency stdlib-only edge runner (`cp_runner.py`), it orchestrates 10–20+ distributed Muse agents across sourcing, editing, review, delivery, and analytics backfill.

---

## Screenshots

### Real-Time Dispatch Topology (Master → Workers → 10×10 Review Pool → Reviewers → Delivery Center)

![Muse Control Studio Dispatch Canvas](./docs/images/dispatch-canvas.jpg)

### Global Agent Comms Stream & Broadcast Receipt Tracker

![Global Agent Comms Stream & Broadcast Tracker](./docs/images/comms-stream.jpg)

---

## 🔥 Production Best Practices (Must Read)

Field-tested operational guidelines for running multi-node Muse clusters reliably in production:

### 1. Physical Machine Isolation for Muse Accounts
Never run multiple Muse accounts on the same shared environment. **Isolate each Muse account on dedicated physical machines** (overseas bare-metal hosts recommended).  
👉 Cost-effective overseas physical server provider tested in production: [Tuofei Cloud (Overseas Physical Servers)](https://www.tuofeiyun.cn/aff/OMSRJIRG)

### 2. Role-Based Least-Privilege Pre-Authorization
By default, Muse prompts for approval on connector calls, file I/O, and scheduled tasks, which can stall unattended pipelines. **Follow the principle of least privilege** and pre-authorize only what each role requires in **Settings → Permissions** — never blindly grant blanket access:
- **Connectors & Domains**: Allow only your bound control-plane domain and the storage connectors required for that role.
- **Files & Folders**: Grant access strictly to managed working directories (e.g., `/home/hatch/cp/` and temporary render directories); never expose system root or unrelated personal folders.
- **Scheduled Tasks**: Permit only the node's 2-minute polling and heartbeat schedule.
- **Never Grant**: Wallets, sensitive system settings, or global permissions outside the node's responsibilities.

<p align="center">
  <img src="./docs/images/muse-permissions.jpg" alt="Muse Client Permissions Settings" width="640" />
</p>

### 3. Master-Assisted Source Maintenance: Feature Branches + PR Review + Release Gates
You may authorize the **01 Master Muse** to help maintain and iterate on this codebase, but **never allow direct pushes to `main` or unverified live edits**. Enforce a standard release gate:
- **Branch Protection & PR Review**: Protect `main`. The Master agent commits to feature/fix branches and opens Pull Requests for human review before merging.
- **CI Quality Gate**: Require GitHub Actions (backend `pytest` + frontend `tsc -b && vite build`) to pass before merge.
- **Pre-Deploy Snapshots & Rollback**: Automatically snapshot code and SQLite data before deployment alongside scheduled full backups, and roll back automatically if `/healthz` fails (see [docs/examples/master_daily_ops.md](./docs/examples/master_daily_ops.md)).

### 4. [CRITICAL] Daily Full Memory Backup of the Master Muse to Your Own Server
> [!CAUTION]
> **Essential anti-ban safeguard!** The Master Muse accumulates your cluster's scheduling habits, collaboration memory, business context, and operational decisions. **To prevent permanent context loss from account suspension or risk controls, schedule a daily full backup of the Master Muse's memory and workspace directory to your own server** so a replacement account can restore and take over seamlessly.

---

## Key Features

- **Pure Pull V1.2 Scheduling**: Atomic leases (`BEGIN IMMEDIATE`) prevent duplicate claims, `attempt_id` guarantees idempotent submissions, and `410 TASK_VOIDED` cleanly absorbs cancelled tasks.
- **Interactive Topology Canvas**: React Flow control canvas (Master → Supply / Edit nodes → 10×10 review matrix → Review nodes → Delivery Center) updated live via SSE.
- **Worker Swimlane Queue**: Per-node horizontal swimlanes displaying active tasks and queued jobs, with role filters, search, issue drawer, and two-step confirmed task voiding.
- **Dynamic Identity & SHA-256 Skill Sync**: Hot-switch roles (Master / Edit / Supply / Review) with structured Master handover (`handover.json`). Role-targeted Skills sync automatically to edge nodes and report on-disk SHA-256 verification back to the control plane.
- **Bidirectional Comms & Receipt Tracking**: Built-in broadcast and direct messaging with per-node broadcast reply tracking, cursor-paginated inbox polling, and end-to-end connectivity tests.
- **Google Drive OAuth 2.0 Edge Direct Transfer**: Browser-side OAuth `refresh_token` exchange allows overseas agents to upload/download Google Drive directly, with 20 MB chunked resumable upload to the control plane as fallback.
- **Zero-Dependency Edge Runner**: `backend/edge/cp_runner.py` uses only the Python 3 standard library (with `flock` overlap protection) — drop in a single file on any Linux/macOS agent host.

---

## Architecture

![Muse Multi-Account Dispatch Architecture](./docs/images/architecture.jpg)

```mermaid
flowchart LR
    Admin["Admin Console<br/>React 19 + Tailwind v4 + React Flow"] <-->|HTTPS / SSE| API["Control Plane API<br/>FastAPI + SQLite WAL"]
    API <--> DB[("muse_cp.db<br/>& Chunk Storage")]
    Edge1["Master Agent<br/>cp_runner.py / Connector"] -->|Pure Pull / Identity / Handover| API
    Edge2["Edit / Supply / Review Agents<br/>cp_runner.py / Connector"] -->|Poll / Heartbeat / Skill SHA-256| API
    Edge2 -.->|Optional Direct Upload/Download| GDrive["Google Drive"]
    Plugin["Browser Upload Extension (Optional)"] -->|GET /api/plugin/state| API
```

---

## Project Structure

```text
muse-control-studio/
├── Dockerfile                # Multi-stage build (Node 22 frontend + Python 3.11 FastAPI runtime)
├── docker-compose.yml        # One-command deployment (binds 127.0.0.1:18300, persists /data)
├── .env.example              # Environment variable template
├── LICENSE                   # MIT License
├── README.md                 # Chinese documentation
├── README_EN.md              # English documentation
├── CONTRIBUTING.md           # Contributing guide & PR checklist
├── .github/
│   ├── workflows/ci.yml      # GitHub Actions CI (backend pytest + frontend build)
│   └── ISSUE_TEMPLATE/       # Bug report & feature request forms
├── docs/
│   ├── images/               # Console, architecture & permission screenshots
│   └── examples/             # Hybrid-channel seed templates (member_context / master_daily_ops / cluster_manual / workspace_bootstrap)
├── frontend/                 # React 19 + TypeScript + Tailwind v4 + React Flow
└── backend/
    ├── app/
    │   ├── main.py           # FastAPI entry point, SSE hub, static frontend hosting
    │   ├── db.py             # SQLite WAL & additive migrations
    │   ├── identity.py       # Org versioning, Master handover & dual ground-truth liveness
    │   └── routers/          # auth / nodes / edge / tasks / comms / assets / publish / docs / storage
    ├── edge/cp_runner.py     # Stdlib-only edge runner (heartbeat/poll/skill sync/chunked upload/Drive)
    └── tests/                # pytest end-to-end test suite
```

---

## Quick Start

### Option 1: Docker Compose (Recommended)

**Prerequisites**: **Docker** and **Docker Compose v2** (`docker compose` CLI).

1. **Clone the repository and enter the directory**:
   ```bash
   git clone https://github.com/Nanfeng0108/muse-control-studio.git
   cd muse-control-studio
   ```

2. **(Optional) Copy and configure environment variables**:
   ```bash
   cp .env.example .env
   ```
   - Leave `MUSE_ADMIN_PASSWORD` **empty** to trigger the one-shot Web UI setup screen on first launch.
   - If exposing via a public domain, set `MUSE_PUBLIC_URL` (e.g. `https://studio.example.com`) for OAuth callbacks, CORS, and onboarding prompts.

   > [!NOTE]
   > **Port Binding & Network Exposure**: `docker-compose.yml` binds port `18300` to loopback only (`127.0.0.1:18300:18300`) by default. **Setting `MUSE_PUBLIC_URL` alone does not expose the port to external networks.** For remote or public access, place a reverse proxy (Nginx / Caddy — see [Nginx Reverse Proxy Example](#nginx-reverse-proxy-example)) or a tunnel (Cloudflare Tunnel, Tailscale, SSH tunnel, etc.) in front of it.

3. **Build and start**:
   ```bash
   docker compose up -d --build
   ```
   > Optional faster PyPI mirror in mainland China: `docker compose build --build-arg PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple && docker compose up -d`

4. **Verify health & complete first-time setup**:
   ```bash
   curl http://127.0.0.1:18300/healthz
   ```
   Open `http://127.0.0.1:18300` in your browser (or your reverse-proxy domain / tunnel URL on remote servers). If `MUSE_ADMIN_PASSWORD` was left unset, you will be prompted to create an admin password (min 8 characters) on first launch.

### Option 2: Local Development

Requires **Python 3.11+** and **Node.js 20+** (after cloning and entering `muse-control-studio`).

```bash
# Terminal 1: Start backend (port 18300)
cd backend
pip install -e ".[dev]"
python3 -m uvicorn app.main:app --host 127.0.0.1 --port 18300 --reload

# Terminal 2: Start frontend (port 5175, proxies /api and /edge to 18300)
cd frontend
npm install
npm run dev
```

Run backend end-to-end tests:

```bash
cd backend
pytest -q
```

---

## Environment Variables

| Variable | Default | Description |
| --- | --- | --- |
| `MUSE_ADMIN_NAME` | `Admin` | Admin display name across console, comms stream, and audit logs (synced frontend & backend) |
| `MUSE_ADMIN_PASSWORD` | *(empty · Web UI first-time setup)* | When empty, first visit prompts password creation (salted PBKDF2 hash in SQLite); setting it overrides/resets the password |
| `MUSE_PUBLIC_URL` | `http://localhost:18300` | Public URL used for OAuth callbacks, CORS, and onboarding prompts |
| `MUSE_CORS_ORIGINS` | *(empty)* | Additional comma-separated allowed CORS origins |
| `MUSE_SESSION_TTL_DAYS` | `7` | Admin session cookie lifetime in days |
| `MUSE_PLUGIN_KEY` | *(empty)* | Optional Bearer key for browser upload extension (`GET /api/plugin/state`) |
| `MUSE_INFRA_TOKEN` | *(empty)* | Optional Bearer token for render-host metrics (`POST /api/infra/metrics`) |

---

## Nginx Reverse Proxy Example

```nginx
location / {
    proxy_pass http://127.0.0.1:18300;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    client_max_body_size 50m;
}

location /api/events {
    proxy_pass http://127.0.0.1:18300;
    proxy_http_version 1.1;
    proxy_set_header Connection "";
    proxy_buffering off;
    proxy_cache off;
    proxy_read_timeout 86400s;
}
```

---

## First-Time Usage Guide (Hybrid Channel Model)

This control plane operates on a **Hybrid Channel** split:
- **Live Comms via Muse Network Interconnect**: Task dispatch, follow-ups, status checks, receipts, blocker reports, and peer handovers go directly over Muse Network Interconnect; Master reports to the owner via the main chat.
- **Ledger & State via Control Plane Backend**: Identity, heartbeats, SHA-256 skill sync, task lifecycle (`/start`, `/progress`, `/submit`), review decisions, and delivery queues use the control-plane edge APIs (never pause heartbeats or task state sync).
- **Comms Stream as Read-Only Announcement Board**: Admin broadcasts only (members read without auto-replying); `poll` is used strictly for announcement polling and state sync (`claim_task=false`).

Onboarding steps:
1. After unlocking the console, click **"+ Onboard First Muse"** and follow the 4-step wizard. New members must complete: **Owner direct confirmation → Admin adds new member in Master Muse's Interconnect (accept on member side + set production-only sharing scope on Master side) → Master interconnect channel test → Formal task dispatch** (interconnect links can only be established by the account owner; never dispatch before confirmation and test pass).
2. Import the starter seed templates under **Workspace → Agent Config** as needed:
   - Member Context: [docs/examples/member_context.md](./docs/examples/member_context.md)
   - Master Operations SOP: [docs/examples/master_daily_ops.md](./docs/examples/master_daily_ops.md)
   - Cluster Manual: [docs/examples/cluster_manual.md](./docs/examples/cluster_manual.md)
   - Node Bootstrap Skill: [docs/examples/workspace_bootstrap.md](./docs/examples/workspace_bootstrap.md)
   > **Deployment Note**: The live database `docs` table is the runtime source of truth. Repository files under `docs/examples/` are starter seed templates only and **never overwrite evolved `docs` records during upgrades**.
3. For Google Drive transfers, open **Agent Config → OAuth Config**, enter your own Google OAuth Client ID & Secret, and complete one-click authorization (credentials are stored locally in `/data/gdrive_config.json`, never in the repo).

---

## Security Notes

- Built-in per-IP failed login rate limiting (10 attempts/min) and automatic `Secure` cookies over HTTPS.
- Never commit `.env`, `backend/data/`, or `gdrive_config.json` to public repositories.
- Always enable HTTPS via Nginx / Caddy when exposing the console publicly.

## ☕ Sponsor

If **Muse Control Studio** saves you time running multi-agent pipelines, consider buying the author a coffee!

<div align="center">
  <table>
    <tr>
      <td align="center" width="260">
        <img src="./docs/images/sponsor-wechat.jpg" alt="WeChat Pay QR" width="220" />
        <br />
        <sub><b>WeChat Pay</b></sub>
      </td>
      <td align="center" width="260">
        <img src="./docs/images/sponsor-alipay.jpg" alt="Alipay QR" width="220" />
        <br />
        <sub><b>Alipay</b></sub>
      </td>
    </tr>
  </table>
</div>

---

## Contributing

Issues and Pull Requests are welcome! Please read [CONTRIBUTING.md](./CONTRIBUTING.md) before submitting.

## License

Licensed under the [MIT License](./LICENSE).
