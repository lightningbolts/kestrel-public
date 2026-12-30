# North Carolina General Assembly fixtures (K-112, decision 0159)

Recorded once on 2026-11-26 on the archbox with
`python -m kestrel_ingest.adapters.nc_ncleg.record <dir> 2025 06-22-2026 06-25-2026 H34 H83 S876`,
plus the chamber action feeds for June 20 to 22 and June 23 to 25, 2026, read the same way. All
went through `PoliteClient` with the rule 13 User-Agent: robots.txt, the `www.ncleg.gov`
`Crawl-delay` of 2 seconds, and 1 request a second on `webservices.ncleg.gov` (no robots.txt).
Tests read these files and never call the site (AGENTS.md rule 14).

| File | What it is |
| --- | --- |
| `listing-2025.xml.gz` | `LastActionByYear/2025/All/RSS`: all 2,342 bills of the 2025-2026 session |
| `actions-<H\|S>-<from>-<to>.xml.gz` | `ChamberActionsByDay` for each chamber and range |
| `history-<bill>.xml.gz` | `webservices.ncleg.gov/BillHistory/2025/<bill>/RSS` |
| `page-<bill>.html.gz` | `www.ncleg.gov/BillLookUp/2025/<bill>`: sponsors, editions, roll calls |
| `roll-<H\|S>-<n>.html.gz` | each roll call transcript the three bill pages link |

The bills: HB 34 (passed the Senate on June 23, 2026, rolls S-606 and S-607, and sent back to
the House for concurrence), HB 83 (the House concurred on June 23, roll H-722; signed July 2,
S.L. 2026-34), and SB 876 (a conference report, adopted July 1; S.L. 2026-25).

The site keeps no history, so the tests make each bill as it stood on June 22 or June 25 from
these files (`tests/fast/nc_fixtures.py`): history items and roll call rows dated after the day
are taken out, and each feed is cut to the three bills.

K-477 (decision 0529) added `page-S257.html`, recorded once on 2026-12-04 from the archbox with
the rule 13 User-Agent (2 seconds apart, the site's Crawl-delay): SB 257, whose editions card
links twelve Fiscal Research Division notes (fiscal, incarceration, actuarial retirement and
health, one revised) over three editions. Only its fiscal links are read from it.
