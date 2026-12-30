# 0250 My legislators' record

Date: 2026-11-26

Task: K-71.

## Context

Spec section 18 (B10) asks for a table, for a signed-in person, of how their own members voted on
each bill they follow or took a position on, private to that person. The design spec (section 9)
gives its shape: on `/reps`, one row per bill, one column per legislator, Aye or Nay in each cell,
with a note that only the person can see it. Neither says what "follow" means when a person
belongs to several workspaces, which roll call a cell shows when a bill has several, or what a
signed-out reader with a district cookie sees.

## Decision

1. **The bills a person follows** are the bills they added to an open (not archived) list, and the
   bills they set a position on, in every workspace they belong to. A bill a colleague added to a
   shared list is not the person's own and stays out. Each workspace is bound through
   `bindWorkspace` and read inside `asUser` as that person (AGENTS.md rules 15 and 16), so row-level
   security and the explicit `workspace_id` filter both apply. Nothing new is stored: the table is
   built from `app.watchlist_items`, `app.positions`, and `core.vote_casts` on each request, and it
   never goes through the shared public cache.
2. **One row per bill.** A bill can have several floor roll calls (an amendment, passage, a vote
   in each chamber, concurrence). Each cell is that member's position on the newest floor roll call
   on the bill in which they cast one, and links to that roll call. A member with none shows
   "No floor vote". Committee votes and voice votes are not floor roll calls and stay out, as in the
   session grid.
3. **Rows** are the followed bills on which at least one of the reader's members cast a floor vote,
   newest vote first. A line under the table counts the followed bills with no such vote yet, so a
   long list of untouched bills does not fill the table. The rows page in memory, 100 at a time
   (`TABLE_PAGE_SIZE`), because the set is bounded by what one person tracks.
4. **Columns** are every member on the page, state and federal together.
5. **A signed-out reader.** With no district cookie, every reader, signed in or not, sees the
   address field and no table. With a cookie, a signed-out reader sees the public page and, in
   place of the table, a link to sign in and come back to `/reps`.

## Consequence

- A person who tracks many bills sees their record across every workspace in one table, and a
  colleague on the same pooled connection never sees it (`apps/web/test/k71-my-record.test.tsx`).
- A cell hides older roll calls on the same bill; the link to the roll call and the bill page show
  the full history.
