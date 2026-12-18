# 贡献指南 (Contributing to Muse Control Studio)

感谢你对 **Muse Control Studio** 的兴趣！无论是修复 Bug、完善文档、补充测试用例，还是贡献新功能，我们都非常欢迎。

## 开发环境准备

- **Python**：3.11+
- **Node.js**：22+（或 20+）

```bash
# 1. Fork 并克隆仓库
git clone https://github.com/<your-username>/muse-control-studio.git
cd muse-control-studio

# 2. 安装后端依赖（含测试依赖）
cd backend
pip install -e ".[dev]"

# 3. 安装前端依赖
cd ../frontend
npm ci
```

## 提交代码前必做检查

在发起 Pull Request 前，请确保本地已通过以下全部检查（与 GitHub Actions CI 一致）：

```bash
# 后端端到端测试
cd backend
pytest -q

# 前端 TypeScript 类型检查与生产构建
cd ../frontend
npm run build
```

## 分支与 Pull Request 规范

1. 从 `main` 切出独立分支，命名建议：`feat/<功能名>`、`fix/<问题名>`、`docs/<文档名>`。
2. 遵循简洁清晰的 Conventional Commits 风格，例如：
   - `feat(tasks): support batch priority update`
   - `fix(auth): handle empty forwarded-for header`
   - `docs: refine deployment reverse proxy example`
3. 每个 PR 聚焦单一目标，在描述中说明：**改动动机、实现要点、本地验证结果**（涉及前端 UI 建议附前后对比截图）。
4. **安全与脱敏红线**：严禁在代码、测试、截图或配置示例中提交真实密码、Token、API Key、个人域名、服务器 IP、SQLite 数据库文件或 `.env`。

## 问题反馈与安全漏洞

- **Bug 反馈与功能建议**：请优先使用仓库内置的 [Issue 模板](./.github/ISSUE_TEMPLATE/)，提供复现步骤、环境版本与日志片段。
- **安全漏洞**：若发现认证绕过、权限提升或敏感信息泄露等安全问题，请勿直接在公开 Issue 贴出可利用细节，建议通过 GitHub Security Advisory（私有报告）联系维护者。
