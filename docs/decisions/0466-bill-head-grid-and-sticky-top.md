# 0466 The bill head on one grid, and sticky blocks under the header

- Date: 2026-12-03
- Task: K-408

## Context

On 2026-12-03 the owner reported two faults on the bill pages after the K-377 redesign. First, the head and the section heads did not line up. The Track button sat at the foot of the head's text (`align-items: flex-end`), level with the lede and not the title. The Votes, History and Bill text heads stacked the count above the source line in a right-aligned column (`.head-side`), so the count was not on the heading's baseline, and the sections without a count drew their heads another way. Second, the compare bar (`.diff-bar`, `position: sticky; top: 0`) slid under the site header. That header (`.pub-nav`) and the workspace bar (`.ws-bar`, above 640 px) also stick at `top: 0` and sit over it (`z-index: 30`).

## Decision

1. **One variable for the stuck bar.** `app/globals.css` defines `--sticky-top` next to the header rule. It is `0px` by default, `57px` on a page with the public header (56 px bar plus its 1 px rule), and `56px` on a page with the workspace bar above 640 px. The workspace bar does not stick at 640 px and below, so there the value stays `0px`. CSS sets the value with `html:has(...)`, so no script measures the header.
2. **Every sticky block under the header uses it.** The blocks are `.diff-bar` (`top: var(--sticky-top)`), `.path-aside` (`top: calc(var(--sticky-top) + 24px)`, with its `max-height` reduced by the same amount) and the loading skeleton's `.sk-pin`. The page's `scroll-padding-top` is `calc(var(--sticky-top) + 16px)` (it was a fixed 72 px), so anchor jumps clear the header. A change the compare bar scrolls to also keeps its `scroll-margin-top: var(--diff-bar-h)`, so it clears both bars.
3. **Two heads keep `top: 0`.** The brief listed `.col h3` (the board's column heads) and `.gantt-head` (the bill timeline's month row). They stick inside their own scroll box, not the window: `.board` has `overflow-x: auto` above 640 px, which makes it a scroll container, and the timeline scrolls in `.gantt-scroll`. Inside such a box the window's header is not above them, and an offset of 56 px would push each head 56 px down into its column. At 640 px and below the board's overflow is visible, but there the workspace bar does not stick, so `top: 0` is already right. The K-408 CSS test lists these two, and the two header bars, as the only sticky rules allowed `top: 0`.
4. **The bill head is one grid** (public bill page and its text page). The head's text column uses `display: contents`, so the line above the title, the title, the official title and the lede are grid items in one left column with one left edge. The Track button sits in the right column of the title's row, aligned to the title's first baseline. At 640 px and below the grid has one column, and the button goes under the lede at the same left edge, 16 px below it. The gaps sit on the spacing scale: 12 px under the line above, 12 px above the official title, and 16 px above the lede (they were 14 and 18). `PageShell` is unchanged, so every other page's head stays as it was.
5. **One section head shape.** Each bill section head holds the heading, then its count in the muted note style 12 px after it, then the source line pushed to the right. All three share the heading's baseline. When the line is full, the source wraps under the heading at the left edge. At 640 px and below it always takes its own line. The count is a child of `.section-head` (`span.note.head-count`), and `.head-side` is gone.

## Consequence

A new sticky block under the header must use `--sticky-top`, or the K-408 CSS test fails. If the header's height changes, update the variable's value with it. The workspace bill page keeps its counts in its tabs (`.tablist .count`), so its head and tabs are unchanged.
