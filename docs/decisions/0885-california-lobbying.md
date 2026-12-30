# 0885: California lobbying from the CAL-ACCESS raw data

## Context

California is the largest state lobbying market with public data. The Secretary of State publishes
every CAL-ACCESS table in one zip, rebuilt once a day:
`https://campaignfinance.cdn.sos.ca.gov/dbwebexport.zip`, linked from the
[raw data page](https://www.sos.ca.gov/campaign-lobbying/helpful-resources/raw-data-campaign-finance-and-lobbying-activity).
It is 1.61 GB, nearly all campaign finance. K-959 (decision 0861) built the layer this uses.

**Access, checked 2026-12-23.** The file's host answers 403 to `robots.txt`, which it has not
published; `www.sos.ca.gov/robots.txt` is empty. The raw data page offers the file so that "people
with technical expertise" can "create their own databases". The host serves byte ranges and honors
`If-None-Match` and `If-Match`. `cal-access.sos.ca.gov` is behind a bot wall and is never requested.

## This source may end in February 2027

The Secretary of State's letter of 18 December 2026 says that the present CAL-ACCESS goes offline at
midnight on **10 February 2027**, that its data is converted to a new database structure, and that
the new CAL-ACCESS (the CARS project) opens on **16 February 2027**. We found nothing that says
whether this export continues, or in what format. More notice is promised for mid-January.

This adapter reads the present export only. If the file stops changing, each run is one 304. That is a
real check that our copy is current, so the pages' as-of time still moves, as in the other states.
**The as-of time therefore does not show that the export has stopped changing.** The day the file itself
last changed is `file_changed_on` (for example 20261223) in the counts of every `ingest.runs` row of
`ca-sos-lobby`, from the file's `Last-Modified`, or else the day its new ETag was first seen. If the
file changes shape, the run fails, the stored rows stay and the as-of time does not move. If it keeps
its shape but holds less, the layer refuses a year that lost more than a third of its rows.

**Somebody must look at the raw data page in mid-January and again after 16 February**; a new format
needs a new adapter.

## Decision

**Three members by range, never the whole file.** One request reads the zip's last 64 KB, which holds
its directory. Then one request for each member that changed:

| Member | Compressed | Gives |
| --- | --- | --- |
| `CVR_LOBBY_DISCLOSURE_CD` | 52.8 MB | each report's form, filer, dates, amendment and activity text |
| `LPAY_CD` | 40.5 MB | payments to firms: in the employer's report, and in the firm's |
| `SMRY_CD` | 64.3 MB | each report's sums |

- The directory is asked for with the last ETag. A 304 ends the run after one request.
- A member whose CRC-32 and size in the directory are unchanged is read from the raw store, when its
  bytes still have the SHA-256 they were stored under. A damaged copy is fetched again and replaced.
- Each member's request carries `If-Match`, so a file replaced between two reads answers 412. A
  short answer, a whole-file answer, another version's ETag or a wrong checksum is refused too. Every
  year then stays as it was, the run is `failed`, and neither the pages' as-of time nor the rollup moves.
- Every column is found by its name in the header, the form's code too. Lines end in LF, with or without
  a CR, and a line over 64 KB is refused at once (the longest has 1,052 bytes).
- An answer larger than 256 MB is dropped while it is being read. `max_bytes` on the shared HTTP
  client does this. It is optional and no other caller passes it; Indiana's client, which overrides
  `get`, takes it too.
- The members are stored raw first, compressed as they came. They hold filers' addresses, phones and
  emails, in private object storage only. Those columns are never read into a row, and contact
  details typed into an activity text are taken out of it.

**Which report carries the money.** An organization that employs a lobbyist or a firm files Form 635
each quarter; one that spends $5,000 or more without either files Form 645. A firm files Form 625,
which reports the same payments again from the other side: in 2025, $352.3M in firms' reports against
$343.3M in employers'. **Only Forms 635 and 645 give an amount.** Form 625 gives the firm's id and
the bills it lobbied on for each client, and settles one contradiction (below).
Form 615 (a lobbyist's own) and the registrations (601 to 607) are not read.

One row per organization, filer and quarter:

| Row | Filer | `compensation` | `expenses` |
| --- | --- | --- | --- |
| Firm | the lobbying firm | what the firm was paid | null |
| Own | the organization | A: its own lobbyists | C + D: activity expenses and other payments |
| Own, Form 645 | the organization | 0 | A + B |

- **Payments about Public Utilities Commission proceedings** (635 part E, 645 part C: $9.4M in 2025)
  are outside the form's own grand total. They are not stored.
- **The stated grand total is not used.** About 1 report in 80 leaves it 0 above lines that are not
  ($39.8M over 2018 to 2026). The lines are added instead, and reports whose total differs are counted.
- **When the line for firms (B) and the firms listed disagree:**
  - *B is absent:* the listed amounts stand. No current report lacks it today.
  - *B is not the listed sum:* B stands. With one firm named, that firm gets it. With several, their rows
    have no amount and B is in the organization's own `expenses`, because the split is not known.
  - *B is stated as 0 over firms listed as paid:* 686 reports, $12.4M over nine years. The firm's own Form
    625 decides, because on the 571 lines it speaks to it gives the same amount on 347, another on 137
    and 0 on 87. The same amount: the listed amount stands. 0 as well: nothing was paid. Another amount,
    or a silent firm (206 lines): the amount is not known, and the row has none.
  - In 67 of those reports ($1.2M) the listed sum is also on line A, C or D. It is counted once, as the
    firm's.
- **An amount that is not known is never 0.** A report without its sums has rows without amounts. An
  amount that is not a plain number is counted (`amounts_unread`) and leaves its part empty.
- **Lines with a tab typed in the text** have too many cells. The text is the only free one, so the cells
  before it are counted from the left and those after it from the right. The row is used when its dates
  are dates, or its parts add up to its total. On 2026-12-23 this read every such line of a current
  report: 70 cover pages ($3.2M that was missing before) and 45 payments.
- **A report that still cannot be read** is left as stored and counted (`reports_unread`). Its older
  amendment never stands in for its money. When a line does not even say whose it is, no organization
  loses its whole quarter in that run. One bad line so never holds up a year.
- **The whole file is refused** when more than 25 reports lack sums, or 25 reports, lines or amounts cannot
  be read. Today's rate is 0 of 151,089 current reports for each, so a multiple of it would be 0 too: 25
  is 1 in 6,000, more than filers' slips and far less than a change of format.
- **Amendments** replace a report whole, so the highest amendment of a filing counts. When a filer has
  two filings for one quarter, the newest with an amount counts (187 cases in nine years).
- **A mistyped date** (about 1 report in 175) is settled from the report's other dates. A report
  whose quarter stays unsure is counted and left out.
- **A row that leaves the newest file**, for example because an amendment dropped a firm, gets
  `removed_at`, as in every state. Decision 0908 changes when: at once if the same report has other
  changes, else after two complete reads miss it, 20 hours apart.
- **A report filed before its quarter ends** waits until the quarter has ended (`reports_early`; 9 on
  2026-12-23, 4 of them organizations' own). "What changed" sets a year so far against the same time a
  year before, and those four set all of Q4 2025 ($140M) against $36,000. For the same reason the page
  shows no comparison while the newest quarter's reports are still coming due, and says when it returns.
- **An employer who is a person** (26 reports) is not stored. A firm's name is matched to its state id
  through Form 625 (95% of lines); a firm that did not match keeps an id made from its name.

**Bills.** The activity text names bills freely ("AB 123, SB 45, 1021"). A number links by its type,
its number and the two-year session of the report's quarter. A bare number in a list takes the type
before it. A number that may not be this session's bill is counted (`bills_unsure`), not guessed: a law
being carried out ("implementation of SB 253"), a bill of another session's year, `HR` and `SR` (often
the federal bill, or a state route), a listed number that reads as a year, and the last number of a
text cut at the field's length. The words are kept as written in `bills_as_written`. The form states no
position, so none is stored. A report's bills go on the row of the firm that lobbied them when the
firm's report says so. The organization's own row has only the bills that no such row of the quarter
has. A type that is unsure on its own (`HR 1, AB 123`) leaves the bills beside it sure.

About 6% of employers' reports say only "see attached". The attachment is not in the export, so those
name no bill.

**Pages.** California reports by quarter, due on the last day of the next month, so a year is "in
progress" until 31 January. The pages say "Its own reports" instead of "Its lobbyists' reports", and
that firms' reports of the same payments are not added. Filers are "organizations or firms", in the
table, on a phone, in the CSV and on an organization's or filer's page.
A "report" in a page's count is one row here, as in Colorado: one organization and one filer in one
quarter, so one Form 635 that pays three firms counts as three or four.

**Weekly, on Sunday.** The reports are quarterly, and each changed file stores up to 158 MB raw: about
8 GB a year instead of 58. The crontab line went on after the first production load was watched on
2026-12-23 (run 749083: 101,730 rows of 2022 to 2026, 17 min and a 2 min rollup).

**Changes to the shared layer:**

- A position without a `position` key sorts, and is left out of the stated positions (`base.py`,
  `rollups.py`), since here a "position" only carries a bill's key.
- A slice can name stored rows to keep (`Slice.keep`, `base.py`). Only California does.
- **For every state:** a run whose slices all failed is now `failed`, not `partial`, and starts no rollup
  (`base.py`, `live.py`). Before, it moved the as-of time. The fault was shown with Colorado too: a
  source that refused every request still gave the pages a new "last read" time.
- `replace_payload` (`rawstore.py`) writes over a damaged object, which a put leaves alone.

## Checked against a published figure

| | Published | From the file |
| --- | --- | --- |
| Employers' and coalitions' lobbying, 2022 | about $444 million, credited to the Secretary of State (CalMatters) | $443,777,536, the stated totals of Form 635 |
| Paid to lobbying firms, 2025 | over $351 million (Capitol Weekly, from Form 625) | $352.3 million, Form 625 part 2 |

Both articles were read as search results, not opened. We found no total published by the Secretary
of State itself. **Kestrel's 2022 total is $470.3 million**, higher than the $444 million for two known
reasons: it adds $18.8M of Form 645, and about $8M from reports whose stated total is 0 or wrong.

In the sample load the rollup's total for each year equals the sum of the stored rows.

| Year | Rows | Total | Year | Rows | Total |
| --- | --- | --- | --- | --- | --- |
| 2018 | 18,750 | $372.4M | 2023 | 20,649 | $515.4M |
| 2019 | 19,091 | $415.9M | 2024 | 21,829 | $566.9M |
| 2020 | 19,703 | $393.6M | 2025 | 21,672 | $588.4M |
| 2021 | 19,124 | $401.2M | 2026, three quarters | 16,897 | $471.8M |
| 2022 | 20,690 | $470.3M | | | |

**Bills matched**, against the Legislature's own list of bills for the two sessions sampled: 101,307 of
101,420 references in 2023-24 (99.89%) and 97,549 of 97,680 in 2025-26 (99.87%). This shows that the
bill exists, not that the filer typed the right number. References to special sessions (288 in all)
were left out of the sample's bills.

## Consequence

Measured on 2026-12-23 with the real file's bytes, from the floor of 2018, on a local database. The
download takes about 26 s more:

| Run | Requests | Bytes | Time | Writes |
| --- | --- | --- | --- | --- |
| First load | 4 | 157.7 MB | 130 s, and an 18 s rollup | 178,405 rows |
| File unchanged | 1 | 0 | about 1 s | the run log and the as-of time |
| New bytes, 300 rows changed | 4 | 157.7 MB | 28 s, and a 6 s rollup | 300 rows, 623 rollup rows |

Peak memory was 374 MB.

- **Size:** `core.lobby_reports` 198 MB and all lobbying tables 420 MB, with bills for two of the five
  sessions. With all five, we estimate about 580 MB, and about 22,000 more rows a year.
- **Raw store:** about 8 GB a year at most, loaded weekly.
- **Organizations:** 8,198 new ones, and 1,099 close names queued for review, on a database that held
  no others. Production already holds some of them.
- Known gaps: PUC payments, "see attached" activity, texts the export cuts at 400 or 200 characters,
  and who each lobbyist is.

**A year of a session Kestrel does not hold has no count of bills** (K-1005). California's 2022 reports
name bills of the 2021-22 session, so their count of 0 said something false. One SQL rule,
`periodBillsSql`, reads a count of 0 as unknown when the middle of the period is before the first
session whose bills Kestrel has. The overview, an organization's years, a lobbyist's page, the CSV and
the MCP and assistant answers all use it, and say "Not counted". It covers Washington's 2016 to 2022
too. A 0 in a session Kestrel holds stays 0.

**A source whose reports name no bills says that instead.** One flag of the source, `namesBillsSql`, is
false when no period of its totals counts a bill (Illinois, Texas, Maryland, Nevada). The overview, an
organization's and a lobbyist's pages, the CSV and the MCP answer read that flag and no list of states:
the count and its column are left out, or null in the MCP answer, with the reason beside it.
