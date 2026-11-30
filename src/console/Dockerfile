# 统一控制台镜像（FastAPI 后端 + 已构建好的前端）。
# 构建上下文是仓库根，Dockerfile.dockerignore 约束输入。
# 开发前端不需要 Docker：在 src/console/web 下 npm run build，产物进 web/dist 即可。
ARG BASE=docker.io/library/python@sha256:807598ca5fc229ee3c3df79960185d05138befcd43ebc337d0a0ac3d19612285
FROM ${BASE}

ENV PYTHONUNBUFFERED=1 TZ=Asia/Shanghai

ARG PIP_INDEX=https://pypi.org/simple
COPY src/console/requirements.lock /tmp/requirements.lock
RUN pip --isolated install --no-cache-dir --progress-bar off --only-binary=:all: --require-hashes \
      -i "${PIP_INDEX}" -r /tmp/requirements.lock && pip check && rm /tmp/requirements.lock

WORKDIR /srv/src/console
COPY src/console/server.py src/console/security.py src/console/templates.py src/console/extras.py src/console/guard_probe.py src/console/schemas.py src/console/jobs.py src/console/office_api.py src/console/VERSION src/console/upstream-versions.json scripts/model_policy.py ./
COPY src/console/web/dist ./web/dist
ARG VL_BUILD_ID=development
ENV VL_BUILD_ID=$VL_BUILD_ID
LABEL org.virtual-lover.build-id=$VL_BUILD_ID

EXPOSE 8080

# --no-access-log：访问日志会绕过 Docker 的日志轮转直接写文件，8 秒一次的状态轮询能把日志撑爆。
# 出错与启动日志仍然会写（挂载到宿主机 data/logs/console.log，诊断屏读的就是它）。
# 必须用 exec 启动：否则 1 号进程是 sh，它不把停止信号转交给 uvicorn，容器每次停止都是到宽限期被强杀。
CMD ["sh", "-c", "m=/vl/restore-status/.vl-restore-in-progress; if [ -e \"$m\" ] || [ -L \"$m\" ]; then echo 'Restore interrupted; refusing startup' >&2; exit 1; fi; exec python -m uvicorn --app-dir /srv/src console.server:app --host 0.0.0.0 --port 8080 --no-access-log --no-proxy-headers --ws none >> /srv/data/logs/console.log 2>&1"]
