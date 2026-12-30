# Arkansas bill action fixtures (K-140, arkleg.state.ar.us)

Recorded once on 2026-11-26 with
`python -m kestrel_ingest.adapters.ar_arkleg.record_bills <dir> --day ... --bill ...`, through
PoliteClient (robots.txt allows all agents but ChatGPT; 1 request a second) with the fixture
recording User-Agent (decision 0003). Each page is stored gzipped, exactly as served.

| File | What it is |
| --- | --- |
| `recent-2025-02-12.html.gz` | `/Bills/RecentActivities?date=2025-02-12`: 297 history lines of the 2025 regular session |
| `recent-2026-11-25.html.gz` | `/Bills/RecentActivities?date=2026-11-25`: out of session, "No bill actions found for this day." |
| `2025_2025R/HB1220.html.gz` | Passed both chambers, the House concurred in Senate amendment 1 on 2025-02-12, Act 102 |
| `2025_2025R/SB16.html.gz` | Became Act 27 on 2025-02-12 |
| `2025_2025R/HB1464.html.gz` | Filed on 2025-02-12, died in committee |
| `2025_2025R/HR1041.html.gz` | A simple resolution filed on 2025-02-12, adopted |
| `2025_2025R/HB1560.html.gz` | Failed on third reading, died on the calendar |
| `2025_2025R/SJR24.html.gz` | A joint resolution filed on 2025-02-12, two Senate amendments, died in committee |

The tests cut a bill page to the day it stood at, and the list to these bills. They never call
the site (AGENTS.md rule 14).
