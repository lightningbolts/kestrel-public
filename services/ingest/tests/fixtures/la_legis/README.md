# Louisiana Legislature fixtures (K-134, decision 0191)

Recorded once on 2026-11-27 (07:55 UTC) on the archbox with
`python -m kestrel_ingest.adapters.la_legis.record <dir>`, from `https://www.legis.la.gov/legis/`
and `https://legis.la.gov/LegisDocs/`, at 1 request per second, with the decision 0003 recording
User-Agent (`manifest.json` holds it). Both hosts answer 404 for `robots.txt`, so nothing is
disallowed. `manifest.json` gives each file's URL, HTTP status, size, SHA-256, ETag and
Last-Modified. Tests read these files and never call the site (AGENTS.md rule 14).

| File | What it is |
| --- | --- |
| `search-26RS.html.gz` | `BillSearch.aspx?s=26RS`: the 2026 Regular Session's bill type list with each type's highest number (2,616 bills) |
| `daily-26RS-h0511.pdf`, `daily-26RS-s0511.pdf` | The House and Senate Daily Legislative Actions PDFs of Monday, May 11, 2026 |
| `daily-26RS-h0512.pdf`, `daily-26RS-s0512.pdf` | The same for Tuesday, May 12 (the House's names 417 bills, the Senate's 367) |
| `page-26RS-HB1.html.gz` | HB 1, the general appropriation bill: 24 history rows, three floor votes, a line-item veto, Act 3 |
| `page-26RS-HB2.html.gz` | HB 2, capital outlay: three floor votes, among them a three-column roll call (vote 1479002) |
| `page-26RS-HB3.html.gz` | HB 3, the omnibus bond bill: two floor votes, Act 779 |
| `page-26RS-HB4.html.gz` | HB 4, a constitutional convention call: reported 10-8 on May 11, passed the House 64-32 on May 13 (vote 1472453) |
| `page-26RS-HB5.html.gz` | HB 5: involuntarily deferred in committee, no floor vote |
| `page-26RS-HCR1.html.gz` | HCR 1: withdrawn from the files of the House |
| `page-26RS-SB1.html.gz` | SB 1: two floor votes, Act 220 |
| `page-26RS-SB2.html.gz` | SB 2: two floor votes, Act 197 |
| `page-26RS-SR1.html.gz` | SR 1: a simple resolution with one history row |
| `page-26RS-HB9999.html.gz` | A number with no bill behind it: the site's error panel, which the parser reads as not a bill |
| `vote-<id>.pdf` | The 13 floor vote PDFs (`ViewDocument.aspx?d=<id>`) the fixture bills list |
| `docs-249908-votes.html.gz` | `BillDocs.aspx?i=249908&t=votes`: HB 1's full vote list, the page a menu cut at 20 links points to |
| `expected/snapshots.json` | The normalized snapshot of each fixture bill, read by hand against the pages |

No fixture bill has a menu cut short: about 14 bills probed in the 2026 session had at most 20
links in each menu. `docs-249908-votes.html.gz` covers the full list the parser reads when one is.

The site keeps no history: a bill page shows its history as it stands on the day it is read. The
tests replay May 2026 by cutting each recorded page back to a day (`tests/fast/la_fixtures.py`):
history rows dated after the day come out, and so do the menu links of floor votes taken after
it. A daily PDF a test has not posted yet answers 404, as the site does for a day not posted.

The daily PDFs' Last-Modified stamps (`manifest.json`) are the evening each chamber adjourned:
May 11 at 6:33 and 6:35 PM, May 12 at 5:48 PM (House) and 9:11 PM (Senate), Central time. Each
equals the PDF's own creation date, the evidence in decision 0191 that the files are written once
and not rewritten during the day.
