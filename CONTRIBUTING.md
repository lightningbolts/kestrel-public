# Contributing to Kestrel

Read [AGENTS.md](AGENTS.md) in full before you change anything. It is the rulebook for people and coding agents alike, and CI enforces every rule a machine can check.

## The short version

1. Take one task from `make tasks`. A new task is its own file, `docs/tasks/K-<number>.md` ([format](docs/tasks/README.md)).
2. Branch as `k-<task number>-<short-name>`. Never push to `main`.
3. Read the spec sections the task names (`docs/spec/`). When the spec is silent, ask; do not invent a rule.
4. Write the tests first when the "Done when" check can be a test.
5. Run `make check` and `make test` (setup in the [README](README.md)).
6. Open a pull request. The template fills itself in; complete every heading.
7. Mark the task done in the same pull request. A decision the spec does not cover goes in `docs/decisions/`, numbered by `make decision-number`.

## Never

- Pay for data, commit a secret, or commit a file over 1 MB.
- Edit a database by hand, or edit a merged migration.
- Run a migration, backfill, or delete against production.
- Delete, skip, or loosen a test to make a change pass.

Security problems go to [SECURITY.md](SECURITY.md), not to an issue.
