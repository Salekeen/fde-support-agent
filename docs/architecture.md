# Architecture: from 3 brands to 200 brands and 1 million messages a day

1 million messages a day is about 12 a second on average; I plan for peaks of 150 a second. The first version already has the right core (decisions in code, one refund row per order, an audit trail). What changes at scale is what sits around it.

```mermaid
flowchart LR
    C[Messaging channels] -->|signed webhook per brand| GW[API gateway + ingest service]
    GW -->|insert event, dedupe on brand + event id| DB[(Postgres, row-level security per brand)]
    GW -->|group = brand + customer| Q[[SQS FIFO queue]]
    Q --> W[Agent workers, autoscaled]
    W -->|small model, then second provider, then rules| LLM[Model router]
    W -->|decide + act in one transaction| DB
    DB -->|refund rows| RW[Refund workers]
    RW -->|idempotency key, ask-first| PAY[Payment provider]
    W --> OUT[Outbox sender] --> C
    A[Approvers and brand admins] --> UI[Approvals, policies, audit] --> DB
    DB --> OBS[Metrics, alerts, daily reconciliation]
    Q -.-> DLQ[[Dead-letter queue]] -.-> OBS
```

## Data isolation

- **In the database.** Every table carries the brand, and Postgres row-level security filters on a setting that the worker sets per transaction from the event's brand. The application role does not own the tables, so a query that forgets its `WHERE brand =` returns nothing instead of everything. Today that filter is only in application code.
- **In the prompt.** The model is shown one brand's policy and one customer's orders, fetched by brand and phone. It has no tools, so there is nothing for an injected instruction to call.
- **At the edges.** Each brand has its own webhook signing secret and its own staff logins. The first version trusts the `tenant` field; that must change before a second client.
- **In testing.** Onboarding a brand adds it to an automated cross-brand test that runs on every release.
- A brand that needs it contractually gets its own database; the code only needs a connection chosen per brand.

## Queues and ordering

- The webhook does two things: write the event (unique on brand + event id) and enqueue it. It answers in milliseconds; the reply goes back through the channel's send API from an outbox.
- SQS FIFO with **message group = brand + customer**. One customer's messages are processed one at a time and in arrival order; different customers run in parallel. This replaces the per-customer database lock used today.
- Arrival order is not sending order, so the worker still compares `seq` with the last one handled and refuses to act on an older message.
- SQS only removes duplicates for five minutes. The database key remains the real guarantee.
- Visibility timeout is set well above the worst processing time, and the model call has a hard limit inside it. Messages that fail five times go to a dead-letter queue that pages someone.
- Refunds stay as database rows claimed with a lease, not queue messages, so "one refund per order" stays a database rule.

## Model choice and monthly cost

| Item | Basis | Per month |
|---|---|---|
| Model, all messages on `gemini-3.5-flash-lite` | measured USD 0.00046 a message x 30 million | about USD 13,700 |
| Model, with routing | status questions with an order number answered by rules (no model); policy text sent as cached input; a cheaper model (`gemini-3.1-flash-lite`) for classification | target USD 6,000 to 8,000 |
| Compute, queue, database, logs | 8 to 12 small containers, Multi-AZ Postgres, SQS, load balancer | about USD 2,000 to 3,000 (estimate, not measured) |

- A small model is enough because it only classifies and words policy answers; it makes no decisions. The evaluation, not a benchmark, decides whether a model is good enough: a candidate must pass all critical cases before it takes traffic.
- Two providers behind one router, with a circuit breaker each, then rules. The budget of USD 0.005 a message is about ten times what we use, which leaves room for a stronger model on hard messages.
- The real saving is not model price but human time: each automated handover avoided is worth far more than a model call.

## Monitoring

Per brand: messages, handover rate, reply latency (p50, p95), cost per message, share answered by fallback, refunds by state, age of the oldest pending approval. Alerts that page: any order with more than one refund at the provider; a refund stuck beyond 15 minutes; fallback share above 20% for 5 minutes; queue age above 60 seconds; any cross-brand test failing. Daily: reconcile our refund rows against the provider's list, and sample 50 audit entries for human review.

## Rollback

- **Code:** immutable images tagged by commit. Deploy to 5% of workers, compare error and handover rates for 10 minutes, then roll forward or back automatically. Today: one instance, health check, previous image restored on failure.
- **Database:** schema changes are additive only, so the previous release always runs on the current schema.
- **Policy:** a policy change is a new version with an effective date. Rolling back is publishing the old text as a new version; every past decision still points at the version it used.
- **Model or prompt:** versioned and released through the same evaluation gate as code, behind a per-brand flag.

## The two choices I am least sure about

1. **Policy kept twice: as text for the model and as rules for the code.** It is what makes actions deterministic, but two copies can drift, and brand staff will edit the text and forget the rules. The alternative is to have a model propose the rules from the text and a person approve the difference. I have not built or tested that.
2. **Acting immediately and discarding an older message that arrives late.** It is simple and never undoes a newer instruction, but it can drop a genuine request, and it acts on message 2 without having seen message 1. The alternative is to hold a message briefly when its `seq` leaves a gap. I do not know real gap sizes or delays on the client's channels; I would measure for a week before choosing.
