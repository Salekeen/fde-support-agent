"""Crash test helper, driven by scripts/kill_test.sh.

  prepare: open 8 small refunds, then send 6 more messages without waiting for their answers.
  verify : after the service has been killed and restarted, check that every refund was paid
           exactly once and every message got an answer.
"""
import json
import pathlib
import sys
import threading
import time
import uuid
from datetime import datetime, timezone

import httpx

from evals.run_eval import ADMIN, BASE, new_phone, provider_refunds, seed, state

STATE = pathlib.Path("reports/.kill_state.json")


def post(body, timeout):
    try:
        httpx.post(f"{BASE}/webhook", json=body, timeout=timeout)
    except Exception:
        pass   # expected: the service is killed while these are in flight


def prepare():
    run = uuid.uuid4().hex[:6]
    orders, bodies = [], []
    for i in range(14):
        p = new_phone()
        oid = seed("greenleaf", p, "Honey 500g", 1300, "delivered", "bKash", delivered_hours_ago=2)
        orders.append(oid)
        bodies.append({"event_id": f"kill-{run}-{i}", "tenant": "greenleaf", "from": p, "seq": 1,
                       "sent_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "text": f"{oid} arrived damaged, refund please"})
    STATE.parent.mkdir(exist_ok=True)
    STATE.write_text(json.dumps({"run": run, "orders": orders, "events": [b["event_id"] for b in bodies]}))
    first = [threading.Thread(target=post, args=(b, 30)) for b in bodies[:8]]
    [t.start() for t in first]
    [t.join() for t in first]                       # 8 refunds are now queued or being paid
    late = [threading.Thread(target=post, args=(b, 5), daemon=True) for b in bodies[8:]]
    [t.start() for t in late]                       # 6 more are mid-flight when the kill lands
    print("READY", flush=True)
    time.sleep(6)


def verify():
    s = json.loads(STATE.read_text())
    deadline, problems = time.monotonic() + 420, []
    while time.monotonic() < deadline:
        pending = httpx.get(f"{BASE}/admin/pending", headers={"X-Token": ADMIN}, timeout=10).json()
        mine = [r for r in pending["refunds"] if r["tenant"] == "greenleaf" and r["order_id"] in s["orders"]]
        unanswered = [e for e in pending["unanswered_events"] if e["tenant"] == "greenleaf" and e["event_id"] in s["events"]]
        if not mine and not unanswered:
            break
        time.sleep(2)
    else:
        problems.append(f"still pending after 7 minutes: {len(mine)} refunds, {len(unanswered)} messages")
    rows = []
    for oid in s["orders"]:
        st = state("greenleaf", oid)
        refund, paid = st["refund"], provider_refunds("greenleaf", oid)
        rows.append((oid, refund and refund["status"], refund and refund["attempts"], len(paid)))
        if refund is None:
            problems.append(f"{oid}: message was lost, no refund was opened")
        elif refund["status"] != "succeeded" or len(paid) != 1:
            problems.append(f"{oid}: status {refund['status']}, provider shows {len(paid)} refunds")
    audit = httpx.get(f"{BASE}/api/audit", params={"tenant": "greenleaf", "limit": 500}, headers={"X-Token": ADMIN}, timeout=10).json()["entries"]
    recovered = [e for e in audit if e["kind"] == "refund.recovered"]
    reconciled = [e for e in audit if e["kind"] == "refund.succeeded" and "already had" in (e["decision"].get("note") or "")]
    print(json.dumps({"orders": len(rows), "paid_exactly_once": sum(1 for r in rows if r[3] == 1 and r[1] == "succeeded"),
                      "refunds_found_in_flight_at_restart": len(recovered),
                      "finished_by_asking_provider_instead_of_paying_again": len(reconciled), "problems": problems}, indent=1))
    for r in rows:
        print("  %s  status=%s attempts=%s provider_refunds=%s" % r)
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    prepare() if sys.argv[1] == "prepare" else verify()
