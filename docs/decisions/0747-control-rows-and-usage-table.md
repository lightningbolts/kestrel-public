# 0747 Page controls share one height, and the usage log reads compactly

- Date: 2026-12-11
- Task: K-773
- Builds on: decisions 0447 (control heights), 0508 and 0526 (the pager), and 0735 (the phone header).

## Context

The owner reviewed four pages on 2026-12-11 and found four things that broke the design spec's
section 4 rules ("Controls": a row of controls shares one height; "Pages and lists": a pager line
under every long list).

- On `/account/ai`, "Your usage" was a wide table with a separate Model column in monospace and an
  `overflow-wrap: anywhere` rule that split model ids mid-word. Its date read with the zone
  ("Dec 8, 2026, 11:44 AM PST") in a nowrap cell, which widened the table, and at phone width the
  whole table scrolled sideways. It held 50 rows a page.
- In the workspace's phone bar the Workspace icon (the folders button) was `.btn small` beside a
  44x44 Search target, so it was a different height and sat off the row's center.
- The folders panel's "Close folders" was a small pill, narrower and 8 px shorter than the panel's
  own "Create list" field and button.
- On the workspace bill page, "Track this bill" was the 36 px small Track beside a 44 px "Public
  page" link, so one actions row held two heights.

## Decision

1. **One height per row.** Every control in one row shares one height: a link, a `<button>`, and a
   button inside a `<form>` all take the row's size. A table row's own actions stay small (36 px, 44
   px at 900 px and below), as section 4 says. The workspace bill page drops `small` from its
   `TrackButton`. No new sizes are introduced: only `--control-h` (44 px) and `--control-h-sm`
   (36 px, 44 px at 900 px and below).
2. **The usage log is compact.** The provider and its model share one cell: the provider's name,
   then the model id on a second line in muted small type, in the body face, never monospace, and
   never broken inside a word. There is no separate Model column, and column heads stay on one
   line. The date is short ("Dec 11, 9:10 AM"), with the year only when it is not the current year;
   the full date, time, and zone stay in the `<time>` element's `title`, and its `dateTime` stays
   the stored instant. This is one option on `LocalTime` (`short`), not a second time component.
3. **25 rows a page.** `USAGE_PAGE` is 25. The pager stays the one `Pager` with its keyset cursor and
   its held place (decision 0526); only the page size changes.
4. **A phone stacks the usage table.** At 640 px and below each row is a block: the date on the
   row's first line, then each cell as a label and value from `data-label`, and `thead` is hidden
   visually but kept for screen readers. The `scroll-x` wrapper stops scrolling at that width only.
5. **The phone folders button is Search's box.** At 640 px and below it is 44x44 (40 px wide at
   360 px and below, with Search), centered on the row, with Search's rim and radius.
6. **Close folders fills its panel.** The panel's close button drops `small` (44 px, like the
   panel's fields) and takes the panel's width.

## Consequence

- The usage table no longer scrolls sideways on a phone, and a long provider-qualified model id
  stays whole.
- The audit of `apps/web/app` and `apps/web/components` found no other row mixing a small control
  with a full-size one; table-row actions stay small as section 4 says.
- Two existing tests that named the old markup changed with the code: the 50-row case in
  `test/k700-ai-routes.test.ts` (in its own commit, because the owner asked for 25 a page), and the
  exact-string checks in `test/k198-friction.test.tsx` and `test/k727-ask-ai-subjects.test.tsx` that
  asserted the old Track size and the unlabelled Subject cell.
