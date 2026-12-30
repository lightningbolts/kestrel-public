# 0937 The workspace frame and its page may share a private read

- Date: 2026-12-25
- Task: K-1078

## Context

The workspace layout and the page inside it draw at the same time, each in its own transaction. Both need some of the same rows: the count of new actions, and the folders. Each read them for itself.

## Decision

1. `sharedInRequest` (`lib/requestCache.ts`) gives the second caller the first caller's answer, within one request only. The key holds the workspace and the user. It is built on `perRequest` (decision 0826), never on React's `cache()`, which can hand one user's result to another on Workers.
2. Only rows read under the user's own row-level security are shared, and only with that same user in that same workspace.
3. The membership check is not shared. Every transaction binds the user and checks the workspace itself (AGENTS.md rule 16). It costs one small read, sent while the frame does the same, so sharing it would save almost no time.
4. When a shared read fails, the other caller reads for itself.

## Consequence

- A server action that writes and then draws in the same request must not read a shared value before it writes.
- Outside a Worker request (tests, `next start`) nothing is shared.
