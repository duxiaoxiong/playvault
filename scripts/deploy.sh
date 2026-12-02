#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
NAS_HOST="${NAS_HOST:-nas}"
REMOTE_DIR="${REMOTE_DIR:-/volume2/docker/ps5/playvault}"
HEALTH_URL="${HEALTH_URL:-http://127.0.0.1:19120/api/health}"
COMPOSE_FILE="docker-compose.yaml"
if [[ -f "${ROOT_DIR}/docker-compose.local.yaml" ]]; then
  COMPOSE_FILE="docker-compose.local.yaml"
fi

bash "${ROOT_DIR}/scripts/check_deploy_compat.sh" "${NAS_HOST}"

echo "==> Syncing PlayVault source to ${NAS_HOST}:${REMOTE_DIR}"
COPYFILE_DISABLE=1 tar -czf - \
  --exclude='.git' \
  --exclude='data' \
  --exclude='__pycache__' \
  --exclude='.pytest_cache' \
  --exclude='.venv' \
  --exclude='venv' \
  --exclude='.DS_Store' \
  --exclude='target' \
  --exclude='ps5upload-snapshot' \
  -C "${ROOT_DIR}" . | ssh "${NAS_HOST}" "
    mkdir -p '${REMOTE_DIR}/data' &&
    find '${REMOTE_DIR}' -mindepth 1 -maxdepth 1 ! -name 'data' -exec rm -rf {} + &&
    tar -xzf - -C '${REMOTE_DIR}'
  "

echo "==> Rebuilding and starting container on ${NAS_HOST}"
ssh "${NAS_HOST}" "cd '${REMOTE_DIR}' && docker compose -f '${COMPOSE_FILE}' up -d --build"

echo "==> Waiting for health check: ${HEALTH_URL}"
for i in $(seq 1 30); do
  if ssh "${NAS_HOST}" "curl -sf -m 5 '${HEALTH_URL}'"; then
    echo ""
    echo "==> PlayVault is healthy!"
    exit 0
  fi
  sleep 2
done

echo "Health check failed after 60s" >&2
ssh "${NAS_HOST}" "docker logs playvault --tail 50" >&2
exit 1
