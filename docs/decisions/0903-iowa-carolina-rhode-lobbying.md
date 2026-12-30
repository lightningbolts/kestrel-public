# 0903: Lobbying in Iowa, North Carolina and Rhode Island

## Context

K-1006 adds three states to the layer of decision 0861. Each was checked on 2026-12-23 with plain
requests, no sign-up, key or CAPTCHA.

| Source | `robots.txt` | Terms |
| --- | --- | --- |
| Iowa Legislature, `www.legis.iowa.gov` | closes only `/chambers/` | the disclaimer limits no use of the data |
| North Carolina Secretary of State, `www.sosnc.gov` | 404, so everything is allowed | the disclaimer points to the Public Records Act and limits no use |
| Rhode Island lobby tracker, `lobbytracker.sos.ri.gov` | 404 | none found; behind Cloudflare, which let plain requests through |

## Decision

Iowa and North Carolina are one module each on the shared layer. Rhode Island is not built. No year,
session or period is written in the code. No address, phone or email is stored.

### Iowa (`ia-legis-lobby`)

**The declarations list of a General Assembly**, newest first, 50 to a page. No export and no list by
client or lobbyist covers a General Assembly in fewer requests, and the page per bill is not used.

- The General Assemblies, their dates and the columns are read from the page itself.
- **A row** is one lobbyist, client and calendar month: the bills declared on that month, each at its
  latest position of the month. Declarations of one minute that differ are all kept, because the
  source states no order. The month is the reporting unit the pages show.
- **Positions** For, Against, Undecided and Withdrawn are stored as `support`, `oppose`, `undecided`
  and `withdrawn`, with the source's word. Undecided is neither support nor opposition. Pages say
  "Undecided" and "Withdrawn".
- **No amount.** Iowa's client reports state compensation, one request per client and period. They are
  not loaded.
- **Bills** are HF, SF, HJR, SJR, HCR, SCR, HR and SR of the General Assembly's session. A study bill
  (HSB, SSB) is kept as written and links to nothing: the bill it became has another number.
- **A change of position** is a new declaration beside the old one, so each month keeps its own. A
  withdrawal is usually a declaration of its own ("Withdrawn", 104 rows of the current General
  Assembly). A row the source deletes only disappears.
- **Daily read.** The newest pages are read down to two days before the newest declaration stored, and
  merged into the stored rows. A day with nothing new is two requests and writes no row. **The whole
  list is read** the first time, once a quarter and once after the General Assembly ends, after which
  it is not asked for again. Only a whole read notes or removes a row, so a deleted declaration can
  stay for up to a quarter. The saved digest says which kind of read it was, so a part of the list
  never stands for the whole: a daily read confirms nothing, and a note keeps its time through it.
- **A row goes after two whole reads lack it** (decision 0908). A monthly row is a filing of its own.
  A whole read that lacks one notes it, and the first run 20 hours or more later, the next day's, reads
  the whole list once more, also when the General Assembly has ended. That is about 70 minutes again,
  and it happens only when something was noted. It is made once for a note: where it holds the row back,
  because a line of the list cannot be read, the row waits for the next quarter's read. After the
  General Assembly has ended there is none, so such a row stays, unless a person runs `--allow-loss`.
- **The search by bill and the second read guard against different faults**, and both are kept. When a
  whole read lacks stored declarations, the page's own search by bill is asked for those bills, nine and
  one bill still listed to a request. Unless it gives exactly the declarations the list has for them, the
  read is refused: it was cut, so it notes nothing and confirms nothing. Over 180 such bills (20 requests)
  are refused without asking. Where the two agree, the source itself no longer lists the declaration at
  that moment. Both answers come from one database in one hour, so a fault of the source would show in
  both, and the row still waits for the second read. The second read is checked the same way.
  `--allow-loss` skips the search and the wait after a person has looked.
- **A declaration deleted from a month that keeps others** changes that month's row, as any correction
  does, at the first whole read whose search by bill agrees. The wait is for rows.
- **A row that cannot be read** can be the latest word on a bill. Where it may be (its date, and as
  much of its bill, lobbyist and client as can be read, allow it), the bill keeps its stored position. With
  none stored, the bill is kept and no position is stated (`positions_unsure`).
- A stored row that was removed is never merged from, so its bills do not come back.
- A General Assembly never loaded waits until `core.bills` has its bills.

### North Carolina (`nc-sos-lobby`)

**The Secretary of State's yearly Principal Compilation Report**, taken from the links on its page:
the workbook where there is one, else the PDF.

- **What the columns are.** `Compensation` (`Cumulative Compensation`, `Comp New Law`) is what the
  principal paid. By law (G.S. 120C-403) it is one figure for lobbying and other work. `TL` is
  transportation and lodging, `EN` entertainment, `FB` food and beverage, `ME` meetings and events,
  `GI` gifts, `OT` other, with `Solicitation`, `Direct Event` and `Reim. Event`. `Contracts` are
  contracts with officials, which the file's `Total` adds. They are not lobbying spending and are left
  out.
- `compensation` holds the compensation column, `expenses` the others without contracts.
- **Rows.** A principal's own line is its yearly report (lobbyist, client and filer are the
  principal). Each lobbyist line under it is a row of that lobbyist for that principal. Most state
  nothing: they are registrations, with a null amount and never 0. The file prints zeros on such a
  line, but it prints them for every lobbyist who reported nothing under a principal, so a line with
  no figure but 0 is read as stating none. Where one states money, it is
  loaded on that row under that principal (28 rows over the loaded years), because the agency's
  figure for the principal includes it. In a few cases such a line may repeat an expense the
  principal reimbursed. The agency counts both, and so do we.
- **Blank and 0.** A blank amount is null and a printed 0 is 0. Expenses are the sum of the amounts
  stated, and null where every one is blank.
- **One filing** is a principal's report for the year: its own row and its lobbyists' (`filing`,
  `nc:<year>:<who>`). A lobbyist or principal retyped in an amended report so replaces the old row at
  once. A lobbyist only missing goes after a second read 20 hours later, which an unchanged file (304) is
  too. A principal whose own name is retyped is another filing, and counts twice until then.
- **Identity.** The files give no ids. A principal is its exact name ignoring case, and a lobbyist is
  the name. Two principals of one name in one file stay two rows.
- **Columns.** The files have had four sets of columns since 2017. Any other set is refused, and so
  are figures under no heading: with a heading gone, its amounts would be lost while `Total` still
  agrees. A new year with new columns waits until someone adds them.
- **Pages.** Every page of a PDF up to its totals must hold the table's figures. After the totals only
  blank pages may follow (the 2024 file has 1,819). A page with a picture, or with a page number out
  of order, refuses the file.
- **Checks.** A PDF's every column must add to its printed totals, and a workbook's `Total` column to
  its own. A workbook's other column totals are not checked: the 2020 file's typed ones are stale
  while its `Total` formula agrees with the rows. A year that fails and was never loaded is left
  unloaded and counted (`years_totals_wrong`). A year already stored is refused.
- A file is believed only for the year it says it is of. Where it does not say (2017, 2018), the
  link's year stands, unless the same file is already another year's: then the second is refused.
- **2019 is not loaded.** Its printed totals disagree with its own rows (compensation 45.26 million
  dollars printed and 41.70 million in the rows, by two PDF readers).
- A weekly run asks again with each file's validators, and the server answers 304 for an unchanged one.

### Rhode Island: not built

The tracker downloads three lists (active entities, firms, lobbyists), which hold names and contact
details and say nothing of who lobbies for whom. Relationships are only on each profile's page (about
640 a year, 4 to 6 seconds each), and bills and amounts paid only in PDF reports for each profile and
report period (1,119 reports in the last period). That is a request per profile per period by the
thousand, the task's stop condition. Loading registrations alone would be about an hour of requests
each week for no bill and no amount. No Rhode Island module, registry entry or crontab line exists.

### What is refused

A page without its columns, General Assemblies or compilation links is refused, whatever its status,
and so is a cut page or file, a page of another General Assembly, a list out of order and a workbook
with unknown columns. An Iowa list that lost more than 5% of its declarations (and more than 5) on a
whole read is refused, before the search by bill. A read with rows that cannot be read only adds to what is stored, and more
than 25 such rows refuse it.

An answer of 401, 403 or 429 ends the source's run: every later slice fails without a request. A
first page that failed in any way is not asked for again in that run (`states/asking.py`). The shared
client still repeats a 429 up to three times before the loader sees it, as for every source.

### Pages

- Iowa says "No amounts", lists organizations by how many lobbyists declared for them, and calls its
  rows declarations wherever they are counted, on its own pages, a bill's and the connections map. One
  is a lobbyist's month for a client. An organization with another place's reports too keeps "reports"
  for its total. An open year says lobbyists can still declare.
- North Carolina's total is "Compensation and expenditures reported". A lobbyist's row with no money
  is a "Registration", on the lobbyist's own page too, and no note counts it as a report that gave no
  amount.
- A lobbyist or principal page heads its amounts "Compensation". A principal's own expenditures show
  in the state's and the organization's totals, not on that page.
- Other places' words are unchanged.

### Schedule

One crontab line each in the states' shared lock, commented out until each first load has been run by
hand and watched: Iowa daily, North Carolina on Sundays. How long Iowa holds the
state lock, from 26 pages spread over the list on 2026-12-23 (1.95 s a request, 2.4 s at most):

| Read | Requests | Time |
| --- | --- | --- |
| A day with nothing new | 2 | under 10 s |
| The busiest days, mid February (90 pages were about three days, with the two-day overlap) | 90 to 110 | 3 to 4 min |
| The whole list: first load, once a quarter, and once when the General Assembly ends | about 2,200 | about 70 min |
| The whole list again, the day after one of these lacked a stored row | about 2,200 | about 70 min |

The daily read is short, so it fetches inside the lock. The quarterly one starts at 22:37 UTC and delays
a load that comes due meanwhile by about an hour, four times a year, or eight if each lacks a row. No scheduled run is lost to it:

- Scheduled runs wait up to 23 hours for the file lock. `live.py` now gives the database's turn the same
  `KC_WAIT`, where it gave up after an hour.
- A load started by hand uses the crontab line's command from `flock` on. Without `KC_WAIT` it gives up
  after an hour.

## Checked against published figures

**Iowa** publishes no total. Its page per bill was compared for two bills of the current General
Assembly:

| Bill | Declarations on the page | Lobbyist and client pairs, page / loaded | Clients, page / loaded |
| --- | --- | --- | --- |
| HF 2801 | 20 | 20 / 20 | 11 / 11 |
| SF 2 | 53 | 45 / 45 | 19 / 19 |

The load read 71,349 bill references and matched 71,201. The bills were stubs made for each HF and SF
number the declarations name, so this says nothing of how many production's bills will match. 35,380
references are study bills, kept as written.

**North Carolina**, each year's `Total` as the file prints it against what is loaded:

| Year | Printed total | Contracts, left out | Loaded | Left over |
| --- | --- | --- | --- | --- |
| 2017 | 51,452,946.37 | 0.00 | 51,449,930.11 | 3,016.26 |
| 2018 | 50,779,219.00 | 15,814.45 | 50,755,562.04 | 7,842.51 |
| 2020 | 50,284,768.83 | 35,000.00 | 50,249,768.83 | 0.00 |
| 2021 | 63,657,086.52 | 0.00 | 63,657,154.93 | -68.41 |
| 2022 | 65,340,808.04 | 0.00 | 65,340,808.04 | 0.00 |
| 2023 | 78,364,605.81 | 1,440.00 | 78,363,165.81 | 0.00 |
| 2024 | 76,829,795.82 | 28,620.00 | 76,801,175.82 | 0.00 |
| 2025 | 90,124,270.68 | 0.00 | 90,124,270.68 | 0.00 |

Amounts in dollars. "Left over" is where a file's `Total` column is not the sum of its own other
columns. The columns are loaded.

## Consequence

Measured on 2026-12-23 on a local database on the archbox, from fetched copies, so times leave out
the download (1 request a second).

| Run | Requests, bytes read | Load | Rollup | Peak memory |
| --- | --- | --- | --- | --- |
| Iowa, first load of GA 91 | 2,198, 53.2 MB | 15 to 24 s | 10 s | 251 MB |
| Iowa, a day with nothing new | 2, 68 KB | under 0.1 s | 0.1 s | |
| Iowa, a day with one new declaration | 2, 68 KB | 3 s | 3 s | |
| Iowa, a whole read again | 2,198, 53.2 MB | 9 s | 3 s | |
| North Carolina, first load, 2017 to 2025 | 10, 14.5 MB | 18 to 26 s | 2 s | 142 MB |
| North Carolina, an unchanged week | 10, the files answer 304 | under 0.1 s | under 0.1 s | |

| State | Rows | Bill links | Lobbying tables grew |
| --- | --- | --- | --- |
| Iowa, GA 91 | 12,407 | 33,288 | 68 to 78 MB |
| North Carolina | 31,940 | 0 | 71 to 81 MB |

- A day with new Iowa declarations reads the stored keys and hashes of the whole General Assembly
  (12,408 rows, 6 ms) and relinks Iowa's bills, as the shared layer does for every state.
- **In production**, expect about 75 MB of tables for each Iowa General Assembly whose bills
  `core.bills` holds, and about 75 MB for North Carolina. Iowa's raw payloads are about 53 MB for a
  first load, and up to as much again for each quarterly read while its list grows.
- Not loaded: Iowa's client reports (compensation), North Carolina's solicitor reports and years
  before 2017 that the floor year leaves out, 2019, and Rhode Island.
- Some long names are cut off in North Carolina's PDF years, as printed.

## Added on 2026-12-24 (K-1062)

The first production load stopped after 698 pages: one page of each General Assembly answered HTTP 500.
Both answered normally when asked again later. A read of about 4,400 pages would almost never finish
that way, so a list page that fails with 500, 502, 503 or 504 is asked for again after 10, 60 and 300
seconds, and 40 times in a run at most. Every other rule stands: a refusal ends the run at once, a page
that keeps failing leaves the stored rows as they were, and the first page is asked for once.
