# 0824. Alerts open at once, and a workspace request holds fewer database connections

## Context

Clicking an alert waited for its read mark before navigating, and that action opened four connections in turn. The workspace layout opened five more at once beside the page's own, near the six simultaneous connections a Worker request may hold. Every signed-in request also spent a connection turning the Click account into an `app.users` id.

`pg` sends one query at a time by default: `Promise.all` on one client only queues, one round trip each. Its `pipeline` option sends queued queries without waiting for each answer.

## Decision

- **The bell navigates first.** A plain click closes the panel and calls `router.push`, then saves the read mark in the background. The bell fetches its list and saves marks through the authenticated, uncached `/api/inbox` route. This avoids Next.js Server Action full-page reloads when a deployment changes action IDs or a session expires. A missing session returns JSON 401, and `keepalive` lets a save continue during navigation. Only the inbox list loads ahead of time. Opening the bell, hovering over an alert, or focusing it must never load the bill page, which can mark activity seen and record a view.
- **One transaction per mark.** The mark, the unread count, and the user's workspace ids run together. `sendToSelf` takes those ids and opens no connection.
- **One connection for the workspace layout.** The header, menu, and folder tree are read in the layout's `loadWorkspace` transaction, under the same user id, row-level security, and membership check. The nav bar's unread count now uses the bell's rule: sent alerts in live workspaces, up to the badge cap.
- **Pipelining is opt-in.** `asUser` and `loadWorkspace` take `pipeline: true`; only the mark actions, the workspace layout, and the workspace home use it. Postgres still runs the statements one at a time, in order. A savepoint (`optional()`) must never be issued beside other queries.
- **Each signed-in request checks the account.** React’s `cache()` shares the result of `currentUserId()` within the request. The next request checks Postgres again so a deleted account immediately loses access.

## Consequence

- The bell applies only the latest save’s unread count. A failed save invalidates the optimistic list and requests fresh rows and a count even if the list was just loaded.
- The account lookup uses a separate connection before the mark or layout transaction.
- The layout's header read is no longer retried on its own. A missing profile row still falls back to the session's claims, but a failed query fails the layout, as a failed unread count or menu read already did.
- Pipelining was tested against local Postgres, not through Hyperdrive. If Hyperdrive misbehaves, removing `pipeline: true` at the three call sites restores one query per round trip, still on one connection.
- `apps/web/test/k916-views.test.tsx` requires the workspace home transaction to enable pipelining. The list and client pages still run their reads in turn.
