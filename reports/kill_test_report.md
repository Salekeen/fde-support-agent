# Crash test report

Service killed with SIGKILL at 2026-12-26T11:09:00Z while 14 refund requests were in progress, then restarted.

| At the moment of the kill | |
|---|---|
| Refund rows by status | approved=4, processing=1, succeeded=3 |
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
  ORD-7639  status=succeeded attempts=2 provider_refunds=1
  ORD-7640  status=succeeded attempts=1 provider_refunds=1
  ORD-7641  status=succeeded attempts=1 provider_refunds=1
  ORD-7642  status=succeeded attempts=1 provider_refunds=1
  ORD-7643  status=succeeded attempts=1 provider_refunds=1
  ORD-7644  status=succeeded attempts=1 provider_refunds=1
  ORD-7645  status=succeeded attempts=1 provider_refunds=1
  ORD-7646  status=succeeded attempts=2 provider_refunds=1
  ORD-7647  status=succeeded attempts=1 provider_refunds=1
  ORD-7648  status=succeeded attempts=1 provider_refunds=1
  ORD-7649  status=succeeded attempts=1 provider_refunds=1
  ORD-7650  status=succeeded attempts=1 provider_refunds=1
  ORD-7651  status=succeeded attempts=1 provider_refunds=1
  ORD-7652  status=succeeded attempts=1 provider_refunds=1
```

**PASS.** Every order was refunded exactly once and every message was answered.
