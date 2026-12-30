# 0988 The position form's gap opens with its field

- Date: 2026-12-28
- Task: K-1220. Extends decisions 0919 (no part swaps in one frame) and 0977 (frame checks on a busy machine).

## Context

Two frame checks failed in CI when the machine was busy.

- **`k1051-no-swaps`, the position form.** The page was at fault. Choosing "Support if" moved what is under the form 8 px at once, before the condition began to grow. Folding it left 8 px that went at once when it had gone. A part that comes or goes takes back its gap with a negative top margin (`--k-gap`). The form was a grid, and a grid row is never less than nothing high, so the margin could not reach the gap. On an idle machine the step falls in the same frame as the start of the motion, or close enough that the limits let it by.
- The same test also pressed "Neutral" a fixed 500 ms after "Support if". On a busy machine the condition was still opening, so the page went down and then up.
- **`k1030-toast-browser`, the toast leaving.** The test was at fault. It recorded for 2.9 s of wall time. When the page's thread is held up, the toast's timers run late, and the record ended before the toast had gone.

## Decision

1. **`.pos-form` is a flex column**, as saved views and the notes on a change are. The form at rest is the same.
2. A container whose parts come and go with `--k-gap` is a flex column or row, never a grid.
3. **The first and last instants are held and compared with the page at rest** for the position form, the lobbying entry's expense fields, and an invitation's client folder.
4. The position form's test waits for the condition to be open, or holds the motion, in place of fixed waits.
5. **The toast's sampler counts what was drawn**, as `k1048-frames.ts` does: a stall counts as two frames. The recording time is the same.

## Consequence

What is under the form moves in one motion. The pixel limits and time limits are unchanged.
