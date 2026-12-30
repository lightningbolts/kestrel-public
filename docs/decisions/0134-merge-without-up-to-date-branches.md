# 0134. Merge without up-to-date branches, and guard the migrations

## Context

Main required a branch to be up to date with main before its `ci` check counted. With about 30
pull requests open and one CI run taking 30 minutes or more, every merge put all the others
behind, and each one had to update and run CI again. Pull requests merged one at a time, about one
per CI run, however many archbox runners were free. The repository belongs to a user account, so
GitHub's merge queue is not available.

## Decision

The owner turned the up-to-date rule off on 2026-11-25. The `ci` check is still required, and it
runs on the pull request merged with main as main was when the run started.

Two kinds of collision could now reach main:

- A text conflict. GitHub refuses to merge a pull request that conflicts with main, so it waits
  until someone merges main into it and resolves the conflict.
- Two migrations that each pass alone. Two Alembic migrations after the same revision give Alembic
  two heads, and two Drizzle migrations with the same number take one slot in the journal.
  `scripts/checks/migration_collisions.py` runs in CI on every pull request. It compares the
  migrations a pull request adds with those every other open pull request into main adds. When
  two claim the same place, the older pull request (the lower number) keeps it, and the newer one
  fails until it is renumbered or the older one merges. The same file in two pull requests, one
  built on the other, is not a collision.

A migration that follows one still in an open pull request (0024 after an unmerged 0023) fails
CI by itself, because `make migrate` finds no 0023 on main, so it cannot merge first.

## Consequence

Ready pull requests merge as soon as their own CI passes. The CI run on main after each merge
still checks the combination, and a failure there is fixed on main at once.
