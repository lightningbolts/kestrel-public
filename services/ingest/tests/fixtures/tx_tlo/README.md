# Texas Legislature Online fixtures (K-110, decision 0157)

Recorded once on 2026-11-27 (UTC) on the archbox with
`python -m kestrel_ingest.adapters.tx_tlo.record <dir> <session> [<bill id> ...]` from the Texas
Legislative Council's anonymous FTP site, `ftp.legis.state.tx.us`, over one login, at 1 request
per second, with the rule 13 contact address as the password. The server refuses `CLNT` (500),
so the full User-Agent string is not sent; FTP has no robots.txt. The site's
`Acceptable_Use_FTP_Public_Site.txt` asks data firms to use this FTP site instead of the website.
Each folder's `stamps.json` holds every file's FTP path and MDTM time. Tests read these files and
never call the site (AGENTS.md rule 14).

| Folder | What it is |
| --- | --- |
| `891/` | The 89th Legislature's first called session, which ended on August 15, 2025. Its lists still hold that day: `history.xml` (2:00 AM, the 14 bills that changed on August 14) and `history_periodic.xml` (the 10:00 AM batch: HB 164, HB 309, HB 84, HJR 20, SR 93, SR 95, SR 96), and the 17 bill files they name. SR 93 is listed, but its file is gone (550): the runner counts it as skipped. |
| `89R/` | The 2025 regular session: both lists (empty `<bills />` since July 2025), and HB 2 (signed, 151 actions with 29 House record votes), SB 3 (vetoed), HJR 1 (a constitutional amendment), HCR 10, HB 1003 (left in committee) and SR 1. |
| `90R/` | The 2027 regular session in prefiling: both lists (empty on Thanksgiving 2026), and HB 1200, HB 1208 and SB 31, filed in November 2026. |
| `bills-nlst.json` | K-250: the NLST of `/bills` on 2026-11-29 (52 session folders, 711 through 90R), recorded the same way. That day the 90R folders held 1,738 bill and resolution files (1,179 HB, 446 SB, 113 resolutions). |

The TLC keeps no history of a bill file, so the earlier state the change-detection test needs is
made from these files inside the test (`test_k110_tx_tlo_db.morning`): the periodic list empty,
as on a quiet morning; HB 309 not yet filed; and SR 95 and SR 96 without their August 15 actions.

## Journals (K-354, decision 0425)

Recorded on 2026-12-01 with `python -m kestrel_ingest.adapters.tx_tlo.record journals
services/ingest/tests/fixtures/tx_tlo <URL> ...`, through `PoliteClient` (1 request per second)
with the rule 13 User-Agent. Neither host publishes a robots.txt (both answer `/robots.txt` with
the journal app's HTML page, decision 0230). Each body is stored gzipped, exactly as served;
`journals/statuses.json` holds each URL's HTTP status:

- `89RDAY50FINAL.HTM`: the House journal of April 25, 2025 (50th day), with Record 561 on HB 491
  (132 Yeas, 0 Nays, 1 Present, not voting; 8 absent and 9 excused members listed) and the local
  and consent calendar's one record vote (Record 552), which names no single bill.
- `89RDAY81FINAL.HTM`: the House journal of June 2, 2025 (81st and last day), with Record 4171 on
  SB 293 (114 Yeas, 26 Nays, 4 Present, not voting; 6 excused).
- `89RDAY82FINAL.HTM`: the 404 page the House serves for a day it never sat.
- `89RSJ04-08-F.HTM`: the Senate journal of April 8, 2025, whose opening roll call names all 31
  senators; SB 1394's two roll calls (Yeas 30, Nays 0) name only the excused senator, the second
  "(Same as previous roll call)".
- `89RSJ04-08-F1.HTM`: the 404 page for that day's continuation, which does not exist.
