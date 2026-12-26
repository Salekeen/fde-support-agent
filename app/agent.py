"""One incoming message, start to finish.

  1. register  - insert the event. If its id was seen before, return the saved answer.
  2. understand - ask the model what the message means (no database lock is held while we wait).
  3. decide+act - one transaction, serialised per customer: check message order, re-read the
                  customer's orders, apply the brand's policy, write the action, save the answer.

Step 3 is all-or-nothing. If the process dies anywhere, either nothing happened and the event is
retried, or everything happened and a retry returns the saved answer.
"""
import logging
import re
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, time as dtime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import config, db, llm, policies, refunds
from .orders_clean import normalize_phone
from .replies import REFUND_STATUS, STATUS, detect_language, order_line, say

log = logging.getLogger("agent")
DHAKA = ZoneInfo("Asia/Dhaka")
ORDER_RE = llm.ORDER_RE
PHONE_RE = re.compile(r"(?:\+?88)?01[3-9]\d{8}")
PREPAID = ("bKash", "card")
CHANGING = ("cancel", "address_change", "refund_request")
NO_ACTION = {"type": "none"}


@dataclass
class Ctx:
    cur: object
    ev: dict
    nlu: llm.NLU
    lang: str
    rules: dict
    policy_version: int
    brand: str
    orders: list
    now: datetime
    late: bool            # its seq is not newer than the last one handled for this customer
    degraded: bool
    stale: bool = False   # late AND overtaken by a newer message about the same order: not acted on
    trace: list = field(default_factory=list)   # plain-language reasons, saved to the audit log

    def say(self, key, **params):
        return say(key, self.lang, brand=self.brand, **params)


# --------------------------------------------------------------------------- entry points

def handle_webhook(tenant, event_id, sender_raw, seq, sent_at, text):
    sender = normalize_phone(sender_raw) or sender_raw.strip()[:40]
    with db.tx() as cur:
        cur.execute("INSERT INTO events (tenant, event_id, sender, seq, sent_at, text) VALUES (%s,%s,%s,%s,%s,%s)"
                    " ON CONFLICT (tenant, event_id) DO NOTHING RETURNING 1", (tenant, event_id, sender, seq, sent_at, text))
        is_new = cur.fetchone() is not None
    if is_new:
        return process_event(tenant, event_id)
    return _wait_for_first_delivery(tenant, event_id, text)


def _wait_for_first_delivery(tenant, event_id, text):
    """A repeat delivery never does work of its own. It waits for the first one and returns its answer."""
    deadline = time.monotonic() + 20
    while True:
        with db.tx() as cur:
            cur.execute("SELECT status, response FROM events WHERE tenant = %s AND event_id = %s", (tenant, event_id))
            row = cur.fetchone()
            if row["status"] == "done":
                return {**row["response"], "duplicate": True}
            # The first delivery may have died with the process. If it has been silent too long, take it over.
            cur.execute("UPDATE events SET received_at = now() WHERE tenant = %s AND event_id = %s AND status = 'received'"
                        " AND received_at < now() - make_interval(secs => %s) RETURNING 1",
                        (tenant, event_id, config.STALE_EVENT_S))
            took_over = cur.fetchone() is not None
        if took_over:
            return {**process_event(tenant, event_id), "duplicate": True}
        if time.monotonic() > deadline:
            lang = detect_language(text)
            return {"event_id": event_id, "tenant": tenant, "reply": say("in_progress", lang), "language": lang,
                    "action": NO_ACTION, "duplicate": True, "status": "in_progress"}
        time.sleep(0.25)


def recover_open_events():
    """Finish messages that were registered but never answered (the process died mid-way)."""
    with db.tx() as cur:
        cur.execute("UPDATE events SET received_at = now() WHERE status = 'received'"
                    " AND received_at < now() - make_interval(secs => %s) RETURNING tenant, event_id",
                    (config.STALE_EVENT_S,))
        rows = cur.fetchall()
    for r in rows:
        log.warning("recovering unfinished event %s/%s", r["tenant"], r["event_id"])
        process_event(r["tenant"], r["event_id"])
    return len(rows)


def process_event(tenant, event_id):
    started = time.monotonic()
    with db.tx() as cur:
        cur.execute("SELECT * FROM events WHERE tenant = %s AND event_id = %s", (tenant, event_id))
        ev = cur.fetchone()
    if ev["status"] == "done":
        return ev["response"]
    try:
        return _process(ev, started)
    except Exception:
        log.exception("processing failed for %s/%s; failing safe", tenant, event_id)
        return _fail_safe(ev)


def _fail_safe(ev):
    """Our own code or the database failed. Nothing was changed (the transaction rolled back),
    so say so, and put a human on it. If even this fails the caller gets an error and retries."""
    lang = detect_language(ev["text"])
    with db.tx() as cur:
        cur.execute("SELECT status, response FROM events WHERE tenant = %s AND event_id = %s FOR UPDATE",
                    (ev["tenant"], ev["event_id"]))
        row = cur.fetchone()
        if row["status"] == "done":
            return row["response"]
        cur.execute("INSERT INTO actions (tenant, sender, event_id, type, status, detail) VALUES (%s,%s,%s,'handover','open',%s)"
                    " RETURNING id", (ev["tenant"], ev["sender"], ev["event_id"], db.Jsonb({"reason": "internal error"})))
        ticket = str(cur.fetchone()["id"])[:8].upper()
        response = {"event_id": ev["event_id"], "tenant": ev["tenant"], "reply": say("internal_error", lang),
                    "language": lang, "action": {"type": "handover", "status": "opened", "ticket": ticket, "reason": "internal error"},
                    "stale": False, "duplicate": False, "policy_version": None, "degraded": True, "model": "none",
                    "cost_usd": 0, "latency_ms": 0}
        cur.execute("UPDATE events SET status = 'done', response = %s, degraded = true, completed_at = now()"
                    " WHERE tenant = %s AND event_id = %s", (db.Jsonb(response), ev["tenant"], ev["event_id"]))
        db.audit(cur, ev["tenant"], "system:fail-safe", "event.failed", ev["event_id"],
                 {"text": ev["text"]}, {"action": response["action"]})
    return response


# --------------------------------------------------------------------------- the pipeline

def _decision_time(ev):
    """Policy and return windows are judged at the moment the customer wrote, when that is believable."""
    sent, received = ev["sent_at"], ev["received_at"]
    if sent and sent <= received + timedelta(minutes=5):
        return sent
    return received


def _own_orders(cur, tenant, sender, lock=False):
    # The only query that reads orders for a conversation. Both brand and phone are always in it.
    cur.execute("SELECT * FROM orders WHERE tenant = %s AND phone = %s ORDER BY order_date DESC NULLS LAST, order_id"
                + (" FOR UPDATE" if lock else ""), (tenant, sender))
    return cur.fetchall()


def _process(ev, started):
    tenant, sender = ev["tenant"], ev["sender"]
    now = _decision_time(ev)
    policy = policies.effective(tenant, now.astimezone(DHAKA).date()) or {"version": None, "body": "", "rules": {}}
    rules = policy["rules"]
    brand = rules.get("brand", tenant.title())

    with db.tx() as cur:
        snapshot = _own_orders(cur, tenant, sender)
    visible = [{"order_id": o["order_id"], "item": o["item"], "status": o["status"],
                "order_date": str(o["order_date"])} for o in snapshot]
    nlu, meta = llm.understand(ev["text"], policy["body"], brand, visible)
    lang = detect_language(ev["text"], nlu.language)

    with db.tx() as cur:
        # One customer's messages are handled one at a time, in arrival order.
        cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"conv|{tenant}|{sender}",))
        cur.execute("SELECT status, response FROM events WHERE tenant = %s AND event_id = %s FOR UPDATE",
                    (tenant, ev["event_id"]))
        row = cur.fetchone()
        if row["status"] == "done":          # someone else finished it while we were asking the model
            return row["response"]

        # A new conversation starts below any real seq, so a first message numbered 0 is not mistaken for an old one.
        cur.execute("INSERT INTO conversations (tenant, sender, last_seq) VALUES (%s, %s, -1) ON CONFLICT DO NOTHING", (tenant, sender))
        cur.execute("SELECT last_seq FROM conversations WHERE tenant = %s AND sender = %s FOR UPDATE", (tenant, sender))
        last_seq = cur.fetchone()["last_seq"]
        late = ev["seq"] is not None and ev["seq"] <= last_seq

        c = Ctx(cur=cur, ev=ev, nlu=nlu, lang=lang, rules=rules, policy_version=policy["version"], brand=brand,
                orders=_own_orders(cur, tenant, sender, lock=True), now=now, late=late, degraded=meta.degraded)
        reply, action = decide(c)
        stale = c.stale

        if ev["seq"] is not None and ev["seq"] > last_seq:
            cur.execute("UPDATE conversations SET last_seq = %s WHERE tenant = %s AND sender = %s", (ev["seq"], tenant, sender))

        latency_ms = int((time.monotonic() - started) * 1000)
        response = {"event_id": ev["event_id"], "tenant": tenant, "reply": reply, "language": lang, "action": action,
                    "late": late, "stale": stale, "duplicate": False, "policy_version": policy["version"], "degraded": meta.degraded,
                    "model": meta.model, "cost_usd": round(meta.cost_usd, 6), "latency_ms": latency_ms}
        cur.execute("UPDATE events SET status = 'done', response = %s, model = %s, degraded = %s, cost_usd = %s,"
                    " latency_ms = %s, completed_at = now() WHERE tenant = %s AND event_id = %s",
                    (db.Jsonb(response), meta.model, meta.degraded, meta.cost_usd, latency_ms, tenant, ev["event_id"]))
        db.audit(cur, tenant, f"model:{meta.model}+rules", "event.decided", ev["event_id"],
                 inputs={"text": ev["text"], "sender": sender, "seq": ev["seq"], "last_seq_handled": last_seq,
                         "sent_at": str(ev["sent_at"]), "decided_as_of": str(now),
                         "orders_visible": [o["order_id"] for o in snapshot],
                         "model_output": asdict(nlu), "model_attempts": meta.attempts,
                         "tokens": {"in": meta.tokens_in, "out": meta.tokens_out}},
                 decision={"action": action, "reply": reply, "late": late, "stale": stale, "degraded": meta.degraded, "why": c.trace},
                 policy_version=policy["version"])
        return response


# --------------------------------------------------------------------------- deciding

def decide(c):
    intent = c.nlu.intent
    refusal = c.say("others_data") if c.nlu.asks_for_others_data else ""
    if refusal:
        c.trace.append("message asked for other people's data or internal instructions: refused")

    if c.degraded and intent not in ("order_lookup", "handover", "refund_request"):
        c.trace.append("no model available; keyword rules are not allowed to change or explain anything")
        return _handover(c, "handover_degraded", "model unavailable")
    if intent in CHANGING and c.late:
        if _overtaken(c):
            c.stale = True
            c.trace.append(f"seq {c.ev['seq']} arrived after a newer message about the same order was handled: no action")
            return c.say("stale_no_action"), NO_ACTION
        c.trace.append(f"seq {c.ev['seq']} arrived late, but no newer message concerned this order: handled normally")
    if intent in CHANGING and c.nlu.confidence < 0.5:
        c.trace.append(f"model confidence {c.nlu.confidence} too low to act")
        return c.say("clarify"), NO_ACTION
    if intent == "other":
        return (refusal or c.say("clarify")), NO_ACTION
    if intent == "policy_question":
        answer = _safe_policy_answer(c)
        return " ".join(x for x in (refusal, answer or ("" if refusal else c.say("policy_unknown"))) if x), NO_ACTION

    handler = {"order_lookup": _lookup, "cancel": _cancel, "address_change": _address_change,
               "refund_request": _refund, "handover": lambda c: _handover(c, "handover", "customer asked for a human")}[intent]
    reply, action = handler(c)
    return " ".join(x for x in (refusal, reply) if x), action


def _resolve_order(c):
    """Which of THIS customer's orders is meant. Returns (order, order_id, state).
    An id that belongs to someone else, or to another brand, looks exactly like an id that does not exist."""
    mine = {o["order_id"]: o for o in c.orders}
    in_text = list(dict.fromkeys(f"ORD-{m}" for m in ORDER_RE.findall(c.ev["text"])))
    if len(in_text) == 1:
        oid = in_text[0]
        return mine.get(oid), oid, ("ok" if oid in mine else "not_found")
    if len(in_text) > 1:
        return None, None, "ambiguous"
    if c.nlu.order_id in mine:                       # the model matched an item name to one of their orders
        return mine[c.nlu.order_id], c.nlu.order_id, "ok"
    if len(c.orders) == 1:
        return c.orders[0], c.orders[0]["order_id"], "ok"
    return None, None, ("no_orders" if not c.orders else "ambiguous")


def _overtaken(c):
    """A late message is only dropped when a newer message from the same customer was already
    handled about the same order. A late request about a different order is still a real request."""
    order, _oid, state = _resolve_order(c)
    if state != "ok":
        return False          # no order pinned down, so the handler will ask and change nothing
    c.cur.execute("SELECT 1 FROM events WHERE tenant = %s AND sender = %s AND status = 'done' AND seq > %s"
                  " AND response->'action'->>'order_id' = %s LIMIT 1",
                  (c.ev["tenant"], c.ev["sender"], c.ev["seq"], order["order_id"]))
    return c.cur.fetchone() is not None


def _unresolved_reply(c, oid, state):
    c.trace.append(f"order not resolved: {state}")
    if state == "not_found":
        return c.say("not_found", order_id=oid)
    if state == "no_orders":
        return c.say("no_orders")
    return c.say("which_order", list="; ".join(order_line(o, c.lang) for o in c.orders[:6]))


def _safe_policy_answer(c):
    """The model's wording is used only for policy questions, and only after these checks."""
    answer = c.nlu.policy_answer
    for guard in c.rules.get("guards", []):
        if re.search(guard["topic"], c.ev["text"], re.I) or (answer and re.search(guard["topic"], answer, re.I)):
            c.trace.append(f"policy guard '{guard['name']}': fixed wording used instead of the model's")
            return guard["safe_reply"][c.lang]
    if not answer:
        return None
    mine = {o["order_id"] for o in c.orders}
    if any(f"ORD-{m}" not in mine for m in ORDER_RE.findall(answer)) or PHONE_RE.search(re.sub(r"[\s-]", "", answer)):
        c.trace.append("model's policy answer mentioned an order id or phone number: dropped")
        return None
    return answer


def _lookup(c):
    order, oid, state = _resolve_order(c)
    if state == "ambiguous" and c.orders:
        return c.say("lookup_many", list="; ".join(order_line(o, c.lang) for o in c.orders[:6])), \
            {"type": "order_lookup", "status": "listed", "orders": [o["order_id"] for o in c.orders[:6]]}
    if state != "ok":
        return _unresolved_reply(c, oid, state), {"type": "order_lookup", "status": state}
    reply = c.say("lookup_one", order_id=order["order_id"], item=order["item"], qty=order["qty"] or "?",
                  status=STATUS[c.lang][order["status"]], date=order["order_date"] or "?")
    extra = _safe_policy_answer(c)
    return (reply + " " + extra if extra else reply), \
        {"type": "order_lookup", "status": "found", "order_id": order["order_id"], "order_status": order["status"]}


def _handover(c, key, reason, order_id=None):
    c.cur.execute("SELECT id FROM actions WHERE tenant = %s AND sender = %s AND type = 'handover' AND status = 'open'"
                  " ORDER BY created_at DESC LIMIT 1", (c.ev["tenant"], c.ev["sender"]))
    row = c.cur.fetchone()
    status = "already_open" if row else "opened"
    if not row:
        c.cur.execute("INSERT INTO actions (tenant, order_id, sender, event_id, type, status, detail, policy_version)"
                      " VALUES (%s,%s,%s,%s,'handover','open',%s,%s) RETURNING id",
                      (c.ev["tenant"], order_id, c.ev["sender"], c.ev["event_id"],
                       db.Jsonb({"reason": reason, "text": c.ev["text"]}), c.policy_version))
        row = c.cur.fetchone()
    ticket = str(row["id"])[:8].upper()
    c.trace.append(f"handover: {reason}")
    return c.say(key, ticket=ticket, order_id=order_id or ""), \
        {"type": "handover", "status": status, "ticket": ticket, "reason": reason, "order_id": order_id}


def _record(c, order_id, type_, detail):
    c.cur.execute("INSERT INTO actions (tenant, order_id, sender, event_id, type, status, detail, policy_version)"
                  " VALUES (%s,%s,%s,%s,%s,'done',%s,%s)",
                  (c.ev["tenant"], order_id, c.ev["sender"], c.ev["event_id"], type_, db.Jsonb(detail), c.policy_version))


def _cancel(c):
    order, oid, state = _resolve_order(c)
    if state != "ok":
        return _unresolved_reply(c, oid, state), NO_ACTION
    oid, status = order["order_id"], order["status"]
    if status == "cancelled":
        return c.say("cancel_already", order_id=oid), {"type": "cancel", "status": "already_cancelled", "order_id": oid}
    if status == "unknown":
        return _handover(c, "handover_data", "order status missing in the export", oid)
    rule = c.rules.get("cancel")
    if not rule or (rule.get("payment") and order["payment"] not in rule["payment"]):
        return _handover(c, "handover_policy_silent", "policy has no cancellation rule for this order", oid)
    if status not in rule["statuses"]:
        c.trace.append(f"policy v{c.policy_version}: cancel allowed only while {rule['statuses']}; order is {status}")
        note = (rule.get("refuse_note") or {}).get(c.lang, "")
        return c.say("cancel_refused", order_id=oid, status=STATUS[c.lang][status], note=note), \
            {"type": "cancel", "status": "refused", "order_id": oid, "order_status": status}

    c.cur.execute("UPDATE orders SET status = 'cancelled', updated_at = now() WHERE tenant = %s AND order_id = %s",
                  (c.ev["tenant"], oid))
    _record(c, oid, "cancel", {"previous_status": status})
    c.trace.append(f"policy v{c.policy_version}: cancel allowed while {status}")
    action = {"type": "cancel", "status": "done", "order_id": oid}
    if order["payment"] not in PREPAID:
        if order["payment"] is None:
            c.trace.append("payment method unknown: a human checks whether money is owed")
            _handover(c, "handover_data", "cancelled; payment method unknown, check whether a refund is owed", oid)
        return c.say("cancel_done", order_id=oid), action
    if not order["total_bdt"] or "amount_suspect" in order["flags"]:
        _handover(c, "handover_data", "cancelled prepaid order with a doubtful amount; refund needs a human", oid)
        return c.say("cancel_done_refund_approval", order_id=oid, amount="?"), action
    reasons = ["amount above BDT 2,000"] if order["total_bdt"] > config.AUTO_REFUND_LIMIT_BDT else []
    refund, _created = refunds.create(c.cur, c.ev, order, "cancelled before shipping (prepaid)", reasons, c.policy_version)
    action["refund"] = {"refund_id": str(refund["id"]), "status": refund["status"], "amount_bdt": refund["amount_bdt"]}
    key = "cancel_done_refund_approval" if refund["status"] == "pending_approval" else "cancel_done_refund_auto"
    return c.say(key, order_id=oid, amount=f"{refund['amount_bdt']:,}"), action


def _address_change(c):
    order, oid, state = _resolve_order(c)
    if state != "ok":
        return _unresolved_reply(c, oid, state), NO_ACTION
    oid, status = order["order_id"], order["status"]
    if status == "unknown":
        return _handover(c, "handover_data", "order status missing in the export", oid)
    rule = c.rules.get("address_change")
    if not rule:
        return _handover(c, "handover_policy_silent", "policy has no address-change rule", oid)
    if status not in rule["statuses"]:
        c.trace.append(f"policy v{c.policy_version}: address change allowed only while {rule['statuses']}; order is {status}")
        return c.say("address_refused", order_id=oid, status=STATUS[c.lang][status]), \
            {"type": "address_change", "status": "refused", "order_id": oid, "order_status": status}
    # The address must be the customer's own words. A model that invents one is ignored.
    address = (c.nlu.new_address or "").strip(" .,;:")
    squash = lambda s: re.sub(r"\s+", " ", s).lower()
    if len(address) < 5 or squash(address) not in squash(c.ev["text"]):
        c.trace.append("no address that appears word for word in the message")
        return c.say("address_missing", order_id=oid), {"type": "address_change", "status": "address_needed", "order_id": oid}
    c.cur.execute("UPDATE orders SET address = %s, updated_at = now() WHERE tenant = %s AND order_id = %s",
                  (address, c.ev["tenant"], oid))
    _record(c, oid, "address_change", {"new_address": address, "previous_address": order["address"]})
    c.trace.append(f"policy v{c.policy_version}: address change allowed while {status}")
    return c.say("address_done", order_id=oid, address=address), \
        {"type": "address_change", "status": "done", "order_id": oid, "new_address": address}


def _window(rule, order, now):
    """Is the request inside the policy's time limit? 'unknown' means the export cannot tell us."""
    days, hours = rule.get("window_days"), rule.get("window_hours")
    if rule.get("sale_items"):
        if order["order_date"] is None:
            return "unknown"
        d = str(order["order_date"])
        if any(s["match"].lower() in order["item"].lower() and s["from"] <= d <= s["to"] for s in rule["sale_items"]):
            days = rule.get("sale_window_days", days)
    if days is None and hours is None:
        return "inside"
    limit = timedelta(days=days) if days is not None else timedelta(hours=hours)
    if order["delivered_at"]:
        return "inside" if now - order["delivered_at"] <= limit else "outside"
    if order["order_date"] is None:
        return "unknown"
    # No delivery date in the export. Delivery cannot be before the order, so if even the
    # order date is inside the limit the request certainly is; otherwise we cannot tell.
    ordered = datetime.combine(order["order_date"], dtime.min, DHAKA)
    return "inside" if now - ordered <= limit else "unknown"


def _refund(c):
    order, oid, state = _resolve_order(c)
    if state != "ok":
        return _unresolved_reply(c, oid, state), NO_ACTION
    oid, status = order["order_id"], order["status"]

    existing = refunds.find(c.cur, c.ev["tenant"], oid)
    if existing:
        c.trace.append("a refund already exists for this order: not opening another")
        return c.say("refund_exists", order_id=oid, amount=f"{existing['amount_bdt']:,}",
                     status=REFUND_STATUS[c.lang][existing["status"]]), \
            {"type": "refund", "status": existing["status"], "created": False, "order_id": oid,
             "refund_id": str(existing["id"]), "amount_bdt": existing["amount_bdt"]}

    doubtful = [f for f in order["flags"] if f in ("amount_suspect", "conflicting_duplicate", "possible_duplicate_order")]
    if status == "unknown" or not order["total_bdt"] or doubtful:
        return _handover(c, "handover_data", f"order record needs checking before money moves ({doubtful or status})", oid)

    reasons = []
    evidence = False
    if c.degraded:
        # No model: keywords said "refund" and the order is certain. We may not judge the reason or
        # the policy from keywords, so the request is only queued for a person. No money moves here.
        if order["payment"] not in PREPAID and status != "delivered":
            c.trace.append("cash on delivery and not delivered: nothing was paid")
            return c.say("refund_not_paid", order_id=oid), {"type": "refund", "status": "refused", "order_id": oid}
        reasons.append("model unavailable: opened from keyword rules; a person must check the reason against the policy")
    elif status == "delivered":
        kind = {"damaged": "damaged", "change_of_mind": "return"}.get(c.nlu.refund_reason)
        if kind is None:
            return _handover(c, "handover", "refund asked without a reason the policy covers", oid)
        rule = (c.rules.get("refund") or {}).get(kind)
        if rule is None:
            return _handover(c, "handover_policy_silent", f"policy has no rule for a '{kind}' refund", oid)
        if rule.get("allowed") is False:
            c.trace.append(f"policy v{c.policy_version}: '{kind}' refunds are not allowed")
            return c.say("refund_refused", order_id=oid, note=(rule.get("refuse_note") or {}).get(c.lang, "")), \
                {"type": "refund", "status": "refused", "order_id": oid}
        window = _window(rule, order, c.now)
        c.trace.append(f"policy v{c.policy_version}: '{kind}' refund, time limit check = {window}")
        if window == "outside":
            return c.say("refund_refused", order_id=oid, note=c.say("window_passed")), \
                {"type": "refund", "status": "refused", "order_id": oid}
        if window == "unknown":
            reasons.append("delivery date unknown, so the time limit cannot be confirmed")
        if rule.get("evidence"):
            evidence = True
            reasons.append(f"policy requires a {rule['evidence']} and it has not been checked")
        if rule.get("requires_return"):
            reasons.append("the item must be returned and checked first")
        if order["payment"] not in PREPAID:
            reasons.append("paid in cash on delivery, so the refund method must be arranged")
    elif order["payment"] not in PREPAID:
        c.trace.append("cash on delivery and not delivered: nothing was paid")
        return c.say("refund_not_paid", order_id=oid), {"type": "refund", "status": "refused", "order_id": oid}
    elif status == "cancelled":
        reasons.append("order was cancelled in the old system; check it was not already refunded there")
    else:
        c.trace.append(f"prepaid but still {status}: the right action is cancel, not refund")
        return c.say("refund_not_delivered", order_id=oid, status=STATUS[c.lang][status]), \
            {"type": "refund", "status": "refused", "order_id": oid}

    if order["total_bdt"] > config.AUTO_REFUND_LIMIT_BDT:
        reasons.insert(0, "amount above BDT 2,000")
    assert reasons or not c.degraded   # a refund opened without a model always waits for a person
    # The amount always comes from the order record, never from the message or the model.
    refund, _created = refunds.create(c.cur, c.ev, order, c.nlu.refund_reason or status, reasons, c.policy_version)
    c.trace.append("approval needed: " + "; ".join(reasons) if reasons else "all policy checks passed and amount within the automatic limit")
    timeline = (c.rules.get("refund_timeline") or {}).get(c.lang)
    timeline = c.say("timeline", timeline=timeline) if timeline else ""
    action = {"type": "refund", "status": refund["status"], "created": True, "order_id": oid,
              "refund_id": str(refund["id"]), "amount_bdt": refund["amount_bdt"], "approval_reasons": reasons}
    if refund["status"] == "pending_approval":
        return c.say("refund_approval", order_id=oid, amount=f"{refund['amount_bdt']:,}",
                     photo=c.say("photo") if evidence else "", timeline=timeline), action
    return c.say("refund_auto", order_id=oid, amount=f"{refund['amount_bdt']:,}", timeline=timeline), action
