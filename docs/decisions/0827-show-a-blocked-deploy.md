# 0827 Show a deploy that CI blocked

## Context

When a commit on main fails CI, the plan job deploys the newest green commit instead (decision 0503). When there is none to deploy, every job is skipped and the run still ends as "success", so a commit that never reached production looks deployed.

## Decision

The plan job sets `blocked` when all of these are true: CI ended as `failure`, `timed_out`, or `startup_failure`; this run deploys nothing; at least one host is set up; and production's last recorded commit does not already contain the failed one. A separate `not-deployed` job then fails the run. The plan job itself still succeeds, so `archbox-keys` runs as before.

A cancelled CI run, a commit already in production, a repository with no hosts, and a green run with nothing newer to deploy stay as they were.

## Consequence

A blocked deploy shows as a failed deploy run, with the failed commit named. A run that deploys an older green commit in place of a failed one still ends as "success"; its plan summary names the commit it deployed. A failed commit is reported even when a newer commit is still in CI.
