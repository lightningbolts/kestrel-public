# Kentucky Legislative Record fixtures (K-125, decision 0157)

Recorded once on 2026-11-26 on the archbox with
`python -m kestrel_ingest.adapters.ky_lrc.record <dir> 26RS hb1 hb311 hb826 hb869 sb197 sb261 hr139 hcr137`
from `https://apps.legislature.ky.gov/record/26rs/`, with the rule 13 User-Agent at 1 request per
second. `apps.legislature.ky.gov` has no robots.txt (404). `manifest.json` holds each file's URL,
status, ETag and Last-Modified (the HTML pages send neither; the PDFs send both). The same run
checked that a conditional GET of `hb1/vote_history.pdf` with its own ETag answers 304 with no body.
Tests read these files and never call the site (AGENTS.md rule 14).

The 2026 Regular Session ended on April 15, 2026, so the proceedings pages hold that last day.

| File | What it is |
| --- | --- |
| `proceedings_House.html.gz`, `proceedings_Senate.html.gz` | April 15, 2026 (sine die): 74 and 132 bills named; the Record's compile stamp is 11/16/2026 9:31 AM |
| `house_bills.html.gz`, `senate_bills.html.gz`, `house_resolutions.html.gz`, `senate_resolutions.html.gz` | The session's lists: 939 HB, 354 SB, 141 House and 303 Senate resolutions |
| `hb1.html.gz`, `hb1-vote_history.pdf.gz` | Vetoed, overridden by both houses in March, Acts ch. 4; six roll calls |
| `hb311`, `hb826`, `hb869`, `sb197`, `sb261` (page and PDF) | Bills on the April 15 proceedings; HB 869 went through a free conference and was signed April 27 |
| `hr139.html.gz`, `hcr137.html.gz` | Resolutions adopted by voice vote on April 15; no vote history |
| `27rs-house_bills.html.gz`, `27rs-senate_bills.html.gz` | K-250: the 2027 Regular Session's lists, recorded on 2026-11-29 with the rule 13 User-Agent: both answer 404 (the IIS "File or directory not found" page). Kentucky no longer takes prefiled bills, so its lists are posted when the session convenes in January |

`withdrawn/` (K-269, decision 0347): the 30 bill pages of the 2026 Regular Session that production
runs failed on with "no Title row" (HB 105, 129, 15, 177, 207, 244, 247, 284, 292, 310, 37, 370, 372,
495, 659, 690, 698, 721, 764 and 800; SB 167, 180, 218, 32, 325, 351, 357, 42, 89 and 95), recorded
on 2026-11-29 on the archbox with the rule 13 User-Agent at 1 request per second. Every one is a
bill withdrawn before it had a title: a Last Action of `MM/DD/YY: WITHDRAWN`, a Bill Request
Number and the sponsors, with no Title row and no action table. `withdrawn/manifest.json` holds
each URL and status (all 200).

The Record keeps no history of a page, so the earlier states the tests need are made from these
files inside the tests, not recorded:

- `test_a_new_day_writes_exactly_its_events` takes the April 15 and April 27 rows off HB 869's
  page, and gives both proceedings pages an earlier compile stamp.
- `test_the_same_payloads_twice_write_nothing` gives both proceedings pages a later stamp with the
  same content.
- `test_a_failed_bill_is_retried_silently_after_the_backfill` serves an error page for HB 826.
