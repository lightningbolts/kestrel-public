# Alaska BASIS fixtures (K-136, decision 0157)

Recorded once on 2026-11-26 on the archbox with

    python -m kestrel_ingest.adapters.ak_basis.record tests/fixtures/ak_basis 34 2026-08-01 \
        "HB 10" "HB 57" "HB 110" "SB 201" "HB 1" "HCR 7" "HR 1" "HB1001" "SB 183" "HSCR 1"

from `https://www.akleg.gov/publicservice/basis/`, through the runner's own requests, with the
rule 13 User-Agent at one request per second. `robots.txt` allows `/publicservice/`. Each file is
gzipped exactly as served; `manifest.json` gives each file's stored URL, with the query header as
its fragment. Tests read these files and never call the API (AGENTS.md rule 14).

| File | What it is |
| --- | --- |
| `sessions-34.json.gz` | The 34th Legislature's two regular and five special sessions, with dates |
| `sessions-35-error.json.gz` | The same request for the 35th Legislature, which BASIS did not know yet: an `Error` answer whose body is not valid JSON (a trailing comma). Fetched the same evening with curl and the same User-Agent. |
| `listing-34.json.gz` | All 857 bills of the 34th Legislature, with no includes (the backfill's list) |
| `changes-2026-08-01.json.gz` | The change list: every bill with an action journaled on or after August 1, 2026 (72 bills) |
| `bill-HB10.json.gz` | Passed both houses, transmitted to the governor August 14, vetoed (journal of September 30, 2026) |
| `bill-HB57.json.gz` | Vetoed, the veto overridden in joint session (two chamber roll calls, one action line), chapter 5 SLA 25 |
| `bill-HB110.json.gz` | Failed passage in the Senate, the action rescinded, passed, law without signature |
| `bill-HB1.json.gz` | Law without the governor's signature, chapter 6 SLA 26, effective August 28, 2026 |
| `bill-SB183.json.gz` | A special session law, chapter 1 FSSLA 25 |
| `bill-SB201.json.gz` | Withdrawn by its sponsor |
| `bill-HCR7.json.gz` | A concurrent resolution that failed on the floor |
| `bill-HR1.json.gz` | A House resolution (a simple resolution) |
| `bill-HB1001.json.gz` | A special session bill (number printed with no space: `HB1001`) |
| `bill-HSCR1.json.gz` | A House special concurrent resolution |

The API keeps no history, so the states the change-detection tests need are made inside the tests
from these files: HB 10 with its actions and roll calls after August 8, 2026 taken out, HB 10
without its Senate passage roll call, and a later start date of the change list (only the bills
and actions journaled on or after it, as the API answers).
