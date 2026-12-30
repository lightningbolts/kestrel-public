# 0132 The alert bell

- Date: 2026-11-25
- Task: K-87 (follow-up to finding F-36 of the 2026-11-25 user test, decision 0128)

## Context

Technical spec section 10 lists the in-app channel as "Instant" through "Bell icon and the
activity feed". The dispatcher already writes in-app deliveries as `status = 'sent'`, and
`app.deliveries` already has `read_at`, the `deliveries_inbox` index, the `deliveries_own` and
`deliveries_mark_read` policies, and a column grant of `update (read_at)` to the web role. No
screen read them, so decision 0128 left In Kestrel out of list and bill alerts. The design spec
does not describe the bell. Its placement and behavior below are the coordinating agent's choice.

## Decision

1. **Where.** An icon button in the workspace account bar (decision 0122), after Public site and
   left of Sign out, on every `/w/[ws]` page and the `/w` picker. It stays in the bar on a phone.
   Its accessible name says the count ("Alerts, 3 unread"). The badge is `--navy` with up to
   "9+"; no party color, no `--hl`.
2. **What it lists.** The newest 20 in-app deliveries with status 'sent', across every workspace
   the user can still read (a workspace they left drops out, through `ws_read`). Each row names
   the workspace, the bill number, the event in the activity feed's plain words (`eventText`), and
   the day the legislature acted (the detection day when the event has none). It links to the
   bill in that workspace. Unread rows are bold. An empty list says so.
3. **Reading and marking.** The badge count is one query on `deliveries_inbox`, counted up to 10,
   loaded with the layout. The list loads only when the panel opens, through a server action.
   Opening marks nothing read. A row click marks that row read and follows its link; "Mark all
   read" marks the rest. Both run as the user under row-level security and change only `read_at`.
   No migration and no new route: the actions post to the page they are on.
4. **Popover or dialog.** A popover under the bar on a wide screen; at 640 px and below
   (`DRAWER_MEDIA`), a full-screen modal dialog with a Close button and a scrim. Escape and a
   click outside close it, and focus returns to the bell.
5. **Activity feed.** A feed row the user got an in-app alert for in that workspace says
   "Alerted". It is one `exists` per row on the deliveries unique key, in the feed's own query.
6. **Channels.** List and bill alerts offer In Kestrel again, and it is the default for a new
   alert; the Free plan keeps In Kestrel and has email disabled (decision 0128, updated).

## Consequence

- Without JavaScript the bell shows the count but does not open; the alerts settings page is still
  reachable from the folder tree.
- Copy is from Gemini Neon, word for word (`BELL_COPY` in `lib/inboxKinds.ts`).
