# 0504 Only a run that can deploy joins the deploy queue

## Context

`deploy.yml` runs after every completed ci run. Its plan job deploys only for a push to `main` or a manual dispatch (decision 0503), so a pull request's ci run starts a deploy run that does nothing. But the whole workflow shared the `deploy-production` concurrency group, and GitHub keeps only the newest pending run in a group, cancelling the older one. On 2026-12-04 PR 536's ci run finished while the deploy of `main` (run 47257331430) was waiting, and its empty deploy run (47260352129) took the pending place. Had no later push followed, `main` would have stayed undeployed with nothing to say so: the failure decision 0503 fixed for failed commits, through a different door.

## Decision

The concurrency group is `deploy-production` only when the plan job's own condition holds (`workflow_dispatch`, or a ci run from a push). Every other run gets `deploy-skip-<run id>`, a group of its own, so it never waits on or cancels a real deploy. A test checks that the group expression uses exactly the plan job's condition, so the two cannot drift apart.

## Consequence

A pull request's deploy run finishes at once, skipped, without touching the queue. The queue now holds only runs that can deploy, and decision 0503's rule (a failed commit's run deploys the newest green commit) covers the rest. If the plan job's condition changes, the group expression must change with it, or the test fails.

## The green-commit listing needs `actions: read`

Decision 0503's fallback lists main's green ci runs with the workflow token, but the workflow granted only `contents: read` and `deployments: write`. On 2026-12-04 the listing answered 403, and because it ran inside a `for` list, `bash -e` did not stop: the loop read the error text as commits, found none on main, and skipped. #531 stayed undeployed, and the summary blamed a missing green commit. The workflow now grants `actions: read`, and the listing is an assignment, so a failed call fails the plan step where it shows. Tests cover both.
