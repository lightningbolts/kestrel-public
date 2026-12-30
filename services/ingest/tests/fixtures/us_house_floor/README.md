# House Clerk floor summary fixtures (K-106, decision 0153)

Recorded once on 2026-11-26 on the archbox with
`python -m kestrel_ingest.adapters.us_house_floor.record <dir> 20261112 20261117 20261118 20261119`
from `https://clerk.house.gov/floor/<YYYYMMDD>.xml`, with the rule 13 User-Agent at 1 request per
second. The site has no robots.txt (404). The same run checked that a conditional GET of a file's
own ETag answers 304 with no body, and that a day the House did not sit (November 26) answers 404.
Tests read these files and never call the site (AGENTS.md rule 14).

| File | What it is |
| --- | --- |
| `floor-20261112.xml.gz` | November 12, 2026: the rule H.Res. 1247 adopted, 271-135 (roll 322); H.R. 2102 passed, 392-18 (roll 323) |
| `floor-20261117.xml.gz` | November 17, 2026: eight results, among them the House's agreement to the Senate amendment to H.R. 2400 (rolls 324, 325) |
| `floor-20261118.xml.gz` | November 18, 2026: H.R. 9640 passed under suspension, 396-14 (roll 326); voice votes on H.R. 5490 and H.R. 7934 |
| `floor-20261119.xml.gz` | November 19, 2026: H.R. 4464 passed under suspension, 401-0 (roll 327) |

The Clerk rewrites each file through the day and keeps no history, so the earlier states the
tests need are made from these files inside the tests, not recorded:

- `test_an_edited_file_does_not_alert_twice` cuts the November 12 file at 10:00 AM (only the rule)
  and at 10:59 AM with the roll call link taken off the H.R. 2102 passage line (the line's
  `update-date-time` is 11:07, after the vote), then reads the real file as the edit.
- `test_a_wrong_result_gets_exactly_one_correction` changes the November 19 tally to 400 - 1.
- `test_a_day_with_no_sitting_and_an_unfinished_day` hides the November 19 day-finished mark.

The November 19 file matches `tests/fixtures/k07/billstatus/BILLSTATUS-119hr4464.xml`, the
official record of the same vote, and `tests/fixtures/k07/house/roll326.xml` and `roll327.xml`,
which the confirm, correct, and roll call tests use.
