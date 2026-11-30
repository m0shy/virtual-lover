# 发布状态 / Release status

当前公开的是 `main` 上的 [0.2.0 源码候选](../src/console/VERSION)。获取方式见 [README](../README.md#获取当前源码)。GitHub 自动生成的 **Source code** ZIP 不是 Windows 安装包：它不包含安装时需要重建的插件，也没有经过独立的发布签名。Releases 页的 `v0.1.0` 只作历史归档，不是当前下载或回退入口。

| 检查范围 | 对发布的意义 |
| --- | --- |
| 源码与测试 | 隐私扫描、合成数据回归、启动器字节校验、锁定依赖审计和前端重建可重复执行，见 [贡献指南](../CONTRIBUTING.md)。结果以当前修订的实际运行记录为准。 |
| 容器冒烟 | [CI 工作流](https://github.com/m0shy/virtual-lover/actions/workflows/ci.yml)配置了独立 Linux 运行器上的控制台、管家及轻办公构建和测试，不启动 NapCat，也不对宿主发布服务端口。以对应提交的运行结果为准；该检查不能替代 Windows Docker Desktop 安装验收。 |
| QQ 与协议端 | 在启用真实 QQ 前需独立核验固定 NapCat 镜像的实际入口和绕开启动器直接重启时的防护。不要在未完成验收时登录真实账户。 |
| 安装包 | 正式发布仍需 Windows 干净安装与受控迁移、实际镜像扫描，以及包外签名与独立验签。构建或 ZIP 校验通过不代表放行。 |

未通过对应验收的能力保持关闭或不使用。不要为使验证通过而关闭保护、回退到旧制品或删除现有卷。见 [运维手册](运维.md) 和 [安全边界](../SECURITY.md)。

`main` hosts the 0.2.0 source candidate. The `v0.1.0` Release entry is historical. GitHub's automatic source ZIP is not a Windows installer, and this source update does not imply signed artifacts or real-account validation.
