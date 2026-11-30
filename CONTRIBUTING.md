# Contributing / 贡献指南

请在干净的源码副本中改动。开发和复现使用合成账号、文档、对话和模型响应；不要挂载真实运行目录或共享 Docker 引擎中的现有项目。提交保持小而可审查。调整公开 API、默认行为、构建或安全边界时，同时更新相关测试与文档。

## Checks / 检查

在仓库根目录使用 Git 和 Python 3.11+，CI 使用 Python 3.13.9 和 Node.js 24.18.0：

```powershell
git config core.hooksPath .githooks
python -B scripts/check_privacy.py --staged
python -m pip --isolated install --index-url https://pypi.org/simple --only-binary=:all: --require-hashes -r requirements-dev.lock
python -m ruff check src scripts docker tests .github/scripts
python -B scripts/gen_launchers.py --check
python -B scripts/check_plugins.py --materialize --runtime-only
python -B -m unittest discover -s tests -v
python -B scripts/frontend_integrity.py
```

Windows 上运行入口回归时，须将受信任的 Git for Windows `bin` 目录加入 `PATH`，使 `sh` 可用。依赖、前端和容器步骤见源码仓库的 `.github/workflows/ci.yml`；它们不需要 QQ 登录或模型账户。

钩子检查完整暂存区，失败会阻止提交。它默认读取本机忽略的 `.githooks/private-terms.local.txt`（每行一个 UTF-8 字面词，空行及 `#` 开头的行忽略）；也可用 `--private-terms` 指定仓库外的文件。旧正则词表需由维护者离线迁移。不要禁用检查来消除误报：先确定数据是否明确合成、确认规则和文件范围。GitHub 推送发生在 CI 之前，因此 CI 不能作为唯一的防泄漏措施。

Use synthetic data only. Prefer the staged scan before committing and a committed-tree scan before pushing. Enable the repository hook in every clone. Report vulnerabilities privately as described in [SECURITY.md](SECURITY.md#reporting-a-vulnerability).
