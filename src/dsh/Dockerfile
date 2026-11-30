ARG BASE=docker.io/library/python@sha256:807598ca5fc229ee3c3df79960185d05138befcd43ebc337d0a0ac3d19612285
FROM ${BASE}
WORKDIR /opt/vl
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY bridge.py office_core.py ./
ENTRYPOINT ["python", "-E", "-s", "-B", "/opt/vl/bridge.py"]
ARG VL_BUILD_ID=development
LABEL org.virtual-lover.build-id=$VL_BUILD_ID
