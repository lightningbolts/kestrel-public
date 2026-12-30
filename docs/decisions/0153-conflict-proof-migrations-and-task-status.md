# 0153 Migration ids and task files that parallel pull requests don't fight over

Date: 2026-11-26

Task: K-158. Builds on decision 0134.

## Context

Several sessions work at once, each on its own branch and pull request, and most merge by squash auto-merge with no up-to-date rule (decision 0134). Two files caused most of the conflicts:

- **Alembic ids.** A new migration took the next number. Two branches started together both wrote `0027_…` with `revision = "0027"` and `down_revision = "0026"`, so the later one had to rename two files, change its id, and point at the new head. On 2026-11-26 PR 196 and PR 203 both added a migration after 0026, and PR 203's `0029_early_actions` still follows `0026` while main's head is `0028`.
- **`docs/TASKS.md`.** AGENTS.md section 7 told every pull request to mark its task done there, and every new task was appended at the end of the one file, so any two pull requests that add tasks conflict.

What Alembic actually needs: `env.py` and `sqlfile.py` run each revision's `.sql` file, and Alembic orders revisions by `down_revision`, never by file name or number. Ids are free-form strings; the repo already mixes `0001`…`0028` with `k06_source_hashes`, `k32_vote_casts_vote`, and others, and production's `alembic_version` (a `varchar(32)`) stores whichever id is the head. `make migrate` already failed on two heads (`alembic upgrade head` refuses), but only in `make test`, after the database was up.

Drizzle names its own files (`0011_workspace_state_map.sql`), and `drizzle-kit migrate` applies them in the order of `meta/_journal.json`. That journal is one shared file, so two Drizzle migrations at once already conflict in it, and the cross-pull-request check compares Drizzle numbers.

## Decision

1. **New Alembic revisions take the id `k<task>_<slug>`**, for example `k158_task_status`, with files `<id>.py` and `<id>.sql`. Task numbers are reserved one per pull request, so the id is unique without coordination. A second migration in one task takes another slug. The id must fit 32 characters. A date in the id (`k158_20261126_…`) was considered and left out: it adds 9 characters toward the 32 and no uniqueness the task number does not already give. Chaining still goes through `down_revision`, set to the head of main.
2. **Existing migrations stay byte for byte.** `0001` to `0028` and every `k…` file keep their names and ids, so production's `alembic_version` still resolves. Numbered ids are still allowed: the rule is about uniqueness, not form, so the numbered migrations in open pull requests (`0029_early_actions`, `0030_house_floor`) pass as long as they chain to the head.
3. **`scripts/checks/migrations.py` runs in `make check`** on the tree (in CI, the pull request merged with main). It fails unless every revision id is unique and at most 32 characters, every stub has its `.sql` file, every `down_revision` names a revision in the tree, and the history has exactly one base and one head. A branch whose migration does not follow main's head fails, because the merged tree has two heads. A merge revision (a tuple `down_revision`) is accepted if it leaves one head.
4. **`scripts/checks/migration_collisions.py` is unchanged in what it checks**: it still fails the newer of two open pull requests that claim the same `down_revision`, the same revision id, or the same Drizzle number. Only its wording changed: the fix is now "once the older one merges, point your `down_revision` at it", one line with no rename.
5. **Drizzle is not changed.** drizzle-kit chooses the numbers and the journal orders them; renaming would break `drizzle-kit migrate` and the snapshot check (`scripts/checks/drizzle_snapshot.py`, decision 0006), and the journal conflict already stops two at once.
6. **New tasks are their own files, `docs/tasks/K-<number>.md`**, with the same fields as before and a `# [ ] K-NNN Title` heading. A pull request marks its task done in that file. `scripts/checks/tasks.py` runs in `make check`: it fails on a misnamed file, a missing status heading or "Done when" line, a heading whose number differs from the file name, or a task number already in `docs/TASKS.md` or another file. `make tasks` prints every task in build order: `docs/TASKS.md` as written, then the files by number. There is no generated index in the repo, because a committed index would be a shared file again.
7. **The tasks already in `docs/TASKS.md` stay there, for now.** Only two lines were added at its top (pointing to `docs/tasks/`); every task's text and order is unchanged (`diff` of the file before and after shows only those two lines). Moving all 91 tasks out today would conflict with every open pull request that appends to the end of the file (PRs 200 to 203 add K-104 to K-157 there, and the K-106 branch builds on PR 203). Leaving the file in place lets those appends merge cleanly with this change. A legacy task is marked done in place, a one-line edit that rarely conflicts.

## Consequence

- Two branches started together can no longer pick the same migration id, and the usual fix after a collision is one changed line. Two migrations after the same head still collide, by design: Alembic needs one chain, and both checks catch it.
- A migration error shows in `make check`, in seconds, instead of in `make test` after a database is built.
- Open pull requests need no change for this decision. PR 203 (and the K-106 branch on it) must still point `0029_early_actions` at `0028` instead of `0026` before it can merge, as it had to before: main has two heads otherwise. They may keep their numbered ids.
- New tasks no longer touch `docs/TASKS.md`. Moving the existing tasks into `docs/tasks/` is a later, optional step once PRs 200 to 203 have merged; it would only save conflicts on status edits to old tasks.
