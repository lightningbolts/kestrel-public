# 0728 Saved assistant chats: tables, access, limits, retention, and routes

- Date: 2026-12-10
- Task: K-743
- Builds on: rules 15, 16, 17, 25 and 27; decisions 0153, 0157, 0707, 0711, and 0718

## Context

K-735 gave the assistant a turn loop and two routes, but a turn ends with the browser tab. The
plan's phase A keeps a reader's chats on their account so the same conversation opens on another
device. It stores only what the reader asked and what the model finally answered: tool results,
handles, and code stay per turn, and the model key never leaves the browser. Two tables hold the
rows, the nightly job deletes threads idle for 12 months, and the account page lets a reader delete
everything.

The rules bind the shape. Rule 15 needs row-level security on every `app` table that holds
workspace data; rule 16 keeps every read and write behind `lib/db`'s helpers; rule 17 needs a
session and a rate limit on every route. The 12-month delete is a scheduled clear of `app` rows,
the pattern decision 0157 and the bot's 30-day text clear already use, run as `kestrel_ingest`.

## Decision

### 1. Tables

Drizzle migration `0033_ai_chat_history` adds two tables and their policies and grants, and
`schema.sql` carries the same text (rule 23). Closed sets are `text` with a `CHECK` (rule 27).

- `app.ai_threads`: `id`, `user_id` (users, cascade), `title` (1 to 120 characters), `workspace_id`
  (workspaces, cascade; null unless the thread used workspace data), `client_id` (clients, cascade;
  a guest's client), `created_at`, `updated_at`, `message_count` (0 or more). A client id requires a
  workspace id. The paging index is `(user_id, updated_at desc, id)`.
- `app.ai_messages`: `id`, `thread_id` (threads, cascade), `user_id` (users, cascade), `role`
  (`user` or `assistant`), `body` (64 KB), `sources` (jsonb, the links cited), `steps` (jsonb, one
  line per step), `checks` (jsonb, nullable), `provider`, `model`, `mode` (`byok` or `on_device`),
  `created_at`. The paging index is `(thread_id, created_at, id)`.

No column holds a tool result, a handle, code the model ran, or a key.

### 2. Access

Both tables enable and force row-level security. A thread is readable, writable, renamable, and
deletable only by its own user. A thread with a `workspace_id` is visible only while that user is a
member of the workspace; for a guest (`client_id` set) only while still that client's guest. This is
exactly `app.can_read(workspace_id, client_id)`, the helper the neighbouring `ai_outputs` workspace
answers use. Messages repeat their thread's test, so a hidden thread's messages are hidden too.
There is no sharing between users.

`kestrel_web` gets select, insert, update, and delete on both tables. `kestrel_ingest` gets select
of the columns the retention delete reads and delete on both, with a retention policy on each; its
delete of a thread cascades to its messages as the referencing table's owner, so the cascade is not
subject to the retention role's row-level security.

### 3. Limits, paging, and retention

- At most **5,000 threads per user**. Creating the 5,001st prunes the user's oldest thread by
  `(updated_at, id)` in the same transaction, under a per-user advisory lock.
- At most **200 messages per thread**. The 201st answers 409 `thread_full`.
- The list carries `nearCap: true` at **4,900** threads, from one indexed count, so the drawer can
  warn before a prune.
- **12 months idle**: `python -m kestrel_ingest.chat_retention` deletes threads whose `updated_at`
  is older than 365 days, nightly at 8:17 UTC. Messages cascade.
- Delete all removes every thread and message for the user in one statement inside one transaction.
- Reads are keyset-paged with opaque base64url cursors: threads at 30 a page newest first, messages
  at 50 a page oldest first. The list is read only when the drawer opens, never on page render
  (rule 25).

### 4. Routes

None is public. The middleware answers 401 without a session and applies the per-user rate limit;
each handler checks the session again and answers `Cache-Control: private, no-store`.

- `GET /api/assistant/threads?cursor=` → `{threads:[{id,title,updatedAt,messageCount,workspaceId}], next, nearCap}`
- `POST /api/assistant/threads` `{title, workspaceId?, clientId?}` → `{id}`. A workspace or client
  id the user is not a member or guest of answers 403.
- `PATCH /api/assistant/threads/[id]` `{title}` → `{id, title}`.
- `DELETE /api/assistant/threads/[id]` → `{deleted: true}`; `DELETE /api/assistant/threads` →
  `{deleted: n}`.
- `GET /api/assistant/threads/[id]/messages?cursor=` → `{messages, next}` (oldest first).
- `POST /api/assistant/threads/[id]/messages` with the message fields validates the body (64 KB,
  100 sources, 40 steps) and bumps the thread's `updated_at` and `message_count`.

Every id must be a uuid (400 otherwise). An id the user cannot see is 404, never 403. A body that
echoes the `X-AI-Key` header's value is refused with `key_in_body`, and nothing logs a header.

### 5. Privacy, terms, and the account row

`/privacy` gains a "Saved chats" section (what is saved, where, for 12 months, how to delete,
the key is never saved, Kestrel reads chats only to run the service). `/terms` gains one matching
line in its AI section. Neon's final words replace the short `// COPY: Neon` placeholders.

`/account/ai` gains a "Saved chats" row whose count is read on the server with the page's existing
`asUser` reads (one indexed count), with Delete all behind the site's confirm step.

## Consequence

- A conversation follows a reader across devices without storing tool results, code, or a key.
- Leaving a workspace or client hides threads that used its data at once, even though the row
  remains until the user deletes it or the nightly job prunes it.
- The tables are capped, indexed, and paged, so the drawer never runs a heavy read when it opens.
- `packages/schema/tests/schema_test.sql` gains new numbered blocks for these tables. That file is
  an existing test; this task appends only and changes no existing line.
