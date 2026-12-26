"""Refunds: the only place money moves.

Four independent protections against paying twice:
  1. UNIQUE (tenant, order_id) in the database: a second refund row for an order cannot exist.
  2. A refund row is written and committed BEFORE the provider is called, so a crash can
     never leave money sent with no record of the attempt.
  3. Every call for a refund carries the same Idempotency-Key (the refund's id), so the
     provider returns the first result instead of paying again.
  4. Before every call we ask the provider whether a refund for the order already exists.

A timeout is treated as "unknown", never as "failed": the provider may have paid and answered late.
"""
import logging
import random
import threading

import httpx

from . import config, db
from .replies import detect_language, say

log = logging.getLogger("refunds")
OPEN = ("pending_approval", "approved", "processing")
stop = threading.Event()


def find(cur, tenant, order_id):
    cur.execute("SELECT * FROM refunds WHERE tenant = %s AND order_id = %s", (tenant, order_id))
    return cur.fetchone()


def create(cur, ev, order, reason, approval_reasons, policy_version):
    """Open a refund for an order, or return the one that already exists. Returns (row, created)."""
    status = "pending_approval" if approval_reasons else "approved"
    decided_by = None if approval_reasons else f"rule:auto-refund<=BDT{config.AUTO_REFUND_LIMIT_BDT}"
    cur.execute(
        "INSERT INTO refunds (tenant, order_id, amount_bdt, status, reason, approval_reasons, event_id, sender,"
        " policy_version, decided_by, decided_at) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s, CASE WHEN %s THEN now() END)"
        " ON CONFLICT (tenant, order_id) DO NOTHING RETURNING *",
        (order["tenant"], order["order_id"], order["total_bdt"], status, reason, db.Jsonb(approval_reasons),
         ev["event_id"], ev["sender"], policy_version, decided_by, decided_by is not None))
    row = cur.fetchone()
    if row is None:
        return find(cur, order["tenant"], order["order_id"]), False
    db.audit(cur, order["tenant"], decided_by or "rule:needs-approval", "refund.opened", str(row["id"]),
             {"order_id": order["order_id"], "order_total_bdt": order["total_bdt"], "order_status": order["status"],
              "payment": order["payment"], "event_id": ev["event_id"], "reason": reason},
             {"status": status, "amount_bdt": order["total_bdt"], "approval_reasons": approval_reasons}, policy_version)
    return row, True


def decide(tenant, refund_id, approve, approver, note=""):
    """A human approves or rejects. The WHERE clause lets exactly one click win; the other gets None."""
    with db.tx() as cur:
        cur.execute(
            "UPDATE refunds SET status = %s, decided_by = %s, decided_at = now(), next_attempt_at = now(), updated_at = now()"
            " WHERE id = %s AND tenant = %s AND status = 'pending_approval' RETURNING *",
            ("approved" if approve else "rejected", f"human:{approver}", refund_id, tenant))
        row = cur.fetchone()
        if row is None:
            cur.execute("SELECT * FROM refunds WHERE id = %s AND tenant = %s", (refund_id, tenant))
            return None, cur.fetchone()
        db.audit(cur, tenant, f"human:{approver}", "refund.approved" if approve else "refund.rejected", str(row["id"]),
                 {"order_id": row["order_id"], "amount_bdt": row["amount_bdt"], "approval_reasons": row["approval_reasons"],
                  "note": note}, {"status": row["status"]}, row["policy_version"])
        if not approve:
            _notify(cur, row, "refund_rejected")
        return row, row


def _notify(cur, refund, key):
    cur.execute("SELECT text FROM events WHERE tenant = %s AND event_id = %s", (refund["tenant"], refund["event_id"]))
    ev = cur.fetchone()
    lang = detect_language(ev["text"]) if ev else "en"
    text = say(key, lang, order_id=refund["order_id"], amount=f"{refund['amount_bdt']:,}")
    cur.execute("INSERT INTO outbox (tenant, sender, text, ref) VALUES (%s,%s,%s,%s)",
                (refund["tenant"], refund["sender"], text, str(refund["id"])))


# --------------------------------------------------------------------------- provider

def provider_lookup(tenant, order_id):
    r = httpx.get(f"{config.PAYMENTS_URL}/refunds", params={"tenant": tenant, "order_id": order_id}, timeout=5)
    r.raise_for_status()
    return r.json()["refunds"]


def provider_refund(refund):
    return httpx.post(f"{config.PAYMENTS_URL}/refund",
                      json={"tenant": refund["tenant"], "order_id": refund["order_id"], "amount_bdt": refund["amount_bdt"]},
                      headers={"Idempotency-Key": f"refund-{refund['id']}"}, timeout=config.PAYMENT_TIMEOUT_S)


# --------------------------------------------------------------------------- worker

def _claim():
    """Take one refund that is ready, or one whose previous worker went silent (its lease ran out)."""
    with db.tx() as cur:
        cur.execute(
            "UPDATE refunds SET status = 'processing', attempts = attempts + 1, updated_at = now(),"
            " lease_until = now() + make_interval(secs => %s) WHERE id = ("
            "   SELECT id FROM refunds WHERE (status = 'approved' AND next_attempt_at <= now())"
            "      OR (status = 'processing' AND lease_until < now())"
            "   ORDER BY next_attempt_at LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING *", (config.REFUND_LEASE_S,))
        return cur.fetchone()


def _finish(refund, status, actor_note, provider_refund_id=None, error=None, notify=None):
    with db.tx() as cur:
        cur.execute("UPDATE refunds SET status = %s, provider_refund_id = coalesce(%s, provider_refund_id), last_error = %s,"
                    " lease_until = NULL, updated_at = now() WHERE id = %s AND status = 'processing' RETURNING id",
                    (status, provider_refund_id, error, refund["id"]))
        if cur.fetchone() is None:
            return
        db.audit(cur, refund["tenant"], "worker:refunds", f"refund.{status}", str(refund["id"]),
                 {"order_id": refund["order_id"], "amount_bdt": refund["amount_bdt"], "attempt": refund["attempts"],
                  "approved_by": refund["decided_by"]},
                 {"status": status, "provider_refund_id": provider_refund_id, "note": actor_note, "error": error},
                 refund["policy_version"])
        if notify:
            _notify(cur, refund, notify)


def _retry_later(refund, error):
    if refund["attempts"] >= config.REFUND_MAX_ATTEMPTS:
        _finish(refund, "needs_attention", "gave up after repeated provider failures; a human must look",
                error=error, notify="refund_delayed")
        return
    delay = min(60, 2 ** refund["attempts"]) * (0.5 + random.random())
    with db.tx() as cur:
        cur.execute("UPDATE refunds SET status = 'approved', last_error = %s, lease_until = NULL, updated_at = now(),"
                    " next_attempt_at = now() + make_interval(secs => %s) WHERE id = %s AND status = 'processing'",
                    (error, delay, refund["id"]))
    log.info("refund %s attempt %s: %s; retry in %.1fs", refund["id"], refund["attempts"], error, delay)


def process_one(refund):
    tenant, order_id = refund["tenant"], refund["order_id"]
    # Ask first. This is what makes a crash or a timeout on the previous attempt harmless.
    try:
        already = provider_lookup(tenant, order_id)
    except Exception as e:
        return _retry_later(refund, f"lookup failed: {type(e).__name__}")
    if already:
        if len(already) > 1 or already[0]["amount_bdt"] != refund["amount_bdt"]:
            return _finish(refund, "needs_attention", "provider shows an unexpected refund for this order",
                           error=f"provider has {len(already)} refund(s): {already}", notify="refund_delayed")
        return _finish(refund, "succeeded", "provider already had this refund (an earlier attempt got through)",
                       provider_refund_id=already[0]["refund_id"], notify="refund_sent")
    try:
        r = provider_refund(refund)
    except httpx.TimeoutException:
        return _retry_later(refund, "timeout: outcome unknown, will ask the provider before trying again")
    except Exception as e:
        return _retry_later(refund, f"network error: {type(e).__name__}")
    if r.status_code == 200:
        return _finish(refund, "succeeded", "provider confirmed", provider_refund_id=r.json().get("refund_id"),
                       notify="refund_sent")
    if r.status_code in (429, 500, 502, 503, 504):
        return _retry_later(refund, f"provider answered {r.status_code}")
    # 400, 409 or anything unexpected: retrying the same request will not help.
    _finish(refund, "needs_attention", "provider refused the request", error=f"{r.status_code}: {r.text[:200]}",
            notify="refund_delayed")


def worker_loop():
    while not stop.is_set():
        try:
            refund = _claim()
            if refund is None:
                stop.wait(0.5)
                continue
            process_one(refund)
        except Exception:
            log.exception("refund worker error")
            stop.wait(2)


def pending_summary():
    with db.tx() as cur:
        cur.execute("SELECT status, count(*) AS n FROM refunds GROUP BY status")
        by_status = {r["status"]: r["n"] for r in cur.fetchall()}
        cur.execute("SELECT count(*) AS n FROM refunds WHERE status = 'processing' AND lease_until < now()")
        interrupted = cur.fetchone()["n"]
        cur.execute("SELECT count(*) AS n FROM events WHERE status = 'received'")
        unanswered = cur.fetchone()["n"]
    return {"refunds_by_status": by_status, "refunds_interrupted": interrupted, "events_unanswered": unanswered}
