# Load test report

Run `b67ab9` at 2026-12-26T10:14:11+00:00 against release `dev`.

50 webhook requests were released at the same instant: 30 distinct messages (10 small refunds, 5 refunds above BDT 2,000, 5 cancellations, 10 order lookups) plus a second delivery of each of the 20 refund and cancel messages. Then two approvers clicked Approve on each of the 5 pending refunds at the same instant.

| Measure | Result |
|---|---|
| Requests answered with 200 | 50 of 50 |
| Duplicates recognised and answered with the first reply | 20 of 20 |
| Time for all 50 to be answered | 1.59 s |
| Latency of the 30 first deliveries | p50 1236 ms, p95 1373 ms, max 1452 ms |
| First deliveries answered by fallback rules (model unavailable or rate-limited) | 0 of 30 |
| Approver race | 5 of 5 refunds: one click won, the other got 409 |
| Orders due a refund | 15 |
| Refunds recorded by the payment provider | 15 (must equal 15) |
| Provider attempts needed | 19 in total, at most 2 for one refund (the provider fails, rate-limits and answers late on purpose) |
| Time until every refund was confirmed paid | 16.2 s |
| Cancelled orders with exactly one cancel action | 5 of 5 |

## Result

**PASS.** Nothing happened twice.
