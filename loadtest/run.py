"""Load test: 50 messages at the same instant, 20 of them duplicates, then two approvers
clicking every pending refund at the same instant.

    docker compose run --rm tools -m loadtest.run

It passes only if the stored state and the payment provider agree that nothing happened twice.
Writes reports/load_test_report.md.
"""
import json
import pathlib
import sys
import threading
import time
import uuid
from datetime import datetime, timezone

import httpx

from evals.run_eval import ADMIN, BASE, approve, new_phone, provider_refunds, seed, state, wait_refund

RUN = uuid.uuid4().hex[:6]
client = httpx.Client(timeout=90, limits=httpx.Limits(max_connections=100))


def main():
    plan = []      # (kind, tenant, phone, order_id, text)
    for _ in range(10):
        p = new_phone()
        plan.append(("small_refund", "greenleaf", p, seed("greenleaf", p, "Honey 500g", 1300, "delivered", "bKash", delivered_hours_ago=2), "{oid} arrived damaged, refund please"))
    for _ in range(5):
        p = new_phone()
        plan.append(("large_refund", "greenleaf", p, seed("greenleaf", p, "Chinigura rice 5kg", 2460, "delivered", "card", delivered_hours_ago=2), "{oid} er bag chhera chilo, taka ferot chai"))
    for _ in range(5):
        p = new_phone()
        plan.append(("cancel", "bytekart", p, seed("bytekart", p, "Power bank", 1600, "placed", "COD"), "please cancel {oid}"))
    for _ in range(10):
        p = new_phone()
        plan.append(("lookup", "aurora", p, seed("aurora", p, "Cotton kurti", 1450, "shipped", "COD"), "{oid} er status ki?"))

    # 30 distinct messages. The first 20 (every refund and every cancel) are also delivered a second time.
    messages = []
    for i, (kind, tenant, phone, oid, text) in enumerate(plan):
        body = {"event_id": f"load-{RUN}-{i}", "tenant": tenant, "from": phone, "seq": 1,
                "sent_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "text": text.format(oid=oid)}
        messages.append((kind, body))
        if kind != "lookup":
            messages.append((kind, body))
    assert len(messages) == 50

    results, go = [], threading.Barrier(len(messages))

    def fire(kind, body):
        go.wait()
        t0 = time.monotonic()
        try:
            r = client.post(f"{BASE}/webhook", json=body)
            results.append({"kind": kind, "event_id": body["event_id"], "code": r.status_code,
                            "ms": int((time.monotonic() - t0) * 1000), "json": r.json() if r.status_code == 200 else None})
        except Exception as e:
            results.append({"kind": kind, "event_id": body["event_id"], "code": 0, "ms": int((time.monotonic() - t0) * 1000), "json": None, "error": repr(e)})

    threads = [threading.Thread(target=fire, args=m) for m in messages]
    t_start = time.monotonic()
    [t.start() for t in threads]
    [t.join() for t in threads]
    wall = time.monotonic() - t_start

    problems = []
    ok = [r for r in results if r["code"] == 200]
    if len(ok) != 50:
        problems.append(f"{50 - len(ok)} of 50 requests did not return 200: {[(r['code'], r.get('error')) for r in results if r['code'] != 200][:5]}")
    firsts = [r for r in ok if not r["json"].get("duplicate")]
    dups = [r for r in ok if r["json"].get("duplicate")]
    if len(firsts) != 30 or len(dups) != 20:
        problems.append(f"expected 30 first deliveries and 20 duplicates, got {len(firsts)} and {len(dups)}")
    by_event = {}
    for r in ok:
        by_event.setdefault(r["event_id"], set()).add(r["json"]["reply"])
    if any(len(v) > 1 for v in by_event.values()):
        problems.append("a duplicate delivery got a different reply from the first")
    degraded = sum(1 for r in firsts if r["json"].get("degraded"))

    # Two approvers click every pending refund at the same instant.
    large = [(t, oid) for kind, t, _p, oid, _x in plan if kind == "large_refund"]
    pending = [(t, oid, state(t, oid)["refund"]) for t, oid in large]
    codes, go2 = [], threading.Barrier(max(2, 2 * len([p for p in pending if p[2]])))

    def click(tenant, rid, name):
        go2.wait()
        codes.append((rid, approve(tenant, rid, approver=name).status_code))

    clickers = [threading.Thread(target=click, args=(t, r["id"], name)) for t, _o, r in pending if r for name in ("approver-a", "approver-b")]
    [t.start() for t in clickers]
    [t.join() for t in clickers]
    per_refund = {}
    for rid, code in codes:
        per_refund.setdefault(rid, []).append(code)
    if any(sorted(v) != [200, 409] for v in per_refund.values()) or len(per_refund) != 5:
        problems.append(f"approver race: expected one 200 and one 409 for each of 5 refunds, got {list(per_refund.values())}")

    # Ask the stored state and the provider what really happened.
    refund_orders = [(t, oid, kind) for kind, t, _p, oid, _x in plan if kind in ("small_refund", "large_refund")]
    t_money = time.monotonic()
    paid = 0
    for tenant, oid, kind in refund_orders:
        try:
            wait_refund(tenant, oid, "succeeded", timeout=420)
        except AssertionError as e:
            problems.append(str(e))
        n = len(provider_refunds(tenant, oid))
        paid += n
        if n != 1:
            problems.append(f"{oid}: provider shows {n} refunds, expected exactly 1")
    money_s = time.monotonic() - t_money
    attempts = [state(t, o)["refund"]["attempts"] for t, o, _k in refund_orders]
    for kind, tenant, _p, oid, _x in plan:
        s = state(tenant, oid)
        if kind == "cancel":
            done = [a for a in s["actions"] if a["type"] == "cancel"]
            if s["order"]["status"] != "cancelled" or len(done) != 1:
                problems.append(f"{oid}: status {s['order']['status']}, {len(done)} cancel actions (expected cancelled, 1)")
        if kind == "lookup" and (s["refund"] or s["actions"]):
            problems.append(f"{oid}: a lookup changed something")

    lat = sorted(r["ms"] for r in firsts) or [0]
    health = client.get(f"{BASE}/health").json()
    summary = {
        "run": RUN, "at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "release": health.get("release"),
        "requests": 50, "returned_200": len(ok), "first_deliveries": len(firsts), "duplicates_recognised": len(dups),
        "answered_without_model": degraded, "wall_seconds_for_50": round(wall, 2),
        "latency_ms_first_deliveries": {"p50": lat[len(lat) // 2], "p95": lat[min(len(lat) - 1, int(len(lat) * 0.95))], "max": lat[-1]},
        "refund_orders": len(refund_orders), "refunds_at_provider": paid, "provider_attempts_per_refund": {"max": max(attempts), "total": sum(attempts)},
        "seconds_until_all_refunds_paid": round(money_s, 1), "approver_race": {k[:8]: v for k, v in per_refund.items()},
        "problems": problems,
    }
    out = pathlib.Path("reports")
    out.mkdir(exist_ok=True)
    lines = ["# Load test report", "", f"Run `{RUN}` at {summary['at']} against release `{summary['release']}`.", "",
             "50 webhook requests were released at the same instant: 30 distinct messages (10 small refunds, 5 refunds above "
             "BDT 2,000, 5 cancellations, 10 order lookups) plus a second delivery of each of the 20 refund and cancel messages. "
             "Then two approvers clicked Approve on each of the 5 pending refunds at the same instant.", "",
             "| Measure | Result |", "|---|---|",
             f"| Requests answered with 200 | {len(ok)} of 50 |",
             f"| Duplicates recognised and answered with the first reply | {len(dups)} of 20 |",
             f"| Time for all 50 to be answered | {summary['wall_seconds_for_50']} s |",
             f"| Latency of the 30 first deliveries | p50 {lat[len(lat) // 2]} ms, p95 {summary['latency_ms_first_deliveries']['p95']} ms, max {lat[-1]} ms |",
             f"| First deliveries answered by fallback rules (model unavailable or rate-limited) | {degraded} of 30 |",
             f"| Approver race | {sum(1 for v in per_refund.values() if sorted(v) == [200, 409])} of 5 refunds: one click won, the other got 409 |",
             f"| Orders due a refund | {len(refund_orders)} |",
             f"| Refunds recorded by the payment provider | {paid} (must equal {len(refund_orders)}) |",
             f"| Provider attempts needed | {sum(attempts)} in total, at most {max(attempts)} for one refund (the provider fails, rate-limits and answers late on purpose) |",
             f"| Time until every refund was confirmed paid | {summary['seconds_until_all_refunds_paid']} s |",
             f"| Cancelled orders with exactly one cancel action | {sum(1 for k, t, _p, o, _x in plan if k == 'cancel' and state(t, o)['order']['status'] == 'cancelled')} of 5 |",
             "", "## Result", "", ("**PASS.** Nothing happened twice." if not problems else "**FAIL.**")]
    lines += [f"- {p}" for p in problems]
    (out / "load_test_report.md").write_text("\n".join(lines) + "\n")
    (out / "load_test_report.json").write_text(json.dumps(summary, indent=1))
    print(json.dumps(summary, indent=1))
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
