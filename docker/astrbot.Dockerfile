# AstrBot 管家镜像 = 官方钉版镜像 + 捆绑组件的依赖 + 捆绑组件本身 + QQ 收发守卫。
#
# 为什么要有这一层：
#   1. 捆绑的插件（vendor/）依赖几十个第三方包。不预装的话，AstrBot 首次加载插件时会现场跑 pip，
#      用户第一次安装要等十几分钟，还可能因为网络慢而看起来像卡死。预装之后只是普通的容器启动。
#   2. 插件源码随镜像走，运行时由入口脚本对齐到一个 Docker 卷里（见 sync_plugins.py）。放不放进
#      data/ 不是口味问题：经 Windows 目录挂载读几千个小文件，实测 AstrBot 每次启动要多等两分多钟；
#      放在卷里是容器本地盘，同样的内容读取几乎不花时间。捆绑的组件是程序，本来也不该混在用户数据里。
#
# 基线：soulter/astrbot v4.29.1，用 digest 钉死（升级 AstrBot = 换这个 digest 并重新生成锁文件）。
# BASE 是构建参数：默认走 daocloud 镜像源（大陆网络直连 docker.io 通常不通），其它网络可在
# .env 里设置 ASTRBOT_IMAGE 覆盖成 docker.io/soulter/astrbot@sha256:<同一 digest>。
#
# 构建上下文是仓库根（镜像需要 vendor/verified/plugins、src/dsh/plugin 与 src/guard），根目录的 .dockerignore
# 只放行下面 COPY 用到的东西。
ARG BASE=m.daocloud.io/docker.io/soulter/astrbot@sha256:a140a326163ac5f82f62153f033cddeac74e38e4ee1809c6e333e950ff19edc4
FROM ${BASE}

ARG PIP_INDEX=https://pypi.org/simple
COPY docker/astrbot-requirements.hashes /tmp/astrbot-requirements.lock
RUN pip --isolated install --no-cache-dir --progress-bar off --only-binary=:all: --require-hashes --no-deps \
        -i "${PIP_INDEX}" -r /tmp/astrbot-requirements.lock \
    && pip check \
    && rm -f /tmp/astrbot-requirements.lock

# 运行时 AstrBot 给插件装依赖，用的也是 pip。把 aiocqhttp 钉在镜像里的版本上：换了版本的 aiocqhttp
# 会把下面追加进包里的 QQ 守卫一起冲掉。PIP_CONSTRAINT 对之后所有的 pip install 都生效，包括插件
# 自己起子进程跑的 pip，和有人 docker exec 进去手动装的。AstrBot 自己的安装器是进程内调用 pip，
# 同样读这个环境变量（astrbot/core/utils/pip_installer.py）。
# 它必须放在我们自己的 pip install 之后，免得影响构建阶段的安装。
COPY docker/pip-constraints.txt /opt/vl/pip-constraints.txt
ENV PIP_CONSTRAINT=/opt/vl/pip-constraints.txt

# QQ 收发守卫（src/guard/vl_qq_guard.py）：她只和绑定的主号私聊，收发两端都强制执行。
# 接法是把一段 import 追加到 aiocqhttp 包的 __init__.py 末尾。只要 aiocqhttp 被导入，守卫就生效，
# AstrBot 在面板里重启（重新起一个 Python 进程）也绕不过去。守卫自己导入失败时，aiocqhttp 也导入失败，
# QQ 适配器起不来：出错时 QQ 停用，而不是毫无防护地照常收发。
COPY src/guard/vl_qq_guard.py /opt/vl/guard/vl_qq_guard.py
# 先核对上游文件没变，再动手。上游一旦变化（比如换了基础镜像），下面的 sha256 对不上，构建直接失败，
# 守卫不会悄悄失效。两个哈希取自镜像里的原始文件（aiocqhttp 1.4.4，LF 行尾）。
RUN SP="$(python -c 'import os,aiocqhttp;print(os.path.dirname(os.path.dirname(aiocqhttp.__file__)))')" \
 && echo "2e89cb1ab25ebf88e8ba1f66a2fdd1b48712dd7d80968fcf66ddcd6d119fc1c1  $SP/aiocqhttp/__init__.py" | sha256sum -c - \
 && echo "25e099093e6e4d27706e90478316cd2952877fb3c48721a6b06ebdd9a18fb8ab  $SP/aiocqhttp/api_impl.py" | sha256sum -c - \
 && cp /opt/vl/guard/vl_qq_guard.py "$SP/vl_qq_guard.py" \
 && printf '\n# Virtual-lover: QQ 收发守卫（见 src/guard/vl_qq_guard.py）\nimport vl_qq_guard as _vlg\nfrom . import api_impl as _vl_api_impl\n_vlg.patch_api_impl(vars(_vl_api_impl))\n_vlg.patch_cqhttp(globals())\n' >> "$SP/aiocqhttp/__init__.py" \
 && python -c "import aiocqhttp, aiocqhttp.api_impl as a; assert aiocqhttp.CQHttp._handle_event.__vl_guard__ and a.WebSocketReverseApi.call_action.__vl_guard__ and a.HttpApi.call_action.__vl_guard__; print('vl_qq_guard OK')"

# 第三方插件与登记的补丁一起核验；本项目插件随后放入同一运行目录。
ENV PYTHONDONTWRITEBYTECODE=1
COPY scripts/component_integrity.py scripts/startup_policy.py scripts/model_policy.py /opt/vl/
COPY vendor/manifest.json /opt/vl/vendor-manifest.json
COPY vendor/verified/plugins/ /opt/vl/plugins/
RUN cd /opt/vl && python -B -c 'from pathlib import Path; from component_integrity import read_components, verify_plugins; verify_plugins(Path("plugins"), read_components(Path("vendor-manifest.json")))'
COPY src/dsh/plugin/ /opt/vl/plugins/vl_dsh/
COPY src/guard/plugin/ /opt/vl/plugins/vl_guard/
COPY src/qq_native/plugin/ /opt/vl/plugins/vl_qq_native/
COPY docker/sync_plugins.py docker/entrypoint.sh /opt/vl/
# 陪伴插件的安全默认值（src/guard/patch_companion_defaults.py）：私聊工具档位改成 none、递话关、网页直读关。
# 只改镜像里 /opt/vl/plugins 下的副本，宿主机 vendor/plugins/ 里的原件不动。脚本先核对三个文件的 SHA-256，
# 对不上就以非零退出码终止构建（上游变了就停下来，绝不悄悄跳过），打完再把模块导入进来断言确实生效。
# 它必须在下面生成内容清单之前运行：清单记的才是打过补丁的版本，老用户升级后才会被更新到这一版。
COPY src/guard/patch_companion_defaults.py /opt/vl/guard/patch_companion_defaults.py
RUN python -B /opt/vl/guard/patch_companion_defaults.py /opt/vl/plugins
# 内容清单：运行时据此判断插件目录里的组件是不是镜像里的版本。
# 顺带去掉入口脚本里可能混进的 CR（Windows 上检出或解压有时会把行尾换成 CRLF，
# 那样 shebang 会失效，容器直接起不来）。
RUN python /opt/vl/sync_plugins.py --manifest \
    && sed -i 's/\r$//' /opt/vl/entrypoint.sh \
    && chmod +x /opt/vl/entrypoint.sh

# 基础镜像只有 CMD（python main.py），没有 ENTRYPOINT。入口脚本先对齐捆绑的组件，再执行 CMD。
# CMD 必须在这里重写一遍：子镜像里一旦设置了 ENTRYPOINT，从基础镜像继承的 CMD 就会被清空
# （Docker 的既定行为），容器会变成空跑。升级基线时核对这里的 CMD 与新基础镜像一致：
#   docker image inspect <基础镜像> --format '{{json .Config.Cmd}}'
ENTRYPOINT ["/opt/vl/entrypoint.sh"]
CMD ["python", "main.py"]
ARG VL_BUILD_ID=development
LABEL org.virtual-lover.build-id=$VL_BUILD_ID
