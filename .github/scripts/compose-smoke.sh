#!/usr/bin/env bash
set -euo pipefail

# Only run on a disposable GitHub-hosted Linux VM, never against a work machine's engine.
[[ ${GITHUB_ACTIONS:-} == true && ${RUNNER_ENVIRONMENT:-} == github-hosted && ${RUNNER_OS:-} == Linux ]]
[[ ${GITHUB_SHA:-} =~ ^[a-f0-9]{40}$ && $(git rev-parse HEAD) == "$GITHUB_SHA" ]]
[[ -z $(git --no-optional-locks status --porcelain --untracked-files=no) ]]
[[ $(docker context show) == default && -z ${DOCKER_HOST:-} && -z ${DOCKER_CONTEXT:-} ]]
[[ $(docker info --format '{{.OSType}}/{{.Architecture}}') =~ ^linux/(x86_64|amd64)$ ]]

source_root=$PWD
scratch=$(mktemp -d "$RUNNER_TEMP/vl-compose.XXXXXXXX")
work=$scratch/project
slug=${scratch##*.}
project=vl-smoke-${slug,,}
mkdir "$work"
git archive --format=tar "$GITHUB_SHA" | tar -x -C "$work"
cd "$work"
[[ ! -e data && ! -e backups && ! -e .env && ! -e vendor/verified ]]
python "$source_root/scripts/check_plugins.py" --runtime-only --bundle "$source_root/vendor/verified"
cp -R "$source_root/vendor/verified" vendor/verified
python scripts/check_plugins.py --runtime-only

export COMPOSE_PROJECT_NAME=$project VL_PROJECT_OWNER=$project VL_BUILD_ID="$GITHUB_SHA-$slug"
ASTRBOT_IMAGE=$(python -c 'import json; print("docker.io/" + json.load(open("docs/upstream-versions.json"))["astrbot"]["pinned_image"])')
export ASTRBOT_IMAGE PIP_INDEX=https://pypi.org/simple VL_CONSOLE_PORT=8080
unset PYTHON_IMAGE NAPCAT_IMAGE
unset COMPOSE_PROFILES COMPOSE_FILE COMPOSE_ENV_FILES COMPOSE_REMOVE_ORPHANS DOCKER_DEFAULT_PLATFORM
[[ -z $(docker ps -aq --filter "label=com.docker.compose.project=$project") ]]
[[ -z $(docker volume ls -q --filter "label=com.docker.compose.project=$project") ]]
for service in tools astrbot console office; do
  [[ -z $(docker image ls -q "$project-$service") ]]
done

# Remove host publication and runtime egress. Builds still use the pinned public registries.
cat > "$scratch/isolated.yml" <<'YAML'
services:
  console:
    ports: !reset []
networks:
  vl-nerve:
    internal: true
YAML
dc=(docker compose --env-file .env.example --project-directory "$work" -p "$project" -f docker-compose.yml -f "$scratch/isolated.yml")
cleanup() {
  local rc=$?
  if (( rc )); then
    "${dc[@]}" ps --all || true
  fi
  "${dc[@]}" --profile tools down --volumes --timeout 15 || exit 1
  exit "$rc"
}
trap cleanup EXIT

"${dc[@]}" --profile tools config --no-env-resolution --format json > "$scratch/compose.json"
python - "$scratch/compose.json" "$work" <<'PY'
import json
import sys
from pathlib import Path

cfg = json.loads(Path(sys.argv[1]).read_text())
allowed = {Path(sys.argv[2], "data").resolve(), Path(sys.argv[2], "backups").resolve()}
assert all(net.get("internal") is True for net in cfg["networks"].values())
assert not any(svc.get("ports") for svc in cfg["services"].values())
for svc in cfg["services"].values():
    for mount in svc.get("volumes", []):
        if mount["type"] == "bind":
            assert any(Path(mount["source"]).resolve().is_relative_to(p) for p in allowed)
PY

"${dc[@]}" --profile tools build --no-cache --pull tools astrbot console office
for service in tools astrbot console office; do
  [[ $(docker image inspect --format '{{index .Config.Labels "org.virtual-lover.build-id"}}' "$project-$service") == "$VL_BUILD_ID" ]]
done

# The Python containers have no DAC override. Give their UID ownership of the fixtures;
# the host Compose client only needs traversal and read access to the synthetic env file.
fixture="$scratch/office-smoke.txt"
printf 'synthetic-office-document\n' > "$fixture"
sudo -n install -d -o 0 -g "$(id -g)" -m 0710 -- "$work/data"
sudo -n install -d -o 0 -g 0 -m 0700 -- "$work/backups" "$work/data/office"
sudo -n install -o 0 -g 0 -m 0600 -- "$fixture" "$work/data/office/smoke.txt"
"${dc[@]}" run --rm --no-deps -T -e PYTHONIOENCODING=utf-8 tools bootstrap.py
sudo -n chgrp -- "$(id -g)" "$work/data/config/astrbot.env"
sudo -n chmod 0640 -- "$work/data/config/astrbot.env"
[[ -r "$work/data/config/astrbot.env" ]]
"${dc[@]}" run --rm --no-deps -T startup-check
# No NapCat container, credentials, model keys or real accounts.
"${dc[@]}" up -d --no-build --pull never --wait --wait-timeout 360 startup-check astrbot office console
[[ -z $("${dc[@]}" ps --all -q heart) ]]
for service in astrbot console office; do
  container=$("${dc[@]}" ps -q "$service")
  [[ $container =~ ^[a-f0-9]{12,64}$ ]]
  [[ $(docker inspect --format '{{.Image}} {{.State.Health.Status}}' "$container") == "$(docker image inspect --format '{{.Id}}' "$project-$service") healthy" ]]
done
"${dc[@]}" exec -T console python -I - "$VL_BUILD_ID" < .github/scripts/compose-smoke.py
"${dc[@]}" stop console astrbot office
[[ -z $("${dc[@]}" ps --status running -q) ]]
"${dc[@]}" run --rm --no-deps -T -e PYTHONIOENCODING=utf-8 -e VL_COMPOSE_SMOKE=synthetic-v1 tools - < .github/scripts/backup-smoke.py

# Record the fixed NapCat image metadata without ever creating its container.
"${dc[@]}" pull heart
heart=$("${dc[@]}" config --images | awk '/napcat-docker@sha256:/ {print}')
[[ $heart =~ ^docker\.io/mlikiowa/napcat-docker@sha256:[a-f0-9]{64}$ ]]
docker image inspect --format '{{.Id}} {{.Os}}/{{.Architecture}} {{json .Config.Entrypoint}} {{json .Config.Cmd}} {{json .Config.WorkingDir}} {{json .Config.User}}' "$heart"
[[ $(docker image inspect --format '{{.Os}}/{{.Architecture}}' "$heart") == linux/amd64 ]]
