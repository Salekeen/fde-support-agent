# Architecture: 200 brands and 1 million messages a day

1 million messages a day is 12 a second on average; I plan for peaks of 150. The first version already has the core (decisions in code, one refund row per order, an audit trail). What changes is what sits around it.

![Architecture: channels, ingest service, queue, agent workers and model router across the top; Postgres in the centre; refund workers and the payment provider to its right](architecture.svg)

## Data isolation

- **Database:** every table carries the brand, and Postgres row-level security filters on a setting the worker sets per transaction. The application role does not own the tables, so a query that forgets its brand filter returns nothing instead of everything. Today the filter is only in application code.
- **Prompt:** the model sees one brand's policy and one customer's orders, and has no tools.
- **Edges:** a signing secret per brand on the webhook and a login per staff member. Today the webhook trusts the `tenant` field.
- **Tests:** onboarding a brand adds it to a cross-brand test that runs on every release. A brand that needs it gets its own database.

## Queues and ordering

- The webhook stores the event and enqueues it, answering in milliseconds. Replies go out through the channel's send API.
- SQS FIFO with **message group = brand + customer**: one customer's messages run one at a time, in arrival order; customers run in parallel. This replaces today's per-customer database lock.
- Arrival order is not sending order, so the worker still compares `seq` and will not let an older message undo a newer one about the same order.
- SQS removes duplicates for only five minutes; the database key stays the real guarantee.
- Visibility timeout sits well above the worst processing time, with a hard limit on the model call inside it. Five failures send a message to a dead-letter queue that pages someone.
- Refunds stay as database rows claimed with a lease, so "one refund per order" stays a database rule.

## Model choice and monthly cost

| Item | Basis | Per month |
|---|---|---|
| Model, everything on `gemini-3.5-flash-lite` | measured USD 0.00046 a message x 30 million | about USD 13,800 |
| Model, with routing | rules answer plain status questions; policy text as cached input; cheaper model for classification | target USD 6,000 to 8,000 (not measured) |
| Compute, queue, database, logs | about 10 small containers, Multi-AZ Postgres, SQS | USD 2,000 to 3,000 (estimate) |

A small model is enough because it classifies and words policy answers but decides nothing. The evaluation decides whether a model may take traffic: it must pass every critical case. Two providers sit behind one router with a circuit breaker each, then rules.

## Monitoring

Per brand: volume, handover rate, latency (p50, p95), cost per message, share answered by fallback, refunds by state, oldest pending approval. Pages someone: any order with more than one refund at the provider; a refund stuck over 15 minutes; fallback share above 20% for 5 minutes; queue age above 60 seconds; a cross-brand test failing. Daily: reconcile refunds against the provider and review 50 sampled audit entries.

## Rollback

- **Code:** images tagged by commit. Release to 5% of workers, compare error and handover rates for 10 minutes, then continue or revert automatically. Today: one instance, a health check, and the previous image restored on failure.
- **Database:** schema changes are additive only, so the previous release runs on the current schema.
- **Policy:** a change is a new version with an effective date; rolling back is publishing the old text as a new version. Past decisions keep the version they used.
- **Model and prompt:** versioned and released through the same evaluation gate, behind a per-brand flag.

## The two choices I am least sure about

1. **Policy kept twice, as text for the model and as rules for the code.** It makes actions deterministic, but the copies can drift when staff edit the text and forget the rules. The alternative is a model proposing rules from the text and a person approving the difference. I have not built that.
2. **Handling an out-of-order message on arrival.** A late older message is dropped only if a newer one about the same order was already handled. That never undoes a newer instruction, but it acts on message 2 before seeing message 1. The alternative is holding a message briefly when its `seq` leaves a gap. I do not know real gap sizes on the client's channels and would measure for a week before choosing.
