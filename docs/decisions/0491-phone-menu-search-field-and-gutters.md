# 0491 An opaque phone menu, a one-rim search field, a styled sign-in wall, and one gutter

- Date: 2026-12-03
- Task: K-433. Finishes the redesign of decisions 0447 and 0455; restyles nothing.

## Context

On 2026-12-03 the owner reported, from production at 375 × 812 in the dark theme, that the Menu
panel drew its links as faint text over the page, that the search dialog's field read as a separate
highlighted bar, that the signed-out 401 page was bare HTML, and that padding needed fixing on every
page.

To check each page type at 375, 768 and 1280 px in light and dark, the pages were served from a
production build over the dashboard tests' seed (Washington, Congress, Oregon, Idaho, Montana) and
photographed with headless Chrome. The before and after screenshots and measurements are kept with
the run, outside the repo: home, `/bills`, a bill, `/people`, a person, `/votes`, a roll call,
`/hearings`, `/dashboards`, a state dashboard, `/legislators`, sign-in, sign-up, account (the 401
page when signed out) and 404. The error page was not drawn: no public route can be made to throw
on purpose.

At 375 px no page scrolled sideways, and every page's column started at the 16 px gutter
(`--gutter`): the side padding already comes from `PageShell` and the global tokens. The sign-in and
sign-up cards sit on the same gutter, with 20 px inside the card.

## Decision

Defects fixed, each checked by `test/k433-browser.test.ts` in headless Chrome at 375 px:

1. **The Menu panel.** In Chrome the card was already opaque. The header itself carried
   `backdrop-filter`, and Safari can draw an absolutely placed child of such an element as
   see-through. A backdrop filter also makes the header the box that a fixed child is sized to.
   The header's translucent fill and blur now sit on a `::before` layer behind its contents
   (`.pub-nav::before`). The test checks that no ancestor of the panel has a backdrop filter and
   that the panel's computed background is opaque.
2. **The Menu adds a scrim and a scroll lock.** Open, the menu dims the page below the header with
   a scrim (`.pub-menu-scrim`, the dialog backdrop's color). The scrim is inside the `<details>`, so
   it shows without scripts too. A tap on the scrim closes the menu.
   - The page stops scrolling (`html:has(.pub-menu[open])` at 1120 px and below). It keeps its
     width, because `scrollbar-gutter` stays reserved.
   - Tab stays inside the card, Esc closes it from anywhere, and focus goes back to the Menu button.
     The card is now `aria-modal`.
   - Each row is at least 44 px tall. The current page is navy on `--sunk`, with no change of
     weight (the stable layout rule).
3. **The search field.** The 2 px navy outline around the field row and the rule under it are gone.
   The field is now a rounded field inside the dialog (12 px corners) with one rim: `--line-strong`
   at rest, and navy while focused, made 2 px wide by a same-color shadow so nothing moves. The
   input itself draws no border, outline, or shadow.
   - At 640 px and below the dialog takes the full width at the top of the screen, with only its
     bottom corners rounded.
4. **Search status on screen.** While a first search was under way, the results list was empty and
   hidden, and "Searching." was only in the screen-reader status. A slow answer on a phone looked
   like nothing happened. The same words now show as a note until the first results arrive. The
   test checks this with a 3 s network delay, and checks that results show inside a 375 px screen.
5. **The signed-out page** (`signInPage` in `lib/route.ts`) has the same words, now with inline CSS:
   - the design spec's `--bg`, `--ink`, `--ink-2` and `--navy` in light and dark, and the saved
     Light or Dark choice through the site's own head script (`THEME_SCRIPT`);
   - the site's font stacks, the header's brand link, its hairline, and the reading width and
     gutters.

   Middleware answers this page before any app code runs, so it cannot link the hashed web font
   files that `next/font` serves. It names the faces ("DM Sans", "Source Serif 4") with the site's
   own fallbacks (system-ui, Georgia).
6. **"Use my location"** cannot wrap. It pulled the last words of the address note onto a short,
   ragged line, and it was under 44 px tall. At 640 px and below it starts its own line as a 44 px
   target.
7. **Stacked table rows.** At 640 px and below, a stacked row (`.t.stack tr`) was padded 16 px on
   each side, so a roll call's members started 32 px from the screen edge. Home, dashboards, people
   and bill pages each reset this in their own file. Rows now line up with the gutter by default.
   They keep the 16 px inset only inside a drawn `.box`. The vote, floor vote and hearing pages draw
   their boxes unboxed, so their rows line up with the gutter too. A row that broke with its party
   keeps 12 px for its marker.

### Test changes

The browser tests share one production build per test run (`test/k433-next.ts`, which uses a lock).
`test/k423-not-found-html.test.ts` now uses the same build, because two `next build` runs into one
`.next` folder break each other. Headless Chrome is driven over the DevTools protocol with Node's
own WebSocket (`test/k433-chrome.ts`), so no dependency is added. The CI runners on the archbox have
Google Chrome installed, and `CHROME_PATH` names another binary.

Two existing assertions pinned the old look and changed in their own commit:

- `k377-frame` now finds the header's fill and blur on `.pub-nav::before`;
- `k384-controls` now checks the field's one rim instead of a 60 px row.

### Not changed

At 375 px a segmented control with five segments wraps each label onto two or three lines. Decision
0447 keeps every segment on one row at equal widths, and `k377-frame` tests this. This task keeps
that look. The segments in one row share one height.

## Consequence

- The phone menu and search read as solid layers over a dimmed page in every browser.
- The 401 page looks like the site without running app code.
- A stacked table needs no reset in each page's file to line up with the gutter.
- Every browser layout test needs Google Chrome on the machine that runs it.
