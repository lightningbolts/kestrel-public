# South Carolina fixtures (scstatehouse.gov)

Recorded on 2026-11-26 with
`python -m kestrel_ingest.adapters.sc_statehouse.record <dir> <year> <from> <to> <bill> ...`, at
1 request a second with the Kestrel User-Agent. Each payload is stored gzipped, exactly as served
(cp1252):

- `report-H-05-05-2026-05-07-2026.html` and `report-S-...`: the House (133 measures) and Senate
  (106 measures) status activity reports (`statusact.php`) for May 5 to 7, 2026, recorded with
  `record <dir> 2025 05-05-2026 05-07-2026 H5641 S26 H4813 H5668 H4086 S1043`
- `report-H-11-25-2026-11-26-2026.html` and `report-S-...`: the same reports for a range with no
  activity ("0 bills found.")
- `page-<code>.html`: the bill pages (summary and printed versions) for H 5641 (enacted, the older
  page layout), S 26, H 4813, H 5668 (a resolution of the whole House), H 4086 (a concurrent
  resolution), and S 1043

K-421 added, recorded on 2026-12-03 with
`record <dir> 2025 12-01-2026 12-02-2026 H3969 H5164 H5182 H4025 H5126` (only the pages were kept):

- `page-H3969.html`, `page-H5164.html`, `page-H5182.html`: enacted bills on the older layout,
  whose version lists are relative links (`../prever/...`)
- `page-H4025.html`, `page-H5126.html`: the 2025 and 2026 appropriations acts, whose version
  heading indexes the act's parts and lists no printed version (decision 0479)

`tests/fast/sc_fixtures.py` builds earlier states of the site from these files. Tests never call
the site (AGENTS.md rule 14).

K-477 (decision 0529) added `fiscal-<code>.html`, recorded once on 2026-12-04 from the archbox
with the rule 13 User-Agent at 1 request a second: each bill's fiscal impact statement listing,
`fiscalimpact.php?type=BILL&session=126&bill_number=<n>`, for H 3021 (two statements), H 4813,
S 1043 and S 26 (two), and for H 4086, H 5641 and H 5668 ("No Fiscal Impact Statements
Returned"). The May 2026 reports link the listing for H 3021 and S 26 but not for H 4813 or
S 1043.
