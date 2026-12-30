# South Carolina meeting and agenda fixtures (K-512)

Recorded on 2026-12-05 with

```
python -m kestrel_ingest.adapters.sc_statehouse.hearings_record . -2 4
python -m kestrel_ingest.adapters.sc_statehouse.hearings_record . 35 --agendas 126h16284
```

through `PoliteClient` with the fixture recording User-Agent, one request a second. `robots.txt`
allows these paths.

- `week--2-H`, `week--2-S`: `archiveweek=-2` (the week of December 14, 2026), the joint SC
  Education Oversight meeting of December 14 with its agenda.
- `week-4-H`, `week-4-S`: `archiveweek=4` (the week of November 2, 2026), the Senate ESTF
  Advisory Panel of November 6 with its agenda.
- `week-35-H`, `week-35-S`: `archiveweek=35` (the week of March 30, 2026), a session week. Its
  House Judiciary subcommittee agenda names H. 4805, H. 4679 and H. 4706.
- `agenda-<stem>.pdf.gz`: the real agenda PDF named by the page. Each is under 200 KB
  compressed; a larger one is not recorded here.

Tests read these files and never call the site.

`monday/` was recorded on Monday, 2026-12-28, at 11:44 AM Eastern, with weeks -2 to 2. On that day the
site counted from the week of January 4: `0` was January 4, `1` was December 28, `2` was December 21,
and `-1` and `-2` were both January 11, the last posted week. No page listed a hearing.
