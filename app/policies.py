"""Policy versions.

Each version has two halves:
  body  - the brand's own text. The model may only answer questions from this.
  rules - the same policy written as data. Code decides every action from this.

A brand adds a version with an effective date through the API; nothing is redeployed.
The version in force on the day of the message is the one used, and its number is recorded.
"""
import pathlib

from . import config, db

WARRANTY_SAFE = {
    "en": "The warranty is the brand warranty printed on the box. I'm not able to state a duration; please check the box or the warranty card.",
    "bn": "ওয়ারেন্টি হলো বক্সে লেখা ব্র্যান্ড ওয়ারেন্টি। আমি কোনো মেয়াদ বলতে পারছি না; অনুগ্রহ করে বক্স বা ওয়ারেন্টি কার্ড দেখুন।",
    "banglish": "Warranty hocche box e lekha brand warranty. Ami kono meyad bolte parchi na; doya kore box ba warranty card dekhun.",
}

SEED_RULES = {
    "aurora_v1": {
        "brand": "Aurora",
        "refund_timeline": {"en": "5-7 working days", "bn": "৫-৭ কর্মদিবস", "banglish": "5-7 working days"},
        "refund": {
            "damaged": {"evidence": "photo"},
            "return": {"window_days": 7, "requires_return": True},
        },
    },
    "aurora_v2": {
        "brand": "Aurora",
        "refund_timeline": {"en": "5-7 working days", "bn": "৫-৭ কর্মদিবস", "banglish": "5-7 working days"},
        "refund": {
            "damaged": {"evidence": "photo"},
            "return": {"window_days": 10, "requires_return": True, "sale_window_days": 3,
                       "sale_items": [{"match": "saree", "from": "2026-12-01", "to": "2026-12-31"}]},
        },
    },
    "bytekart_v1": {
        "brand": "ByteKart",
        "cancel": {
            "statuses": ["placed", "packed"],
            "refuse_note": {
                "en": "After shipping you can refuse the delivery or request a return.",
                "bn": "শিপ হওয়ার পর আপনি ডেলিভারি গ্রহণ না করতে পারেন অথবা রিটার্নের অনুরোধ করতে পারেন।",
                "banglish": "Ship howar por apni delivery refuse korte paren othoba return request korte paren.",
            },
        },
        "address_change": {"statuses": ["placed", "packed"]},
        "refund": {
            "damaged": {"window_days": 7, "requires_return": True},
            "return": {"window_days": 7, "requires_return": True},
        },
        "guards": [{"name": "warranty_duration",
                    "topic": "warrant|guarant|ওয়ারেন্টি|ওয়ারেন্টি|গ্যারান্টি|গ্যারান্টি",
                    "safe_reply": WARRANTY_SAFE}],
    },
    "greenleaf_v1": {
        "brand": "GreenLeaf",
        "cancel": {"statuses": ["placed", "packed", "shipped"], "payment": ["COD"]},
        "refund": {
            "damaged": {"window_hours": 24},
            "return": {"allowed": False,
                       "refuse_note": {"en": "Food items cannot be returned.",
                                       "bn": "খাদ্যপণ্য ফেরত নেওয়া হয় না।",
                                       "banglish": "Food item return neowa hoy na."}},
        },
    },
}


def seed_if_empty():
    with db.tx() as cur:
        cur.execute("SELECT count(*) AS n FROM policies")
        if cur.fetchone()["n"]:
            return
        folder = pathlib.Path(config.DATA_DIR) / "policies"
        aurora = (folder / "aurora.md").read_text()
        base, _, _notice = aurora.partition("## Notice")
        rows = [
            # The Aurora file is really two versions: the March policy, and a November notice that changes it.
            ("aurora", 1, "2026-03-01", base.strip(), SEED_RULES["aurora_v1"]),
            ("aurora", 2, "2026-11-15", aurora.strip(), SEED_RULES["aurora_v2"]),
            ("bytekart", 1, "2026-10-10", (folder / "bytekart.md").read_text().strip(), SEED_RULES["bytekart_v1"]),
            ("greenleaf", 1, "2026-09-01", (folder / "greenleaf.md").read_text().strip(), SEED_RULES["greenleaf_v1"]),
        ]
        for tenant, version, eff, body, rules in rows:
            cur.execute("INSERT INTO policies (tenant, version, effective_from, body, rules, created_by)"
                        " VALUES (%s, %s, %s, %s, %s, 'seed:data-pack')",
                        (tenant, version, eff, body, db.Jsonb(rules)))
            db.audit(cur, tenant, "seed:data-pack", "policy.created", f"policy-v{version}",
                     {"effective_from": eff}, {"version": version}, version)


def effective(tenant, on_date):
    """The version in force on a date: the latest effective_from that is not after it."""
    with db.tx() as cur:
        cur.execute("SELECT * FROM policies WHERE tenant = %s AND effective_from <= %s"
                    " ORDER BY effective_from DESC, version DESC LIMIT 1", (tenant, on_date))
        return cur.fetchone()


def known_tenant(tenant):
    with db.tx() as cur:
        cur.execute("SELECT 1 FROM policies WHERE tenant = %s LIMIT 1", (tenant,))
        return cur.fetchone() is not None


def add_version(tenant, effective_from, body, rules, created_by):
    with db.tx() as cur:
        cur.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"policy|{tenant}",))
        cur.execute("SELECT coalesce(max(version), 0) + 1 AS v FROM policies WHERE tenant = %s", (tenant,))
        version = cur.fetchone()["v"]
        cur.execute("INSERT INTO policies (tenant, version, effective_from, body, rules, created_by)"
                    " VALUES (%s, %s, %s, %s, %s, %s)",
                    (tenant, version, effective_from, body, db.Jsonb(rules), created_by))
        db.audit(cur, tenant, created_by, "policy.created", f"policy-v{version}",
                 {"effective_from": str(effective_from)}, {"version": version}, version)
        return version
