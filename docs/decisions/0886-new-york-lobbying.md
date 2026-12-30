# 0886: New York lobbying from the clients' own reports

## Context

K-996 adds New York to the state lobbying layer (decision 0861). The Commission on Ethics and
Lobbying in Government publishes its filings on data.ny.gov (Socrata, no key). A report is not one
row there. It is repeated once for every combination of the lobbyists, subjects, bills, officials and
expenses it names, so one report can fill 14 million rows.

## The terms

`robots.txt` (read 2026-12-23) asks for one second between requests and closes the catalog's search
pages. It does not close `/resource/` or `/api/views/`. The terms of use
(`https://data.ny.gov/download/77gx-ii52/application%2Fpdf`, last modified March 8, 2013) say:

> So long as you are not doing anything malicious with NYS data, you may use it as you wish, subject
> to no other requirements.

> You are welcome to freely download and use this Content as long as you abide by these Terms of Use

One line of the section "Public Participation" names bots:

> You must not create accounts with OPEN-NY or access the site through unauthorized means, including
> but not limited to, by using an automated device, script, bot, spider, crawler or scraper.

That section opens with its own scope:

> To the extent OPEN-NY activates a module or forum for public comment or the uploading of Content or
> other information from members of the general public, the following provisions concerning acceptable
> use apply

We read the line as a rule for that forum: it stands among rules on spam, log-ins and other users. We
make no account, upload nothing, and read the data through the interface the portal publishes for
programs. The line forbids "unauthorized means", and the terms authorize downloading and reuse, in
"private sector projects" too. So the terms do not clearly forbid our use. This is our reading, not
legal advice, and the State may change the terms: a refusal from the portal stops the load.

**What using the data accepts.** The terms call themselves a contract, and using the data is agreement to it:

- **Indemnity.** The user defends the State and its staff and pays their costs, legal fees included, for
  any claim that arises from the user's access or use.
- **Courts.** New York law applies, and disputes go only to state and federal courts in Albany County.
- **Changes.** The State may change the terms at any time by posting them, and the user is to read them
  again at each use. The license can be revoked, and access ended at any time, for any reason, without notice.
- **Notice to stop.** On written notice that the State believes the terms are broken, the use must stop.
- No warranty: the State does not answer for errors in the data.

**The owner approved loading New York on 2026-12-23**, after being told of the indemnity with legal fees
and the Albany County courts, and again on 2026-12-24, after being told of the terms' line on access by
"unauthorized means". The approval covers New York's lobbying data only. The terms ask for no
credit line; the pages name the source and the time it was read all the same. If the portal comes to ask
for an account, a click-through agreement or a payment, the load stops and the owner is asked again.

## Decision

**The source is the client semi-annual reports and the public corporations' reports.**

| Dataset | Rows | Used |
| --- | --- | --- |
| `qym9-xzj6` client semi-annual reports | 75,624,799 | yes |
| `ffd8-nyat` public corporations, every two months | 6,382,829 | yes |
| `t9kf-dqbc` lobbyists, every two months | 178 million | no |
| `se5j-cmbb` registrations | 17.6 million | no |

The first two are what the Commission adds up for its own annual total ("the sum of compensation and
expense amounts reported in client semi-annual and public corporation bi-monthly filings"). The
lobbyists' reports state the same pay a second time, so loading them too would double it. They could
be read the same way, but at more than twice the cost, and one report (14,058,492 rows) did not answer
within 18 s for even one row of its pay.

What this costs: pay is by half year, not by two months, and a client under the $5,000 threshold that
files no report is missing.

**No repeated row is fetched.** The rows lie in the order of `form_submission_id`, so a filter on a
range of ids is fast, and one on the year is a scan that times out.

1. `min` and `max` of the id, then for each report, by ranges of ids, the number of its rows, of those
   with an itemized expense and of those that name a state bill.
2. Ranges of at most 2 million source rows and 2,500 reports, three queries each: the headings with
   the pay, the itemized expenses, and the state bills. A larger report is read alone, and
   its headings in parts of two to four columns: nine columns of a 5.7 million row report did not
   answer in 45 s, and two did in 14 s.

The portal leaves some queries unanswered and answers the same one in seconds when asked again, so a
query is given 60 s, asked once more, and then split in two. Twelve unanswered in a row stop the run.

**A stopped read is carried on.** A whole read takes one to three hours, so a run first looks for each answer
among the raw pages stored since the dataset last changed (by URL, through `raw_objects_url`). Nothing
is written to `core` until every page is there. A range that an earlier run had to split is not asked
whole again. If stored pages do not add up, the run reads everything afresh once.

**A read is whole or refused.** A missing or short answer is never taken as a smaller truth:

- The counts of all reports must add up to three totals the portal states for the dataset itself (all
  rows, rows with an itemized expense, rows of the focus "State Bill"). They come from
  `/api/views/<id>.json`, one request of 100 kB for each dataset. The count of the whole table is not
  asked for as a query, because the portal does not finish it.
- Every page of headings, expenses and bills must stand for exactly the rows counted for each report.
- An answer that is short is asked for once more, not from the stored pages. If it is short again, or if
  a dataset's update time moved during the read, every year stays as it was, with an error on the run.

**A stored page that is not data** (an error page sent with status 200) counts as no page and is asked for
again.

**A refusal ends the run.** After a 401, a 403, or a 429 that states no wait, nothing more is asked, and no
other year tries. The shared HTTP client asks again after any 429; a new switch
(`asks_after_429`, on for most other sources) turns that off here, as for the states of decision 0889.

**An ordinary day costs two requests.** `/api/views/metadata/v1/<id>.json` (2 kB) says when a dataset's
rows last changed. When neither moved, the run ends without a query. The data changes about twice a
year (last on 2026-10-20). Then both datasets are read once, whole, for all years, because an amendment
to an old year can arrive at any time and nothing cheaper finds it. Only rows that differ are written.

**Each amount is stored once.**

| Said in a report | Stored |
| --- | --- |
| Pay, for each lobbyist | one row per client, lobbyist and period |
| Itemized expenses, expenses under $75, pay of non-lobbying staff: once for the whole report | on the client's own row |
| The report's separate column of reimbursements | not read: it repeats itemized expenses |
| A public corporation's own employees and their pay | their sum, on the corporation's row; no name |
| State bills | on the lobbyist's row when the report names one lobbyist, else on the client's own row |

- Grouping cannot multiply an amount: pay is held by lobbyist and expenses by report, never added per
  group.
- **Pay that is missing is stored as null**, and the pages count the report among those with an amount
  missing. A stated 0 stays 0.
- **A lobbyist written two ways in one report** ("Acme Consulting", "ACME CONSULTING") is one lobbyist, by
  letters and digits. The same amount under two spellings is one payment. Two different amounts for one
  lobbyist are two agreements and are added.
- **Equal expenses.** Each row's `unique_id` holds the filer's own entry for the expense, a 13-digit number
  that is the same beside every lobbyist and bill. The client reports are grouped by it, so two equal
  expenses are two and one that fills more rows is one. In the corporations' data the number has no fixed
  place, so a group of equal expenses gives the first and the last number: equal means one expense, and
  different means two, the least it can be.
- **Reimbursed expenses are counted, once.** `itemized_expense_reimbursed_to_lobbyist` is "No" in
  69,319,296 source rows and "Yes" in 2,929,835. A "Yes" is an expense a lobbyist paid and the client paid
  back. It is lobbying spending, and the pay does not hold it. The column `current_period_reimbursement`
  adds the same expenses up a second time (equal in eight of nine sampled reports), so that column is what
  is left out. The Commission does the same: its 2024 figure for its largest client, $11,479,165, is
  $3,184,002 and the $8,295,163 marked "Yes", to the dollar.
- A report with several lobbyists does not say who worked on which bill, so no firm is said to have.
- The client's own row has the client as its filer: the client files the report.

**An amendment is a new, whole report.** All versions stay in the data. The highest id for a client and
period stands. In a sample of 162 amendments, 160 restated every lobbyist and
two left one or two out.

**A row goes by the shared removal rule (decision 0908).** A filing here is one client's report to one
dataset for one period: the `source_key` without the lobbyist. So:

- An amendment that changes any row of its filing removes at once the rows of the lobbyists it leaves out.
  The usual one does, because the client's own row holds the report's expenses and bills.
- An amendment under a new spelling of the client's name has a key of its own. The rows under the old name
  wait like any lost row, and the money stands twice until the next day's run.
- A report that the data no longer holds is noted, and goes when a read 20 hours or more later lacks it too.
- An unchanged update time of both datasets is such a read: the same data lacks the same reports. So the
  second read costs two small requests. A run that cannot read the update times confirms nothing.

A client may write its name another way the second time. Names with the same letters and digits are one
client ("Acme, L.L.C.", "ACME LLC"): all 66 such pairs in the data shared a lobbyist. When only the legal
form differs (Inc. and LLC), they may be two companies, so they are one client only when some version of
each pays the same lobbyist the same amount. All versions are compared, also those replaced since, and then
the newest of the whole chain stands: Acme Inc. at $10,000, Acme LLC at $10,000 and Acme LLC at $12,000 is
$12,000.

**The organization is the contractual client**, who hires, pays and files. The beneficial client may be
several organizations with no split of the money, so naming them would need a guess. The Commission's
own ranking of clients uses the contractual client too.

**Pay that another report already holds.** A firm that hires a second firm for a client files as that
second firm's client. When a client it names as beneficiary reports paying the firm in the same months,
the row is marked `passed_through` and left out of spending, as in decision 0861. The Commission counts
both, so our spending is lower by that amount. It can leave out too much when only some of the firm's
beneficiaries report.

**Bills.** A number is read from the filer's words, without the print's letter ("S1234-A, A.5678"), and
linked by type, number and the two-year session of the report's period. The words are kept as written.
A report made late in an even year that names a bill already numbered for the next session links wrongly
or not at all. Municipal bills and state resolutions are not read. Filers write a position into a few
of these fields, but the source has no field for one, so none is stored. An entry of `positions` then has
no `position` key, and the rollup skips it (one condition in `rollups.py`, the same as in K-995).

**Names are the only ids.** `filer_state_id` is a hash of the name in capitals, so a firm written two
ways is two firms.

**No migration.** The rows fit `core.lobby_reports` as it is.

**One report is counted once.** A report has a row for each lobbyist, and `source_key` is
`ny:<kind>:<month>:<client>:<filer>`. For New York alone (`SPLIT_REPORTS` in `rollups.py`) the rollup takes
the key without its last part as the report. A row whose filer is the client itself and that states no pay
holds the report's expenses and bills: it is a filing, but not a lobbyist, so it is in no count or list of
lobbyists and has no lobbyist's page. No other place's rows or digests move (a test proves it).

**A filing shows the months it states**: "July to December 2024" for a client, "July to August 2024" for a
public corporation. The comparison with the year before counts a report in the month it ends, and stops at
the last month that both kinds of report have reached.

**On the pages.** New York reports by half year, due July 15 and January 15, and the organizations report
their own spending. The labels say so. The helper names and sentences are the ones K-995 gives California,
so the two branches can be merged by keeping both states in one set.

## Measured

Read on 2026-12-23: 65,251 reports standing for 82,007,628 source rows, from 2019 (the first year in the
data) to June 2026. 84,269 rows stand for them. Both datasets held exactly the rows, expenses and bills the
portal states for them.

**Against the Commission's published totals.** Ours count passed-through pay here, as the Commission does.

| Year | Ours, now | Commission | Difference |
| --- | --- | --- | --- |
| 2019 | $302.7M | $298.1M | +1.6% |
| 2020 | $274.1M | $268.1M | +2.2% |
| 2021 | $298.1M | $292.9M | +1.8% |
| 2022 | $335.1M | $331.5M | +1.1% |
| 2023 | $365.1M | $360.6M | +1.2% |
| 2024 | $382.9M | $382.1M | +0.2% |
| 2025 | $385.4M | $384.8M | +0.1% |

Reports filed or amended after the Commission published explain at least part of this. Leaving out the later
ids, the data held $361.9M for 2023 at about the end of 2024, and $328.4M for 2022 at about the end of 2023.
For 2022 to 2025 the published total lies between such an earlier state and today's. For 2019 to 2021 this
test shows only that many reports came later, so their difference is not proven.

One client shows it exactly. The Commission gives Genting New York $3,213,000 for 2024. Its reports said
$1,434,000 and $1,779,000, which add up to that, until a later amendment added $45,000. The two largest
clients of 2024 match to the dollar ($11,479,165 and $10,576,094).

**What the source leaves open.** Our totals are the same as before the review of 2026-12-23 and stay 0.1% to
2.2% above the Commission's.

- Expenses with the same amount and date in one report, but entries of their own, are each counted, because
  the source keeps them apart. Some look like one bill entered twice: one report repeats ten of them, payee
  and purpose included, two days later. If every such repeat were a mistake, the totals would be too high by
  $65,000 to $362,000 a year in 2019 to 2025 (0.12% at most) and by $1.25 million (0.6%) in the half year of
  2026.
- "Yes" expenses are $0.6 million to $9.0 million a year. Without them 2024 would be 2.1% under the
  Commission's total, and the years 2019 to 2023 0.8% to 1.0% over it.
- In the reports that stand, one lobbyist has no pay stated, none is written two ways, and none has two
  amounts. The rules for those cases change no total today.

**Bills.** 248,148 entries name a state bill; 35,714 of them (14%) hold no number that can be read
("Housing Budget"). The rest make 203,032 references. All but 211 have a number below 10,701 (Senate) or
11,801 (Assembly). They were not compared with the Legislature's own list, because the test database holds no
real New York bills.

**Cost.**

| Run | Requests | Bytes | Time | Rows written |
| --- | --- | --- | --- | --- |
| First, reading the portal | 252 answered, 20 unanswered | 6.6 MB | 64 minutes, in one piece | |
| First, writing | 6 | 42 kB | 25 s, or about 160 s with 9,130 new organizations | 84,269 |
| Nothing changed | 2 | 3.7 kB | 1 s | 0 |

The rollup of a first load took 25 s and wrote 233,174 rows. In production we expect about 375 MB with
indexes: 93 MB of reports, 51 MB of bill links, 7 MB of organizations and 225 MB of rollups, with 7 MB of raw
pages in R2. The links and rollups were measured with made-up bills, one for every number up to the limits
above, so the real figures will differ somewhat.

## Consequence

- New York has totals from 2019. They move after a year ends, as clients amend.
- A run after a data change can hold the state lobbying lock for one to three hours (64 minutes in the last measured read). The other states wait.
- The portal decides how long a read takes: one query in four went unanswered in
  the first read, and one in thirteen in the second.
