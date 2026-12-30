# 0496 Teammates' changes show live on every workspace page

- Date: 2026-12-03
- Task: K-438. Builds on decisions 0493 (a user's own change shows at once), 0473 (worker.ts in
  front of OpenNext), 0031 (Hyperdrive), 0006 (rate limits) and 0143 (client guests).

## Context

The owner, 2026-12-03, after K-435: "Yes, add live sync". A change one member makes must show on
every other member's open workspace pages within about 2 seconds, with no reload and no lost
scroll, focus or unsent input. The same goes for the same user in another tab or on another
device. Before this, only the acting tab updated (decision 0493, point 7); the workspace had no
push channel.

## Decision

1. **One Durable Object per workspace.** `lib/live/hub.ts` exports `WorkspaceLive`, which
   `worker.ts` re-exports and `wrangler.jsonc` binds as `WORKSPACE_LIVE`. Its migration tag is
   `k438-workspace-live` with `new_sqlite_classes`, as Cloudflare advises for a new class. The
   object is named by the workspace id, not the slug, because a slug can change. It holds the open
   tabs' sockets through the WebSocket Hibernation API (`acceptWebSocket`), so an idle socket costs
   no duration. It stores nothing, reads no database, and only passes notices on (rule 24). A tab
   may send "ping"; an auto response answers it without waking the object.
2. **The socket's door is the app's own checks.** A Next route cannot answer with a WebSocket, so
   `worker.ts` catches a WebSocket request for `/w/<slug>/live` (`lib/live/upgrade.ts`). It first
   runs the same path through the OpenNext handler as a plain GET. Middleware applies the session
   (401) and the user rate limit (429), as on every route (rule 17). The route
   `app/w/[ws]/live/route.ts` then checks a current membership through `inWorkspace` in `lib/db`
   (rule 16; 403 for a non-member, so a member of X gets 403 for Y). It answers the workspace id,
   the user, and for a client guest their client. Only then does the request reach the object,
   with that scope in two headers `worker.ts` sets after dropping any the browser sent. A request
   whose `Origin` is not this site gets 403. The route itself needs no `public()`: it is a normal
   signed-in route, and the auth sweep covers it.
3. **Notices carry no data.** After an action's transaction commits, it sends one notice
   (`lib/live/notify.ts`): `{kind, ids, actorTab}`. `kind` is one word from a closed list
   (`NOTICE_KINDS` in `lib/live/notice.ts`), `ids` are row ids (UUIDs only, at most 50), and
   `actorTab` is the acting tab's random id. The object rebuilds each message from those three
   checked fields, so nothing else can ride along. A tab that gets one re-reads through its normal
   authorized paths (`router.refresh()` in a transition). Nothing from the socket is ever shown, so
   row-level security stays the only gate on what anyone sees.
4. **Who gets a notice.** Every socket is tagged with its user, and with either "member" or its
   guest's client. A notice goes to members only (the default), to members and one client's
   guests (a position or a list made for that client, a draft created for it), or only to the
   acting user's own tabs (their alert settings, Mark all as seen, the bell). A client guest
   therefore never receives a notice about a bill or object outside their client's scope. Where an
   action does not know an object's client without another query, the notice stays members-only,
   and a guest catches up on focus or reconnect. The bell is the user's own across workspaces, so
   Mark read sends a self notice to every workspace the user belongs to (one read of their
   memberships).
5. **The acting tab skips its own notice.** Each tab makes a random id at load. `LiveSync` wraps
   `fetch` once, so every request carrying Next's `Next-Action` header also carries
   `x-kestrel-tab`. The action puts that id in the notice. Its own tab ignores it, because K-435
   already updated that tab. The same user's other tabs have other ids and do refresh. A form
   posted without scripts has no id, so every tab refreshes, which is harmless.
6. **Seamless.** `lib/live/client.ts` coalesces notices into one refresh per 300 ms burst.
   `router.refresh()` keeps scroll, focus, typed input and open menus, because React keeps the
   mounted components and their state. While a `dialog[open]` is on the page, the refresh waits
   until it closes. A hidden tab waits until it is shown, so a background tab costs no reads. The
   draft editor keeps a section the reader is typing in. It takes a teammate's text only for a
   section the reader has not changed. A conflicting save then shows the existing words
   ("Someone else saved this section while you were editing."). The effect statement works the
   same way. No new copy.
7. **Resilience.** A dropped socket reconnects with backoff (1, 2, 4, 8, 15, then 30 s, with
   jitter). It stops after 10 failures in a row until the next focus. A socket that opens again
   refreshes once to catch up. Tab focus, being shown again, and `online` each refresh once, and
   focus and visibility together count as one. Without `WebSocket`, or with the socket blocked,
   the page works as before. Locally (`next dev`, tests) there is no binding: actions send nothing,
   and the socket fails quietly and stops trying.
8. **Alerts from the worker server are not user mutations.** Deliveries the dispatcher writes
   keep the bell's existing freshness: its panel reads fresh on open, and the layout's count
   refreshes with any refresh, including the focus and reconnect ones. No secret and no call from
   the worker server to the Worker were added.
9. **Not covered.** Revoking a connected assistant changes `/account`, which is not a workspace
   page, so it sends nothing. Creating a workspace has no one else to tell. Billing changes come
   from the Stripe webhook, not a user action, and keep their behavior. A removed member's open
   socket keeps receiving notices, which carry only kinds and ids, until it reconnects. The
   reconnect is refused, and their next refresh already fails the membership check.

## Cost (owner gate: spending)

Durable Objects on Workers Paid, which the account already pays for (technical spec, hosting
table). Per Cloudflare's pricing page (read 2026-12-03), the plan includes 1 million requests a
month, 400,000 GB-s of duration, and 5 GB-month of SQLite storage. Opening a WebSocket is one
request. Incoming messages count at 20:1. Outgoing messages and protocol pings are free. An
object that is idle and able to hibernate is billed no duration, even before it hibernates.

Estimate for 50 workspaces with 10 open tabs each (500 sockets), over a 30-day month:

| Item | Assumption | Per month |
| --- | --- | --- |
| Socket opens | 20 a tab a day (page loads, sleep and network changes, deploys) | 500 × 20 × 30 = 300,000 requests |
| Notices | 200 changes a workspace a day, one request each | 50 × 200 × 30 = 300,000 requests |
| Tab messages | Tabs send nothing (the runtime answers protocol pings) | 0 |
| **Requests** | | **600,000 of 1,000,000 included** |
| Duration | 600,000 events × about 20 ms × 128 MB | about 1,500 GB-s of 400,000 included |
| Storage | The object writes nothing; an empty SQLite object is about 12 KB | under 1 MB of 5 GB included |

The estimate stays inside the included usage with room for twice the socket opens. The included
amounts are shared with any other Durable Object on the account. OpenNext exports its classes
unbound, and the site uses none today. If use grows past the allowance, requests cost $0.15 a
million.

Each refresh re-reads the page's server components, as a navigation does. Coalescing and the
hidden-tab wait keep that to about one read for each visible tab per burst of changes.

## Consequence

- A new workspace action should wrap its `inWorkspace` work in `live().bind(...)` and call
  `send(kind, ids, scope)` after the commit (`lib/live/notify.ts`). Choose `"self"` for a
  user's own settings, and `{ client }` only when the object belongs to that client.
- `test/k438-two-clients.test.ts` performs each mutation in decision 0493's list as client A. It
  finds client B's page refreshed within 2 s with no navigation and its scroll and typed text
  unchanged, A's own tab not refreshed again, and a client guest not told about something outside
  their client. Every message must have the notice shape. A dropped socket refreshes once on
  reconnect and shows the change it missed. The test runs the real actions, the real object class
  and the real `LiveClient` against fakes for the Workers runtime. Next's and React's handling of
  `router.refresh` in a browser is not run, because the repo has no browser in its tests.
- `test/k438-socket-auth.test.ts` covers the door: 401 signed out, 403 for another workspace or
  another site, 429 from the rate limit, and the guest's scope. `test/k438-hub.test.ts` covers the
  fan-out and the message shape, `test/k438-client.test.ts` the browser logic, and
  `test/k438-draft-merge.test.tsx` the draft editor.
