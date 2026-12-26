# AI tools used, and where they were wrong

**Tool:** Claude Code (Anthropic), used for most of the code, the tests and first drafts of the documents. I directed the design decisions, reviewed the output and ran everything.

**Runtime model:** Google Gemini (`gemini-3.5-flash-lite`, fallback `gemini-3.1-flash-lite`).

## Where the tool was wrong, and how it was caught

| What went wrong | How it was caught | Fix |
|---|---|---|
| It configured `gemini-2.5-flash-lite` from memory. That model is closed to new API keys. | The first full evaluation: every message was answered by the fallback rules and 24 of the 47 cases then in the suite failed. The audit log showed a 404 from Google. | Listed the models the key can use, switched, and took prices from Google's pricing page instead of memory. |
| The first evaluation checks were too loose. A Banglish question answered in English, with the whole policy instead of the customer's case, counted as a pass; so did a delivery question answered without the delivery time. | Reading the actual replies after a clean result that looked too good. | Tightened the prompt and added checks for language and for the specific fact. |
| It first reported the incident total as BDT 16,410. | Recomputing from the log with a script before writing the postmortem: BDT 16,510. | Corrected everywhere. |
| A shell command to test models returned an empty 404 for a model that works. | The same model answered when called from the service. The shell had mangled the URL. | Fixed the quoting; not a service bug. |
| The first CI pipeline pushed the image to GitHub's container registry and the push was denied, so the first deploy job failed. | The first pipeline run. | Removed the registry: the pipeline copies the image to the server over SSH. Then ran a real rollback and roll-forward on the live server to prove that path. |
| The architecture diagram was written as Mermaid, which printed as raw code in the PDF. | Opening the rendered PDF instead of trusting the page count. | Replaced with an SVG file that renders the same everywhere. |
| Its first out-of-order rule dropped every late older message, including a genuine request about a different order. | Reviewing the system against each line of the assignment. | A late message is now dropped only if a newer one about the same order was handled (case D04). |
| The crash test failed once in CI although every order was paid exactly once. Its random test order numbers had collided with an unrelated order waiting for approval. | The pipeline run after the release-gate demonstration. | Order numbers for tests now come from a much larger range, and the check also matches on brand. |
| A model that confidently returns a wrong intent can open an approval request on the customer's own order from an unrelated message. | Failure case F04 in the evaluation. | Not fixed: a human still has to approve before money moves. It runs as known-gap case K03 in every evaluation. |

## What I checked by hand rather than trusting

- The incident log, line by line for the two patterns (timeout then retry; message given to a second worker).
- That "no double refund" is asserted by asking the payment provider, not by reading our own database or the reply text.
- Every reply to the 12 sample messages.
