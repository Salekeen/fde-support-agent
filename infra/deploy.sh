#!/usr/bin/env bash
# Runs ON the instance, in /opt/agent.   ./deploy.sh <image> [release-name]
# Starts the new image, waits for it to report healthy, and puts the previous image back if it does not.
set -euo pipefail
cd /opt/agent
NEW_IMAGE="$1"; NEW_RELEASE="${2:-$1}"
PREV_IMAGE=""; PREV_RELEASE=""
if [ -f .release ]; then . ./.release; PREV_IMAGE="${IMAGE:-}"; PREV_RELEASE="${RELEASE:-}"; fi

start() {   # start <image> <release>
  printf 'IMAGE=%s\nRELEASE=%s\n' "$1" "$2" > .release
  set -a; . ./.env; . ./.release; set +a
  docker compose -f docker-compose.prod.yml pull -q app || true
  docker compose -f docker-compose.prod.yml up -d --remove-orphans
  for _ in $(seq 1 40); do
    if docker compose -f docker-compose.prod.yml exec -T app python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')" 2>/dev/null; then return 0; fi
    sleep 3
  done
  return 1
}

if start "$NEW_IMAGE" "$NEW_RELEASE"; then
  if [ -n "$PREV_IMAGE" ] && [ "$PREV_IMAGE" != "$NEW_IMAGE" ]; then printf 'IMAGE=%s\nRELEASE=%s\n' "$PREV_IMAGE" "$PREV_RELEASE" > .previous; fi
  echo "DEPLOYED $NEW_RELEASE"
  exit 0
fi
echo "New release $NEW_RELEASE did not become healthy." >&2
docker compose -f docker-compose.prod.yml logs --tail 40 app >&2 || true
if [ -n "$PREV_IMAGE" ]; then
  echo "Rolling back to $PREV_RELEASE" >&2
  start "$PREV_IMAGE" "$PREV_RELEASE" && echo "ROLLED BACK to $PREV_RELEASE" >&2
fi
exit 1
