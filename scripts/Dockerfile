# 维护命令镜像：只装 Python 标准库 + scripts/ 下的维护脚本。构建上下文就是 scripts/ 本身。
ARG BASE=docker.io/library/python@sha256:807598ca5fc229ee3c3df79960185d05138befcd43ebc337d0a0ac3d19612285
FROM ${BASE}

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
# 备份加密（backup.py create --encrypt）需要。
ARG PIP_INDEX=https://pypi.org/simple
COPY requirements.lock /tmp/requirements.lock
RUN pip --isolated install --no-cache-dir --progress-bar off --only-binary=:all: --require-hashes \
      -i "${PIP_INDEX}" -r /tmp/requirements.lock && pip check && rm /tmp/requirements.lock
WORKDIR /vl/scripts
COPY backup.py bootstrap.py startup_policy.py model_policy.py ./
ARG VL_BUILD_ID=development
LABEL org.virtual-lover.build-id=$VL_BUILD_ID

# 用法：docker compose run --rm --no-deps -T tools <脚本名> [参数]
ENTRYPOINT ["python"]
