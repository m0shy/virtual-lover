# Virtual-lover · 住在网络里的伴生体

[English](README.en.md) · [运维手册](docs/运维.md) · [数据与隐私](docs/privacy.md) · [安全边界](SECURITY.md) · [发布状态](docs/release-status.md)

**当前版本：[0.2.0 源码候选](src/console/VERSION)** · [更新记录](CHANGELOG.md)

Virtual-lover 是一个本机单用户的 QQ 陪伴程序。小号只与绑定的主号好友私聊，提供对话、记忆、人格和受控互动。轻办公可以读取专用目录里的文档和表格，并在本机确认后另存副本。

## 获取当前源码

从 [默认分支 `main`](https://github.com/m0shy/virtual-lover/tree/main) 获取当前源码，或[下载 `main` 的源码 ZIP](https://github.com/m0shy/virtual-lover/archive/refs/heads/main.zip)。Releases 页面上的 `v0.1.0` 是历史归档，旧安装说明不适用于当前源码。

**源码 ZIP 不是 Windows 安装包。** 当前没有已签名且通过真实环境验收的安装包。请在独立环境中用合成资料测试，不覆盖原安装、不登录真实 QQ，也不用旧 ZIP 回退。

## 开始前

- 目标环境为 Windows 10/11 x64、Docker Desktop 的 Linux 容器模式。不要把有相同项目名的原安装和候选接到同一个引擎。目录太深可能触及 Windows 路径限制。
- 从审定源码安装需要先生成、核验 `vendor/verified/`；经认证的发行应随包提供它。源码重建还需要 Git、Python 和固定版本的 Node.js，见[组件说明](vendor/README.md)和[运维手册](docs/运维.md)。
- 在独立副本上先检查程序与私有目录的 ACL，再运行 `安装.bat`。只发布控制台的 IPv4 回环端口，默认 <http://127.0.0.1:8080>。从本机 `scripts/console-token.ps1` 读取访问口令；未认证网页不显示口令，也不能设置初始口令。
- 新装不带维护者的 API Key、服务账户、QQ 绑定或私有人设。访问口令和内部令牌在本机生成；模型和人设按需在本机控制台配置。仅允许登记的 DeepSeek、OpenAI、火山方舟 API 地址；对话和用于推理的资料会交给所选服务商。

## 日常使用

| 任务 | 入口 |
| --- | --- |
| 安装、启动、停止 | `安装.bat`、`启动.bat`、`停止.bat`。启动会构建并核对当前候选；构建失败不会退回使用旧镜像。 |
| 口令、模型、绑定 | 控制台。敏感操作由服务端要求重输访问口令。QQ 使用非官方协议，存在账户风控风险。 |
| 轻办公 | 只处理 `data/office/` 内的文件。可在主号私聊中显式启用只读工具；导出或修改副本必须在本机控制台重输口令，写入 `_virtual_lover_out/`，不改原件。 |
| 备份、恢复 | `备份.bat`、`恢复.bat`。停机操作，完成后保持停机。可在窗口无回显地输入加密密码。没有清单的旧备份只能检查，不能直接恢复。 |
| 排障 | 看启动器失败提示以及控制台的运行日志和构建标识；不要反复重装或清卷。详见[运维手册](docs/运维.md)。 |

轻办公支持 TXT、CSV/TSV、DOCX、XLSX 的有限读取及表格统计，不运行宏或公式，只读 Excel 已保存的公式缓存值。QQ 空间、通用 DeepSeek Harness、本机模型和本机语音启动、插件市场安装及上游管理应急反代在本候选中不开放。旧脚本或文档不是这些能力的启用入口。

## 数据与代码

- `data/` 和 `backups/` 可能含聊天、凭据、资料、QQ 登录态和备份；不要发给他人或纳入 Git。`.env` 是本机镜像源、端口等覆盖配置，同样不入 Git。
- `src/` 是控制台、QQ 守卫、互动和轻办公源码；`docker/`、`scripts/` 是构建、启动与维护实现。
- `vendor/` 记录固定上游、仓内补丁和预期 SHA-256；构建只使用核验包。运行时插件在单独 Docker 卷，每次启动核验实际目录；检测到漂移会保全现场或拒绝启动，不以旧标记代替核验。
- 运行会连接 QQ 和配置的模型服务；联网搜索等可选能力须另行确认。固定镜像和组件哈希不代替网络隔离、ACL、运行态核验或发行签名。
- 参与开发前先看 [贡献指南](CONTRIBUTING.md)。公开问题只附脱敏资料；漏洞按 [SECURITY.md](SECURITY.md#reporting-a-vulnerability) 私下报告。

## 许可

当前集成版本采用 [AGPL-3.0](LICENSE)。早期以 MIT 发布的版本及其沿用材料保留[原版权和许可声明](LICENSES/Virtual-lover-legacy-MIT.txt)，不影响原有 MIT 授权。第三方组件保留[各自许可](LICENSES/THIRD-PARTY.md)；安装时获取的 NapCat 不在本仓库分发，其限制性许可禁止商用。请勿用来冒充真人、诈骗或批量联系他人。
