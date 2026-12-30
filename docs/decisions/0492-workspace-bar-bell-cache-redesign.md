# 0492 Keep the workspace bar on top, cache the bell's alerts, finish the workspace redesign

- Date: 2026-12-03
- Task: K-434. Builds on decisions 0083 (the phone folder drawer), 0132 (the alert bell), 0447 (the
  redesign's frame and the blurred header), 0453 and 0454 (the workspace pages in the redesign).

## Context

On 2026-12-03 the owner reviewed the workspace and asked for these changes: "Workspace should be
refined, the nav bar should still be there, alert loading should not need 'loading alerts' (add
caching). Rework this", "Fix all workspace issues not being fully up to date with the redesign",
"Fix all padding issues", and better formatting "especially for mobile ... and the workspace".

Measured on the local sample (one firm workspace, two clients, three lists, 60 bills, six unread
alerts) on main, with headless Chrome at 375, 768 and 1,280 px in both themes:

- **The bar.** At 375 px the account bar was `position: static` and scrolled away (decision 0447
  kept it out of the blur at phone width). At 768 px it sat in the view column below the whole
  stacked folder tree, about 1,200 px down the page. At 641 px and up it was 88% opaque over a blur,
  so a scrolled page title showed through it.
- **The bell** fetched its list each time it opened, so every open showed "Loading alerts..."
  first.
- **Padding.** Workspace pages padded 48 px at the sides above 900 px. The public frame and the
  design spec (section 4) use the 28 px `--gutter`. The tree was 240 px, but section 7 says 256 px.
- **Cut-off text.** The picker's card cut the address mid-word ("/w/click-platf…") and wrapped "60
  bills / tracked". The tree's New list "List for" menu cut "Click Platforms (the workspace)". A
  list's table cut its Client column at the box edge at 1,280 px. The members table at 375 px showed
  an empty role menu, and Remove ran off the screen. The drafts table at 375 px put one word of a
  draft's title on each line.
- **The bell panel's** Close button, meant only for the phone dialog, also showed in the desktop
  popover, because `.btn.link { display: inline }` outranked `.bell-close { display: none }`.

## Decision

1. **One bar across the top of every workspace page, sticky, on a solid band, at every width.**
   - The layout passes `AccountBar` to `WorkspaceFrame` as `bar`. The frame renders the bar above
     the tree-and-view grid, so it spans both columns.
   - The bar holds the Workspace button (900 px and below), the brand "Kestrel", Search, Public
     site, the bell, Account and Sign out. The workspace bar now shows the brand too, as the
     picker's bar already did. No new words.
   - The background is `var(--bg)`, opaque in both themes, with no `backdrop-filter`. This differs
     from the public header's 88% blur in design spec section 4, on purpose: the owner asked that
     nothing show through. A blur would also become the containing block of the bell's
     full-screen phone dialog, which is why 0447 dropped the sticky bar on phones.
   - The bar's height is the token `--ws-bar-h`: 57 px, then 61 px at 900 px and below (controls
     are 44 px), then 93 px at 640 px and below, where the bar has two fixed rows (the button, brand,
     Search and bell, then Public site, Account and Sign out).
   - `workspace.css` sets `--sticky-top: var(--ws-bar-h)` on `html:has(.ws-bar)`. This overrides
     the global value on workspace pages only, so the global `scroll-padding-top`, the bill page's
     sticky blocks and the skeleton's pin all clear the bar. `globals.css` is unchanged (K-433 owns
     it).
2. **The tree is a sheet at 900 px and below** (it was a drawer at 640 px and below).
   - `DRAWER_MEDIA` is `(max-width: 900px)`. Between 641 and 900 px the tree used to stack above the
     view and push the bar and the page below the fold.
   - The bell's phone dialog keeps 640 px, as the new constant `BELL_MEDIA`.
   - Without scripts the tree still stacks, now under the bar.
3. **The bell reads ahead and keeps a per-user client cache** (`lib/inboxCache.ts`).
   - The list is read once the page is idle (`requestIdleCallback`, with a 1.5 s timer where that is
     missing), and again when the pointer or focus reaches the bell, unless the cache holds a list
     under 60 s old whose unread count matches the page's.
   - Every open shows the cached rows at once and reads them again behind the panel
     (stale-while-revalidate). "Loading alerts..." shows only on a cold miss with nothing cached,
     such as a click before the idle read has finished. A read that fails behind cached rows keeps
     the rows.
   - Marking one row read, or Mark all read, updates the cached rows and takes the server's count,
     so the badge and the list stay in step without a reload.
   - A read that started before a mark cannot restore the old read state: a version counter
     discards it.
   - The cache is module memory in the tab only: no storage, no HTTP or shared cache. Its key is the
     signed-in user's id, which the layout and the picker pass to the bar.
   - Storing one user's list drops every other user's, and a read for a user never returns another
     user's entry. Signing out is a full page load, which empties the cache.
   - The server actions, the queries, row-level security and the 20-row limit are unchanged (rules
     15 and 16). A bar with no user (the account page, owned by K-436) keeps its list in the
     component, as before.
   - `InboxItem` moved to `lib/inboxKinds.ts` so the client cache can name it. `lib/data/inbox.ts`
     re-exports it.
4. **The redesign's frame on every workspace page.**
   - `.page:has(> .ws-area)` pads `24px var(--gutter) 80px`: 28 px sides, and 16 px at 900 px and
     below. This is the public frame's gutter and top. Only the longer foot is kept.
   - The tree is 256 px.
   - The bell panel keeps the menu card that `controls.css` already gives it (decision 0447). Its
     Close button shows only in the phone dialog.
5. **Defects fixed, page by page** (all 21 routes measured at 375, 768 and 1,280 px, light and
   dark):

   | Page | Before | After |
   | --- | --- | --- |
   | Every workspace page | Bar scrolled away at 375 px. It sat below the tree at 768 px. It was 88% see-through above 640 px. Sides were 48 px above 900 px. | Sticky, opaque bar at the top at every width. Sides use the 16 px and 28 px gutter. The tree is a sheet at 900 px and below. |
   | `/w` picker | Card cut the address mid-word, and "60 bills tracked" wrapped. | The count holds one line. The address wraps at its own characters under the count when the card is narrow. |
   | Tree, New list (every page) | "List for" cut "Click Platforms (the workspace)". The field, menu and button had three widths. | All three take the tree's width, and the menu's label wraps inside it. |
   | Workspace home, a list, a client (Table view) | Client column cut at the box edge at 1,280 px. Position menus shrank to their first letter. | The stage name wraps under its pips. Position menus keep the width of their longest grade. |
   | Settings, members and pending invitations | At 375 px the role menu was empty and Remove ran off the screen. | `t stack` rows at 640 px and below, with Sent and Expires labelled from their column heads. |
   | Drafts (and a bill's Amendment drafts tab) | At 375 px the title column was one word per line. | `t stack` rows labelled from their column heads. |
   | Bell (every page) | "Loading alerts..." on every open. Close showed on desktop. | Cached list at once. Close only in the phone dialog. |

   The routes measured are `/w`; the workspace home; a bill; a list; people; a chamber; a vote; a
   client; conflicts; drafts; a draft; history; the dashboard and its Bills and Fiscal roll-up
   pages; lobbying and its firm roll-up; reports; settings; alerts settings; and Slack settings.
   - On main, 21 routes had a bar that left the screen at 375 px or 768 px, and every route's bar
     was translucent.
   - After the change, all 126 measurements (21 routes × 3 widths × 2 themes) find the bar at
     `top: 0` after a 700 px scroll, with an opaque background, no element past the window's right
     edge, and the page's scroll width at most the window's.
   - Before and after screenshots of every route, width and theme, the scrolled light shots and the
     bell are in the pull request's run folder (`~/kestrel-runs/k434/shots/{before,after}` on the
     archbox), with each run's measurements in `report.json`.

## Consequence

- The account page (`app/account`, K-436) renders `AccountBar` without `user`, so its bell does not
  use the shared cache. K-436 can pass the user.
- Tables wider than the view still scroll inside their own box, as designed. A list's Table view at
  1,280 px needs about 1,100 px with full-width position menus, so Client and Remove scroll into
  view. On a phone, the workspace bill tables (`BillTable`, outside this task's files) scroll the
  same way.
- The bill page's tab row and the bill timeline's last date label are cut at their box edge at 768
  px and below. Both are shared with the public bill page, outside this task's files, and are left
  for that page's owner.
- `test/k434-css.ts` resolves the site stylesheet at a given width and theme (plain rules and
  `@media` with widths, scripting and color scheme). The K-434 tests use it to check the bar and the
  gutter at 375 and 1,280 px without a browser.
- Five older tests encoded the replaced behavior: the bell reading only on open, the 640 px drawer,
  and the bar's props. They were updated in their own commit.
