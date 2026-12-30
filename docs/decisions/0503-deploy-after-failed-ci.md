# 0503 A failed commit's deploy run deploys the newest green commit

## Context

The `deploy-production` concurrency group runs one deploy at a time and keeps only the newest pending run (decision 0117). On 2026-12-03 the deploy run for green `bd652a75` (#526 to #529) waited behind the running deploy of `d28632cf`. Then `1ce02f43` (#524) failed ci, and its run, although its plan would skip, took the pending place and cancelled the green run. Production stayed on `d28632cf` with four merged pull requests never deployed, and nothing said so: the `production` environment's records showed `bd652a75`, because GitHub stamps them with main's tip (decision 0117).

## Decision

- The plan job runs for every ci run from a push to `main`, whatever its conclusion. A pull request still never deploys.
- When the triggering commit's ci did not pass, the plan does not deploy that commit. It takes the newest commit on `main` among the last ten green ci runs from pushes to `main` and deploys it under decision 0117's checks: on `main`, and ahead of the last commit the plan recorded.
- If production already has that commit, the plan skips instead of redeploying it. If there is no green commit, it skips.
- A green commit's own run is unchanged.

## Consequence

- A failing merge can no longer strand the green commits merged before it. The worst case is a delay of one deploy, not a lost one.
- The plan job of a failed run takes the `archbox-main` runner for a few seconds of API calls.
- `services/ingest/tests/test_deploy_plan.py` covers the fallback with a stubbed `gh`.
