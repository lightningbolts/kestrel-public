# 0156 Decision numbers are unique

- Date: 2026-11-26
- Task: none (owner request). Builds on decisions 0134 and 0153.

## Context

Each decision file takes the next number, and parallel sessions take it at the same time. Main
has six repeated numbers: 0033, 0034, 0046, 0098, and 0099 twice each, and 0153 three times.
0153, the decision on conflict-proof migrations, was itself one of them: three pull requests
took that number on 2026-11-26. A repeated
number makes "decision 0153" in a comment or commit ambiguous.

Decision 0153 made migration ids collision-proof by building them from the task number. That does
not carry over to decisions: many decisions have no task ("Task: none (owner request)"), and
about 700 files in the repo cite decisions by number.

## Decision

1. **Decisions keep `NNNN-short-title.md`.** `make decision-number` prints the next number that
   is free in the checkout, on origin/main (fetched first), and in every open pull request
   (through `gh`). Offline, it uses the checkout alone.
2. **`scripts/checks/decisions.py` runs in `make check`.** It fails on a file not named
   `NNNN-short-title.md` and on two files with one number. In CI the tree is the pull request
   merged with main, so a branch whose number main has since taken fails.
3. **The existing repeats stay as they are**, listed by file name in the check, because other
   files cite them. The list never grows: a third file on a known number fails.
4. **`scripts/checks/migration_collisions.py` also compares decision numbers** across open pull
   requests, so the newer of two open pull requests with one number fails before either merges.
   A pull request stacked on another that edits the same decision file is not a collision.
   Two files with one number collide even when their text matches.
5. **The window decision 0134 accepts for migrations stays for decisions.** If the older pull
   request adds its decision after the newer one's CI passed, the newer one is not rechecked,
   and both can merge. Main's own `make check` then fails, and the fix is one rename.

## Consequence

- A repeated decision number fails CI instead of merging.
- `0153-house-floor-and-faster-roll-calls.md` (PR 206) merged before this check, so it is on the
  known list like the other repeats.
- A collision costs one rename plus its references, made by the newer pull request.
