# 发布状态 / Release status

当前仓库用于源码审查。GitHub 自动生成的 **Source code** ZIP 不是 Windows 安装包：它不包含安装时需要重建的插件，也没有经过独立的发布签名。

| 检查范围 | 对发布的意义 |
| --- | --- |
| 源码与测试 | 隐私扫描、合成数据回归、启动器字节校验、锁定依赖审计和前端重建可重复执行，见 [贡献指南](../CONTRIBUTING.md)。结果以当前修订的实际运行记录为准。 |
| 容器冒烟 | CI 计划在独立 Linux 运行器上构建并测试控制台、管家及轻办公，不启动 NapCat，也不对宿主发布服务端口。该验证不等于 Windows Docker Desktop 安装验收。 |
| QQ 与协议端 | 在启用真实 QQ 前需独立核验固定 NapCat 镜像的实际入口和绕开启动器直接重启时的防护。不要在未完成验收时登录真实账户。 |
| 安装包 | 正式发布仍需 Windows 干净安装与受控迁移、实际镜像扫描，以及包外签名与独立验签。构建或 ZIP 校验通过不代表放行。 |

未通过对应验收的能力保持关闭或不使用。不要为使验证通过而关闭保护、回退到旧制品或删除现有卷。见 [运维手册](运维.md) 和 [安全边界](../SECURITY.md)。

The repository is a source-review candidate. No signed installer or real-account validation is implied. GitHub's automatic source archive is not an installation package.
