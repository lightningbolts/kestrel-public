# Senate LIS floor activity fixtures (K-151, decision 0157)

Recorded once on 2026-11-27 on the archbox with
`python -m kestrel_ingest.adapters.us_senate_floor.record <dir> 20261109 20261110 20261118 20261119 20261120 20261121`
and, for the not-found page, `... record <dir> 20261127`, from
`https://www.senate.gov/legislative/LIS/floor_activity/<MM_DD_YYYY>_Senate_Floor.xml`, with the
rule 13 User-Agent at 1 request per second. senate.gov's robots.txt redirects to its "file not
found" page, so there are no rules. A conditional GET of the November 9 file with its own ETag
answered 304 with no body. Tests read these files and never call senate.gov (AGENTS.md rule 14).

| File | What it is | Last-Modified |
| --- | --- | --- |
| `floor-20261109.xml.gz` | November 9, 2026: cloture on the motion to proceed to H.R. 2347 invoked, 73 - 25 (vote 257); S. 3589 and S.Res. 952 by voice vote and unanimous consent | Tue 10 Nov 2026 08:40 GMT |
| `floor-20261110.xml.gz` | November 10: motion to proceed to H.R. 2347 agreed to, 62 - 21 (vote 258); unanimous consent passages | Wed 11 Nov 2026 13:35 GMT |
| `floor-20261118.xml.gz` | November 18: an amendment vote (266, skipped) and cloture on H.R. 2347 invoked, 65 - 31 (vote 268) | Fri 20 Nov 2026 08:41 GMT (a later edit) |
| `floor-20261119.xml.gz` | November 19: H.R. 2347 passed, 62 - 33 (vote 270); H.Con.Res. 93 failed, 48 - 51 (vote 269); a nomination cloture (271, skipped); unanimous consent blocks | Fri 20 Nov 2026 14:35 GMT |
| `floor-20261120.xml.gz` | November 20: resolutions submitted and agreed to at once | Mon 23 Nov 2026 14:35 GMT |
| `floor-20261121.xml.gz` | Saturday, November 21: no sitting; the file holds only the next convening | Sun 22 Nov 2026 08:36 GMT |
| `missing-20261127.htm.gz` | November 27 asked for on the same day: not posted yet, so senate.gov redirected to its "file not found" page (200, HTML) | none |

These files match `tests/fixtures/k07/billstatus/BILLSTATUS-119hr2347.xml.gz`, the BILLSTATUS
record of the same four H.R. 2347 votes, and the press gallery posts in
`tests/fixtures/us_senate_press`, which the confirm and correct tests use.

The edit tests make two files from `floor-20261119.xml.gz` that were not recorded: the file with
the H.R. 2347 document taken out (the file as first posted, before an edit added it), and the
file with the tally changed. LIS keeps no history, so an earlier state cannot be recorded.
