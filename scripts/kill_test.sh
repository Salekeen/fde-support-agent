#!/usr/bin/env bash
# Crash test: kill the service (SIGKILL, no clean shutdown) while refunds are being paid and
# messages are being processed, restart it, and prove nothing was lost or paid twice.
#   ./scripts/kill_test.sh        (the stack must be running: docker compose up -d --wait)
set -euo pipefail
cd "$(dirname "$0")/.."
OUT=reports/kill_test_report.md
mkdir -p reports
q() { docker compose exec -T db psql -U agent -d agent -At -c "$1"; }

echo "1. Opening refunds and sending messages..."
docker compose run --rm tools -m loadtest.kill_test prepare 2>/dev/null | grep -q READY &
PREP=$!
# wait until the helper has its 8 refunds queued and has just fired the 6 late messages
until [ "$(q "select count(*) from events where event_id like 'kill-%' and received_at > now() - interval '2 minutes'")" -ge 12 ]; do sleep 0.1; done
echo "2. Killing the service with SIGKILL"
docker compose kill -s SIGKILL app >/dev/null 2>&1
KILLED_AT=$(date -u +%Y-%m-%dT%H:%M:%SZ)
wait $PREP || true
AT_KILL_REFUNDS=$(q "select coalesce(string_agg(status || '=' || n, ', '), 'none') from (select status, count(*) n from refunds where event_id like 'kill-%' and created_at > now() - interval '2 minutes' group by status order by status) s")
AT_KILL_EVENTS=$(q "select count(*) from events where status = 'received' and event_id like 'kill-%'")
echo "   state left behind: refunds [$AT_KILL_REFUNDS], messages registered but unanswered: $AT_KILL_EVENTS"
echo "3. Restarting"
docker compose up -d --wait app >/dev/null 2>&1
docker compose logs --since 30s app 2>&1 | grep -E "in flight|recovering|startup recovery" | sed 's/^/   /' || true
echo "4. Waiting for everything to finish, then asking the provider what was really paid"
set +e
RESULT=$(docker compose run --rm tools -m loadtest.kill_test verify 2>/dev/null)
CODE=$?
set -e
echo "$RESULT"
{
  echo "# Crash test report"; echo
  echo "Service killed with SIGKILL at $KILLED_AT while 14 refund requests were in progress, then restarted."; echo
  echo "| At the moment of the kill | |"; echo "|---|---|"
  echo "| Refund rows by status | $AT_KILL_REFUNDS |"
  echo "| Messages registered but not yet answered | $AT_KILL_EVENTS |"; echo
  echo "## After restart"; echo; echo '```'; echo "$RESULT"; echo '```'; echo
  if [ $CODE -eq 0 ]; then echo "**PASS.** Every order was refunded exactly once and every message was answered."; else echo "**FAIL.**"; fi
} > "$OUT"
echo "Report: $OUT"
exit $CODE
