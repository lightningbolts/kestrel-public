# Vermont fixtures (legislature.vermont.gov)

Recorded on 2026-11-24 from the archbox with

    python -m kestrel_ingest.adapters.vt_legislature.record <dir> 2026 1 100 150 175 188 189 190 191 192

The summaries and member lists are stored gzipped, exactly as served. The journals are stored
without their embedded font programs and with every page emptied except those around the
recorded roll calls. Each journal keeps its page count, so the summaries' `#page=` links still
point at the right page. The recorder checks that the recorded roll calls parse the same after
slimming (decision 0098).

- `2026/roll-call-<n>.html.gz`: roll call summaries
  - 1: a Senate confirmation, which names no bill.
  - 100: H.545, a House concurrence whose journal link is broken (no `.pdf`, page 0).
  - 150: H.660, a Senate amendment.
  - 175: H.955, a Senate third reading.
  - 188: H.727, a House veto override, failed.
  - 189 and 190: H.955 and H.949, conference reports.
  - 191: S.208, a House rule suspension.
  - 192: J.R.S.56, a joint resolution.
- `2026/hj260310.pdf.gz`, `hj260529.pdf.gz`, `sj260513.pdf.gz`, `sj260526.pdf.gz`: the House
  and Senate Journals those roll calls are printed in.
- `2026/people-House.json.gz` and `people-Senate.json.gz`: the member lists, with each
  member's PersonID.

- `2026/passed-house.json.gz` (236 rows) and `passed-senate.json.gz` (223 rows): the Bills Passed
  lists, `/bill/loadBillsPassed/2026/house` and `/senate`, as served. Recorded on 2026-11-27 with
  `python -m kestrel_ingest.adapters.vt_legislature.record_passed <dir> 2026` (K-156, decision
  0157). The tests make each list as it stood before a day from these files, because the site
  keeps no history of a list.

Tests answer the site's URLs from these files and never call the site (AGENTS.md rule 14).
