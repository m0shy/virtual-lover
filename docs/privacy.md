# 数据与隐私 / Data and privacy

## 公开代码不含个人配置

| 内容 | 存放位置与默认状态 |
| --- | --- |
| 模型 API Key、个人端点、账户 | 仅在本机按需配置。模型配置保存于 `data/astrbot/`；源码只提供登记的公共服务商地址和通用接口。 |
| 人设、聊天、记忆 | 保存在本机运行资料中，不随安装预填维护者的人设。新建人设由用户填写；界面的说明文字和测试夹具不是运行数据。 |
| 控制台访问口令、内部服务令牌 | 新装在 `data/config/` 及对应的协议端配置中生成，不在源码中提供固定值。 |
| QQ 绑定与登录态 | 新装未绑定；运行时本机保存。不要上传协议端目录、二维码、QQ 号码或会话。 |
| 办公文件、日志、备份和本机覆盖设置 | 私有。`data/office/` 限范围读取，QQ 只读权限默认关闭；备份可能含上述资料。`.env.example` 是公开示例，实际 `.env` 不应提交。 |

## 哪些内容会离开电脑

- 使用模型时，为生成回复而选择的对话、人设、记忆或资料片段可能发送给配置的模型服务商。各服务商的保留政策独立于本项目。
- 使用 QQ 时，消息经过 QQ；仅限绑定的两个账号好友私聊。启用联网搜索等可选能力也可能向外部服务发送查询或请求。仅本机部署不等于离线，也不等于隔绝所有出站网络。
- 本机控制台中的掩码用于减少误展示，不能保护原始配置、备份、Git 历史或已经发送给服务商的数据。

## 维护者发布前

从明确审查过的路径生成独立源码仓。首次公开适合使用一个新根提交，避免旧分支、Tag、内部审计和未审查历史随推送公开。检查 Git 的文件树、提交作者与提交消息；安装 ZIP 还必须验证其中的构建产物和捆绑组件。隐藏界面字段或补 `.gitignore` 不会删除 Git 对象。

运行 `python -B scripts/check_privacy.py --commit HEAD`。人工复核公共地址、测试夹具和文档。识别自己的私密名称、号码片段或定制端点时，在受保护的 UTF-8 私有文件中每行写一个字面词，并用 `--private-terms <本机文件>` 追加扫描；不上传词表、不把词写进命令行或 Issues。该检查检测配置的模式和字面词，不是对任意人设、密钥或隐私内容的保证。若发现凭据已被其他人或服务取得，先撤销或轮换，并处理已传播的副本。

Fresh installs generate their own local credentials and include no maintainer accounts or persona. Keep local config, chats, documents, and backups out of Git. A local console does not prevent network egress: model inference and QQ still send data to their respective services. Use only synthetic material in public reports and tests.
