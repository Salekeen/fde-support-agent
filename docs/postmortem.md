# Postmortem: duplicate refunds, 18 December 2026

**Status:** root causes identified from `incident/worker.log`; fixes below are built into the new service.

## Impact

Between 02:00 and 02:28 on 18 December the old refund workers processed 60 refund messages and sent 72 payment requests. **12 orders were refunded twice. BDT 16,510 was paid out that should not have been.** No order was refunded more than twice, and no order was missed.

| Cause | Orders (amount in BDT) | Extra paid |
|---|---|---|
| A. Retry after a timeout | ORD-3004 (820), ORD-3013 (1,600), ORD-3022 (1,450), ORD-3031 (1,900), ORD-3040 (820), ORD-3049 (820), ORD-3058 (1,450) | 8,860 |
| B. Message handed to a second worker | ORD-3007 (1,900), ORD-3020 (1,600), ORD-3033 (1,900), ORD-3046 (1,600), ORD-3059 (650) | 7,650 |
| **Total** | **12 orders** | **16,510** |

Only the five orders in row B show two `status=200` lines in the log. The seven in row A show one, so a count of successful responses finds 5 duplicates and misses 7. Finance should reconcile against the provider's records, not our log.

## Root causes

**A. A timeout was treated as a failure.** The worker gave up on a payment request after 5 seconds and sent it again. The provider answers slow requests after about 8 seconds *and completes them*. So the first request paid after we stopped listening, and the retry paid again. Example, ORD-3004: request at 02:02:41, `ReadTimeout after=5s` at 02:02:46, second request at 02:02:47, `200` at 02:02:48.

**B. The queue's 30-second visibility timeout was shorter than the work.** Five model calls took 41 seconds (normal is under 2.5). The queue assumed the worker had died and gave the same message to the other worker, which paid. The first worker then finished its model call and paid too. Example, ORD-3007: worker-1 receives m507 at 02:04:08, worker-2 receives it again at 02:04:41 and pays at 02:04:46, worker-1 pays at 02:04:53.

**C. Nothing downstream could stop either.** These are the causes that turned two ordinary faults into lost money:
- Payment requests carried no idempotency key, so the provider could not recognise a repeat.
- There was no record of "a refund for this order is in progress or done" that a worker had to check or claim before paying.
- The worker never asked the provider whether a refund already existed.
- The model call ran inside the message's processing window with no time limit of its own.

## Immediate fix (same day)

1. Stop the refund workers.
2. Pull the provider's refund list for 18 December, confirm the 12 orders above, and start recovery of BDT 16,510 with finance.
3. Before restarting: send an `Idempotency-Key` derived from the order on every payment request, and on a timeout ask the provider (`GET /refunds`) before sending anything again.
4. Raise the visibility timeout above the longest possible processing time, and put a hard time limit on the model call.

## The change that stops it happening again

One refund per order becomes a rule the database enforces, not something each worker is trusted to remember:

- A `refunds` table with a unique key on (brand, order). A second refund for an order cannot be created, whichever worker, retry or duplicate message asks.
- The row is written and committed **before** the provider is called, and every call for that row uses the same idempotency key.
- A timeout means "unknown", never "failed". The next attempt first asks the provider whether the refund exists.
- A worker claims a row with a lease longer than one payment attempt; if the worker dies the row is picked up again and goes through the same ask-first path.
- The model is called before any lock or lease is taken, with its own time limit and a fallback.

**How we know it works:** the load test sends 50 messages at once with 20 duplicates and checks the provider shows exactly one refund per order; the crash test kills the service mid-payment and checks the same. Both run in CI on every change (`reports/`).

**Detection, which was also missing:** an alert when the provider's refund count for any order exceeds one, and a daily reconciliation of our refund rows against the provider's list. Finance found this incident; next time we should find it first.
