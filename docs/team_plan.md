# Team plan: two junior engineers, two weeks

**Goal for the two weeks:** the first version live for all three brands on real traffic, with the client's team approving refunds, and numbers good enough to decide what to automate next.

## Who does what

| | Me | Junior A | Junior B |
|---|---|---|---|
| **Owns** | Money, isolation, releases, the client | Data in | Messages out and quality |
| **Week 1** | Harden refunds and tenant isolation (row-level security, signed webhooks). Run shadow mode: the agent drafts, humans send. Agree the go-live bar with the client. | Replace the one-off CSV load with a scheduled import from the client's order system, including delivery dates. Keep the cleaning report; alert on new kinds of bad rows. | Connect the outbox to the client's messaging channel so follow-ups (refund sent, rejected, delayed) reach customers. Label 200 real past conversations as evaluation cases. |
| **Week 2** | Go live brand by brand, 10% then 100%. Daily review of handovers with the client. Decide which handover reasons to automate. | Approver page: login per person, filters, the customer's conversation beside each request. Handover queue for the support team. | Dashboard per brand: cost, latency, fallback share, pending approvals, with alerts. Short conversation memory so "yes, that one" is understood. |

I keep the refund worker, the approval rule and every query that reads orders. Those are the places where a small mistake costs money or leaks data, and I would rather be slow there than delegate early.

## What we will not build in these two weeks

- Photo checking and voice messages (bonus items; no value until the basics are trusted).
- More automatic refunds. We first need delivery dates and two weeks of approver decisions to learn from.
- The move to queues and multiple instances. Three brands do not need it; the design is written down for when they do.
- Fine-tuning or a bigger model. Nothing in the evaluation says the model is the bottleneck.
- A policy editor with rule extraction. Policy changes go through me for now.

## How I check their work

- **Every change is a pull request I review**, and CI runs the full evaluation, load test and crash test on it. A change that fails cannot be released.
- **Every pull request adds or changes at least one evaluation case.** If it cannot be tested, we talk before it is written.
- **Protected paths.** Changes under refunds, order queries or the schema need my approval by repository rule, not by habit.
- **First task paired.** I sit with each of them for their first day's task, then step back to written reviews within 24 hours.
- **Small slices.** Nothing larger than two days without something merged and visible on staging.
- **Daily 15 minutes:** what is blocked, what surprised you. Surprises are what I most want to hear.
- **Weekly:** each of them walks me through 20 audit entries from their area and explains why the system decided what it did. If they cannot explain it, the code or the audit entry needs fixing.
- **Friday of week 1:** each presents their piece to the other. It spreads knowledge and shows me what they actually understand.

## Risks I am watching

- The client's order system may not expose delivery dates. If so, by day 3 I escalate to the head of operations; it decides how much can be automated.
- Juniors go quiet when stuck. The rule is: 45 minutes stuck, then ask.
