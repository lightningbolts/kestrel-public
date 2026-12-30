# 0131. A public page of every floor roll call

## Context

The home page's "Recent floor votes" shows the newest few roll calls and says how many it shows
(UI test 2026-11-25, N-10). Neon's review asked for that line to link to the rest, but no public page
listed every floor vote: a reader could open one roll call at `/votes/[id]` and nothing more. The
design spec has no such page. The owner asked us to handle it.

## Decision

`/votes` is a new public route (`route.public`, listed in `PUBLIC_ROUTES`, the sitemap, and the
page skeleton list).

- It lists one legislature's floor roll calls, newest first, 50 to a page: the same rows the home
  section reads (`committee_id is null`, `record_kind = 'roll_call'`, not removed). It does not list
  voice votes or committee reports.
- The legislature comes from `?state=`, then the reader's district cookie, then Washington, as on
  `/hearings`. It has the same "Legislature:" links.
- A chamber filter ("Both chambers" and each chamber by name, `?chamber=lower|upper`) shows when the
  legislature has two chambers. The Chamber column shows only when both chambers are listed.
- Each row shows the date, the bill (or "No bill"), the motion linked to `/votes/[id]` with Passed,
  Failed, Adopted, or Not adopted in words, and the Aye and Nay bar with the counts, also linked to
  the roll call, so every number links to what is behind it.
- The pager says "Roll calls 1 to 50 of N." A page past the last shows the last page.
- The page shows its source and as-of time (`SourceLine`), and with no rows it says so: "No floor
  roll calls are on file for this legislature."
- It reads from the shared cache like the other public lists, using one count and one page query.
  No new table or precomputed figure is needed, because the page is bounded at 50 rows.
- Neon wrote the copy, and it is used word for word. The tab title uses the site's existing
  "%s, Kestrel" pattern.

The home section's line that says how many it shows links to this page ("See all floor votes"),
with `?state=wa` so it opens the legislature the home page shows, not the reader's district state.

## Consequence

`apps/web/test/k87-floor-votes.test.ts` covers which rows are listed, the order, the counts, the
chamber filter, paging and the clamp, the empty case, the page parameter, and the public-route lists.
The auth sweep opens `/votes` without a session.
