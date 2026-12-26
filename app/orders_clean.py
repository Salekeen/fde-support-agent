"""Clean the client's order export.

Three outcomes per problem:
  fixed     - the right value is certain (a phone number written three ways is still one number)
  rejected  - the row is not loaded
  undecided - we cannot know the right value; the row is loaded with a flag, and any action
              that depends on the doubtful field goes to a human instead of being guessed
"""
import csv
import re
from collections import Counter, defaultdict
from datetime import datetime

TENANTS = {"aurora", "bytekart", "greenleaf"}
STATUSES = {"placed", "packed", "shipped", "delivered", "cancelled"}
PAYMENTS = {"bkash": "bKash", "card": "card", "cod": "COD"}
DATE_FORMATS = [("%Y-%m-%d", "iso"), ("%d/%m/%Y", "dd/mm/yyyy"), ("%d %b %Y", "d Mon yyyy")]


def normalize_phone(raw):
    """Bangladesh mobile -> +8801XXXXXXXXX, or None if it is not one."""
    digits = re.sub(r"\D", "", raw or "")
    if digits.startswith("880"):
        digits = digits[2:]
    elif digits.startswith("1") and len(digits) == 10:
        digits = "0" + digits
    if re.fullmatch(r"01[3-9]\d{8}", digits):
        return "+88" + digits
    return None


def parse_date(raw):
    for fmt, name in DATE_FORMATS:
        try:
            return datetime.strptime(raw.strip(), fmt).date(), name
        except ValueError:
            continue
    return None, None


def clean(rows):
    """rows: list of dicts straight from csv.DictReader. Returns (orders, report)."""
    fixed, rejected, undecided = [], [], []
    orders, seen = [], {}

    def note(bucket, row, kind, detail):
        bucket.append({"tenant": row.get("tenant"), "order_id": row.get("order_id"), "kind": kind, "detail": detail})

    for line_no, row in enumerate(rows, start=2):
        row = {k: (v or "").strip() for k, v in row.items()}
        tenant, order_id = row["tenant"].lower(), row["order_id"].upper()
        flags = []

        if tenant not in TENANTS or not re.fullmatch(r"ORD-\d+", order_id):
            note(rejected, row, "bad_identity", f"line {line_no}: unknown brand or malformed order id")
            continue

        key = (tenant, order_id)
        if key in seen:
            if seen[key] == row:
                note(rejected, row, "exact_duplicate", f"line {line_no} repeats an earlier row exactly; kept one")
            else:
                note(rejected, row, "conflicting_duplicate",
                     f"line {line_no} reuses the id with different data; kept the first row and flagged it")
                for o in orders:
                    if (o["tenant"], o["order_id"]) == key and "conflicting_duplicate" not in o["flags"]:
                        o["flags"].append("conflicting_duplicate")
            continue
        seen[key] = row

        phone = normalize_phone(row["phone"])
        if not phone:
            note(rejected, row, "bad_phone", f"line {line_no}: '{row['phone']}' is not a Bangladesh mobile number, so the order has no owner")
            continue
        if phone != row["phone"]:
            note(fixed, row, "phone_format", f"{row['phone']} -> {phone}")

        order_date, fmt = parse_date(row["order_date"])
        if order_date is None:
            flags.append("date_invalid")
            note(undecided, row, "date_invalid", f"'{row['order_date']}' is not a real date; stored as unknown")
        elif fmt != "iso":
            note(fixed, row, "date_format", f"{row['order_date']} ({fmt}) -> {order_date.isoformat()}")

        status = row["status"].lower()
        if status not in STATUSES:
            flags.append("status_missing")
            note(undecided, row, "status_missing", f"status '{row['status']}' is blank or unknown; stored as 'unknown'")
            status = "unknown"

        payment = PAYMENTS.get(row["payment"].lower())
        if payment is None:
            flags.append("payment_unknown")
            note(undecided, row, "payment_unknown", f"payment '{row['payment']}' not recognised")
        elif payment != row["payment"]:
            note(fixed, row, "payment_case", f"{row['payment']} -> {payment}")

        try:
            qty = int(row["qty"])
        except ValueError:
            qty = None
        try:
            total = int(row["total_bdt"])
        except ValueError:
            total = None
        if qty is None or qty <= 0:
            flags.append("qty_invalid")
            note(undecided, row, "qty_invalid", f"qty '{row['qty']}'")
        if total is None or total <= 0:
            flags.append("amount_suspect")
            note(undecided, row, "amount_suspect",
                 f"total '{row['total_bdt']}' is not a positive amount; stored as unknown, never refunded automatically")
            total = None

        orders.append({"tenant": tenant, "order_id": order_id, "phone": phone, "item": row["item"],
                       "qty": qty, "total_bdt": total, "order_date": order_date, "status": status,
                       "payment": payment, "flags": flags, "_raw_total": row["total_bdt"]})

    # A total that does not match quantity x the item's usual unit price is doubtful.
    unit = defaultdict(Counter)
    for o in orders:
        if o["total_bdt"] and o["qty"]:
            unit[(o["tenant"], o["item"])][o["total_bdt"] / o["qty"]] += 1
    usual = {k: c.most_common(1)[0][0] for k, c in unit.items()}
    for o in orders:
        price = usual.get((o["tenant"], o["item"]))
        if price and o["total_bdt"] and o["qty"] and o["total_bdt"] != price * o["qty"]:
            o["flags"].append("amount_suspect")
            note(undecided, o, "amount_mismatch", f"total {o['total_bdt']} != {o['qty']} x usual unit price {price:g}")
        if price and o["total_bdt"] is None and o["qty"]:
            for u in undecided:
                if u["kind"] == "amount_suspect" and (u["tenant"], u["order_id"]) == (o["tenant"], o["order_id"]):
                    u["detail"] += f" (likely a sign error: {o['qty']} x {price:g} = {price * o['qty']:g})"

    # Same customer, item, quantity, amount and day under two ids: possibly one order entered twice.
    twins = defaultdict(list)
    for o in orders:
        twins[(o["tenant"], o["phone"], o["item"], o["qty"], o["_raw_total"], o["order_date"])].append(o)
    for group in twins.values():
        if len(group) > 1:
            ids = ", ".join(o["order_id"] for o in group)
            for o in group:
                o["flags"].append("possible_duplicate_order")
                note(undecided, o, "possible_duplicate_order", f"{ids} look like the same order entered twice; kept all, flagged")

    for o in orders:
        del o["_raw_total"]

    shared_ids = Counter(o["order_id"] for o in orders)
    cross = sorted(i for i, n in shared_ids.items() if n > 1)
    phones = defaultdict(set)
    for o in orders:
        phones[o["phone"]].add(o["tenant"])
    report = {
        "summary": {
            "rows_in_file": len(rows), "orders_loaded": len(orders), "rows_rejected": len(rejected),
            "orders_flagged_undecided": sum(1 for o in orders if o["flags"]),
            "fixed": dict(Counter(f["kind"] for f in fixed)),
            "rejected": dict(Counter(f["kind"] for f in rejected)),
            "undecided": dict(Counter(f["kind"] for f in undecided)),
        },
        "notes": [
            f"{len(cross)} order ids are used by more than one brand (for example {', '.join(cross[:3])}). "
            "An order is identified by brand + id, never by id alone.",
            f"{sum(1 for t in phones.values() if len(t) > 1)} phone numbers have orders with more than one brand. "
            "A customer only ever sees the orders of the brand they are writing to.",
            "Dates written 07/12/2026 are read as day/month: every such date in the file has a second part "
            "of 11 or 12 and many have a first part above 12, so month/day is impossible.",
            "The export has no delivery date. Return windows are counted from delivery, so a window is only "
            "confirmed when even the order date is inside it; otherwise a human decides.",
        ],
        "fixed": fixed, "rejected": rejected, "undecided": undecided,
    }
    return orders, report


def load_csv(path):
    with open(path, newline="", encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))
