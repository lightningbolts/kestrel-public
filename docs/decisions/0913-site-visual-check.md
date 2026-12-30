# 0913 One visual check for the whole site, and the leftovers of K-1044

- Date: 2026-12-24
- Task: K-1046. Builds on decisions 0525 (one easing curve), 0817 (bulk triage), 0863 (Kestrel's own
  controls), 0902 (lists of options glide) and 0912 (the workspace line and details).

## Context

The owner kept reporting the same kinds of fault, one page at a time: stock browser controls, a menu
with no "All" choice, text that overflowed or broke inside a word, checkboxes that moved, forms that
appeared with no motion, controls that showed when they should not. Each fix came with a test for its
own page; nothing checked the whole site. K-1044 also left three things: the bulk bar wrapped into a
tall, untidy stack from 1024 to 1440 px; a list with a Client column scrolled inside its box below
about 1,520 px; and a chat search excerpt could start inside a word or hide the matched word.

## Decision

1. **One check, one list.** `apps/web/test/k1046-site.test.ts` serves a production build with one
   `next start`, drives one headless Chrome with four tabs, and opens every page in
   `test/k1046-pages.ts`, seeded with long real-looking titles, names, a committee, clients and a
   full list. Each page is read at 320, 375, 768, 1280, 1440 and 2000 px for its layout (by resizing
   the loaded page, not loading it again), at 1440 px in dark for the parts color decides (a
   control's own look, a hidden part's words), and at 375 and 1440 px by doing what a reader does:
   hover titled elements, open each menu and hover its options, open a form in a `<details>`, tick
   boxes, and tab through the controls. Its seven rules are in `test/k1046-check.ts`; each is proven
   on a page broken on purpose in `test/k1046-check.test.ts`. A fault names its route, width, rule
   and element. Every route in `app/` is in the list or in its short list of exceptions with a
   reason; a new page in neither fails, and so does an exception for a page that is gone. The check
   waits only for conditions (load, fonts, hydration, animations finishing), each with a limit, and
   reads no pixels.
2. **Lists that cannot offer "All legislatures" yet** are named with their reason: `/rules` (decision
   0912) and `/lobbying` (its figures are never added across legislatures, and PR #1072 is rewriting
   it). Only pages marked as a list or feed are held to the rule.
3. **Faults that are not fixed here** are listed in the suite's `LISTED` by route and rule, each with
   its reason, and screenshots in `~/kestrel-runs/shots/k-1046/`; a listed fault that no longer
   happens is named in the run's report so it can come off. Faults in the lobbying files PR #1072 is
   changing are listed, not fixed. Each signed-in tab reads as its own workspace member in its own
   browser context, and every load comes from its own address, so the rate limits never answer in
   place of a page; a page that answers "Too many requests" fails the run.
8. **Forms that open in place move.** What a `<details>` opens (New list, New workspace, Edit
   position, the bill filters, the embed code, Show all sponsors) fades in and rises 3 px on the
   reveal's keyframes (`styles/reveal.css`), at zero specificity so a menu's own drop, the account
   menu and the footer's slide keep theirs; reduced motion gets none. Decision 0525 had the `<details>`
   menus close at once because a fade on `::details-content` kept links unfocusable; this animates
   the content's children instead, which never blocks focus.
9. **The Markdown hint** keeps each example whole ("[link](https://…)" broke between "]" and "(").
4. **The bulk bar.** Its menus are at most 160 px (a long list or client name ends in an ellipsis on
   the button and shows whole in the open menu), each menu stays beside its button, and the bar's
   buttons take 10 px a side. From 1280 px it is two rows: the count, Clear, Owner, List and Remove
   from list; then Position for, Position, Set position, Mark selected as seen and Copy briefing.
   From 641 to 1279 px the two rows flow as one wrapped line: three lines from 1100 px, four at 1024
   px (the view is 697 px there, and three would need menus narrower than their own placeholders).
5. **The Client column.** From 901 to 1,519 px, a list with both Owner and Client columns shows the
   client as a second line in the Owner cell (one line, ellipsis, tooltip), with "Client" under
   "Owner" in the heading, and hides the Client column; its least width is then 932 px, which fits
   the view from 1280 px with every other column as decision 0912 set it. Narrowing the columns
   instead broke "Oppose unless amended", "Communications," and the stage pips. Printed, the columns
   are as before. In its own column a client's name takes two lines, then an ellipsis and tooltip.
6. **Chat excerpts.** An excerpt starts at a word at most 24 characters before the word that holds the
   match, so the match shows in the drawer's two lines; a match inside a word the cut opened starts
   the excerpt itself. The excerpt's words break only when wider than the line.
7. **The rules test's legislature code** is `kw`, which no test draws or names (it was `zy`, which
   k1027, k997 and k742 can take).

10. **What the check counts as drawn and moved (K-1046 follow-up).** Chrome lays out a closed
    `<details>`' content in a slot no element style shows, so its boxes measure as if open: the check
    skips it (the account menu "past the window" at 320 px was the closed menu). An element keeps one
    identity for the page's life, so an element a menu adds is never compared with another; a
    position is counted within its scroll box; a tab row is hovered before its glide is looked for;
    a date field shows the browser's look when its own calendar button is what is drawn at its right
    end (Chrome gives no style for that part); a page's finite intro motion plays out before any
    comparison. Each correction has a fixture that a real fault still fails.
11. **Fixed at the shared part:** the account menu is never wider than the window less 16 px and
    moves in from the left edge as it opens (`AvatarMenu`); at phone width the sources drawer hangs
    from the whole head (`globals.css`); the list settings panel opens from its button's left edge
    at every width; a bill timeline with only a first and last date puts the last on the axis's
    second line; the MCP address wraps only after "//" and before "." and "/" (`CopyAddress`, with
    `<wbr>`); a connections row's first cell leaves the Explore button's room on a phone.
12. **The list settings panel** opens from its button's left edge and, by CSS anchor positioning,
    flips to the button's right edge where it would pass the page's (the button ending the head's
    row); without anchor positioning the left edge holds.
13. **Windows that overlap still render.** The test Chrome keeps occluded and background windows
    rendering (`--disable-backgrounding-occluded-windows`, `--disable-renderer-backgrounding`,
    `--disable-background-timer-throttling`), and a comparison waits until the page holds still
    (two snapshots a settle apart agree).
14. **Listed, not fixed:** the alert settings page (ticking a list's alert opens its settings in
    place), another session's; and the dashboards' Ask panel, whose failed first lookup is retried
    when a menu is opened, so its line rewords itself and its sign in link moves 64 px (cause not
    traced).
15. **One load a page.** The layout at six widths, the dark pass and the interactions at 1440 and
    then 375 px all use one load: the interactions close what they open and untick what they tick.
    Four windows, each its own signed-in member, keep the check within four cores. On four cores
    the check takes about 152 s: of 584 s of page work, opening menus is 273 s (the still-page
    snapshots and up to 1.5 s waiting for a menu that Escape does not close), stepping the focus
    83 s, opening forms 50 s, the six-width layout 72 s, loads 92 s.

## Consequence

`make test` runs the whole check. A new page must join the list or say why not, and a fault the
check finds must be fixed or listed with its reason.
