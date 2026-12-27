# Support agent: first safe version

A support agent for three retail brands (Aurora, ByteKart, GreenLeaf). It reads a customer message in Bangla, English or Banglish, answers in the same language, and can look up an order, cancel it, change its address, open a refund request or hand over to a human.

**The design in one sentence:** the model reads and writes text; plain code makes every decision and is the only thing that touches data or money.

- **Live URL:** <https://3-111-96-207.sslip.io> (`POST /webhook`, approval page at `/approvals`; AWS EC2 in Mumbai, created by `infra/main.tf`)
- **Results:** [evaluation](reports/eval_report.md) · [load test](reports/load_test_report.md) · [crash test](reports/kill_test_report.md)
- **Documents:** [postmortem](docs/postmortem.md) · [architecture](docs/architecture.md) · [code review](docs/code_review.md) · [team plan](docs/team_plan.md) · [client message](docs/client_message.md) · [order data report](docs/data_report.md) · [AI tools used](docs/ai_tools.md). PDF copies, used to check the page limits, are in [docs/pdf](docs/pdf)
- **Release gate evidence:** [a failing change blocked, then reverted](docs/release_gate_evidence.md)

## Run it (about 5 minutes)

You need Docker and a Gemini API key.

```bash
cp .env.example .env          # then put your key after GEMINI_API_KEY=
docker compose up -d --build --wait
curl -s localhost:8000/health
```

Send the sample messages, one line at a time:

```bash
while IFS= read -r line; do
  curl -s -X POST localhost:8000/webhook -H 'Content-Type: application/json' --data-binary "$line"; echo
done < data/events.jsonl
```

Approve a refund: open <http://localhost:8000/approvals>, choose the brand, and use the token `dev-aurora`, `dev-bytekart` or `dev-greenleaf`.

Run the proofs:

```bash
make reset   # the evaluation needs a clean database
make eval    # 49 cases (13 attacks) plus 3 known gaps that are expected to fail; exit code 1 blocks a release
make load    # 50 simultaneous messages with 20 duplicates, then racing approvers
make kill    # SIGKILL in the middle of refunds, restart, check the provider
```

Without a key the service still starts and runs in fallback mode (order lookups and handovers only).

## How one message is handled

1. **Register.** The event is inserted with the key (brand, event id). A repeat delivery finds the row and returns the saved answer. It never does work of its own.
2. **Understand.** The model gets one brand's policy, this customer's orders for that brand, and the message. It returns JSON: intent, order, address, refund reason, and a policy answer in the customer's language. It has no tools.
3. **Decide and act.** One database transaction, one customer at a time:
   - a message that arrives late (its `seq` is not newer than the last one handled) is dropped only if a newer message about the same order was already handled; a late request about a different order is still carried out;
   - the order must belong to this brand and this phone number, or it is "not found" (the same answer whether or not it exists elsewhere);
   - the brand's policy version in force on the message's date decides what is allowed;
   - the action, the reply and an audit entry are saved together.
4. **Reply.** Every reply that reports an action is a fixed sentence, so the model cannot claim something happened that did not. The model's own words are used only for policy answers, after checks.

## How each requirement is met

| Requirement | Where | How |
|---|---|---|
| Clean orders, report fixes | `app/orders_clean.py`, [report](docs/data_report.md) | Fix only what has one right answer; flag the rest; flagged orders go to a human |
| Reply in the customer's language | `app/replies.py`, `app/llm.py` | Bengali script decides Bangla; the model tells Banglish from English |
| Only that brand's policy and that customer's orders | `agent._own_orders` | One query reads orders, always by brand and phone; the model sees nothing else |
| Lookup, cancel, address change, refund, handover | `app/agent.py` | One function each, driven by the policy's rules |
| Refunds above BDT 2,000 need a human | `app/refunds.py`, `/approvals` | Refund row waits in `pending_approval`; the amount comes from the order record, never from the message |
| Duplicates and out-of-order messages | `events` key, `conversations.last_seq` | See steps 1 and 3 |
| Model slow, down or wrong | `app/llm.py` | Time limit, second model, circuit breaker, then keyword rules. Rules may look up an order, hand over, or queue a refund request for a person; they never cancel, change an address or move money. Wrong output is caught by validation and by code checks (the address must appear in the message; the order must be the customer's) |
| Unreliable payments, never twice | `app/refunds.py` | Unique (brand, order); row saved before the call; same idempotency key every attempt; ask the provider before every attempt; a timeout means unknown |
| Crash safety | `main.recover_after_restart` | Refunds in flight are resumed through the ask-first path; unanswered messages are answered |
| 50 concurrent, two approvers | [load test](reports/load_test_report.md) | Per-customer lock; approval is one conditional UPDATE, so one click wins and the other gets 409 |
| Policy changes without redeploy | `POST /api/policies/{brand}` | New version with an effective date; every response and audit entry carries the version used |
| Audit | `GET /api/audit?tenant=&ref=` | Actor, inputs (message, model output, orders shown), decision, reasons, policy version, time |
| Infrastructure as code, CI, rollback | `infra/`, `scripts/bootstrap_server.sh`, `.github/workflows/` | Terraform plus one script take an empty AWS account to a deployable server; CI runs evaluation, load and crash tests and only then deploys; an unhealthy release is rolled back automatically; the manual `rollback` workflow was run against the live server (back one release, then forward) |
| Model outage and cost | `app/llm.py`, [evaluation](reports/eval_report.md) | Fallback chain above (case F06 takes the main model away and the second one answers). A second provider can be added with two settings (`SECOND_PROVIDER_*`); none is configured yet. Measured cost is in the evaluation report (limit USD 0.005) |

## API

| Method and path | Who | Purpose |
|---|---|---|
| `POST /webhook` | messaging platform | One line of `events.jsonl` in; reply and action out |
| `GET /approvals` | approver | Page to approve or reject refunds |
| `GET /api/approvals?tenant=` · `POST /api/approvals/{id}?tenant=` | approver (`X-Token`) | Same, as an API. Body: `{"decision": "approve", "approver": "name"}` |
| `GET /api/audit?tenant=&ref=` | brand (`X-Token`) | Audit entries for an event id or refund id |
| `GET` / `POST /api/policies/{tenant}` | brand (`X-Token`) | List versions / publish a new one |
| `GET /api/outbox?tenant=` | brand (`X-Token`) | Follow-up messages owed to customers |
| `GET /admin/pending` · `/admin/metrics` · `/admin/orders-report` | admin (`X-Token`) | Unfinished work, cost and latency per brand, cleaning report |
| `GET /health` | anyone | Liveness, release, counts of open work |

A brand's token opens only that brand. `/admin/test/*` (seed an order, break the model on purpose) exists only when `ENABLE_TEST_ENDPOINTS=1`; it is off in production.

## Decisions worth knowing

- **Automatic refunds are rare on purpose.** One is paid without a person only if the amount is BDT 2,000 or less, the policy needs no photo and no returned item, and the time limit is provably met. With this data that means GreenLeaf damaged items.
- **The export has no delivery date.** A time limit is confirmed only when even the order date is inside it; otherwise a human decides.
- **When the policy is silent, a human decides.** Aurora's policy says nothing about cancelling, so the agent does not cancel Aurora orders.
- **A late older message never undoes a newer one.** It is dropped only when a newer message about the same order was already handled.
- **Aurora's policy file is two versions**: the March policy and the November notice that changes it. Both are stored; the message's date picks one.

## Known limits

The first three run as failing tests in every evaluation (cases K01 to K03) and are listed in the report under "What still fails".

- No conversation memory. Each message is understood on its own, so "yes, that one" after "which order?" is not understood.
- The webhook trusts the `tenant` and `sent_at` fields. Production needs a signed webhook per brand.
- A confidently wrong model can open an approval request on the customer's own order. It cannot move money without a human.
- Follow-up messages (refund sent, rejected, delayed) are written to an outbox table; nothing sends them to a channel yet.
- Policy is kept twice (text and rules) and can drift.
- Photo evidence is asked for but not checked; a human does that.
- A rejected refund cannot be reopened without a database change.
- The webhook has no rate limit per sender. A daily cap on model calls (`LLM_DAILY_CALL_CAP`, set to 10,000 on the live server) bounds the model bill; past it the service answers in fallback mode.
- Both models are Google's. In a full Google outage only lookups, handovers and queued refund requests work.
- One instance, database on the same disk, no backups; Terraform state is kept on the deployer's machine. See the architecture document for what replaces this.
- The mock payment provider keeps its records in memory, so restarting it forgets past refunds. Our own records do not depend on it.

## Layout

```
app/          the service (agent.py is the pipeline; refunds.py is the only place money moves)
data/         the data pack as received
vendor/       mock_payments.py, unmodified (CI checks its checksum)
evals/        the evaluation
loadtest/     load test and crash test
infra/        Terraform, production compose, deploy and rollback scripts
docs/         postmortem and Part B documents
reports/      latest evaluation, load and crash test results
```
