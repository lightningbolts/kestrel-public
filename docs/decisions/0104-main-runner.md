# 0104 A third runner kept for main

## Context

Decision 0089 put every job on two archbox runners. On 2026-11-25 two pull requests held both,
so CI for a push to main sat queued for 19 minutes before it started, and the deploy of merged
work waited behind pull request CI.

## Decision

- A third repository runner, `archbox-3` (`~/actions-runner/archbox-3`, the same
  `gh-runner@.service`, instance 3), carries the label `archbox-main` and not `archbox`, so a
  pull request job never takes it.
- CI for a push to main runs on `[self-hosted, archbox-main]`. Pull request CI stays on
  `[self-hosted, archbox]`.
- Every deploy job runs on `archbox-main`. A deploy follows main's CI, so the two take turns on
  one runner. Worker jobs stay on the shared runners.

## Consequence

Main's CI and its deploy start as soon as they are queued, however many pull requests are in CI.
They depend on one runner: while `archbox-3` is down, main's CI and deploys queue until it is
back. The archbox runs up to three CI jobs at once, so each is slower while all three run.

## Addendum, 2026-11-26

About ten pull requests on auto-merge kept the two shared runners full for hours. Three more
shared runners, `archbox-4` to `archbox-6` (instances 4 to 6 of the same unit, label `archbox`),
take pull request CI and worker jobs. The archbox now runs up to six CI jobs at once. Each uses its
own `ci_<run>` database in the shared Postgres container, which allows 100 connections.

