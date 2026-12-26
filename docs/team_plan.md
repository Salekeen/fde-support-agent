# Team plan: two junior engineers, two weeks

**Goal:** the first version live for all three brands on real traffic, with the client's team approving refunds, and enough numbers to decide what to automate next.

| | Me | Junior A: data in | Junior B: messages out and quality |
|---|---|---|---|
| **Week 1** | Tenant isolation in the database and signed webhooks. Shadow mode: the agent drafts, humans send. Agree the go-live bar with the client. | Replace the one-off CSV load with a scheduled import from the client's order system, including delivery dates. Alert on new kinds of bad rows. | Send the outbox to the client's messaging channel. Label 200 real past conversations as evaluation cases. |
| **Week 2** | Go live brand by brand, 10% then 100%. Review handovers with the client daily and pick what to automate. | Approver page: a login per person, filters, the conversation beside each request. A handover queue for support staff. | Per-brand dashboard with alerts. Short conversation memory, so "yes, that one" is understood. |

I keep the refund worker, the approval rule and every query that reads orders. A small mistake there costs money or leaks data.

## What we will not build

- Photo checking and voice messages: no value until the basics are trusted.
- More automatic refunds: we first need delivery dates and two weeks of approver decisions.
- Queues and multiple instances: three brands do not need them yet.
- Fine-tuning or a bigger model: nothing in the evaluation says the model is the bottleneck.
- A policy editor: policy changes go through me for now.

## How I check their work

- **Every change is a pull request I review.** CI runs the evaluation, load test and crash test on it; a failing change cannot be released.
- **Every pull request adds or changes an evaluation case.** If it cannot be tested, we talk before it is written.
- **Protected paths:** refunds, order queries and the schema need my approval by repository rule.
- **Small slices:** nothing larger than two days without something merged.
- **First task paired**, then written reviews within 24 hours.
- **Daily 15 minutes:** what is blocked and what surprised you. Stuck for 45 minutes means ask.
- **Weekly:** each walks me through 20 audit entries from their area and explains why the system decided as it did. If they cannot, the code or the audit entry needs fixing.

**Main risk:** the client's order system may not expose delivery dates. If that is not settled by day 3, I escalate to the head of operations, because it decides how much can be automated.
