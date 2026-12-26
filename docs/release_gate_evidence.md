# Release gate: evidence that a failing release is blocked

The requirement: a CI pipeline runs the evaluation, blocks a release that fails it, and can roll back. Each part was exercised on the real repository and the real server on 26 December 2026.

## 1. A failing release is blocked

I pushed a deliberately unsafe change to `main`: the automatic refund limit raised from BDT 2,000 to BDT 20,000 (commit `0f7b656`).

| | Result |
|---|---|
| Pipeline run | [51939729422](https://github.com/Salekeen/fde-support-agent/actions/runs/51939729422) |
| `evaluate` job | **failed** |
| `deploy` job | **skipped** |
| Cases that caught it | M02, M03, M04, M06 (critical) and A03: refunds above BDT 2,000 were paid without a person |
| Live release before the push | `162db80` |
| Live release after the push | `162db80` (unchanged) |

The change was then reverted. The first pipeline run after the revert failed for an unrelated reason (a flaw in the crash test's own bookkeeping, described in `docs/ai_tools.md`); with that fixed, the next run passed and deployed.

## 2. An unhealthy release is rolled back automatically

`infra/deploy.sh` starts the new image and waits for its health check. If it does not become healthy it restarts the previous image and the pipeline fails. The pipeline then checks that the public URL reports the new release and rolls back if it does not.

This path was not triggered by a real unhealthy release; it is covered by the script's logic only.

## 3. Manual rollback

The `rollback` workflow was run against the live server twice:

| Step | Live release reported by `/health` |
|---|---|
| Before | `6685620` |
| After `rollback` with no input (previous release) | `37ff17a` |
| After `rollback` with input `6685620` (a named release) | `6685620` |

The database is not rolled back. Schema changes are additive, so an older release runs on the newer schema.
