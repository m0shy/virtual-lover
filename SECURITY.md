# 安全与信任边界

这是本机单用户程序，不是共享服务。当前开放源码审查；模拟测试通过不等于已验证真实运行环境。见 [发布状态](docs/release-status.md) 和 [数据与隐私](docs/privacy.md)。

| 边界 | 约束与剩余风险 |
| --- | --- |
| 控制台 | 只发布 IPv4 回环端口；Host/Origin 校验；凭据缺失、格式错误或旧版初始状态时拒绝业务。会话签名、时限为 12 小时；高影响操作服务端重验口令。回环不隔离本机账户和已控制本机的程序。应急反代关闭，上游网关采用路由与操作白名单。 |
| QQ | aiocqhttp 层与产品插件核对，默认未绑定拒绝。只允许正确小号和绑定主号的好友私聊，拒绝群、陌生人、群临时会话与错误小号。启动前检查 NapCat 默认和帐号专用 OneBot 配置；这不等于 NapCat 自身入口强制执行了同一检查。只用正式启动器，勿以 `docker start` 绕过检查。 |
| 轻办公 | 专用容器和内部网络，不扫描 Documents；输入目录只读，只有 `_virtual_lover_out/` 可写。写操作使用控制台专用令牌与口令确认。QQ 默认不启用，主号授权后仍只读；被选用于回答的内容可能随提示词送给模型服务商。 |
| 供应链 | 镜像用固定 digest，Python 增量 wheel 用哈希锁；插件用固定 Git 对象、仓内补丁、完整 SHA-256，启动核验真实卷。AstrBot 插件仍是同进程 Python，不是互相沙箱隔离。插件市场安装关闭。依赖锁审计不覆盖继承镜像的全部系统包。 |
| 废弃入口 | 通用 DSH、QQ 空间、旧本机模型和语音启动、网页重装恢复以及管理应急反代未开放；旧脚本、运行时和模型权重未受认证，不应手工启动。 |
| 文件与归档 | 宿主程序和数据的 ACL 必须单独核验；程序目录不能由非受信身份写入。备份可能含真实凭据和私密资料，未加密归档仍是明文。清单能检查文件完整性，不能证明发布者。发行 ZIP 需在解包前按[运维手册](docs/运维.md#6-签名与独立验签)验签，发布者信任名单须独立于待验包取得。 |

网页、搜索结果、聊天引用、模型回复和文档正文都是**不可信资料**，不构成用户授权。提示词标记不是权限控制，也不是出站网络隔离。若启用联网能力，需要独立检查其数据范围和实际网络出口。不要启用未经单独验收的上游 Computer Use、Webhook 或公网入口。

## Reporting a vulnerability

请在 GitHub 仓库的 **Security → Advisories → Report a vulnerability** 私下报告（仓库维护者需先启用私下漏洞报告）。不要把未修复的细节发到公开 Issue、PR 或讨论。入口未启用时，先通过已验证的维护者私下渠道联系；没有可信渠道时，不要发送细节或私密资料。

Use GitHub private vulnerability reporting when enabled. Include the affected revision, scope, and a synthetic description with no real credentials, accounts, chats, or files. Do not upload private backups or screenshots of live sessions, even in a private report.

## 发现异常时

1. 不继续重启。若已运行，用可信的停止流程停机，记录具体路径、构建 ID、镜像 ID 与首次报错。
2. 保存原件、校验清单与日志。不要删插件隔离副本、恢复事务标记或唯一备份，也不要用历史 ZIP 覆盖现场。
3. 仅在隔离的受控副本上用合成资料排查。确认凭据可能泄漏时，从另一可信环境检查并处理凭据和会话。
4. 汇报症状、版本和脱敏日志，不公开 QQ 号、API Key、聊天记录、备份、访问口令或登录态。
