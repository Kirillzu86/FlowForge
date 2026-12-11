#!/usr/bin/env bash
set -euo pipefail

SHA="${1:?Usage: ./deploy/deploy.sh <sha>}"
COMPOSE_FILE="${COMPOSE_FILE:-docker-compose.prod.yml}"
BACKUP_DIR="${BACKUP_DIR:-./backups}"
STATE_FILE="${STATE_FILE:-.last_deploy_sha}"
HEALTHCHECK_URL="${HEALTHCHECK_URL:-http://localhost:8000/api/health/}"
POSTGRES_DB="${POSTGRES_DB:-flowforge}"
POSTGRES_USER="${POSTGRES_USER:-flowforge_user}"
PREV_SHA=""

if [[ -f "$STATE_FILE" ]]; then
  PREV_SHA="$(cat "$STATE_FILE")"
fi

alert() {
  local msg="$1"
  echo "[ALERT] $msg" >&2
  if [[ -n "${ALERT_WEBHOOK_URL:-}" ]]; then
    curl -fsS -X POST -H "Content-Type: application/json" \
      -d "{\"text\": \"FlowForge deploy alert: ${msg}\"}" \
      "$ALERT_WEBHOOK_URL" || true
  fi
}

rollback() {
  echo "[ROLLBACK] Healthcheck failed for SHA=$SHA"
  if [[ -n "$PREV_SHA" ]]; then
    echo "[ROLLBACK] Restoring previous release IMAGE_TAG=$PREV_SHA..."
    IMAGE_TAG="$PREV_SHA" docker compose -f "$COMPOSE_FILE" up -d
    alert "Deploy of $SHA failed; rolled back to $PREV_SHA."
  else
    alert "Deploy of $SHA failed; no PREV_SHA available for rollback."
  fi
  exit 1
}

echo "[1/6] Creating PostgreSQL backup..."
mkdir -p "$BACKUP_DIR"
BACKUP_FILE="${BACKUP_DIR}/db_$(date +%Y%m%d_%H%M%S).sql"
docker compose -f "$COMPOSE_FILE" exec -T postgres \
  pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" > "$BACKUP_FILE"
echo "Backup saved to $BACKUP_FILE"

echo "[2/6] Pulling images with tag IMAGE_TAG=$SHA..."
IMAGE_TAG="$SHA" docker compose -f "$COMPOSE_FILE" pull backend celery_worker frontend

echo "[3/6] Running expand database migrations..."
IMAGE_TAG="$SHA" docker compose -f "$COMPOSE_FILE" run --rm backend python manage.py migrate --noinput

echo "[4/6] Starting new containers..."
IMAGE_TAG="$SHA" docker compose -f "$COMPOSE_FILE" up -d

echo "[5/6] Verifying /api/health/ (10 attempts)..."
HEALTHY=false
for attempt in $(seq 1 10); do
  if docker compose -f "$COMPOSE_FILE" exec -T backend python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/api/health/', timeout=3)" >/dev/null 2>&1; then
    echo "Healthcheck passed on attempt $attempt/10"
    HEALTHY=true
    break
  fi
  echo "Attempt $attempt/10 failed; retrying in 3s..."
  sleep 3
done

if [[ "$HEALTHY" != "true" ]]; then
  rollback
fi

echo "[6/6] Release $SHA verified! Recording state and pruning old images..."
echo "$SHA" > "$STATE_FILE"
docker image prune -f
echo "Deploy complete: $SHA"
