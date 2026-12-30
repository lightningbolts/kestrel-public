# 0890: Lobbying in Oregon and Louisiana

## Context

K-1022 adds two states to the layer of decision 0861. Each was checked on 2026-12-23. Both can be read
with plain requests: no sign-up, key or CAPTCHA.

**The owner approved Louisiana on 2026-12-24**, after being told that its site says "All rights reserved" and
states no terms. Its first load ran that day, and its crontab line is on (K-1088). The approval covers the
current year's list that the site serves; earlier years stay out.

| Source | `robots.txt` | Terms |
| --- | --- | --- |
| Oregon Government Ethics Commission, `apps.oregon.gov` | 404, so everything is allowed | The page's footer links the state's Terms & Conditions, which cover every agency site. They set no limit on reuse or on automated reading. The deciding words: "Most information collected by state government is assumed to be open to the public unless specifically exempted", and content is "provided 'as is'". They forbid "unauthorized attempts to upload information or change information". The records search itself is headed "View or search public records". |
| Louisiana Board of Ethics, `ethics.la.gov` | 404, so everything is allowed | No terms page was found on the home, lobbying, general or search pages. Every page's footer says "© 2026 Louisiana Board of Ethics. All rights reserved." It says nothing of reuse or automated reading, so it is unclear. For it: R.S. 24:53(G) says that registrations "shall be maintained by the board and made available to the public via the Internet". |

## Decision

One module each. No year or period is written in the code. No address, phone or email is stored in a row.
No bill is named by either source, so no bill is linked.

### Oregon (`or-ogec-lobby`)

**The public records search, as JSON**, the answer its own page draws. Five lists make a year: the
registrations of its two-year period, and for clients and for lobbyists the year's expenditures and which
quarters' reports are filed.

- **Registrations** are one row per lobbyist, client and calendar year in which the registration stood, with no
  amount. Active, Expired (its two years are over) and Terminated count. Unconfirmed, Cancelled, Declined and
  Pending do not: the client never confirmed them. They are counted. A status not seen before is a line that
  cannot be read, and costs no stored row. Three registrations of 2022 to 2025 have no date, or one
  after their own period (an Active one of 2024-2025 is dated 2028). They are left out and counted.
- **A registration starts on 1 January of its year**, whenever it was made. The rollup compares a year so far
  with the year before up to its newest row. A registration made in December would have set three quarters
  against four.
- **Money is the client's.** ORS 171.750 has each client or employer report "all moneys expended for lobbying
  activities on the person's behalf", its lobbyists' pay included, each quarter. One row per client and
  quarter, in `expenses`.
- **A quarter with no report is no row.** The expenditure list says $0.00 for it. The filed list tells it from
  a report of $0.00, which is stored as 0. In 2025 that is 322 of 5,304 client quarters.
- **A lobbyist's own spending** (food, refreshments and entertainment, ORS 171.745) is one row for the year,
  marked `own_funds`: counted for the state and the lobbyist and for no client.
- **The lobbyists' quarters are not read.** The search heads them "Net", but they hold all that was spent. A
  lobbyist's page shows $426.93 spent and $426.93 paid back for a quarter the list gives as $426.93. Only the
  year's total is without what a client paid back, and that money is in the client's report too. In 2025 the
  quarters add up to $316,258.74 and the year to $198,003.08.
- **A year's total below zero** (more paid back than spent) is no spending. It has no row and is counted.
- **An amount is loaded as filed**, also when it is surely a slip: the League of Oregon Cities reported
  $4,876,349 for one quarter of 2022, 11% of that year. Both pages name such a report beside the total
  (below).

**Pages of 2,000 rows.** The server cannot build an answer over about 2 MB of JSON: a whole period's
registrations gave an error for two of three periods. Every page states the list's length. The list is
ordered by last name only, and rows of one name come in another order from one request to the next, also in
a closed period. So a row can be on two pages and another on none, and one that goes while another comes
leaves the length as it was. A list of more than one page is therefore taken only when its rows are all
different, no dated registration is there with two statuses, and the pages before the last, asked again, hold
no row that was not read. Otherwise it is read again, three times at most. The order is no part of what
"unchanged" means.

**A line that cannot be read keeps the stored row, and is counted:** a filed quarter with no amount that can be
read, an amount in a quarter that was not filed, or either of these in a lobbyist's year. On 2026-12-23 no
such line was in the lists of 2022, 2025 and 2026.

**What is refused.** A year is left as it was when: a page is not whole JSON, lacks a column, or states no
length; the pages do not add up to the length, or never hold still; a row is of another year or period; the
expenditure and filed lists name different filers, or one filer twice; a sum differs from the one the agency
states beside the list; a quarter has amounts and nobody filed it; a list, or one quarter's filed reports,
lost more than 5%; a list is empty, on a first load too; or the year is no longer offered. Only until its
first quarter ends may a new year's expenditure and filed lists be empty.

**A refusal ends the run.** After a 401 or 403, or a 429 that the shared client gave up on, no further request
goes to the site in that run, for any year.

**`--allow-loss`** also reads a closed year that rests, and works when the answer did not change.

Not loaded: a client's legislative interests, which are on one page per client (over 1,000 slow requests), and
the officials entertained.

### Louisiana (`la-ethics-lobby`)

**One CSV of the current lobbyists**, at the address the list page's own form leads to. A row is one lobbyist,
client and calendar year.

- **Pay is a range.** R.S. 24:53(A)(3) has a lobbyist report "the amount he is paid or is to be paid for the
  purpose of lobbying" by each payer, in five categories. It is stored as `compensation_low` and
  `compensation_high`. "$24,999 or less" is 0 to 24,999, and "$250,000 or more" has no high end.
- **Only where the client pays.** For 702 of 3,711 rows the list says that the client does not pay the
  lobbyist; it names another payer, usually a firm, for 615. That category is not the client's cost, so the row
  has no amount.
- **Listed twice for one client** (six pairs): one row. The same category is one amount. Two categories are
  not added: the row has the range that holds both.
- **A line needs a category only where the client pays.** Without one, or without readable dates, years or
  names, it is not read, is counted, and costs no stored row.
- **Only the current year.** The list is of today. A year begins with the lobbyists registered in it and
  keeps growing. **One who stops leaves the list, and the year's row stays**: it is a registration that ended.
  So a client's name retyped by the source leaves both rows, until a load with `--allow-loss`. That load
  works on an unchanged file too, and keeps every row that an unreadable line may be about.
- **No id is given, so a lobbyist is a name**, the middle name included. **Two people of one name count as one
  lobbyist.** Only an address or phone could tell them apart, and neither is stored, nor a digest of one. An id
  that changed when a namesake came or went would count the first person's pay twice. Each client's row stands
  as listed; a client that both represent has one row, so no pay is doubled, but one of two equal payments
  would be missed. On 2026-12-23 no name of the 667 was listed at two addresses.

**Not loaded, and why:**

- *Earlier years, and who stopped before the first load.* **They are left out, so Louisiana does not go back to
  the other states' first year.** The site's search holds past representations since 2009, 160 pages of 100,
  with dates and no pay. Its pages are reached only by sending its form back, and a permission check on our
  side refused that request. It was not tried again.
- *Monthly expenditure reports.* They are meals and events for officials, not the cost of lobbying.

The file states no count, so a file cut exactly between two lines is caught only by the 5% rule.

### Pages

- Oregon's report is an "Expenditure report" named by its quarter, and its registration is a "Registration"
  named by its year. The total is "Expenditures clients and lobbyists reported".
- Oregon's reports are due on the 15th after each quarter (ORS 171.752). Until then a quarter is not compared.
- An organization with no amount in one of the two years is left out of "What changed", as in Maryland. The
  rollup now leaves it out before it keeps the ten largest changes (`BOTH_YEARS` in `rollups.py`); before, ten
  such organizations could fill the list and the page would say that nothing changed. The first year held has
  no "What changed", as it has nothing to be compared with. Only Maryland's and
  Oregon's periods are rebuilt for this, once each. Every other place's rows and digests stay as they are.
- **One report behind most of a total** (decision 0875) is now named for Oregon too, on `/lobbying` and on the
  organization's page: "$4,876,349 of this is one report, Q3 2022". Its amounts are the client's
  own expenses, filed a quarter at a time, so one can be a slip. It is not said in Maryland, whose figure is
  yearly or half-yearly, or in Nevada, whose organizations have no amounts. A total of one or two reports has
  no note, as everywhere.
- Louisiana reads like Texas: a yearly registration with pay in ranges. Its total is called "Compensation,
  reported in ranges", because its list gives no expenses. No page shows an id made from a name.

### Schedule

One crontab line each, Sundays, in the states' shared lock, commented out.

## Checked against published figures

Oregon states a sum beside each list, and the loader refuses a year whose lines add up to anything else.

| | Published by the agency | Loaded |
| --- | --- | --- |
| Oregon clients, 2022 | $45,419,200.25 | $45,419,200.25 |
| Oregon clients, 2025 | $57,141,620.93 | $57,141,620.93 |
| Oregon clients, 2026 to September | $38,956,456.74 | $38,956,456.74 |
| Oregon lobbyists' own spending, 2022 | $36,387.23 | $39,713.50 |
| Oregon lobbyists' own spending, 2025 | $198,003.08 | $205,230.33 |
| Oregon lobbyists' own spending, 2026 | $132,185.02 | $138,109.65 |
| Louisiana, 2026 | states no count or sum | 3,711 lines read, none unread |

The lobbyists' sums differ by the totals below zero, 57 in the five years, which are left out here. For 2023
($52,178,933.40) and 2024 ($48,076,839.80) the clients' sum was compared only by the loader's own check.
Louisiana's 3,711 lines are 3,704 rows: six pairs are one row each, and one line is of another year.

## Consequence

Measured on 2026-12-23 on a local database. The download was timed against the real sites, at 1 request a
second; the load was timed from the saved copies.

| | Oregon, 2022 to 2026 | Louisiana, 2026 |
| --- | --- | --- |
| First load reads | 34 requests, 18.2 MB, 68 s | 1 request, 1.2 MB, 23 s |
| A usual week reads | 21 requests, 11.3 MB, 43 s | the same |
| First run of a quarter reads (the largest) | the same as the first load | the same |
| Rows | 43,051 | 3,704 |
| First load, then rollup | 9.3 s, 2.4 s | 13.6 s, 0.4 s |
| Unchanged run, then rollup | 0.2 s, under 0.1 s | under 0.1 s, under 0.1 s |
| Peak memory | 103 MB | 108 MB |

No run holds the states' lock for more than about two minutes.

**Size.** Both states together: `lobby_reports` 44.2 MB, `lobby_org_periods` 14.6 MB, `lobby_filer_periods`
13.4 MB and `lobby_org_summaries` 5.7 MB, 78 MB with indexes. Production should grow by about 80 MB, and by
about 20 MB for each further year. The rollup of one state changed no row of another place.

**Pages.** The overview, an organization and a lobbyist of each state, and an Oregon client, were read in
Chrome on this load at 320, 375, 768 and 1440 px. Nothing leaves the page's edge. On a phone a lobbyist's
clients and their pay stack in rows (decision 0889). "What changed" shows two Oregon organizations at $0: each filed
three reports of $0.00 for 2026.
