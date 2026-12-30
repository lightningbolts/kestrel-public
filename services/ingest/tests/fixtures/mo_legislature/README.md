# Missouri fixtures (senate.mo.gov, documents.house.mo.gov)

Recorded on 2026-11-26 with `python -m kestrel_ingest.adapters.mo_legislature.record <dir> 2026
--days ... --senate SB835=417,... --senate-list --house HB1740,...`, through `PoliteClient` with the
User-Agent `Kestrel/<version> (+https://kestrel.joinclick.co/bot; <contact>)`. Both hosts' `robots.txt`
allow these paths. The Senate was read at 1 request a second, and `documents.house.mo.gov` at its
`Crawl-delay: 20`. Never `house.mo.gov`. Each payload is stored gzipped, exactly as served:

- `daily-20260513`, `daily-20260514`: the Senate `DailyActions` lists for May 13 and 14, 2026 (the
  session's last days: 39 bills on May 14). `daily-20261125`, `daily-20261126`: two days with no
  actions (the page carries the year's heading and no detail panel).
- `senate-list`: the 2026 regular session's Senate bill list (1,060 linked bills and 3 bare numbers).
- `senate-<bill>-page`, `-actions`, `-text`: the bill page, its actions and its versions for each of
  the 29 Senate bills on the May 14 list.
- `house-list`, `house-calendar`, `house-hearings`: the House `261-BillList.XML` (2,100 bills and one
  `HC 1`), `261-CalendarList.XML` (the September 16 veto session calendar, 12 bills) and
  `261-UpcomingHearingList.XML` (empty in November).
- `house-HB<n>`: `261-HB<n>.xml` for the 10 House bills on the May 14 list and the 12 calendared bills.
- `house-error-page`: what the House serves, with a 200, for a file it has not published
  (`271-BillList.XML`).
- `senate-list-2027` (K-250, recorded 2026-11-29 with the rule 13 User-Agent): the Senate's
  `BillList?year=2027&session=R` before prefiling opened on December 1: a 200 page that lists no
  bill. The House's `271-BillList.XML` answered the error page above the same day.
- `daily-20261202` (K-399, decision 0458): the Senate's `DailyActions?selectedId=20261202&year=2027`
  page of December 2, 2026, as fetched by the production live run with the rule 13 User-Agent and
  stored raw in R2 (`ingest.raw_objects`), copied from that stored object, not fetched again. It
  lists six prefiled Senate bills (billid 994 to 999) whose card number is 0 and whose header link
  says only `SB`: the Senate had not numbered them yet.

Neither chamber keeps a past copy of a bill page. The database tests make a bill "as it stood" on
a date by taking out its actions dated later (`cut_senate_actions`, `cut_house` in
`tests/fast/test_k126_mo_db.py`), and cut the bill lists down to the recorded bills. Tests answer
the sources' URLs from these files and never call them (AGENTS.md rule 14).

## Journals (K-350, decision 0421)

Recorded on 2026-12-01 with `python -m kestrel_ingest.adapters.mo_legislature.record <dir> 2026
--journals-only --house-journals 46 --senate-journal-list --senate-journals
/26info/Journals/RDay5404221064-1119.pdf`, the same User-Agent and pacing. `robots.txt` on both
hosts allows these paths (`documents.house.mo.gov`: `Crawl-delay: 20` only; `www.senate.mo.gov`:
only `/Trade/` and `/DistrictWebApps/` are disallowed).

- `house-journal-046`: `bills261/jrnpdf/jrn046.pdf`, the House journal of the 46th day (Thursday,
  April 2, 2026): 28 floor roll calls with members' names, among them HB 1740's third reading
  (141 ayes, 5 noes, 1 present; the HB 1740 XML links it as `jrn046.pdf#page=1562`), and 39
  committee reports.
- `house-journal-074`: `jrn074.pdf`, one past the last day posted for 2026 (the veto session's
  `jrn073`): the House's error page, served with a 200.
- `senate-journal-list`: `journallist/?SelectedYear=2026`, the Senate's journal list (70 regular
  session days and the veto session's first day).
- `senate-journal-list-2027`: `journallist/?SelectedYear=2027` on December 1, 2026, before the
  2027 session convened: the year selector and no journal cards.
- `senate-journal-RDay5404221064-1119`: the Senate journal of the 54th day (Wednesday, April 22,
  2026), pages 1064 to 1119: 14 roll calls, among them HCS HB 2002's third reading (21 yeas, 11
  nays, as the HB 2002 XML gives it on Senate journal page 1094).
