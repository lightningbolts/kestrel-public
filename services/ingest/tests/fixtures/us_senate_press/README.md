# Senate Periodical Press Gallery fixtures (K-151, decision 0152)

Recorded once on 2026-11-26 with
`python -m kestrel_ingest.adapters.us_senate_press.record <dir> 91347 91355 91392 91402`
from `https://www.periodicalpress.senate.gov/wp-json/wp/v2/posts` (category 37, `floor-logs`).
Tests read these files and never call the site (AGENTS.md rule 14).

| File | What it is |
| --- | --- |
| `list.json.gz` | The list the live runner polls: the two most recently edited floor logs (November 20 and 19, 2026) |
| `post-91347.json.gz` | November 9, 2026: cloture on the motion to proceed to H.R. 2347 invoked, 73-25 |
| `post-91355.json.gz` | November 10, 2026: motion to proceed to H.R. 2347 agreed to, 62-21 |
| `post-91392.json.gz` | November 18, 2026: an amendment vote and a waiver (both skipped), and cloture on H.R. 2347 invoked, 65-31 |
| `post-91402.json.gz` | November 19, 2026: H.R. 2347 passed, 62-33; H.Con.Res. 93 not adopted, 48-51; unanimous consent blocks |
| `post-91402.first.json.gz` | Made from `post-91402.json.gz`, not recorded: the same post cut before the H.R. 2347 line, with `modified_gmt` set back to its `date_gmt` (2026-11-19T19:43:40). It stands for the post as first published, before the gallery edited it. The site publishes no revisions, so the earlier state cannot be recorded. |

These posts match `tests/fixtures/k07/billstatus/BILLSTATUS-119hr2347.xml.gz`, the official record
of the same four H.R. 2347 votes, which the confirm and correct tests use.
