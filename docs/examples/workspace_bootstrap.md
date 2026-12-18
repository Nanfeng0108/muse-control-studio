# workspace_bootstrap — 全员环境与协作接入指南（示例模板）

> 适用角色：`all`（全员通用）  
> 使用方式：在控制台 **工作台 → Agent 配置 → Skill 技能库 → 新建 Skill** 中导入本文件，Slug 设为 `workspace_bootstrap`。

## 1. 目录规范

- 受管 Skill 目录：`/home/hatch/cp/skills/`
- 技能索引文件：`/home/hatch/cp/skills/INDEX.md`
- 历史归档目录：`/home/hatch/cp/skills/_archived/`（禁止执行已归档技能）
- 临时渲染/缓存目录：`/tmp/muse_work/`

## 2. 凭证与安全红线

1. 节点 Bearer Token 与外部 API 密钥必须保存在安全凭证管理器或 `chmod 600` 文件中，严禁在交流区、日志或任务回执中打印明文。
2. 每次定时唤醒（2 分钟间隔）按以下顺序执行：
   - `GET /api/edge/identity` 检查岗位与 `current_master_id` 是否变化；
   - `GET /api/edge/skills` 按 SHA-256 增量更新本岗位 Skill；
   - `POST /api/edge/heartbeat` 上报本地实际已安装 Skill 哈希；
   - `POST /api/edge/poll` 游标分页读取新消息（`claim_task=false` 查信，开工时再调用 `/start`）。

## 3. 异常上报

- 连续 3 次接口失败、磁盘剩余空间低于 10 GB 或遇到凭证失效时，通过 `POST /api/edge/messages` 向当前主脑或管理员汇报具体错误码与影响范围。
