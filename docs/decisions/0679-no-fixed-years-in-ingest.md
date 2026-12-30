# 0679 No fixed years anywhere in ingest

## Context

Decision 0678 (K-684) stopped statute adapters from writing in a code edition. A sweep of the
rest of `kestrel_ingest` on 2026-12-09 found 112 string literals holding a year. Most were safe
(fixture recorders, XML namespaces, the 2020 census), but some would go stale with no error:
`WashingtonAdapter`, `run_roster` and `run_reports` defaulted to the 2025-26 biennium although
`current_biennium()` existed, and the Nevada and Georgia executive-order loaders read only their
2026 list pages, so they would have stopped seeing new orders on 2027-01-01.

## Decision

- Ingest code takes any year from the source or from today's date in the jurisdiction's time
  zone, never from a literal. A default that needs a session computes the current one.
- A source that lists by year is read for the current year, and in January for last year too
  (`orders.sources.list_years`); a missing new-year page then counts, not fails.
- `tests/fast/test_k685_no_fixed_years.py` fails on any year in a string literal outside
  `statutes/` (which K-684 covers). Its `ALLOWED` table lists the literals that stay, each with
  its reason: backfill floors, hand-checked official session dates (later sessions get dates
  from each source's loader), the 2020 census, the pinned population-estimates vintage (a new
  vintage changes every district's numbers and is loaded deliberately), and help-text examples.
  Fixture recorders (files whose docstring starts "Record") and XML namespaces are skipped.

## Consequence

A new year or biennium is read with no code change. A new fixed year fails CI, and keeping one
takes a written reason that a reviewer sees.
