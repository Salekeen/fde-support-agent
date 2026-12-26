-- Every table that holds customer data has a tenant column, and every key starts with it.
-- Order IDs repeat across brands (ORD-1000 exists in all three), so tenant is part of identity.

CREATE TABLE IF NOT EXISTS orders (
  tenant       text NOT NULL,
  order_id     text NOT NULL,
  phone        text NOT NULL,              -- normalised to +8801XXXXXXXXX
  item         text NOT NULL,
  qty          int,
  total_bdt    int,                        -- NULL when the export value could not be trusted
  order_date   date,                       -- NULL when the export value was not a real date
  delivered_at timestamptz,                -- not in the export; filled when the client can supply it
  status       text NOT NULL,              -- placed | packed | shipped | delivered | cancelled | unknown
  payment      text,
  address      text,
  flags        jsonb NOT NULL DEFAULT '[]',
  updated_at   timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant, order_id)
);
CREATE INDEX IF NOT EXISTS orders_owner ON orders (tenant, phone);

CREATE TABLE IF NOT EXISTS policies (
  tenant         text NOT NULL,
  version        int  NOT NULL,
  effective_from date NOT NULL,
  body           text NOT NULL,            -- the brand's own words; the model answers questions from this
  rules          jsonb NOT NULL,           -- the same policy as data; code decides actions from this
  created_by     text NOT NULL,
  created_at     timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant, version)
);

-- One row per incoming message. The primary key is what makes a repeated delivery harmless.
CREATE TABLE IF NOT EXISTS events (
  tenant       text NOT NULL,
  event_id     text NOT NULL,
  sender       text NOT NULL,
  seq          int,
  sent_at      timestamptz,
  text         text NOT NULL,
  received_at  timestamptz NOT NULL DEFAULT now(),
  status       text NOT NULL DEFAULT 'received',   -- received | done
  response     jsonb,
  model        text,
  degraded     boolean,
  cost_usd     numeric(12,6),
  latency_ms   int,
  completed_at timestamptz,
  PRIMARY KEY (tenant, event_id)
);
CREATE INDEX IF NOT EXISTS events_open ON events (status, received_at);

CREATE TABLE IF NOT EXISTS conversations (
  tenant   text NOT NULL,
  sender   text NOT NULL,
  last_seq int  NOT NULL DEFAULT 0,        -- highest seq already handled for this customer
  PRIMARY KEY (tenant, sender)
);

-- Cancels, address changes and handovers. Each is written in the same transaction as its event.
CREATE TABLE IF NOT EXISTS actions (
  id             uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant         text NOT NULL,
  order_id       text,
  sender         text NOT NULL,
  event_id       text NOT NULL,
  type           text NOT NULL,            -- cancel | address_change | handover
  status         text NOT NULL,            -- done | open
  detail         jsonb NOT NULL DEFAULT '{}',
  policy_version int,
  created_at     timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS actions_by_tenant ON actions (tenant, created_at);

-- UNIQUE (tenant, order_id) is the rule that an order can be refunded at most once.
CREATE TABLE IF NOT EXISTS refunds (
  id                 uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  tenant             text NOT NULL,
  order_id           text NOT NULL,
  amount_bdt         int  NOT NULL CHECK (amount_bdt > 0),
  status             text NOT NULL,        -- pending_approval | approved | processing | succeeded | rejected | needs_attention
  reason             text,
  approval_reasons   jsonb NOT NULL DEFAULT '[]',
  event_id           text NOT NULL,
  sender             text NOT NULL,
  policy_version     int,
  decided_by         text,
  decided_at         timestamptz,
  attempts           int NOT NULL DEFAULT 0,
  next_attempt_at    timestamptz NOT NULL DEFAULT now(),
  lease_until        timestamptz,
  provider_refund_id text,
  last_error         text,
  created_at         timestamptz NOT NULL DEFAULT now(),
  updated_at         timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant, order_id)
);
CREATE INDEX IF NOT EXISTS refunds_queue ON refunds (status, next_attempt_at);

-- Who or what decided, from which inputs, and when. Rows are only ever added.
CREATE TABLE IF NOT EXISTS audit_log (
  id             bigserial PRIMARY KEY,
  at             timestamptz NOT NULL DEFAULT now(),
  tenant         text NOT NULL,
  actor          text NOT NULL,            -- model name, rule name, approver name or worker
  kind           text NOT NULL,
  ref            text,                     -- event id, refund id or order id
  inputs         jsonb NOT NULL DEFAULT '{}',
  decision       jsonb NOT NULL DEFAULT '{}',
  policy_version int
);
CREATE INDEX IF NOT EXISTS audit_by_ref ON audit_log (tenant, ref);

-- Messages we owe the customer after the webhook has already answered (refund sent, refund rejected).
CREATE TABLE IF NOT EXISTS outbox (
  id         bigserial PRIMARY KEY,
  tenant     text NOT NULL,
  sender     text NOT NULL,
  text       text NOT NULL,
  ref        text,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS kv (
  key   text PRIMARY KEY,
  value jsonb NOT NULL
);
