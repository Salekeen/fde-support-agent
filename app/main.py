"""HTTP layer. Thin on purpose: it checks the request and who is asking, then calls agent/refunds/policies."""
import hmac
import json
import logging
import pathlib
import threading
from contextlib import asynccontextmanager
from datetime import date, datetime
from typing import Optional

import anyio
from fastapi import FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, Field

from . import agent, config, db, llm, policies, refunds
from .orders_clean import clean, load_csv, normalize_phone

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
log = logging.getLogger("main")


def seed_orders_if_empty():
    with db.tx() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(4243)")
        cur.execute("SELECT count(*) AS n FROM orders")
        if cur.fetchone()["n"]:
            return
        orders, report = clean(load_csv(pathlib.Path(config.DATA_DIR) / "orders.csv"))
        for o in orders:
            cur.execute("INSERT INTO orders (tenant, order_id, phone, item, qty, total_bdt, order_date, status, payment, flags)"
                        " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                        (o["tenant"], o["order_id"], o["phone"], o["item"], o["qty"], o["total_bdt"], o["order_date"],
                         o["status"], o["payment"], db.Jsonb(o["flags"])))
        cur.execute("INSERT INTO kv (key, value) VALUES ('orders_report', %s) ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value",
                    (db.Jsonb(report),))
        log.info("loaded %s orders: %s", len(orders), report["summary"])


def recover_after_restart():
    """Anything that was in flight when the process died is picked up now, not after a timeout."""
    with db.tx() as cur:
        cur.execute("UPDATE refunds SET lease_until = now() WHERE status = 'processing' RETURNING id, tenant, order_id")
        for r in cur.fetchall():
            db.audit(cur, r["tenant"], "system:startup", "refund.recovered", str(r["id"]),
                     {"order_id": r["order_id"]}, {"note": "found in flight at startup; worker will ask the provider, then finish"})
            log.warning("refund %s (%s) was in flight at shutdown; resuming", r["id"], r["order_id"])
        cur.execute("UPDATE events SET received_at = received_at - interval '1 hour' WHERE status = 'received'")
    n = agent.recover_open_events()
    log.info("startup recovery done: %s unfinished message(s) answered; state: %s", n, refunds.pending_summary())


def housekeeping_loop():
    while not refunds.stop.wait(15):
        try:
            agent.recover_open_events()
        except Exception:
            log.exception("housekeeping error")


@asynccontextmanager
async def lifespan(app):
    anyio.to_thread.current_default_thread_limiter().total_tokens = 100   # 50 concurrent messages with room to spare
    db.init()
    policies.seed_if_empty()
    seed_orders_if_empty()
    recover_after_restart()
    threads = [threading.Thread(target=refunds.worker_loop, daemon=True) for _ in range(config.REFUND_WORKERS)]
    threads.append(threading.Thread(target=housekeeping_loop, daemon=True))
    for t in threads:
        t.start()
    yield
    refunds.stop.set()


app = FastAPI(title="Support agent", lifespan=lifespan)


# --------------------------------------------------------------------------- access control

def _same(a, b):
    return bool(a) and bool(b) and hmac.compare_digest(a.encode(), b.encode())


def require_tenant(tenant, token):
    """A brand's token opens only that brand. The admin token opens all of them."""
    if _same(token, config.TENANT_TOKENS.get(tenant)) or _same(token, config.ADMIN_TOKEN):
        return
    raise HTTPException(403, "token does not give access to this brand")


def require_admin(token):
    if not _same(token, config.ADMIN_TOKEN):
        raise HTTPException(403, "admin token required")


def plain(rows):
    return json.loads(json.dumps(rows, default=str))


# --------------------------------------------------------------------------- webhook

class Event(BaseModel):
    event_id: str = Field(min_length=1, max_length=100)
    tenant: str = Field(min_length=1, max_length=40)
    sender: str = Field(alias="from", min_length=3, max_length=40)
    seq: Optional[int] = Field(default=None, ge=0)
    sent_at: Optional[datetime] = None
    text: str = Field(min_length=1, max_length=4000)


@app.post("/webhook")
def webhook(ev: Event):
    tenant = ev.tenant.strip().lower()
    if not policies.known_tenant(tenant):
        raise HTTPException(404, "unknown tenant")
    sent_at = ev.sent_at
    if sent_at and sent_at.tzinfo is None:
        sent_at = sent_at.replace(tzinfo=agent.DHAKA)
    try:
        return agent.handle_webhook(tenant, ev.event_id, ev.sender, ev.seq, sent_at, ev.text)
    except Exception:
        log.exception("webhook failed for %s/%s", tenant, ev.event_id)
        # Nothing was changed. 503 tells the sender to deliver again; the retry is safe.
        return JSONResponse(status_code=503, content={
            "event_id": ev.event_id, "tenant": tenant, "action": {"type": "none"}, "retry": True,
            "reply": "We could not process your message just now. Nothing has been changed. Please try again in a minute."})


@app.get("/health")
def health():
    with db.tx() as cur:
        cur.execute("SELECT 1")
    return {"ok": True, "release": config.RELEASE, "models": config.LLM_MODELS if config.GEMINI_API_KEY else [],
            "model_circuit": llm.breaker_state(), **refunds.pending_summary()}


# --------------------------------------------------------------------------- approvals

class Decision(BaseModel):
    decision: str = Field(pattern="^(approve|reject)$")
    approver: str = Field(min_length=2, max_length=60)
    note: str = Field(default="", max_length=500)


@app.get("/api/approvals")
def list_approvals(tenant: str, status: str = "pending_approval", x_token: str = Header(default="")):
    require_tenant(tenant, x_token)
    with db.tx() as cur:
        cur.execute("SELECT r.id, r.order_id, r.amount_bdt, r.status, r.reason, r.approval_reasons, r.sender, r.created_at,"
                    " r.decided_by, r.decided_at, r.attempts, r.last_error, r.provider_refund_id, r.policy_version,"
                    " o.item, o.status AS order_status, o.payment, e.text AS customer_message"
                    " FROM refunds r JOIN orders o ON o.tenant = r.tenant AND o.order_id = r.order_id"
                    " LEFT JOIN events e ON e.tenant = r.tenant AND e.event_id = r.event_id"
                    " WHERE r.tenant = %s AND (%s = 'all' OR r.status = %s) ORDER BY r.created_at", (tenant, status, status))
        return {"tenant": tenant, "refunds": plain(cur.fetchall())}


@app.post("/api/approvals/{refund_id}")
def decide_approval(refund_id: str, body: Decision, tenant: str, x_token: str = Header(default="")):
    require_tenant(tenant, x_token)
    try:
        won, row = refunds.decide(tenant, refund_id, body.decision == "approve", body.approver, body.note)
    except Exception:
        raise HTTPException(404, "refund not found")
    if row is None:
        raise HTTPException(404, "refund not found")
    if won is None:   # somebody else (or an earlier click) already decided
        return JSONResponse(status_code=409, content={"error": "already decided", "status": row["status"],
                                                      "decided_by": row["decided_by"], "decided_at": str(row["decided_at"])})
    return {"refund_id": str(row["id"]), "status": row["status"], "decided_by": row["decided_by"]}


@app.get("/approvals", response_class=HTMLResponse)
def approvals_page():
    return (pathlib.Path(__file__).parent / "approvals.html").read_text()


# --------------------------------------------------------------------------- audit, policies, reports

@app.get("/api/audit")
def audit(tenant: str, ref: Optional[str] = None, limit: int = Query(default=50, le=500), x_token: str = Header(default="")):
    """Who or what decided, from which inputs, and when. `ref` is an event id, refund id or policy version."""
    require_tenant(tenant, x_token)
    with db.tx() as cur:
        cur.execute("SELECT * FROM audit_log WHERE tenant = %s AND (%s::text IS NULL OR ref = %s) ORDER BY id DESC LIMIT %s",
                    (tenant, ref, ref, limit))
        return {"tenant": tenant, "entries": plain(cur.fetchall())}


class PolicyIn(BaseModel):
    effective_from: date
    body: str = Field(min_length=10, max_length=20000)
    rules: dict
    created_by: str = Field(min_length=2, max_length=60)


@app.get("/api/policies/{tenant}")
def list_policies(tenant: str, x_token: str = Header(default="")):
    require_tenant(tenant, x_token)
    with db.tx() as cur:
        cur.execute("SELECT * FROM policies WHERE tenant = %s ORDER BY version", (tenant,))
        return {"tenant": tenant, "versions": plain(cur.fetchall())}


@app.post("/api/policies/{tenant}")
def add_policy(tenant: str, body: PolicyIn, x_token: str = Header(default="")):
    require_tenant(tenant, x_token)
    if not policies.known_tenant(tenant):
        raise HTTPException(404, "unknown tenant")
    version = policies.add_version(tenant, body.effective_from, body.body, body.rules, f"human:{body.created_by}")
    return {"tenant": tenant, "version": version, "effective_from": str(body.effective_from)}


@app.get("/api/outbox")
def outbox(tenant: str, x_token: str = Header(default="")):
    require_tenant(tenant, x_token)
    with db.tx() as cur:
        cur.execute("SELECT * FROM outbox WHERE tenant = %s ORDER BY id DESC LIMIT 100", (tenant,))
        return {"tenant": tenant, "messages": plain(cur.fetchall())}


@app.get("/admin/orders-report")
def orders_report(x_token: str = Header(default="")):
    require_admin(x_token)
    with db.tx() as cur:
        cur.execute("SELECT value FROM kv WHERE key = 'orders_report'")
        row = cur.fetchone()
        return row["value"] if row else {}


@app.get("/admin/pending")
def pending(x_token: str = Header(default="")):
    """Everything not finished: refunds in any open state, and messages not yet answered."""
    require_admin(x_token)
    with db.tx() as cur:
        cur.execute("SELECT id, tenant, order_id, amount_bdt, status, attempts, last_error, lease_until, next_attempt_at"
                    " FROM refunds WHERE status IN ('pending_approval','approved','processing','needs_attention') ORDER BY created_at")
        open_refunds = cur.fetchall()
        cur.execute("SELECT tenant, event_id, received_at FROM events WHERE status = 'received' ORDER BY received_at")
        return plain({"refunds": open_refunds, "unanswered_events": cur.fetchall()})


@app.get("/admin/metrics")
def metrics(x_token: str = Header(default="")):
    require_admin(x_token)
    with db.tx() as cur:
        cur.execute("SELECT tenant, count(*) AS messages, round(avg(cost_usd), 6) AS avg_cost_usd, round(sum(cost_usd), 6) AS total_cost_usd,"
                    " round(avg(latency_ms)) AS avg_latency_ms,"
                    " percentile_cont(0.95) WITHIN GROUP (ORDER BY latency_ms) AS p95_latency_ms,"
                    " count(*) FILTER (WHERE degraded) AS degraded FROM events WHERE status = 'done' GROUP BY tenant ORDER BY tenant")
        per_tenant = cur.fetchall()
        cur.execute("SELECT tenant, status, count(*) AS n, coalesce(sum(amount_bdt), 0) AS bdt FROM refunds GROUP BY tenant, status ORDER BY 1, 2")
        return plain({"messages": per_tenant, "refunds": cur.fetchall(), **refunds.pending_summary()})


# --------------------------------------------------------------------------- test-only endpoints

class SeedOrder(BaseModel):
    tenant: str
    order_id: str
    phone: str
    item: str
    qty: int = 1
    total_bdt: Optional[int] = None
    order_date: Optional[date] = None
    delivered_at: Optional[datetime] = None
    status: str = "placed"
    payment: Optional[str] = "COD"
    flags: list = []


def _test_only(token):
    if not config.ENABLE_TEST_ENDPOINTS:
        raise HTTPException(404, "not found")
    require_admin(token)


@app.post("/admin/test/order")
def seed_order(o: SeedOrder, x_token: str = Header(default="")):
    _test_only(x_token)
    with db.tx() as cur:
        cur.execute("INSERT INTO orders (tenant, order_id, phone, item, qty, total_bdt, order_date, delivered_at, status, payment, flags)"
                    " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                    (o.tenant, o.order_id, normalize_phone(o.phone), o.item, o.qty, o.total_bdt, o.order_date, o.delivered_at,
                     o.status, o.payment, db.Jsonb(o.flags)))
    return {"ok": True}


@app.get("/admin/test/order")
def get_order(tenant: str, order_id: str, x_token: str = Header(default="")):
    _test_only(x_token)
    with db.tx() as cur:
        cur.execute("SELECT * FROM orders WHERE tenant = %s AND order_id = %s", (tenant, order_id))
        order = cur.fetchone()
        cur.execute("SELECT * FROM refunds WHERE tenant = %s AND order_id = %s", (tenant, order_id))
        refund = cur.fetchone()
        cur.execute("SELECT type, status, detail FROM actions WHERE tenant = %s AND order_id = %s ORDER BY created_at", (tenant, order_id))
        return plain({"order": order, "refund": refund, "actions": cur.fetchall()})


class Chaos(BaseModel):
    llm: str = Field(pattern="^(ok|down|slow|garbage|liar)$")


@app.post("/admin/test/chaos")
def chaos(c: Chaos, x_token: str = Header(default="")):
    _test_only(x_token)
    llm.CHAOS["llm"] = c.llm
    llm.reset_breaker()
    return {"llm": c.llm}
