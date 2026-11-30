# 捆绑组件与重建

`manifest.json` 固定四个 Git 提交、补丁及完整 SHA-256。`patches/` 中的补丁随主仓审查。`verified/plugins/` 才进入 AstrBot 的构建上下文；不读取 `plugins/` 的历史工作树，不复制整棵 vendor。DSH TGZ 仅作为历史归档保全并核验，不安装、不进入当前运行镜像或发行包。

| 组件 | 本项目改动 |
| --- | --- |
| Private Companion | 收紧隧道、移动监听和屏幕上传默认值，标记外部正文资料；同步 FastMCP 哈希锁版本。镜像构建另有本项目默认值策略。 |
| Anysearch | 外部资料标记、URL 检查及网页提取字段修正。地址检查不等于网络隔离。 |
| Memory Companion、Master Aware | 导出登记提交，不应用本地补丁。 |

## 从受审查的源码恢复

在权限受控的副本中，使用受信任的 Git 和 Python：

```powershell
python -B scripts/check_plugins.py --materialize --runtime-only
python -B scripts/check_plugins.py --runtime-only
```

解压后的候选包也用 `python -B scripts/check_plugins.py --runtime-only` 校验。常规构建不下载 DSH；如单独保全历史归档，在新的、独立的 `--bundle` 路径上省略 `--runtime-only`，不要将归档装入运行树。

重建只取固定 Git 对象，核对清单和补丁，通过校验后才发布。校验用完整目录摘要：固定排序的相对路径和 Git 导出的文件字节；拒绝非普通条目、额外组件以及目录篡改。目标存在时重建不会覆盖。要重建另一候选，用 `--bundle` 指定新的空闲路径，再比较并保留旧目录；不要删唯一副本。可选 `--git-cache` 只从可信缓存读取提交对象，不读取工作目录；`--dsh-cache` 也必须匹配已登记摘要。网络失败先检查上游连接，不改钉版或停用校验。

维护者更新时要分别审查上游变更、补丁、哈希锁与依赖，再在空缓存环境重建并跑 CI。`docker/astrbot-requirements.hashes` 是相对于钉版 AstrBot 镜像的增量，不能替代容器实际物料清单或镜像扫描。独立验证发布者与签名，不要仅相信同一包里的清单。
