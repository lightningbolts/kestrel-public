# Delaware fixtures (K-143, decision 0186)

Recorded once on 2026-11-27 from `legis.delaware.gov`, through `PoliteClient` (robots.txt, 1
request per second, the rule 13 User-Agent):

    uv run python -m kestrel_ingest.adapters.de_legis.record tests/fixtures/de_legis \
        20260112 20260113 20260114

`index.json` maps each method and URL to its gzipped body, its HTTP status and its media type.
The recording holds:

- the RSS page and its eight stage feeds (empty: no General Assembly was sitting);
- the All Legislation page (current General Assembly: 154), and the first list page of the 154th
  (empty) and of the 153rd (20 rows) with each listed bill;
- the Daily Records of January 12 (no activity), 13 and 14, 2026, the committee lists each names,
  and every bill those rows name, with its substitutes, actions, roll call lists and roll calls.

Added on 2026-12-04 for K-493 (decision 0543), with the same command plus the day `20261127`. The
recorder reuses every file it holds and asked the site only for what it lacked:

- the five bills on the 153rd's first list page that show amendments ("HB 472 w/ HA 1"), which
  the old list filter skipped, with their actions, roll call lists and roll calls;
- the Daily Record of November 27, 2026 (no activity), the day production's backfill read.

The site keeps no history: each page shows the bill as it is now. `tests/fast/de_fixtures.py`
cuts each answer back to the day a test plays. Never re-record over these files: the tests'
expected events come from them.
