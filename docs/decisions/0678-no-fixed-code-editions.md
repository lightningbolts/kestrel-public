# 0678 No fixed code editions in statute adapters

## Context

Codes are republished every year, and each year's files often sit at their own address. On
2026-12-09 the Indiana adapter (K-662) still read `iga.in.gov/ic/2025/...` because the year was
written into the module, while the ALISON API listed the 2025 edition as empty and the 2026
edition (37 titles, not 36) as current. Colorado's archive address named `crs2026-htm.zip`, and
`statutes check` defaulted to the 2025-2026 Washington biennium. Nothing failed, so nothing
showed the code was stale.

## Decision

- A statute adapter takes the edition it reads from the source (an index's links, an API's
  listing, a stated "current through" year) or, failing that, from today's date in the state's
  time zone. It never writes a year into a constant, a URL, or a default.
- Title, chapter and page counts come from the source too, never from a fixed range, when the
  source lists them.
- `tests/fast/test_k684_no_fixed_editions.py` fails on any string literal under
  `kestrel_ingest/statutes/` that holds a year (docstrings and comments are not checked). A
  literal that must stay, such as a fallback used only when the source cannot be read, goes in
  its `ALLOWED` table with the reason.

## Consequence

A new year's edition is read on the next run with no code change. A reviewer who sees a year in
an adapter's code gets a failing check instead of having to spot it.
