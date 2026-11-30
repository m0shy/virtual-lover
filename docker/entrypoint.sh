#!/bin/sh
# 每次启动先做两件事：把镜像里捆绑的组件对齐到插件目录；确认 QQ 收发守卫还在。然后交还给镜像原本的启动命令。
# 基础镜像只有 CMD（python main.py），没有 ENTRYPOINT；本镜像把同一条 CMD 重写在 Dockerfile 里
# （设置 ENTRYPOINT 会清空继承来的 CMD）。所以这里的 "$@" 就是它，或者 run 时给的命令。
if [ -e /vl/restore-status/.vl-restore-in-progress ] || [ -L /vl/restore-status/.vl-restore-in-progress ]; then
  echo '[Virtual-lover] Restore interrupted; do not start until data has been reviewed.' >&2
  exit 1
fi
if ! python -B /opt/vl/startup_policy.py --astrbot-runtime /AstrBot/data; then
  echo '[Virtual-lover] AstrBot runtime configuration failed validation.' >&2
  exit 1
fi
if ! python -B /opt/vl/sync_plugins.py; then
  echo '[Virtual-lover] Plugin verification failed; AstrBot will not start.' >&2
  exit 1
fi

# 守卫是追加在 aiocqhttp 包里的。有插件在运行时把 aiocqhttp 重装过，守卫就没了；发现不了的话，
# 她会在毫无防护的情况下照常收发。所以这一步宁可不起：退出码非 0，并在日志里说清楚怎么修。
# 三个挂钩点都要在：入站口、反向连接的出站口、HTTP 那条出站的路（和 vl_guard 插件的自检是同一口径）。
# 2>/dev/null：import 失败时的 traceback 对用户没有用，只留下面那句人话。
if ! python -c "import aiocqhttp, aiocqhttp.api_impl as a; assert getattr(aiocqhttp.CQHttp._handle_event, '__vl_guard__', False) and getattr(a.WebSocketReverseApi.call_action, '__vl_guard__', False) and getattr(a.HttpApi.call_action, '__vl_guard__', False)" 2>/dev/null; then
  echo "[Virtual-lover] [X] QQ 安全守卫不在了，管家不启动。保留镜像和插件卷，核对构建身份及依赖；不要通过禁用守卫或反复重装排障。" >&2
  exit 1
fi
exec "$@"
