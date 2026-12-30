# 0711 Drizzle journal order

## Context

K-727's migration 0030 added `app.ai_outputs.facts`. Its journal entry's `when` (1796890184931) sorted before 0029's (1797000000000, a hand-set time in the future that K-725 used). The Drizzle migrator applies only those migrations whose `when` is later than the last one it recorded. So production skipped 0030 without an error: the deploy's migrate job passed, and the column was missing. Every read of a person, committee or vote answer then failed with 503 on 2026-12-10. Bill answers were not affected, because their read does not select the column.

## Decision

- **0031 applies 0030's change again**, with `ADD COLUMN IF NOT EXISTS`, the same grant, and a `when` of 1797000000001. Where 0030 already ran (a fresh database, CI), it does nothing. 0030 is left as it is (AGENTS.md rule 23: never edit a merged migration).
- **A new check, `scripts/checks/drizzle_journal.py`, runs in `make check-migrations`.** It requires:
  - journal entries numbered 0, 1, 2, ... in order;
  - each tag starting with its number and having its `.sql` file;
  - each `when` later than the one before.

  0030 is the one named exception, and only while 0031 is present.
- **0029's `when` is in the future**, until 2026-12-11 14:40 UTC. Until then, `drizzle-kit generate` will write a `when` earlier than 0031's, and the check fails the PR. Set the new entry's `when` to the previous `when` plus one.

## Consequence

- A misordered Drizzle migration fails `make check` instead of being skipped in production.
- The deploy's migrate job can still pass while a migration is skipped, so after an `app` migration deploys, check its effect in production (the column or table exists). The kestrel-ship check list says so.
