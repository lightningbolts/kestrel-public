# 0117 Deploy any commit on main that is newer than production

## Context

Decision 0007 made `deploy.yml` deploy only the current tip of `main`, so a rerun of an older commit's CI could not roll the code back behind migrations that already ran. On 2026-11-25 and 26 about ten pull requests were on auto-merge. CI on `main` took longer than the gap between merges, so every green run found that `main` had moved and deployed nothing. No web deploy shipped from 20:27 UTC (af61657) until merges paused, although each commit after it passed CI.

## Decision

- The plan job deploys a green commit when it is on `main` (the tip or an ancestor of it) and is ahead of the last commit the plan deployed.
- The plan keeps that record itself: when it decides to deploy, and before any job runs, it creates a GitHub deployment for the commit in a `kestrel-release` environment that nothing else writes. Recording first means an older commit can never deploy after this one's migrations start, even when this run fails.
- The `production` environment's own deployment records are not used. For a `workflow_run` event GitHub stamps them with the tip of `main`, not the commit `ci` tested, and `worker-job.yml` also creates them without deploying code.
- It deploys nothing for a commit that is not on `main`, or for one the record has already passed. A retry of the recorded commit still deploys, as before.
- The workflow token gains `deployments: write` for the record.

## Consequence

- During a burst of merges, production moves forward on each green run instead of waiting for a quiet tip. The `deploy-production` concurrency group still runs one deploy at a time and keeps only the newest pending run, so a burst skips middle commits.
- The first run after this change finds no record and deploys whatever green commit on `main` it was given.
- Rollback still means a revert on `main`. Migrations still only move forward, because a deployed commit is always a descendant of the last one.
- `services/ingest/tests/test_deploy_plan.py` runs the plan step against a stubbed `gh` for each case.

## Note, 2026-11-26: main's CI runs are not cancelled

During the merge burst of 2026-11-26, `ci.yml`'s `cancel-in-progress: true` cancelled each main run when the next merge landed, so no main commit went green and nothing deployed. Main's runs now finish; GitHub keeps only the newest pending run in the group, so main checks at most one commit behind the one running. Pull request runs are still cancelled by a newer push.

## Note, 2026-12-03: a failed commit's run deploys the newest green commit

Keeping only the newest pending run let a failed commit's run displace a green one's, so #526 to #529 never deployed. A run for a failed commit now deploys the newest green commit on `main` instead (decision 0503).
