# 0040 Track this bill, "new since you last looked", and followed legislators

## Context

K-33 adds a Track this bill button to the public bill pages, and the yellow highlight for what is new since a person last looked (design spec sections 1, 4, and 7). The design spec says what the highlight looks like, but not when a look starts or ends, or how a folder's look relates to a bill's. The technical spec's pricing table gives the Public tier "1 watchlist of 25 bills". It does not say how a signed-in person with no workspace gets that watchlist.

On 2026-11-22 the owner asked, during K-33, for a way to follow legislators. The spec does not cover following legislators.

## Decision

### Track this bill

- A bill is tracked when it is on a list (an `app.watchlist_items` row) in a workspace the user belongs to. Tracking adds no new table.
- **Signed out**, the button links to `/sign-in?redirect_url=<this page>`, and sign-in comes back to the page.
- **Signed in**, the button opens a menu of the user's workspaces and their open lists.
  - When the user can edit exactly one list, it adds the bill at once.
  - The button reads Tracking when any list holds the bill. Choosing a checked list removes the bill from it.
  - Viewer and client guest workspaces appear with a note, because those roles cannot add bills.
- **The server actions** (`lib/actions/track.ts`) run in `inWorkspace`. They write `item.added` or `item.removed` to the audit log, and they answer with a 2.2-second toast such as "Tracking HB 1427".
  - Middleware gives public paths only the IP rate limit, so each action checks the session itself with `requireUserId`.
- **Per-user reads** go through `asUser` in the page, after the shared read. These are the menu, the Tracking state, and the follows. They are never passed to `sharedRead` (decision 0035). Public pages are `force-dynamic`, so no per-user HTML is cached.
- **No workspace, or no list.** A signed-in user with no workspace gets a link to `/w` to create one. A workspace with no list says "Make a list in <name> first". Kestrel does not create a workspace or a list for the user, because the spec does not say it should. This is open for the owner.

### The Public tier limit

- A workspace on the `public` plan (the Free plan) tracks at most 25 distinct bills. This counts bills, not list items. A bill on two lists counts once.
- The limit is checked in the data layer, in the same transaction as the insert, under `pg_advisory_xact_lock` keyed by the workspace (`lib/data/limits.ts`).
  - The single add refuses with "The Free plan tracks up to 25 bills, and <name> has 25. Stop tracking a bill or upgrade the workspace to add more."
  - Bulk input (`addBills`) adds what fits and lists the rest under `overLimit`.
- It is not a database trigger, because test seeds and the report jobs fill public-plan workspaces with more than 25 bills as superuser fixtures. Paid plans have no limit.
- The "1 watchlist" half of the Public tier is not enforced yet. A Free workspace may still make several lists. This is open for the owner.

### New since you last looked

- `app.seen_marks (user_id, workspace_id, kind, target_id, seen_at)` holds one user's last look. Its primary key is `(user_id, workspace_id, kind, target_id)`.
  - `kind` is one of `workspace` (All tracked bills), `list`, `client`, `bill`, or `people` (Followed legislators).
  - For `workspace` and `people`, `target_id` is the workspace id.
- The `seen_marks_own` policy lets a user read and write only their own rows, in a workspace where they hold a membership. A look is never shared, not even with a workspace owner.
- **A bill's floor** is the latest of:
  - its first list item's `added_at` in the workspace;
  - the user's `joined_at`;
  - the user's mark on the bill;
  - the user's mark on All tracked bills;
  - the user's marks on any list or client folder that holds the bill.
- The floor depends only on the bill, so a bill is new in every folder that holds it or in none. An event in `core.bill_events` with `detected_at` after the floor is new.
- **Opening a bill's workspace page marks the bill seen.** A prefetch (`isPrefetch`) is not a look and marks nothing. The highlight still shows on the visit that clears it. The mark records the latest detection time the page read, taken inside the page's read transaction, not the time of the write, so an event committed between the read and the mark stays new. A mark never moves backward.
- **Opening a folder does not mark it seen.** Only "Mark all as seen" in the folder's toolbar does, so a quick glance does not erase the highlights.
- **Display.** The `.hl` class sets `--hl` behind the bill number in the table, the board, the activity feed, the bill page, and the people feed. The text is fixed to `--ink`.
  - Ink on `--hl` is 12.9:1 in light mode and 8.6:1 in dark mode.
  - Navy link text on the dark `--hl` would be 4.1:1, which fails, so it is not used.
- **Folder dots.** A folder shows the yellow dot when any bill in it has new events. Its rim is a new `--hl-edge` token, used only for this dot. The dot carries screen reader text.
- **The toolbar** shows "N new actions since you last looked" with Mark all as seen.
- **Yellow audit.** The dark `--amber` (oppose positions, and fiscal committee seats) was #FBBF24, the same yellow as dark `--warn`. It is now orange #FB923C, so yellow means only "new".
- Two yellows remain because the spec itself sets them, and they are open for the owner:
  - the dark `--warn` #FBBF24, for party-break rows and hearings;
  - the pending-invitation dot in the workspace menu (design spec section 6).

### Followed legislators (owner decision, 2026-11-22)

- **Storage.** A workspace-scoped table, `app.follows (workspace_id, person_id, added_by, added_at)`, unique on `(workspace_id, person_id)`. It shares one Drizzle migration with `seen_marks`.
  - Kestrel does not add a `people` scope to `alert_rules` for this.
  - A follow is a thing a workspace keeps, like a list. A rule is one user's alert setting.
  - A table gives a plain unique key, a plain row-level security policy, a cheap count for the limit, and a source for the feed.
- **Policies.** `follows_read` lets owners, admins, editors, and viewers read the follows. Client guests cannot, because a follow is firm-wide. `follows_write` needs `app.can_edit`.
- **Limit.** The spec gives the Public tier no figure for legislators. Kestrel follows the bill rule: 25 followed legislators per Free-plan workspace, under the same advisory lock.
- **Buttons.** A Follow button sits on the public person page and on each card on `/reps`. It works like Track this bill:
  - signed out, it links to sign-in and comes back;
  - signed in, it acts through `inWorkspace`, writes `person.followed` or `person.unfollowed` to the audit log, and shows a toast such as "Following Rep. Jane Doe";
  - it then reads Following, with a way to stop.
  - The honorific comes from the person's latest role: Rep. for a state house or U.S. House member, Sen. for a senator.
- **Feed.** The new folder, Followed legislators (`/w/<ws>/people`), lists:
  - bills the person sponsors being introduced (`bill.introduced`);
  - sponsorships being added (`sponsor.changed` with `change = add`, matched to the sponsor row by name and kind). A sponsor the bill was introduced with (a `core.bill_sponsors.added_on` that is null, or on or before the introduction date) is folded into its introduction. A later sponsor shows only as a sponsorship addition, never as the introduction.
  - roll call votes the person cast (`vote.recorded`, joined through `core.votes.source_key`).
- **Feed newness.** An item is new after the later of the follow's `added_at`, the user's `joined_at`, and the user's `people` mark.
- **Committee assignments** are on the person page but not in the feed, because `core.committee_members` records no detection time.
- **Alerts.** `match_event` (`kestrel_ingest.alerts.match`) accepts a `people` key in a rule's scope: a list of `core.people` ids.
  - An event is the person's when they cast a vote in the roll call, sponsor a newly introduced bill, or are the sponsor a `sponsor.changed` event names.
  - The same guest, priority, backfill, and one-delivery-per-channel rules apply.
  - No code writes a `people` rule yet, and following does not create one. The alert settings screen needs that choice. This is open for the owner.

## Consequence

- Seen marks grow by one row per user per bill opened and per folder marked. They never grow per event.
- The folder tree runs one read of new-event counts per page view. It uses `bill_events_bill (bill_id, detected_at desc)`.
- A Free workspace that already holds more than 25 bills (a downgrade, or a fixture) keeps them, but cannot add more until it is under the limit.
- Making a workspace or list automatically for a new user, the one-watchlist rule, alert rules for follows, and committee changes in the feed each need an owner decision. Each also needs its own task.
