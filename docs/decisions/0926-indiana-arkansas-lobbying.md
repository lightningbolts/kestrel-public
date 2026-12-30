# 0926: Lobbying in Idaho and Alabama; Indiana, Arkansas and Montana left out

## Context

K-1061 adds states to the layer of decision 0861. The order was Indiana, Arkansas, Idaho and Montana,
with Alabama in reserve. Each was checked on 2026-12-24, terms and `robots.txt` first. A state is built
only when nothing forbids commercial reuse or automated reading, or when its site states no terms and
claims no rights.

| State | Built | Deciding words |
| --- | --- | --- |
| Indiana | No | https://www.in.gov/core/terms_of_use.html grants "a limited, nonexclusive license for use solely by you for your own personal use, and not for republication, distribution, assignment, sublicense, sale, preparation of derivative works or other use", and no content may be "incorporated into any information retrieval system". The footer says "All rights reserved". `robots.txt` holds only a sitemap line. |
| Arkansas | No | `sos.arkansas.gov` pages: "© Arkansas Secretary of State. All Rights Reserved." The older search, `sos-efd-search.ark.org`: "Copyright © 2026 State of Arkansas. All Rights Reserved." The current application states no terms of its own and is the same office's. No permission to reuse was found. |
| Montana | No | `lobbyist-ext.mt.gov` says "Lobbyist Application © 2020" and states no permission to reuse. The linked [disclaimer](https://mt.gov/discover/disclaimer) is about accuracy only, and the [privacy policy](https://mt.gov/1240-X06.pdf) sets no reuse limit. A claim of copyright with no permission is unclear, so it is left out. **The owner may overrule this.** `robots.txt` is 404 on both hosts. |
| Idaho | Yes | `sos.idaho.gov` and `sunshine.voteidaho.gov` state no terms and claim no rights. The [privacy policy](https://sos.idaho.gov/privacy-policy/) says the site is kept "as a public service" and that what it holds is governed by Idaho's Public Records Law. `robots.txt`: 404 on `sos.idaho.gov` and the API host; the Sunshine host answers its application. |
| Alabama | Yes | `ethics.alabama.gov` states no terms and claims no rights on its home, lobbyist, search and transparency pages. `robots.txt` is 404 on it and on `ethics-form.alabama.gov`. |

**One request broke a `robots.txt`.** While Idaho's older years were looked for, one request to
`votertools.voteidaho.gov` (`Launchpad.aspx?LobbyingYear=2024`) went out in the same command that read
that host's `robots.txt`, which says `Disallow: /`. Nothing from the page is used and the host was not
asked again.

For Indiana and Arkansas, the application's first page and script were read to find their terms. No
data was sampled or loaded from them.

## Decision

One module each. No year is written in the code. No address, phone or email is stored. Payloads are
stored raw first.

### Idaho (`id-sos-lobby`)

**The requests the Sunshine portal's public pages make**: the lobbyist search (every yearly
registration with its employers) and the expenditure search (every expenditure line), each whole in one
request, and the bills download, one request a year.

- **A registration** is one row per lobbyist, employer and calendar year, with no amount.
- **A report** is one row per lobbyist, employer and report month. `expenses` is what its expenditure
  lines add up to. A report that names bills and lists no expenditure is 0: the search holds every line.
  A yearly or half-yearly report covers that time.
- **Lobbyists' pay is not reported in Idaho**, so no amount is compensation.
- **A line counts once per `expenditureID` and report.** The search repeats it for each registration and
  each person benefited.
- **A 48-hour notice in no report** counts in the month of its date, unless a report has a line of the same
  employer, amount and date. The agency's employer totals add both. Two such lines, $13,766.39 of one
  employer's 2025, are the whole difference from the agency's totals for 2025 and 2026 together
  ($4,175,126.23). $50,000 of one employer's notices dated 2026 stand in the agency's 2025.
- **Bills** are those a report names, by session (the year), type and number.
- **Lobbyists are names**, since the source's id changes between years and it gives nothing else that lasts.
  Two people of one name are one filer, always, so a lobbyist's address never moves with who else is listed.
  Their rows stay apart (the row key holds the source's id).
- **A filing is a lobbyist's report for one time, or registration for one year** (`filing`), since one fills a row
  for each employer. A corrected employer name replaces the old row in the same read; a row that is only gone
  waits for a second read 20 hours later.
- **A line that cannot be read** (no amount, no period) keeps its report's stored row as it is and stores no new
  one, so no total leaves a line out. A line that does not say whose it is keeps the whole year unchanged.
- **The source's counts are checked**, and the read is refused: each answer's `totalItems`, and each expenditure
  row's `totalRows`, must equal the rows given. A registration must give at least `numberOfEmployers` employers:
  in the real answers it gives some twice and ended ones beside the count (132 of 1,037 differ upward, none
  downward), so equality cannot be asked.
- **No answer over 100 MB is read** (`PoliteClient.post` takes `max_bytes`). The 38 MB expenditure answer and the
  rest of one run peak at about 225 MB of memory, the whole process.
- **What a run stores raw.** The raw store is keyed by content, so an answer with the same bytes is not stored
  again: the lobbyist and expenditure answers were identical between two reads. The bills download states the time
  in its first line, so it is stored again every run (about 10 MB). Every read is still requested in full: the
  source gives no validator.
- **The official expenditure download is not used.** On 2026-12-24 it lacked whole employers that the
  search held.
- **A second year's report names the first year's bills by number** (K-1097). Idaho numbers bills through the two
  years of a legislature. Of the first production load's 69,158 references, 14,428 in reports of 2026 had numbers
  that only the session of 2025 gave, and none matched. All 734 bills that both years' files name have the same
  title in both. A number no higher than the last one the first year gave its type is now that year's bill.
- **From 2025.** The portal holds 2025 on. Earlier years are on the host whose `robots.txt` forbids.
- **Both years compared** (`rollups.BOTH_YEARS`, `comparesBothYears`): an organization with no report in one
  of two years is left out of what changed.

### Alabama (`al-ethics-lobby`)

**The registered lobbyist lists**, one PDF a year: the current year's from the form that makes it, a
finished year's from the archive page. Both addresses are read from the source's own links, on its lobbyists
page and its archive page. Read with `pypdf`, already in the lockfile.

- A row is one lobbyist, principal and calendar year, with **no amount and no bill**: the lists state
  neither. The quarterly reports are form searches and are not read. The workbook downloads are `.xls`,
  which no library here reads.
- A lobbyist's name is bold at the left, a principal is plain further right; addresses and phones are never
  read. Page numbers must run from 1 to the last, or the list is refused.
- A block is a name, the address, the phone and the principals, as in all 2,903 blocks of the lists of 2022 to
  2026. A plain line at the left after a block's phone or a principal, or a bold one out of place, is a heading
  that cannot be read, and the list is refused: its principals would else go to the lobbyist before. The list
  states no count of lobbyists to check against.
- A lobbyist is a name, and every block under one name is that lobbyist's.

### Schedule

Weekly, Sundays, in the shared state lock. Both lines are on since K-1097: the first loads ran on 2026-12-25 (Idaho
9,055 rows, Alabama 4,660, no errors) and were checked against the sources and on the public pages. A year two years closed is read once
a quarter (`inventory.resting`).

## Consequence

- Idaho has no history before 2025, and no pay.
- Alabama says who lobbies for whom, and nothing about money or bills.
- Indiana, Arkansas and Montana need written permission or the owner's word.

## Measured

Sample loads into a scratch database on 2026-12-24 from the live sources, one request a second a host, after the
outside review's fixes. Idaho's matching used stand-in bills: the database held no real Idaho bill, so the share
of named bills that match is **not checked**.

| Load | Requests | Read | Seconds | Rows written | Rollup | Peak memory |
| --- | --- | --- | --- | --- | --- | --- |
| Idaho, first | 5 | 52.5 MB | 19 | 9,055 | 2.8 s | 225 MB |
| Idaho, unchanged | 5 | 52.5 MB | 15 | 0 | 0.1 s | 225 MB |
| Alabama, first (2022 to 2026) | 6 | 0.8 MB | 16 | 7,610 | 1.3 s | 74 MB |
| Alabama, unchanged | 4 | 0.5 MB | 7 | 0 | 0 s | 69 MB |

Since then each Alabama run asks for one page more, the lobbyists page (17 kB). The largest scheduled run is the first of a quarter, no larger than a first load. Lines that could not be read:
0 in both. Idaho: 2025 $2,614,415.81 over 772 organizations and 441 lobbyists; 2026 $1,546,944.03 over 777
organizations. The agency states $2,678,182.20 and $1,496,944.03. Of 1,570 employer-years of 2025 and 2026 on
either side, 1,567 are equal; the three others are the two differences above. Alabama publishes no total to
compare with.

Sizes in the sample: the report and bill-link tables grew 29 MB for Idaho (stand-in bills linked) and 9 MB for
Alabama. Idaho adds about 4,500 rows a year. Raw answers: the bills download, about 10 MB, is stored at every
run; the two searches only when their bytes change.
