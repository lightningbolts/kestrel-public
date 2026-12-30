# Nebraska Legislature fixtures (K-148, decision 0191)

Recorded once on 2026-11-27 on the archbox with
`python -m kestrel_ingest.adapters.ne_legislature.record <dir> --day ... --bill ...` from
`https://nebraskalegislature.gov`, through `PoliteClient` with the rule 13 User-Agent at the site's
`Crawl-delay: 3`. robots.txt disallows only `/trans/search.php`, `/bills/search_by_date.php` and
`/bills/search_by_introducer.php`; none of these files comes from them. Each body is gzipped as
served, and `manifest.json` maps each URL to its file. Tests read these files and never call the
site (AGENTS.md rule 14).

What is here:

- **Calendar lists** (agenda, journal summary, introduced legislation) of April 8, 9, 16, and 17,
  2026, and of November 27, 2026, a day off. On April 16 and November 27 the agenda CSV print
  answers with the HTML agenda page, which names no bill. The empty summaries and introduced lists
  are header-only CSVs.
- **Introduced lists** of January 10, 2025, and January 7, 8, and 14 and March 6, 2026: the days
  the recorded bills were introduced.
- **Six bill pages and every recorded vote they link** (23 votes):
  - LB 737 (DocumentID 63128): passed on Final Reading April 9, approved by the governor.
  - LB 1237A (65234): passed April 10, became law without the governor's signature.
  - LB 878 (63092): vetoed; the override failed 21-27.
  - LB 1050 (63185): cloture failed April 8; indefinitely postponed April 17.
  - LR 508 (65816): introduced April 9, adopted April 17; no recorded vote.
  - LR 5CA (59576): a constitutional amendment from 2025, indefinitely postponed April 17, 2026.

The site keeps no history of a page, so the earlier states the database tests need are made from
these files inside the tests, not recorded: `test_k148_ne_db.bill_as_of` takes a bill page's
history rows after a day out, and `trim_list` cuts each list down to the six bills. A scan day
with no recording answers with the November 27 lists.

| File | URL |
| --- | --- |
| `001.csv.gz` | `/calendar/agenda.php?day=2026-04-08&print=csv` |
| `002.csv.gz` | `/calendar/summary.php?day=2026-04-08&print=csv` |
| `003.csv.gz` | `/calendar/legislation.php?day=2026-04-08&print=csv` |
| `004.csv.gz` | `/calendar/agenda.php?day=2026-04-09&print=csv` |
| `005.csv.gz` | `/calendar/summary.php?day=2026-04-09&print=csv` |
| `006.csv.gz` | `/calendar/legislation.php?day=2026-04-09&print=csv` |
| `007.csv.gz` | `/calendar/agenda.php?day=2026-04-16&print=csv` |
| `008.csv.gz` | `/calendar/summary.php?day=2026-04-16&print=csv` |
| `009.csv.gz` | `/calendar/legislation.php?day=2026-04-16&print=csv` |
| `010.csv.gz` | `/calendar/agenda.php?day=2026-04-17&print=csv` |
| `011.csv.gz` | `/calendar/summary.php?day=2026-04-17&print=csv` |
| `012.csv.gz` | `/calendar/legislation.php?day=2026-04-17&print=csv` |
| `013.csv.gz` | `/calendar/agenda.php?day=2026-11-27&print=csv` |
| `014.csv.gz` | `/calendar/summary.php?day=2026-11-27&print=csv` |
| `015.csv.gz` | `/calendar/legislation.php?day=2026-11-27&print=csv` |
| `016.html.gz` | `/bills/view_bill.php?DocumentID=63128` |
| `017.html.gz` | `/bills/view_votes.php?KeyID=13854` |
| `018.html.gz` | `/bills/view_votes.php?KeyID=14001` |
| `019.html.gz` | `/bills/view_votes.php?KeyID=14126` |
| `020.html.gz` | `/bills/view_bill.php?DocumentID=65234` |
| `021.html.gz` | `/bills/view_votes.php?KeyID=13571` |
| `022.html.gz` | `/bills/view_votes.php?KeyID=13904` |
| `023.html.gz` | `/bills/view_votes.php?KeyID=14260` |
| `024.html.gz` | `/bills/view_bill.php?DocumentID=63092` |
| `025.html.gz` | `/bills/view_votes.php?KeyID=13631` |
| `026.html.gz` | `/bills/view_votes.php?KeyID=13632` |
| `027.html.gz` | `/bills/view_votes.php?KeyID=13633` |
| `028.html.gz` | `/bills/view_votes.php?KeyID=14063` |
| `029.html.gz` | `/bills/view_votes.php?KeyID=14064` |
| `030.html.gz` | `/bills/view_votes.php?KeyID=14077` |
| `031.html.gz` | `/bills/view_votes.php?KeyID=14271` |
| `032.html.gz` | `/bills/view_votes.php?KeyID=14304` |
| `033.html.gz` | `/bills/view_bill.php?DocumentID=63185` |
| `034.html.gz` | `/bills/view_votes.php?KeyID=13823` |
| `035.html.gz` | `/bills/view_votes.php?KeyID=13826` |
| `036.html.gz` | `/bills/view_votes.php?KeyID=14094` |
| `037.html.gz` | `/bills/view_votes.php?KeyID=14096` |
| `038.html.gz` | `/bills/view_votes.php?KeyID=14100` |
| `039.html.gz` | `/bills/view_votes.php?KeyID=14104` |
| `040.html.gz` | `/bills/view_votes.php?KeyID=14106` |
| `041.html.gz` | `/bills/view_votes.php?KeyID=14110` |
| `042.html.gz` | `/bills/view_votes.php?KeyID=14113` |
| `043.html.gz` | `/bills/view_bill.php?DocumentID=65816` |
| `044.html.gz` | `/bills/view_bill.php?DocumentID=59576` |
| `045.csv.gz` | `/calendar/legislation.php?day=2025-01-10&print=csv` |
| `046.csv.gz` | `/calendar/legislation.php?day=2026-01-07&print=csv` |
| `047.csv.gz` | `/calendar/legislation.php?day=2026-01-08&print=csv` |
| `048.csv.gz` | `/calendar/legislation.php?day=2026-01-14&print=csv` |
| `049.csv.gz` | `/calendar/legislation.php?day=2026-03-06&print=csv` |
