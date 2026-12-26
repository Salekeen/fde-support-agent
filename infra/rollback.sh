#!/usr/bin/env bash
# Runs ON the instance.   ./rollback.sh            -> the release that was live before the current one
#                         ./rollback.sh <image>    -> a specific image
# The database is not rolled back: schema changes are additive, so an older release runs on a newer schema.
set -euo pipefail
cd /opt/agent
if [ $# -ge 1 ]; then exec ./deploy.sh "$1" "rollback-to-${1##*:}"; fi
[ -f .previous ] || { echo "No previous release recorded." >&2; exit 1; }
. ./.previous
exec ./deploy.sh "$IMAGE" "$RELEASE"
