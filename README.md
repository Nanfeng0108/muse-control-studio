# MUSE / NEURAL · 调度中枢 (Muse Control Studio)

**简体中文** | [English](./README_EN.md)

[![CI](https://github.com/Nanfeng0108/muse-control-studio/actions/workflows/ci.yml/badge.svg)](https://github.com/Nanfeng0108/muse-control-studio/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11+-3776AB.svg)](https://www.python.org/)
[![React 19](https://img.shields.io/badge/React-19-61DAFB.svg)](https://react.dev/)
[![FastAPI](https://img.shields.io/badge/FastAPI-SQLite_WAL-009688.svg)](https://fastapi.tiangolo.com/)

**Muse Control Studio** 是一套面向多 Agent 内容 / 短视频生产流水线的 **Pure Pull V1.2 调度控制面**（也可按需扩展到其他多 Agent 协作场景）。采用白纸浮雕风（White-Paper Ceramic Neumorphism）前端、轻量级 FastAPI + SQLite WAL + SSE 后端，以及零第三方依赖的纯标准库边缘执行器 `cp_runner.py`，可稳定编排 10–20+ 个分布式 Muse Agent 节点完成供料、剪辑、审核、交付与数据回填全链路。

---

## 界面预览

### 实时调度拓扑画布（主脑 → 执行节点 → 10×10 待审池 → 审核 → 交付中心）

![Muse Control Studio 调度台拓扑画布](./docs/images/dispatch-canvas.jpg)

### 全局 Agent 交流区 & 广播已读回执追踪

![全局 Agent 消息通道与全员广播追踪](./docs/images/comms-stream.jpg)

---

## 🔥 生产实战避坑与最佳实践（必读）

以下是多节点真实跑通后的核心避坑经验，**强烈建议上线前逐条落实**：

### 1. Muse 账号必须物理机隔离
多开 Muse 账号切忌混跑在同一套环境里，**必须做好物理机隔离**，推荐使用独立的海外物理机承载节点。  
👉 实测性价比很高的海外物理机平台：[拓飞云（海外物理机）](https://www.tuofeiyun.cn/aff/OMSRJIRG)

### 2. 按岗位最小权限预授权（Least Privilege，避免卡单又守住边界）
Muse 默认对连接器、文件读写和定时任务会频繁弹窗审批，在无人值守流水线中容易卡单。**建议遵循最小权限原则，在客户端「设置 → 权限」中仅按岗位预授权必需范围，切勿盲目全开**：
- **连接器与域名**：仅放行已绑定的调度台域名及本岗位必需的存储连接器；
- **文件与文件夹**：仅授权受管工作目录（如 `/home/hatch/cp/` 与渲染临时目录），不放开系统根目录或无关个人目录；
- **定时任务**：仅允许维护本节点的 2 分钟轮询与心跳任务；
- **严禁放开**：钱包、敏感系统设置或超出当前岗位职责的无关全局权限。

<p align="center">
  <img src="./docs/images/muse-permissions.jpg" alt="Muse 客户端权限设置入口" width="640" />
</p>

### 3. 主脑接管源码协作：独立分支 + PR 审核 + 发布门禁
可将调度台源码交给 **01 主脑 Muse** 协助维护迭代，但**严禁直接推 `main` 或跳过校验直改生产环境**，建议启用标准发布门禁：
- **分支与 PR 审核**：开启 `main` 分支保护，主脑在独立功能/修复分支提交代码并发起 Pull Request，经人工 Review 确认后再合并；
- **CI 质量门禁**：强制要求 GitHub Actions（后端 `pytest` + 前端 `tsc -b && vite build`）全部绿灯才允许合并；
- **发版快照与回滚**：部署前自动对当前版本与数据库做快照，配合定时全量备份，若新版本 `/healthz` 健康检查失败则自动回滚（参考模板 [master_daily_ops.md](./docs/examples/master_daily_ops.md)）。

### 4. 【重要！！】每天对主脑 Muse 做一次记忆全量备份到服务器
> [!CAUTION]
> **防封号核心保命措施！** 主脑 Muse 沉淀了整个集群的排班习惯、协作记忆、业务上下文与历史决策。**为防止 Muse 账号风控或封号导致核心上下文永久丢失，必须配置每日定时任务，将主脑 Muse 的全部记忆与工作目录全量备份到你自己的服务器**（即使换新号，也能一键恢复主脑无损接管）。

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

![Muse 多账号调度架构](./docs/images/architecture.jpg)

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
├── README.md                 # 中文文档
├── README_EN.md              # 英文文档
├── CONTRIBUTING.md           # 贡献指南与提交流程
├── .github/
│   ├── workflows/ci.yml      # GitHub Actions CI（后端 pytest + 前端构建校验）
│   └── ISSUE_TEMPLATE/       # Bug 反馈与功能建议模板
├── docs/
│   ├── images/               # 控制台、架构与权限配置截图
│   └── examples/             # 混合通道通用种子模板（member_context / master_daily_ops / cluster_manual / workspace_bootstrap）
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

**前置要求**：已安装 **Docker** 与 **Docker Compose v2**（支持 `docker compose` 命令）。

1. **获取源码并进入仓库目录**：
   ```bash
   git clone https://github.com/Nanfeng0108/muse-control-studio.git
   cd muse-control-studio
   ```

2. **（可选）复制并修改环境变量**：
   ```bash
   cp .env.example .env
   ```
   - `MUSE_ADMIN_PASSWORD` **默认留空即可**，首次打开页面会自动引导你设置管理员密码。
   - 如需通过公网域名访问，可在 `.env` 中设置 `MUSE_PUBLIC_URL`（如 `https://studio.example.com`），用于配置 OAuth 回调、CORS 与节点接入引导。

   > [!NOTE]
   > **端口与访问范围说明**：`docker-compose.yml` 默认仅将 `18300` 端口绑定到宿主机回环地址 `127.0.0.1:18300:18300`（仅本机可访问）。**单独设置 `MUSE_PUBLIC_URL` 并不会开放公网端口或外网访问**；如需远程或公网访问，请在宿主机配置反向代理（如 Nginx / Caddy，参考下方 [Nginx 反向代理参考](#nginx-反向代理参考)）或内网穿透/隧道工具（如 Cloudflare Tunnel、Tailscale、SSH 隧道等）。

3. **构建并启动**：
   ```bash
   docker compose up -d --build
   ```
   > 如在国内服务器构建，可加速 PyPI 下载：`docker compose build --build-arg PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple && docker compose up -d`

4. **验证服务与首次初始化**：
   ```bash
   curl http://127.0.0.1:18300/healthz
   ```
   打开浏览器访问 `http://127.0.0.1:18300`（若部署在远程服务器，请通过反向代理域名或隧道访问）：若未在 `.env` 中预设密码，页面会自动进入 **「首次启动初始化」**，设置 8 位以上管理员密码后即可直接进入控制台。

### 方式二：本地开发联调

需要 **Python 3.11+** 和 **Node.js 20+**（先完成上面的仓库克隆并进入 `muse-control-studio` 目录）。

```bash
# 终端 1：启动后端（默认监听 18300）
cd backend
pip install -e ".[dev]"
python3 -m uvicorn app.main:app --host 127.0.0.1 --port 18300 --reload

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
| `MUSE_ADMIN_NAME` | `Admin` | 管理员在控制台、交流区与审计日志中的显示名称（前后端自动联动） |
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

## 首次使用指南（混合通道口径）

本调度台采用 **「Muse 网络互联 + 调度台后台账本 + 只读公告栏」** 混合通道协作：
- **说话走 Muse 网络互联**：主脑与成员间的派单、催办、问状态、回执、报卡点与交接全部走互联直连；主脑向主人汇报走主聊天窗口。
- **账本与状态走调度台后台**：身份核验、心跳、Skill 同步校验、任务领取/进度/提交、审片判定与交付队列走调度台 edge 接口（心跳与状态同步不可停）。
- **交流区降级为只读公告栏**：仅管理员发全员公告，成员只读不回；`poll` 仅用于公告查收与状态同步（固定 `claim_task=false`）。

接入步骤：
1. 登录控制台后，点击 **「+ 接入首个 Muse」**，按 4 步向导完成节点接入；新成员入队须严格遵循：**主人亲口确认 → 管理员在主脑 Muse 互联中添加新成员（对方侧接受 + 主脑侧配置生产分享范围）→ 主脑经互联发测试消息验收 → 正式派单**（互联只能由账号主人建立，主人开口且通道测试通过前不派单）。
2. 在 **工作台 → Agent 配置** 中按需导入通用种子模板：
   - 成员上下文：[docs/examples/member_context.md](./docs/examples/member_context.md)
   - 主脑工作规矩：[docs/examples/master_daily_ops.md](./docs/examples/master_daily_ops.md)
   - 集群手册：[docs/examples/cluster_manual.md](./docs/examples/cluster_manual.md)
   - 新节点 Bootstrap 技能：[docs/examples/workspace_bootstrap.md](./docs/examples/workspace_bootstrap.md)
   > **部署注意**：提示词与手册文档以线上数据库 `docs` 表为运行时真相；仓库 `docs/examples/` 仅为新实例种子模板，**部署或升级代码时不会覆盖线上已演进的 `docs` 表**。
3. 如需自动上传/下载 Google Drive 素材，在 **Agent 配置 → 授权配置** 填入你自己的 Google OAuth Client ID / Secret 并点击一键授权（凭证仅保存在本地持久化目录 `/data/gdrive_config.json`，不会写入代码仓库）。

---

## 安全提示

- 登录接口内置单 IP 失败频次限流（10 次/分钟），HTTPS 环境下自动启用 `Secure` Cookie。
- 请勿将 `.env`、`backend/data/` 或 `gdrive_config.json` 提交到公开仓库。
- 公网部署请务必通过 Nginx / Caddy 启用 HTTPS。

## ☕ 支持与打赏

如果 **Muse Control Studio** 帮你的多 Agent 流水线省下了大量时间，欢迎请作者喝杯咖啡，支持项目持续维护与更新！

<div align="center">
  <table>
    <tr>
      <td align="center" width="260">
        <img src="./docs/images/sponsor-wechat.jpg" alt="微信赞赏码" width="220" />
        <br />
        <sub><b>微信支付</b></sub>
      </td>
      <td align="center" width="260">
        <img src="./docs/images/sponsor-alipay.jpg" alt="支付宝赞赏码" width="220" />
        <br />
        <sub><b>支付宝</b></sub>
      </td>
    </tr>
  </table>
</div>

---

## 参与贡献

欢迎提交 Issue 或 Pull Request！提交前请先阅读 [CONTRIBUTING.md](./CONTRIBUTING.md)。

## License

本项目采用 [MIT License](./LICENSE) 开源。
