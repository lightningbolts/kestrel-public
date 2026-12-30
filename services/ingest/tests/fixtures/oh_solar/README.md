# Ohio SOLAR API fixtures (K-114, decision 0157)

Recorded once on 2026-11-26 on the archbox with
`python -m kestrel_ingest.adapters.oh_solar.record <dir> 2026-11-18 sb120 hb992 hb405 hb96 hb10 hr1 hcr21 hjr2 hb1043 sb2`
from `https://search-prod.lis.state.oh.us/api/v2/`, with the rule 13 User-Agent at 1 request per
second. `robots.txt` allows every path. The legislation list was fetched with
`Accept-Encoding: gzip` (460 KB, 6.2 MB plain). Every file is stored as plain JSON or PDF inside
its own gzip. Tests read these files and never call the API (AGENTS.md rule 14).

| File | What it is |
| --- | --- |
| `assemblies.json.gz` | Every general assembly with its dates; the 136th runs 2025-01-06 to 2026-12-31 |
| `legislation.json.gz` | The full legislation list of the 136th: 2,688 rows with their `revno` |
| `legislators.json.gz` | The 142 members, whose ids name the votes' `yeas` and `nays` |
| `calendars-house.json.gz`, `calendars-senate.json.gz` | Every floor calendar with its date and `revno` |
| `house_calendar_11182026_02.pdf.gz` | The House calendar for November 18, 2026: 34 bills, among them H.B. 405 |
| `senate_calendar_11182026_01.pdf.gz`, `rules_calendar_11182026_01.pdf.gz` | The Senate and Rules calendars for that day: 15 bills |
| `meetings-house-2026-11-18.json.gz`, `meetings-senate-2026-11-18.json.gz` | Committee meetings on or after November 18 (11 House and 9 Senate that day) |
| `<bill>-versions.json.gz`, `<bill>-actions.json.gz`, `<bill>-meetings.json.gz` | Each bill's versions, actions and committee meetings |

The bills: S.B. 120 (committee votes in both chambers, on the November 18 House Agriculture
agenda), H.B. 992 (same agenda, first hearing), H.B. 405 (passed from the November 18 House
calendar), H.B. 96 (the operating budget: conference, line-item veto, two overrides), H.B. 10
(enacted, signed December 19, 2025), H.R. 1 (adopted on the day it was offered), H.C.R. 21 and
H.J.R. 2 (a concurrent and a joint resolution), H.B. 1043 (introduced November 16, 2026) and
S.B. 2 (passed the Senate, in House committee).

The API keeps no history, so the earlier states the tests need are made from these files
(`tests/fast/oh_solar_kit.py`), not recorded:

- H.B. 405's and S.B. 120's actions cut at 7 PM Eastern on November 17, with S.B. 120's
  November 24 "As Reported by the House Agriculture Committee" version taken out;
- H.B. 1043 left out of the list, as before its introduction;
- H.C.R. 21's last action or its enrolled version taken out, and its list `revno` changed;
- H.B. 405's actions cut at 9 PM Eastern on November 18 (its Senate introduction came on
  November 24).

## Documents pages (K-478, decision 0530)

`<bill>-documents.html.gz`: `https://www.legislature.ohio.gov/legislation/136/<bill>/documents`
for each bill above, recorded once on 2026-12-04 from the archbox with the rule 13 User-Agent at
one request a second. HB 10, HB 1043, HB 405, HJR 2, SB 120 and SB 2 list LSC fiscal notes; HB 96
lists analyses and a veto message only.
