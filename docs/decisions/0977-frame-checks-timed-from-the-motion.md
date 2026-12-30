# 0977 Frame checks are timed from the motion, and borders keep their width

- Date: 2026-12-27
- Task: K-1206. Extends decisions 0915 (one move) and 0919 (no part swaps in one frame).

## Context

On a busy CI machine, three web test files failed on pull requests that changed no web code.

- `k1049-all-rules` changed every `wa-wsr` run in the shared test database from inside one snapshot.
  `k954-rules-paging` commits changes to such a run, and Postgres refuses the second change.
- `k1051-no-swaps` counted its time windows from the press. A motion that started some frames late was
  still in full flow when the check expected its last, slow part. Another check looked 260 ms after
  the press for a fold that takes 220 ms from its first frame.
- `k1048-no-jolt` was right. When an alert was saved, the page under the list moved 1 px up, then 2 px
  down, before it moved up. The old last row lost its bottom line at once, and the browser draws any
  border width over 0 as a whole pixel, so the new row's two lines came in one frame. A normal first
  frame of the motion covers this up.

With Chrome slowed on purpose, a fourth fault showed, also real: deleting the last note on a change ended
the fold 8 px short, and the page stepped up as the row left. The margin under the row before it joined
the list's own margin only then. The old limits let a last step of that size by.

## Decision

1. **Borders keep their width** in `Grow`'s motion (`k-grow`, `k-shrink`). A negative top margin of the
   borders' measured size (`--k-b`) gives back their room when the part has no height.
2. **Each topic alert row has both its lines** and lies 1 px over the row before it, so no row's line
   depends on which row is last. The resting page is unchanged.
3. **Notes on a change are a column with a gap** that a note takes with it (`--k-gap`), as saved views are.
4. **The frame check runs on the frames' own clock** (the time animations use), counts its windows from
   the last frame before the marker moves, and records for the full time after that. The pixel limits
   are the same. Where frames were dropped, a step may be as long as the motion covers in that time.
5. **`stills`** (`test/k1048-frames.ts`) holds every animation at exact times, so a fault in the first
   millisecond, or a step as the motion ends, is found on every run.
6. A test that acts part way through a motion holds it there first (`holdAt`, then `GO_ON`), so a slow
   machine cannot finish it early. A test that waits for a motion waits for its result, not a fixed
   time. A test's slow server answer is held until the test lets it go.
7. A test file that reads the rules index, or changes the rule registers' runs, holds `holdRulesIndex`.

## Consequence

A jump that falls in a stretch of dropped frames as long as the motion cannot be told from the motion.
`stills` does not depend on frames, so use it for a new part whose first or last step matters.
