# Postmortem: duplicate refunds, 18 December 2026

## Impact

Between 02:00 and 02:28 the old refund workers handled 60 refund messages and sent 72 payment requests. **12 orders were refunded twice: BDT 16,510 overpaid.** No order was paid more than twice and none was missed.

| Cause | Orders (BDT) | Overpaid |
|---|---|---|
| A. Retry after a timeout | ORD-3004 (820), 3013 (1,600), 3022 (1,450), 3031 (1,900), 3040 (820), 3049 (820), 3058 (1,450) | 8,860 |
| B. Message given to a second worker | ORD-3007 (1,900), 3020 (1,600), 3033 (1,900), 3046 (1,600), 3059 (650) | 7,650 |

Only the five orders in row B show two `status=200` lines in the log. The seven in row A show one, so counting successes in our log finds 5 and misses 7. Finance should reconcile against the provider's records.

## Root causes

**A. A timeout was treated as a failure.** The worker gave up after 5 seconds and sent the request again. The provider answers slow requests after about 8 seconds *and completes them*, so both requests paid. ORD-3004: request 02:02:41, `ReadTimeout` 02:02:46, second request 02:02:47, `200` 02:02:48.

**B. The queue's 30-second visibility timeout was shorter than the work.** Five model calls took 41 seconds (normal is under 2.5). The queue assumed the worker had died and gave the message to the other worker, which paid; the first worker then finished and paid too. ORD-3007: worker-1 receives 02:04:08, worker-2 receives 02:04:41 and pays 02:04:46, worker-1 pays 02:04:53.

**C. Nothing downstream could stop either.** No idempotency key on payment requests; no record of "a refund for this order exists" that a worker had to claim before paying; no check with the provider before paying; no time limit on the model call.

## Immediate fix

1. Stop the refund workers. Confirm the 12 orders against the provider's list and start recovery with finance.
2. Before restarting: send an `Idempotency-Key` per order on every payment request, and after a timeout ask the provider (`GET /refunds`) before sending again.
3. Raise the visibility timeout above the longest processing time and put a hard limit on the model call.

## The change that stops it happening again

One refund per order becomes a rule the database enforces:

- A `refunds` table with a unique key on (brand, order). A second refund cannot be created by any worker, retry or duplicate message.
- The row is committed **before** the provider is called, and every call for it uses the same idempotency key.
- A timeout means "unknown". The next attempt first asks the provider whether the refund exists.
- A worker claims a row with a lease longer than one payment attempt; a dead worker's row is picked up through the same ask-first path.
- The model is called before any lock or lease, with its own time limit and a fallback.

**Proof:** the load test (50 simultaneous messages, 20 duplicates) and the crash test (killed mid-payment) both check with the provider that each order has exactly one refund. Both run in CI on every change.

**Detection was also missing:** alert when the provider shows more than one refund for an order, and reconcile our refunds against the provider's list daily. Finance found this; next time we should.
