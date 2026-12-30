# 0925: Lobbying in Kentucky, Vermont, West Virginia, Connecticut and Kansas

## Context

K-1060 was to add up to four states to the layer of decision 0861: Kentucky, Vermont, West Virginia and
Connecticut, with Kansas in reserve. A state is built only where the site's terms forbid neither commercial
reuse nor automated reading, or the site states no terms and claims no rights. Terms that forbid it or are
unclear end the state before any adapter code. Each was read on 2026-12-24 with plain requests, one a
second, under the project's User-Agent.

**One state is built: Connecticut.**

| State | `robots.txt` | The deciding words | Outcome |
| --- | --- | --- | --- |
| Kentucky, `klec.ky.gov` | 404 | Every page's footer: "© 2022 Commonwealth of Kentucky. All rights reserved." The footer's Disclaimer is about outside links; the Policies page gives no permission to reuse. | Not built |
| Vermont, `lobbying.vermont.gov` | 404 | The lobbying system states nothing. The Secretary of State's lobbying page, which links it: "Copyright © 2026 State of Vermont All rights reserved." | Not built |
| West Virginia, `ethics.wv.gov` | closes only Drupal's own folders | Footer: "© 2026 State of West Virginia". Its Legal Notices (`www.wv.gov/policies/legal-notices`): "WV.gov is provided for public use on computer systems located within the State of West Virginia and for the use and benefit of citizens of West Virginia." | Not built: unclear |
| Kansas, `kpdc.kansas.gov` | closes `/wp-admin/` | Its footer links the Kansas.gov Terms of Use: content is licensed "for your own personal use, and not for republication, distribution, assignment, sublicense, sale, preparation of derivative works or other use", and may not be "incorporated into any information retrieval system". | Not built: forbidden |
| Connecticut, `data.ct.gov` | `Crawl-delay: 1`; closes browse pages | The dataset's licence is "Public Domain". The portal's Terms of Use only disclaim warranty and liability. | Built |

Kentucky was built later: the owner approved it on 2026-12-24 after being told that the site says
"All rights reserved" (decision 0948). Its first production load has not been run.

What was seen of the sources left out, should their terms change:

- **Kentucky** would be the best of them: plain `.txt` files of agents' pay, employers' expenses and, as PDF
  and RTF, the bills lobbied. Kentucky's open records law also treats a commercial purpose separately
  (KRS 61.874), which the owner should weigh.
- **Vermont** has a second bar. Its search is a Blazor Server page: rows arrive only over the page's own
  live connection, so no plain request gives them, and no export has an address of its own.
- **West Virginia's** reports were not opened beyond the list page. Whether it lists lobbyists with their
  employers is not known.

## Decision

### Connecticut (`ct-ose-lobby`)

**The dataset `4ixq-tnwe`**, the Office of State Ethics' communicator lobbyists of one two-year period. The
Office's own system is behind a bot wall and is never asked.

- **Only "In-House" rows say who lobbies for whom**: the lobbyist is the named organization's own. A "Bus Org
  Member" row names the lobbying firm and no row names the firm's clients, so those are counted and left out
  (194 of 782). The pages say that hired firms' clients are missing.
- **A row** is one lobbyist, organization and calendar year in which the registration stood, from 1 January
  to the termination date or 31 December (as Oregon and South Dakota). No amount and no bill.
- **The years** are those of the period in the dataset's name that its own update has reached. It was last
  written on 2025-09-10, so it gives 2025 and nothing about 2026. 2026 appears if the Office writes it
  again in 2026. A row registered after the named period refuses the read.
- **A new period** leaves the stored years as they are. If the Office publishes 2027 to 2028 as a new
  dataset with another id, the loader will not find it: the id must then be changed by hand.
- **A lobbyist is one name at one organization.** The dataset has no lobbyist id. An In-House lobbyist is
  one organization's own employee, so the id is made from both, and never depends on who else is listed. A
  person who works for two organizations is two filers, with two pages; a change of employer or a renamed
  organization starts a new one. Two people of one name at one organization would be one. No page shows the
  id.
- **Never asked for:** addresses, cities, ZIP codes, phones and emails.
- **Columns.** The portal leaves an empty field out of a row, so a registration with no `status` is current
  only while the dataset's description still lists the column. A description without any column the loader
  asks for, and a row with a column it did not ask for, refuse the read.
- **A row that cannot be read** (no whole name, organization or registration date, an unknown member type,
  or a status that is neither empty nor `Terminated:` with a date) keeps every stored row it may be about, as
  stored, and counts no miss (decision 0885). A later unchanged read confirms nothing for them. More than 10
  such rows refuse the read.
- **The update year** that opens a year is read in America/New_York.
- **A licence other than "Public Domain"** refuses the read.
- **Unchanged** is the dataset's own update time and name: one request, and nothing parsed. Such a read
  confirms a removal that was waiting (decision 0908). A row is a filing of its own.
- **Refused:** an answer that is not the description or a row list, pages that do not add up to the dataset's
  own count, and a list that lost more than 5% (and 5) of its rows.

### Schedule

Sundays in the states' shared lock, commented out until the first load has been run by hand and watched.

## Checked against published figures

The agency publishes no total beyond the dataset. The dataset's own count is 782 rows, and the loader
refuses pages that add up to anything else. The sample load of 2026-12-24 read 782 rows: 588 "In-House", all
loaded (330 organizations, 588 lobbyist ids, all 2025), and 194 of firms' members, left out.

## Consequence

Measured on 2026-12-24 on a local database on the archbox, from the real source.

| Run | Requests | Bytes read | Load and rollup |
| --- | --- | --- | --- |
| First load | 3 | about 173 kB (22 kB as stored raw) | 3.9 s |
| A usual week (unchanged) | 1 | 24 kB (4 kB as stored raw) | 1.3 s, no row written |
| The largest scheduled run (the dataset rewritten) | 3 | about 173 kB | as the first load |

No run holds the states' lock for more than a few seconds. The lobbying tables hold under 5 MB for
Connecticut; production should grow by about that, and by about as much for each further year.

The loader adds no query of its own. The shared layer's, on the sample:

| Query | Plan | Buffers | Time |
| --- | --- | --- | --- |
| Stored rows of one year | index `lobby_reports_state_period` | 33 | 0.1 ms |
| Upsert of all 588 rows (the worst case) | `lobby_reports_source_key_key` | 15,523 | 11 ms |

Not loaded: clients of hired lobbying firms, pay and
expenses, and every year the dataset does not cover.
