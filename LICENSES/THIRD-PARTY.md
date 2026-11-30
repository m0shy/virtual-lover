# 第三方组件与许可

本程序由下面这些组件搭成。当前集成版本采用 GNU Affero General Public License v3
（见 [LICENSE](../LICENSE)）；第三方组件保持各自的许可。早期以 MIT 发布的项目版本及其沿用材料
保留[原版权和许可声明](Virtual-lover-legacy-MIT.txt)。

## 随发行包分发或安装时下载的

### AstrBot

- **许可**：GNU Affero General Public License v3.0
- **来源**：<https://github.com/Soulter/AstrBot>
- **用法**：产品的运行时。安装时拉取官方镜像 4.29.1（按 digest 钉版），在它之上加一层：
  预装捆绑组件的依赖、带上组件源码、加入口校验，并在镜像里的 `aiocqhttp` 依赖接入 QQ 收发守卫。
- 当前集成版本同样采用 AGPL-3.0。

### NapCat

- **许可**：自定义的限制性许可，**禁止商用**
- **来源**：<https://github.com/NapNeko/NapCatQQ>
- **用法**：QQ 协议端。安装时拉取官方镜像（按 digest 钉版），原样运行，没有改动，
  仓库里不分发它的代码。
- QQ 是腾讯的商标。使用非官方协议实现有账号被风控的风险。

### astrbot_plugin_private_companion 7.3.0

- **许可**：GNU Affero General Public License v3.0
- **来源**：<https://github.com/menglimi/astrbot_plugin_private_companion>（提交号见 `vendor/manifest.json`）
- **用法**：她的灵魂层：状态、关系、主动消息。按登记提交和 `vendor/patches/` 的补丁重建到
  `vendor/verified/plugins/`，随候选发行包和管家镜像分发；构建期另施加本项目的安全默认值策略。

### astrbot_plugin_memory_companion 2.6.8

- **许可**：MIT
- **来源**：<https://github.com/menglimi/astrbot_plugin_memory_companion>
- **用法**：长期记忆与自然遗忘。固定提交原样导出、核验后分发。

### astrbot_plugin_master_aware 4.6.0

- **许可**：MIT
- **来源**：<https://github.com/QuanWander/astrbot_plugin_master_aware>
- **用法**：认出主人，在请求模型前注入身份说明。固定提交原样导出、核验后分发。

### astrbot_plugin_anysearch v0.3

- **许可**：MIT
- **来源**：<https://github.com/AgIzT/astrbot_plugin_anysearch>
- **用法**：联网搜索。按登记提交和仓内补丁重建，标注外部正文并加固 URL 检查。搜索服务是 `api.anysearch.com`。

### 构建时安装的 Python 包

管家镜像按 `docker/astrbot-requirements.hashes` 补齐组件的 Python 依赖。控制台和备份工具各有独立哈希锁。
这些包不入库，从可信 Python 源按锁下载，各自的许可见包内附带的文件；锁不枚举基础镜像的全部物料。

### 控制台前端

Vue、二维码组件及其他实际打入浏览器脚本的第三方代码保留原许可。Vite 从锁定依赖生成
[前端许可清单](../src/console/web/dist/assets/THIRD-PARTY-LICENSES.md)，随仓库、安装包和控制台镜像分发。
调整依赖后须重建、核对并随构建产物更新该文件。

## 历史或停用组件，不随当前候选分发或安装

### @deepseek-ai/dsh（DeepSeek Harness）0.2.2-rc.1

- **许可**：MIT
- **来源**：npm 上的 `@deepseek-ai/dsh@0.2.2-rc.1`，归档身份见 `vendor/manifest.json`。
- **状态**：历史包只保留来源校验。当前轻办公使用独立容器，不调用通用 DSH；发行包不包含该归档。

### GPT-SoVITS v5

- **许可**：MIT
- **来源**：<https://github.com/RVC-Boss/GPT-SoVITS>
- **状态**：本机语音引擎和权重不随包分发，候选不执行本机已有语音程序或加载其权重。

### llama.cpp

- **许可**：MIT
- **来源**：<https://github.com/ggml-org/llama.cpp>
- **状态**：旧本机模型启动器已停用，不执行用户机器里的 `llama-server.exe`。

---

各组件许可的全文见对应源码仓库；核验的插件导出保留完整上游许可文件。
