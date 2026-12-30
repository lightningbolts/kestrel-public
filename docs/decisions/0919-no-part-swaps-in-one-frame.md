# 0919 No part of a page swaps in one frame

- Date: 2026-12-24
- Task: K-1051. Builds on decision 0915 (parts that swap in place move once). Replaces the part of
  decision 0525 that says `<details>` opens at once (its decision item 2), for the folds listed below.

## Context

K-1048 made the topic alerts move once and listed every other place that still swapped in one frame
(`docs/tasks/K-1048.md`). Most fit its `Grow`. Four did not: a button that becomes a question beside
other things (its width changes too), an editor whose field must stay the same element, words that
open inside a running paragraph, and lists that only the server knows.

## Decision

1. **`Swap`** (`components/Swap.tsx`): one box whose content is replaced. The box goes straight from
   its old size to its new one on the reveal's 220 ms and curve, while an inert copy of the old part
   fades out over the new part fading in, as `lib/menuExit.ts` leaves a copy of a closing menu. The
   copy has no ids, field names or submit button, so it takes no clicks, keys or focus, is not read
   out, and is no part of a form sent meanwhile. Turned back part way, it goes on from the size and
   opacity it has. In a row that wraps, a part too wide for its line slides to one of its own while the
   row opens under it, and what stood beside it slides to its new place. At rest an inline swap is
   `display: contents`, so nothing about the page's layout changes. Used by `ConfirmButton` (all its
   callers), Saved chats, Add bills' answer, the lobbying entry's answer, the invitation form's answer,
   the lobbying panel, and the form or note under the saved views.
2. **`GrowList`** (`components/GrowList.tsx`): a list the server renders. A row that arrives grows in and
   a row that is gone folds away by its own key, whatever new props come meanwhile. In it, a form's
   `remove` folds the row as it is sent instead of hiding it, and a refusal grows it back. `GrowWhen` is
   one part that comes and goes with its content. Used by the notes on a comparison, the saved views,
   the idle note and the upgrade offer under Add bills.
3. **The editor** (`lib/panes.ts`): the field and the preview trade places inside one box. Side by side
   narrows the field as its preview comes. The field's `hidden` attribute did nothing, since its own
   `display` won, so Preview showed the field with the preview under it; now Preview shows the preview.
4. **Unchanged words** (`lib/foldText.ts`): the paragraph grows; what stands before the words does not
   change, and what follows them fades from its old place to its new one.
5. **Fields that come and go** (the position's condition and drafts, the client folder, the expense
   fields) sit in a `<fieldset disabled>` while they fold, so a form sent meanwhile leaves them out, as
   when they are gone. The expense amount opens in width where it joins a row.
6. **The lobbying entry without scripts** still gets every field from the server.
   `@media (scripting: enabled)` hides that copy from the first paint, so the page no longer moves when
   its scripts start (it did before).
7. **`<details>` folds** in the page's flow (View all sources, the filter panels, Show all, saved views,
   Add an entry, Edit position, the section links, the alert boxes) open and close on the same motion,
   in CSS alone: `::details-content` with `interpolate-size`. The reasons 0525 gave are met:
   - No script. A browser without the two properties opens and closes the fold at once, as before.
   - Keyboard: opening, `content-visibility` is not part of the transition, so the content can take
     focus from the first frame (0525's fade failed this). Closing, the content is inert.
   - Find-in-page, a link to something inside a closed fold, a fold opened by a script, and page load
     open it at once: the motion runs only while the reader's own focus is in the fold, which a click, a
     tap or a key on the summary gives it. So the browser scrolls to where the text really is.
   - Reduced motion opens and closes at once.
   Menus and panels that float over the page (the site Menu, the workspace switcher, list settings, a
   source list in a section's head) are not folds and keep their own motion.

8. **However a motion ends, the final state is there** (`whenOver` in `lib/oneMove.ts`). Finished,
   cancelled, reduced motion turned on part way, the tab hidden, a second press, or the page left: each
   part listens for all of them. Before, a cancelled animation never settled: the lobbying entry's
   amount could stay visible but disabled, and a confirm question could keep a dead second button.
9. **The bill's lobbying section** folds away when its place has no lobbying source. It notes no height
   for a Back (decision 0900), as before.
10. **One arrow for every fold** (`app/styles/reveal.css`): right when closed, down when open. It is the
   default for `details > summary` with no specificity, so a new fold gets it and any rule can replace
   it. Folds that draw their own arrow, menus and buttons are left out by name. So are four lists whose
   heads have never had a mark: the fiscal note packages and agencies, the sections a bill amends, and
   the law outline. `test/k1051-folds-hints.test.tsx` reads every `<summary>` in app and components and
   fails on the browser's triangle, on no arrow, and on two.
11. **Hints fit.** A text field in a `.row.top` fills its column, and a row that wraps adds no gap of its
   own. A hint that says when a field is needed is a note under the field. On a phone the public lists'
   search boxes show their hint as a note too (`components/SearchHint.tsx`), since the button beside the
   field leaves it too narrow. `test/k1051-folds-hints.test.tsx` measures the hints of the forms it can
   render at 320, 375, 768 and 1440 px.

## Still in one frame

- Folds in a browser without `::details-content` or `interpolate-size` (Safari and Firefox when this was
  written): they open at once, as decision 0525 had it.

## Consequence

- A new part that replaces another uses `Swap`; a list the server changes uses `GrowList`; a new
  in-flow `<details>` adds its class to the list in `app/styles/reveal.css`.
- `test/k1051-no-swaps.test.tsx` runs the frame check on every place above at 375 and 1440 px, with new
  props from the server part way through.
