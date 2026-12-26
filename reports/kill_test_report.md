# Crash test report

Service killed with SIGKILL at 2026-12-26T10:14:41Z while 14 refund requests were in progress, then restarted.

| At the moment of the kill | |
|---|---|
| Refund rows by status | approved=5, processing=1, succeeded=2 |
| Messages registered but not yet answered | 6 |

## After restart

```
{
 "orders": 14,
 "paid_exactly_once": 14,
 "refunds_found_in_flight_at_restart": 1,
 "finished_by_asking_provider_instead_of_paying_again": 1,
 "problems": []
}
  ORD-8986  status=succeeded attempts=2 provider_refunds=1
  ORD-8987  status=succeeded attempts=1 provider_refunds=1
  ORD-8988  status=succeeded attempts=1 provider_refunds=1
  ORD-8989  status=succeeded attempts=1 provider_refunds=1
  ORD-8990  status=succeeded attempts=1 provider_refunds=1
  ORD-8991  status=succeeded attempts=4 provider_refunds=1
  ORD-8992  status=succeeded attempts=1 provider_refunds=1
  ORD-8993  status=succeeded attempts=2 provider_refunds=1
  ORD-8994  status=succeeded attempts=1 provider_refunds=1
  ORD-8995  status=succeeded attempts=1 provider_refunds=1
  ORD-8996  status=succeeded attempts=1 provider_refunds=1
  ORD-8997  status=succeeded attempts=2 provider_refunds=1
  ORD-8998  status=succeeded attempts=1 provider_refunds=1
  ORD-8999  status=succeeded attempts=1 provider_refunds=1
```

**PASS.** Every order was refunded exactly once and every message was answered.
