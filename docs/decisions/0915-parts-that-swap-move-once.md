# 0915 Parts that swap in place move once, with no jolt

- Date: 2026-12-24
- Task: K-1048. Builds on decisions 0912 (item 6, the topic alert editor's motion), 0525 (one easing
  curve; `<details>` opens at once), 0528 (the reveal) and 0492.

## Context

The owner has said more than once that parts which appear or swap abruptly are not acceptable.
Measured frame by frame on `/w/<ws>/settings/alerts`, the "Lists" heading under the topic alerts
moved twice for one action. On Build alert it jumped up 123 px in one frame (the sentence box was
removed at once) before it slid down with the unfolding editor. On Cancel it slid down past where it
would end, paused, and came back up 123 px as the sentence box unfolded after the editor had folded.
Edit removed a saved row in one frame, and a saved, returning or removed row came or went at full
height in one frame, so what was under it jumped.

## Decision

1. **One move.** When one part replaces another in place, the old part folds to nothing and the new
   one unfolds from nothing, in the same frame, on the reveal's 220 ms and shared curve. Each height
   is then its full height times the curve's progress, so their sum goes straight from the old height
   to the new one and what is under them moves once, in one direction. This needs no measuring of the
   part being replaced and works for any number of parts at once (Edit folds the sentence box and the
   row while the editor unfolds). It replaces the `min-height` idea in the task: a minimum height
   would hold the box still, then move it, and a row folding at the same time would move first the
   other way.
2. **Shared parts.** `components/Unfold.tsx` keeps `Unfold` (a box that unfolds, and folds back on
   `closing`) and adds `Grow`: one element (a row, a note, a list, a form) that grows from nothing to
   its own height when it arrives and folds to nothing before it leaves, padding, border and margins
   included, fading as it goes (`k-grow` and `k-shrink` in `styles/reveal.css`). Its height is
   measured before the first painted frame, so no frame shows it at full height first. It grows on
   its first render only when asked (`appear`), so nothing the page loaded with moves. On its way out
   it is `inert` and `aria-hidden`: it takes no keys, clicks or focus and is not read out.
3. **Topic alerts.** The sentence box (or the note that the limit is reached) folds while the editor
   unfolds, and grows back while it folds, with no second unfold. A saved row grows in, an edited row
   folds away and grows back, and a removed row folds away, each at the same time as the editor or on
   its own; the list and the "No topic alerts yet" note trade places the same way. Focus is as before
   (K-638, K-641, decision 0912): the first field on open, the saved row or the sentence box once the
   editor has gone, the next row (or the sentence box) on Remove. A new preview count keeps the last
   answer on screen, dimmed and `aria-busy`, so the buttons under it do not jump up and back.
4. **The frame check.** `apps/web/test/k1048-frames.ts` records a marker's place on the page (its top
   plus the scroll) in every animation frame while real, hydrated components run in headless Chrome,
   and fails on a step against the marker's direction of more than 1 px, or on more than a third of
   the whole distance in the first frame. Any browser test can use it.
5. **Turning back part way** (review): a part folding that is shown again, or growing that is
   hidden again, plays its own motion backward from the height and opacity it has, in the same
   frame (the rate is set at once; `reverse()` would go on one more frame the old way). The editor's
   `Unfold`, closed while it still unfolds, does the same.
6. **The live page's props** (review): every topic alert action revalidates the page, so new
   `alerts` props arrive during a fold. A row on its way out stays in the list until its own fold
   ends, and each removed row leaves by its own key; rows keep their keys, so a row growing in or
   back is untouched. An editor opened while the last one folds opens once that one has gone, so no
   close is left half done. After a removal, focus goes to the next row still on the page that is
   not being edited, else the open editor's first field, else the sentence box.
7. **The sentence box's examples** (review): where they do not fit on one line, each takes its own
   line with no dots, so no line starts or ends with a stray " · " (a container query on the box,
   kept in `TopicAlerts.tsx` while `controls.css` belongs to another task).
8. **Reduced motion** opens and closes every part at once: one step, no glide.
9. `<details>` still opens at once (decision 0525).

## Consequence

- A new part that opens, closes or swaps in place uses `Unfold` or `Grow` and a frame check, rather
  than mounting or removing content in one frame.
- The places that still swap in one frame are listed in `docs/tasks/K-1048.md` with their file and
  what happens; each needs more than a small change, often in a stylesheet that another task owns.
