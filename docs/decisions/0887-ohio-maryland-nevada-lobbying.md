# 0887: Lobbying in Ohio, Maryland and Nevada

## Context

K-1005 adds three states to the layer of decision 0861. Each was checked on 2026-12-23: all three
can be read with plain requests, with no sign-up, key or CAPTCHA.

| Source | `robots.txt` | Terms |
| --- | --- | --- |
| Ohio JLEC, `www2.jlec-olig.state.oh.us` | 404, so everything is allowed | none found |
| Maryland portal, `lobby-ethics.maryland.gov` | empty | the Disclaimer link answers 404; the page says registrations and reports are "made available to the public" |
| Maryland totals, `ethics.maryland.gov` | closes only `/wp-admin/` | none found |
| Nevada LCB, `www.leg.state.nv.us` | closes `*/Reports/*` and `*/reports/*` (plural) | only Nevada's privacy policy is linked |

Nevada's pages are under `/Lobbyist/Report/` (singular), which is allowed.

## Decision

Each state is one module on the shared layer. No period, year or session is written in the code:
each comes from the source's own page. No address, phone or email is stored in a row.

**What is read, and when.** The run is weekly. A slice is a year. The digest of its raw answers is
compared before anything is parsed, so an unchanged year costs its download only. A year that closed
more than two years ago is read once a quarter, by the first run of the quarter (a weekly schedule's
first Sunday) or the next run when that one fails. A year skipped this way is not a missing one.

### Ohio (`oh-jlec-lobby`)

**The legislative bill search, one reporting period at a time, as CSV.** Asked with no other filter,
it answers a row per employer, agent and bill. May to August 2026 is 59,191 rows (7 MB), the count
the search page itself states. There are three periods a year, listed by the search form.

- A row here is one employer, agent and period. The employer's own report has no agent, and its
  filer is the employer.
- **No amount.** Ohio reports no pay. Its expenditure search lists gifts and meals to officials (778
  items for May to August 2026, mostly tens or hundreds of dollars). They are not loaded: shown as an
  organization's "spending" they would read as the cost of its lobbying.
- Only employers and agents who named something are in the search. The two plain lists of employers
  and of agents do not say who works for whom, so they are not read. An employer whose report names
  no bill is missing.
- **A year loads only when its bills are here.** A year is asked for only when `core.sessions` has the
  General Assembly that sat in it with at least one bill in `core.bills`. Otherwise its rows would name
  bills no page can link. An older year loads by itself once its bills exist. This rule never removes
  a year already stored.
- **Bills** are HB, SB, HR, SR, HJR, SJR, HCR and SCR. Joint committee rule reviews (JC) and
  Controlling Board items (CB) share the column and are not bills. A number links to the General
  Assembly in `core.sessions` that sat in the period's year. No position is stated.
- Executive agency and retirement system lobbying are separate searches and are not loaded.

### Maryland (`md-ethics-lobby`)

**Registrations by lobbying year, and each employer's total.**

- Registrations come from the portal's export for one lobbying year (November to October): form id,
  lobbyist, firm, employer and period, about 4,100 rows. The other export, the current employer list,
  holds addresses and phones and only the current year, so it is not used. A list of 10,000 rows is
  refused: the portal cuts there.
- A row is one registration form. It carries no amount.
- **Money** is published only as PDF tables. `pypdf` reads them whole: each table's lines are all
  "name, amount" but its headings. A total is loaded as one row of the employer's own, in `expenses`.
  A stated $0.00 is 0.
- **Joining a total to an employer.** The exact name comes first, ignoring case and spacing. A name
  without its punctuation is used only when it means one registered employer. Otherwise the total is
  left out and counted (`totals_unjoined`, `totals_unclear`). The real tables need this: DraftKings,
  Inc. and DraftKings Inc. are registered apart, each with its own amount, and so are Parsons
  Transportation Group Inc. and Parsons Transportation Group, Inc.
- **No name is listed twice** in any of the 19 employer tables published today, so the source does not
  say whether a repeat would be one line or two amounts. A repeated name is therefore not added: it is
  left out and counted.
- **Which tables a year is made of.** The totals page states each table's dates, and each PDF's own
  heading must agree. The full year's table stands alone. A year with none holds the halves published,
  added. They must start on 1 November, follow each other without a gap or an overlap, and lie inside
  the lobbying year. A row ends on the last day its tables cover, so a page can tell half a year from
  a whole one. A half never replaces a full year.
- The lobbyists' compensation tables are the same money from the other side and are not read.
- **A lobbying year is filed under the calendar year it ends in**, which holds its session, and its
  rows start no earlier than 1 January of that year (as Texas's rows are kept inside their year).
  Pages group by calendar year, so November 2024 to October 2025 is 2025.
- The portal offers about four years. An older year keeps its stored rows.

### Nevada (`nv-lcb-lobby`)

**The report page's lists for each session**, whose rows are JSON inside the page.

- "Lobbyists and clients" gives a row per lobbyist, client and calendar year, with no amount. A
  session's year is the one in its name; an interim's is the year after (`Interim2025` is 2026).
- **Spending is by lobbyist, never by client.** "Lobbyist expenditures" lists items by month. A
  lobbyist's items of one session are one row marked `own_funds`: counted for the state and the
  lobbyist, and for no organization, however many clients the lobbyist has.
- **Each row's own session is checked.** A list holding another session's rows is refused.
- **Who a lobbyist is.** `LobbyistId` is unique within a session, is the same in its two lists, and
  is never shared between sessions, so it cannot join them. The name joins sessions. Where two ids
  share a name in one session, each stays its own lobbyist of that session, and neither is joined to
  another session, because the source does not say which is which. Today that is four names in the
  2025 interim (three among those with clients). For two of them both ids show the same photo and
  email, so one person may appear twice there. Two ids' money is never added together.
- "No Expenditures Reported" is a stated 0. "Report Not Submitted" is no report: a lobbyist with
  none submitted in a session has no row. A total with some months not submitted holds the rest.
- Commercial loans are in the agency's monthly totals and in no lobbyist's list, so they are not
  loaded. Several lobbyists of one firm can list the same event at the same amount. Each is counted,
  as the agency's own totals count them.
- A list the report page does not link (the interim has no expenditures page) is not asked for.
- No bill is named.

### What is refused

In all three, a page without what it must hold (the form's list, the columns by name, the JSON, the
table's heading) is refused, whatever its status, and so is a cut file.

**A list that shrank or went away.** Each year's stored state keeps which periods, tables and session
lists it was read from and how many rows each had. The year is refused, and its rows stay, when one of
them is no longer offered, is empty, or lost more than 5% of its rows (and more than 5 rows). A file
cut between two lines looks whole, and the shared layer stops only the loss of a third. Ohio states
its own count, but only on a page of 53 MB for each period, so it is not asked for. `--allow-loss`
applies a real reduction.

**A line that cannot be read costs nothing stored.** It is counted. In Ohio the stored rows of its
whole period are kept as they were, because the line may have held one bill of a longer report. In
Maryland a registration that cannot be read keeps the year's totals as they were, because it may have
been the employer a total joins to. So such a period stays as it was until the source mends the line.
A first load with a few unreadable lines goes in, counted.

### Pages

- Ohio says "No amounts" and that its reports name the employer, the agent and the bills. It is not
  called "Registrations only".
- Ohio's filings are named by their four months ("May to August 2026") and due by the end of the
  next month.
- **Half years.** A change is shown only when both years are whole. A Maryland year that has only its
  November to April table says so beside the figure, on the overview, the organization's page and the
  employer's page. An organization with no amount in one of the years is not shown as $0.
- **Nevada's organizations** are listed by their number of registered lobbyists, under
  "Organizations with registered lobbyists", with no spending column and no list of changes.
- **What a row is.** A row without an amount is a "Registration" and Maryland's total is an
  "Expenditure total". The amounts of a lobbyist or employer are headed "Expenditures" in both
  states, never "Compensation". No page shows an id we made from a name. Other places' words are
  unchanged.
- Maryland's total is "Expenditures employers reported". Nevada's is "Expenditures lobbyists
  reported", and an organization's page says why it has no amount.
- Maryland's and Nevada's registrations carry no amount by design, so no note counts "reports that
  gave no amount" there.

### Schedule

One crontab line each, Sundays, in the states' shared lock, commented out until each first load has
been run by hand and watched.

## Checked against published figures

| | Published by the agency | Loaded |
| --- | --- | --- |
| Ohio, May to August 2026 | 59,191 matching bills (search page) | 59,191 lines read, none refused |
| Maryland 2023 | $77,631,221 (the table's lines added) | $77,147,183 |
| Maryland 2024 | $86,030,136 | $85,681,877 |
| Maryland 2025 | $91,416,171 | $90,878,778 |
| Maryland 2026, half year | $60,461,872 | $60,193,531 |
| Nevada 2021 session | $18,782 (monthly totals page) | $18,782 |
| Nevada 2023 session | $212,401 without loans | $211,901 |
| Nevada 2025 session | $255,302 without loans | $255,302 |

Maryland prints no grand total, so its figure is our sum of the table. The differences are the
totals that join to no registered employer, or to more than one: 25 lines of the four years. Nevada's $500 for 2023 is between its own two pages: the
lobbyists' lists add up to $211,901.

## Consequence

Measured on 2026-12-23 on a local database, from fetched copies, so times leave out the download
(1 request a second).

| State | First load reads | A week reads | Rows | First load | Rollup | Unchanged run |
| --- | --- | --- | --- | --- | --- | --- |
| Ohio, 2023 to 2026 | 13 requests, 54.4 MB | 10, 45.4 MB | 56,592 | 41 s, 322 MB peak | 14.6 s | 0.1 s |
| Maryland, 2023 to 2027 | 11 requests, 3.1 MB | 9, 2.5 MB | 26,611 | 13 s | 1.7 s | under 0.1 s |
| Nevada, sessions 2021 to 2027 | 14 requests, 10.2 MB | 8, 5.3 MB | 20,178 | 22 s | 1.2 s | under 0.1 s |

A week reads 53 MB, and the first run of a quarter 68 MB. Before the bills rule and the quarterly rule
every week read 147 MB, 129.5 MB of it Ohio's. An unchanged run writes the run log, the raw fetch
records and the as-of time.

**Ohio's size.** With a bill stored for each of the 2,711 numbers its reports of 2023 to 2026 name, the
lobbying tables went from 96 MB (Maryland and Nevada) to 305 MB: 209 MB for 56,592 rows, 428,195 bill
references and 129,755 links. After the load, `lobby_reports` is 116 MB, `lobby_org_bills` 52 MB and
`lobby_bill_links` 51 MB.

**A report row holds its bill list three times**, in the shared layer's columns, not changed here:

| Column of Ohio's rows | Bytes, all rows | Per row |
| --- | --- | --- |
| `positions` (session, type, number and words of each) | 15.8 MB | 278 |
| `bills_as_written` (the text) | 5.7 MB | 101 |
| `bill_numbers` (the numbers) | 2.9 MB | 51 |
| The whole row | 49.5 MB | 875 |

- Not loaded: Ohio's gifts and meals, its executive and retirement lobbying, and employers who named
  no bill; Maryland's compensation and the totals that join to no one name; Nevada's loans.
- The three states' pages were read in Chrome on this load at 320, 375, 768 and 1440 px.

**An overview with no totals is shown but never stored.** During Colorado's first load a reader's
visit stored "No totals for Colorado yet", and it stayed for four minutes after the totals were
there. `sharedRead` now takes `keep`, which says whether an answer may be stored, and the overview
keeps only one with totals. The page's copy at the edge still lasts up to a minute.
