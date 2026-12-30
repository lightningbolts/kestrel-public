# 0488 Worktrees are removed once their pull request merges

- Date: 2026-12-03
- Task: none (owner request). Same problem as decision 0271, for checkouts instead of databases.

## Context

Every agent session works in its own git worktree: the Claude app makes
`.claude/worktrees/<task>-<hash>`, subagents make `.claude/worktrees/agent-<id>`, and sessions
made `~/Code/kestrel-k<n>` checkouts by hand. Each holds a full checkout plus its own
`node_modules` and `.venv`. Nothing removed one after its pull request merged. On 2026-12-03 the
Mac had 57 under `.claude/worktrees` alone, 62 GB, and free space fell from 119 GB to 74 GB in a
week.

A merged worktree is not always detectable from git alone: PRs merge as squash commits and
`--delete-branch` deletes the remote branch, so the branch's commits are on no remote ref.

## Decision

1. **`make prune-worktrees`** (`scripts/dev/prune_worktrees.py`) removes a linked worktree only
   when all of these hold:
   - It is not locked, and no process has it as its working directory or a file open in it
     (`lsof`). Without `lsof` it removes nothing.
   - `git status` is empty, untracked files included. Ignored files don't count.
   - Its HEAD is on a remote branch, or is exactly the last commit of a merged PR (`gh`). A commit
     made after the merged one keeps the worktree.
   - Its HEAD and reflog haven't changed for 6 hours (`--grace-hours`). The index is not used,
     because any `git status` rewrites it, and the script's own status runs with
     `--no-optional-locks` so it doesn't.

   It removes with `git worktree remove` without `--force`, so git refuses a worktree with changes
   on its own as well. Local branches stay, so `git worktree add <path> <branch>` brings one back.
2. **After a merge**, the kestrel-ship skill's `ship.sh` runs
   `prune_worktrees --pr <n>`, which removes that PR's worktrees at once, without the 6-hour wait,
   under the same other checks.
3. **Once a day**, `make install-worktree-sweep` installs a launchd job on the Mac that runs
   `prune-worktrees` at 04:30, which catches merges done outside `ship.sh` (by hand, or in the
   GitHub UI).

## Consequence

A finished task's checkout goes away the day its PR merges. Worktrees with uncommitted changes,
local-only commits, or a running session stay until a person decides. The archbox's
`k-<n>-run` worktrees are not covered: the script runs there too, but needs its own timer.
