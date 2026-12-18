# MUSE / NEURAL · 调度中枢 (Muse Control Studio)

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11+-3776AB.svg)](https://www.python.org/)
[![React 19](https://img.shields.io/badge/React-19-61DAFB.svg)](https://react.dev/)
[![FastAPI](https://img.shields.io/badge/FastAPI-SQLite_WAL-009688.svg)](https://fastapi.tiangolo.com/)

**Muse Control Studio** 是一套面向多 Agent 协同生产流水线的 **Pure Pull V1.2 调度控制面**。采用白纸浮雕风（White-Paper Ceramic Neumorphism）前端、轻量级 FastAPI + SQLite WAL + SSE 后端，以及零第三方依赖的纯标准库边缘执行器 `cp_runner.py`，可轻松编排 10–20+ 个分布式 Agent 节点完成素材供料、剪辑渲染、成片审核与发布回填全链路。

---

## 核心特性

- **Pure Pull V1.2 任务调度**：原子租约（`BEGIN IMMEDIATE`）防并发抢单、`attempt_id` 幂等提交、`410 TASK_VOIDED` 终端吸收，彻底消除重复渲染与僵尸任务。
- **实时拓扑调度画布**：基于 React Flow 的可视化调度中枢（主脑 → 供料 / 剪辑节点 → 10×10 待审成片池 → 审核节点 → 交付中心），通过 SSE 实时推送状态。
- **生产工单 · 工位泳道**：按节点展示在途任务与排队工单，支持角色筛选、搜索、问题工单抽屉与二次确认安全作废。
- **动态身份与 Skill 自动同步**：支持主脑/剪辑/供料/审核角色热切换与主脑交接（`handover.json`）；Skill 技能库按角色精准下发，节点自动落盘并回传本地 SHA-256 哈希核验。
- **双向交流与收信闭环**：内置管理员与全员/定向节点的交流流，支持广播已读回执追踪、游标分页拉信与在线连通性闭环测试。
- **Google Drive OAuth 2.0 边缘直连**：支持浏览器侧 OAuth 换取 `refresh_token`，海外 Agent 节点可直接拉取凭证直传/直下 Google Drive，也支持 20 MB 分片断点续传回控制面。
- **零依赖边缘脚本**：`backend/edge/cp_runner.py` 仅使用 Python 3 标准库（自带 `flock` 防重叠），单文件部署即可接入任意 Linux/macOS Agent 环境。

---

## 系统架构

```mermaid
flowchart LR
    Admin["管理员控制台<br/>React 19 + Tailwind v4 + React Flow"] <-->|HTTPS / SSE| API["控制面后端<br/>FastAPI + SQLite WAL"]
    API <--> DB[("muse_cp.db<br/>& 分片存储")]
    Edge1["Master 主脑 Agent<br/>cp_runner.py / Connector"] -->|Pure Pull / Identity / Handover| API
    Edge2["Edit / Supply / Review Agents<br/>cp_runner.py / Connector"] -->|Poll / Heartbeat / Skill SHA-256| API
    Edge2 -.->|可选直连上传/下载| GDrive["Google Drive"]
    Plugin["浏览器发布插件 (可选)"] -->|GET /api/plugin/state| API
```

---

## 目录结构

```text
muse-control-studio/
├── Dockerfile                # 多阶段构建（Node 22 编译前端 + Python 3.11 托管服务）
├── docker-compose.yml        # 一键编排（默认监听 127.0.0.1:18300，持久化卷 /data）
├── .env.example              # 环境变量配置模板
├── LICENSE                   # MIT 开源协议
├── frontend/                 # React 19 + TypeScript + Tailwind v4 + React Flow
└── backend/
    ├── app/
    │   ├── main.py           # FastAPI 入口、SSE 广播、前端静态托管
    │   ├── db.py             # SQLite WAL 与自动迁移
    │   ├── identity.py       # 组织版本、主脑交接与双真值在线判定
    │   └── routers/          # auth / nodes / edge / tasks / comms / assets / publish / docs / storage
    ├── edge/cp_runner.py     # 纯标准库边缘节点脚本（心跳/拉单/Skill 同步/分片上传/Drive 直连）
    └── tests/                # pytest 端到端测试套件
```

---

## 快速开始

### 方式一：Docker Compose 一键部署（推荐）

1. **（可选）复制并修改环境变量**：
   ```bash
   cp .env.example .env
   ```
   如需公网访问，建议在 `.env` 中设置 `MUSE_PUBLIC_URL`（如 `https://studio.example.com`）。`MUSE_ADMIN_PASSWORD` **默认留空即可**，首次打开页面会自动引导你设置管理员密码。

2. **构建并启动**：
   ```bash
   docker compose up -d --build
   ```
   > 如在国内服务器构建，可加速 PyPI 下载：`docker compose build --build-arg PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple && docker compose up -d`

3. **验证服务与首次初始化**：
   ```bash
   curl http://127.0.0.1:18300/healthz
   ```
   打开浏览器访问 `http://127.0.0.1:18300`：若未在 `.env` 中预设密码，页面会自动进入 **「首次启动初始化」**，设置 8 位以上管理员密码后即可直接进入控制台。

### 方式二：本地开发联调

需要 **Python 3.11+** 和 **Node.js 20+**。

```bash
# 终端 1：启动后端（默认监听 18300）
cd backend
pip install -e ".[dev]"
MUSE_ADMIN_PASSWORD=dev-pass python3 -m uvicorn app.main:app --host 127.0.0.1 --port 18300 --reload

# 终端 2：启动前端（默认监听 5175，Vite 已配置 /api 与 /edge 代理到 18300）
cd frontend
npm install
npm run dev
```

运行后端端到端测试：

```bash
cd backend
pytest -q
```

---

## 环境变量说明

| 变量名 | 默认值 | 说明 |
| --- | --- | --- |
| `MUSE_ADMIN_NAME` | `Admin` | 管理员在交流区与审计日志中的显示名称 |
| `MUSE_ADMIN_PASSWORD` | *(空 · 触发网页端首次初始化)* | 留空时首次打开页面设置密码（加盐哈希入库）；显式填写则覆盖并可用于忘记密码时重置 |
| `MUSE_PUBLIC_URL` | `http://localhost:18300` | 公网访问地址，用于 OAuth 回调、CORS 与节点接入引导 |
| `MUSE_CORS_ORIGINS` | *(空)* | 额外允许的 CORS 来源（逗号分隔） |
| `MUSE_SESSION_TTL_DAYS` | `7` | 管理员登录 Cookie 有效天数 |
| `MUSE_PLUGIN_KEY` | *(空)* | 可选，浏览器发布插件调用 `/api/plugin/state` 的 Bearer Key |
| `MUSE_INFRA_TOKEN` | *(空)* | 可选，渲染机上报 `/api/infra/metrics` 的独立 Token |

---

## Nginx 反向代理参考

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

## 首次使用指南

1. 登录控制台后，点击 **「+ 接入首个 Muse」**，按 4 步向导依次接入 `01 主脑` 及剪辑 / 供料 / 审核节点。
2. 在 **工作台 → Agent 配置 → Skill 技能库** 创建技能文档（支持按角色定向下发），节点会在 2 分钟内自动同步并回传磁盘 SHA-256 校验结果。
3. 如需自动上传/下载 Google Drive 素材，在 **Agent 配置 → 授权配置** 填入你自己的 Google OAuth Client ID / Secret 并点击一键授权（凭证仅保存在本地持久化目录 `/data/gdrive_config.json`，不会写入代码仓库）。

---

## 安全提示

- 请勿将 `.env`、`backend/data/` 或 `gdrive_config.json` 提交到公开仓库。
- 公网部署请务必通过 Nginx / Caddy 启用 HTTPS，并修改默认 `MUSE_ADMIN_PASSWORD`。

## License

本项目采用 [MIT License](./LICENSE) 开源。
