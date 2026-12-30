# 0752 Chat pin, search, and undo by deferred delete

- **Status:** accepted
- **Date:** 2026-12-12

## Context

K-743's saved chats listed every thread newest first and deleted one only after the site's confirm
step. K-795 moved the list into the dialog's sidebar, where a reader now expects to keep a few
chats at hand, find an older one by a word from it, and recover a mistaken delete without a modal.
The saved-chat table already has a per-user keyset page and row-level security; the list needs a
pin, a search over titles and message bodies, and a delete that is reversible without a second
network round trip.

## Decision

**Pin.** `app.ai_threads` gains `pinned boolean not null default false`. The thread page orders
`pinned desc, updated_at desc, id desc`, and the opaque cursor carries the pinned flag so the
keyset comparison resumes inside or across the pinned group. `PATCH /api/assistant/threads/[id]`
accepts `{ pinned }` alone or with `title`; a pin changes only that column, never `updated_at`, so
pinning does not reorder the unpinned group. The oldest-thread prune orders `pinned asc,
updated_at asc, id asc`, which takes the oldest unpinned chat first and takes a pinned chat only
when every chat is pinned. The new `(user_id, pinned desc, updated_at desc, id desc)` index serves
the forward page and the backward prune; K-741's existing index stays because a schema test pins it.

**Search.** `GET /api/assistant/threads?q=` trims the query, accepts 2 to 80 characters, escapes
`%`, `_`, and `\`, and matches `title` or any message body with `ilike`. It returns at most 30 of
the signed-in user's chats, newest first, each with up to 100 characters around the first body
match (null when the title matched). The query always names `user_id` and runs through the same
row-level-security transaction as every other route. Migration `0035` adds GIN `gin_trgm_ops`
indexes on `ai_threads(title)` and `ai_messages(body)`; `pg_trgm` is already installed in
`schema.sql`.

**Undo by deferred delete.** The sidebar removes the row at once and shows "Chat deleted. Undo" in
a reserved slot. No DELETE is sent while the six-second toast lives. Undo restores the row in place
and sends nothing. The held DELETE is flushed when the toast expires, when another delete starts,
when the dialog closes, or on `pagehide`; a failure restores the row and shows the existing failure
note. "Delete all" keeps its confirm step because it is destructive and bulk.

**Automatic title.** A new thread's title is the first question collapsed to single spaces, at most
60 characters, cut back to the last word unless that leaves under 20 characters, with trailing
punctuation at the cut removed and one ellipsis only when text was cut. There is no model call.
A rename overrides it, and a renamed thread is never retitled because titles are set only when the
thread is created.

## Part B: turn management, export, and shortcuts

**Last-pair route.** Part B needs the saved thread to replace its final turn, not stack a second
copy. `DELETE /api/assistant/threads/[id]/messages/last` runs `dropLastPair` inside the same
`asUser` transaction as every sibling route. It locks the thread, reads its last two messages
newest first, and deletes them only when the newest is an assistant message and the one before it
is a user message. Otherwise it answers `409 {error:"no_pair"}`; another user's thread (or an id
whose thread the caller cannot see) is `404`, a malformed id is `400`. Success decrements
`message_count` by two, sets `updated_at = now()`, and keeps the thread even when it is now empty;
the title never changes. Regenerate and Edit await this DELETE before starting the new turn, so a
successful replacement is one pair in the account. A failed DELETE does not block the turn; its
answer carries the existing quiet save note.

**Shortcuts.** The map is pure (`lib/assistant/client/shortcuts.ts`): Mod+K toggles, Mod+Shift+O
starts a new chat, Alt+ArrowUp/Down step through the sidebar's chats (and work from the composer),
and `?` opens help. Mod is Cmd on a Mac and Ctrl elsewhere; a modifier set that does not match
exactly is ignored, and ordinary typing keys stay out of inputs, textareas, and contenteditable.
Mod+K is registered inline in the already-eager `HeaderCapsule` because its effect is about 350
bytes gzipped and imports nothing new, so opening works before the lazy drawer chunk has loaded;
all other shortcuts live in the drawer's one listener while it is mounted. The help popover is a
non-modal, absolutely positioned two-column definition list that fits 320 px, closes on Esc or an
outside click, and returns focus to its `?` button.

**Drafts.** The composer's unsent text is per chat in `sessionStorage` under
`kestrel.ask.draft.<threadId|new>`, written after 300 ms and on close, restored on open or when a
chat is chosen, and cleared on send or delete. Only the typed text is stored; every read and write
is wrapped, so a browser without storage behaves exactly as before.

**Export.** Export is client-side and produces Markdown only: a title, the export date, each turn's
question and answer as stored, and a Sources list. The file name is a slug plus the date. No share
link or public URL is created.

## Consequences

- Pinning is cheap and does not disturb the newest-first order of unpinned chats.
- Search is index-backed for ordinary queries; a 2-character query may scan, but it is always
  bounded to the signed-in user's rows.
- A reader can recover a delete without a modal, while the database never sees a row that the
  reader will keep.
- The DELETE is at most six seconds late. Closing the dialog or leaving the page does not lose it.
- The old thread index is redundant with the new one; keeping it preserves K-741's schema assertion
  and costs one more index on a small per-user table.
