# Crash test report

Service killed with SIGKILL at 2026-12-26T11:28:57Z while 14 refund requests were in progress, then restarted.

| At the moment of the kill | |
|---|---|
| Refund rows by status | approved=4, processing=1, succeeded=3 |
| Messages registered but not yet answered | 6 |

## After restart

```
{
 "orders": 14,
 "paid_exactly_once": 14,
 "refunds_found_in_flight_at_restart": 2,
 "finished_by_asking_provider_instead_of_paying_again": 2,
 "problems": []
}
  ORD-747612  status=succeeded attempts=1 provider_refunds=1
  ORD-747613  status=succeeded attempts=1 provider_refunds=1
  ORD-747614  status=succeeded attempts=1 provider_refunds=1
  ORD-747615  status=succeeded attempts=2 provider_refunds=1
  ORD-747616  status=succeeded attempts=2 provider_refunds=1
  ORD-747617  status=succeeded attempts=1 provider_refunds=1
  ORD-747618  status=succeeded attempts=2 provider_refunds=1
  ORD-747619  status=succeeded attempts=2 provider_refunds=1
  ORD-747620  status=succeeded attempts=1 provider_refunds=1
  ORD-747621  status=succeeded attempts=1 provider_refunds=1
  ORD-747622  status=succeeded attempts=1 provider_refunds=1
  ORD-747623  status=succeeded attempts=1 provider_refunds=1
  ORD-747624  status=succeeded attempts=1 provider_refunds=1
  ORD-747625  status=succeeded attempts=1 provider_refunds=1
```

**PASS.** Every order was refunded exactly once and every message was answered.
