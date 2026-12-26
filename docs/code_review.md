# Code review: `pr/refund.py`

**Decision: changes requested. Please do not merge.**

Thanks for getting this up quickly. The shape is right (check the limit, call the provider, record the result), but several of these would lose money or leak data in production, and the first one is the same fault that caused the 18 December incident. I've ordered them by how much damage they can do. I'm happy to pair on the first three; they are subtle and nobody gets them right the first time.

## Blockers

**1. An order can be refunded more than once (lines 12-20).**
The loop retries on any exception, including a timeout. A timeout does not mean the provider did nothing: on 18 December it paid and answered late, and our retry paid again. There is also no idempotency key, and nothing stops two requests for the same order running at once: both read the row, both pay, both write `refunded`.
*Please:* create a refund record with a unique key on (tenant, order) before calling the provider; send `Idempotency-Key`; on a timeout, ask the provider whether the refund exists before trying again.

**2. We say "refunded" even when every attempt failed (lines 12-23).**
If all three attempts fail, the loop simply ends and the code carries on: the order is marked `refunded` and we return `{"status": "ok"}`. The customer is told they were paid and they were not.
*Please:* only record success after a confirmed 200, and return an explicit pending or failed result otherwise.

**3. A live payment key is in the source and in the logs (lines 3 and 22).**
`PAY_KEY = "sk_live_..."` is committed, and `print(..., PAY_KEY)` writes it to the log on every refund. Anyone with repo or log access can move money.
*Please:* treat the key as leaked and rotate it today, load it from the environment, and never log it.

**4. SQL injection (lines 8 and 20).**
`order_id` is pasted into the SQL with `%`. An order id of `x' OR '1'='1` marks every order refunded. Order ids arrive from customer messages.
*Please:* use parameters: `db.execute("... WHERE tenant = ? AND order_id = ?", (tenant, order_id))`.

**5. The brand is ignored, so the wrong brand's order can be refunded (lines 8 and 20).**
`tenant` is accepted and then only printed. Order ids repeat across brands (ORD-2001 exists at both Aurora and ByteKart), so the SELECT can return another brand's order, and the UPDATE marks every brand's order with that id. This is the cross-brand mix-up the client already complained about.
*Please:* put `tenant` in every WHERE clause, and also check the order belongs to the customer asking.

**6. The amount and the approval come from the caller and are never checked (lines 7-11).**
- `row` is fetched and never used. A missing order, a cancelled order, or one already refunded all go through.
- `amount` is whatever was passed in, not the order's total. BDT 50,000 can be refunded on a BDT 500 order.
- `float("nan") > 2000` is `False`, so a NaN amount skips approval. A negative amount goes to the provider as-is.
- `approved` is a flag anyone can set to `True`; there is no record of who approved. `approved == False` also lets any other value (`None`, `"no"`) through as approved.
*Please:* take the amount from the order row as an integer, check the order's status, and make approval a stored decision with the approver's name that this function reads, not a parameter.

## Should fix before merge

**7. No timeout on the provider call (line 14).** `requests.post` without `timeout=` can hang forever and take the worker with it.

**8. The request does not match the provider's contract (lines 14-15).** The provider expects `{tenant, order_id, amount_bdt}` with an integer amount; this sends `{order, amount}` with a float. It returns 400 every time, which problem 2 then reports as success. This suggests the "tested locally" run did not reach the real provider; what did the test cover?

**9. Retries ignore what the provider said (lines 12-19).** A 429 means slow down, yet we retry immediately, three times, with no backoff. A 400 will never succeed, yet we retry it. `except Exception: pass` hides every error, including our own bugs.

**10. Payment and database update are not tied together (lines 14-21).** If the process dies after the provider pays and before `commit`, nothing records the refund and the next request pays again. Writing the record first (problem 1) fixes this too.

**11. One SQLite connection shared across threads (line 5).** `check_same_thread=False` turns off the safety check without adding a lock. Concurrent requests will interleave on one connection.

## Smaller things

- Use logging, not `print`, and write an audit entry for every refund: who asked, who approved, amount, when.
- Money as `float` invites rounding errors; use integer taka.
- `AUTO_LIMIT` should come from configuration, since each brand may set its own.
- Please add tests with the PR. The ones I'd want to see: same order twice, provider timeout then success, all attempts fail, order from another brand, amount above the limit without approval.

## How to move forward

Have a look at `app/refunds.py` in the main service: it solves 1, 2 and 10 with a refund row, a lease and an ask-first step, and you can reuse it rather than rewrite it. Let's spend an hour together on the timeout case; once that makes sense the rest follows.
