# 0386: Alabama reads every ALISON list a page at a time

- Task: K-313
- Date: 2026-11-30
- Builds on: decision 0236 (the ALISON fast adapter), 0149 (section 1, rule 9: an unknown shape
  stops the run), K-268 (the change list's history rows in pages)

## Context

ALISON's GraphQL server returns at most 2,500 rows of a list asked for with no `limit`, while
the list's `count` still gives the full total. K-268 paged the change list's history rows after
22 failed runs on 2026-11-29. Three more lists were still read whole and checked against their
count, so each would stop every run once it passed 2,500 rows: the backfill's `alBillList` (the
2026 Regular Session already has 1,531 bills), the change list's `newBills` (the whole session
when `afterId` is "0", as it is for a session first read live), and the change list's `meetings`
with the `alAgenda` items on them (small today).

A live check on 2026-11-30, three requests at one a second through `PoliteClient`, showed that
`meetings`, `agendaItems` and `instruments` all take `limit`, `offset` and
`order: ["id", "ASC"]` and answer a page with the full `count`.

## Decision

- Every list goes through one helper, `Runner.pages`: pages of `PAGE` (2,500) rows in id order,
  each stored raw before it is parsed and checked to hold every row from its offset up to the
  limit; the rows gathered must be all `count` of them. When the count moves between pages, the
  pass starts again from the first row, up to `PAGE_TRIES` (3) times, then the run stops with
  `ShapeChanged`. The history pages (K-268) use the same helper, with the same requests, raw keys
  and run counts as before.
- `alBillList` and `alAgenda` take `offset` and `limit` and serve every page themselves.
- `alChanges` asks for the first page of all three of its lists. The next pages come from
  `alHistories` (K-268), and the new queries `alNewBills` and `alUpcoming`, each the same filter
  and order as its `alChanges` list.
- A list that fits in one page takes one request, as before; the extra pages count as
  `<list>_pages` in the run counts, and a restarted pass as `<list>_passes_restarted`.
- A paged change list or agenda list is read whole at every poll: equal bytes on the first page
  say nothing about the pages after it, so no `changes_sha` or `agenda_sha` is kept for it.

## Consequence

No Alabama list can fail on the 2,500-row cut, and none loses a row quietly: a short page or a
total the pages do not reach still stops the run. The query text changed, so the first poll
after deploy reads each change list whole once (its bytes differ from the last stored ones).
`alBills` is still read whole per batch of 50 bills; 50 bills' history rows stay far below
2,500, and its count check still stops the run if that ever changes.
