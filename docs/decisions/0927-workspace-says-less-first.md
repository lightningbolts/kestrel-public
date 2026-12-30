# 0927: The workspace shows the work first and the controls when asked

## Context

The owner's review (2026-12-24): the workspace has "way too much bloat", buttons sit too close to what is beside them, and pages load slowly. A walk through the live workspace found:

- The sidebar listed about 19 places. Alerts had three of them, two of which open a tab of Members and settings; Ask Kestrel is also in the top bar; Legislators and Amendments were headings over one row each.
- The tracked bills table came after three rows of controls, and on a list after an open Add bills form too.
- One bill that gained dozens of sponsors filled the activity feed, and its own page opened with 44 one-line changes above the bill.
- The dashboard printed up to six titled sections with nothing in them, and all 99 districts of one chamber.
- Followed legislators took 6 to 13 seconds. Counting every new item since the reader's last look took about 10 of them; the feed itself took about 1.4.

## Decision

- **Sidebar.** One Alerts row, for the member's own alerts; their page links to the alert history, and the row is marked there too. Slack is a tab of Members and settings. Ask Kestrel stays in the top bar. Recently viewed, Followed legislators, and Amendment drafts sit with the folders, with no heading of their own. Every page keeps its address.
- **Folder toolbar.** Find, Filters, and Clear filters share one line. Position, Owner, Review, and Client open under Filters, which is open while one of them is on and says how many. The fields post without scripts either way.
- **Add bills** on a list that already has bills is one line until opened. **Save a report** is too, once a report is saved.
- **Sponsors.** One bill's sponsors added (or removed) on one day are one row: "12 sponsors added: A, B, C, and 9 more" in the feed, with every name one click away in the row. On the bill's page the row is the same, and after five rows the rest fold.
- **Bill table.** With bills of more than one legislature, each number names its own. Remove stays as decision 0912 has it.
- **Dashboard.** Cutoffs, This week, Recorded votes, Sponsor strength, Allies and opponents, and Stale bills with no rows are one line each in one panel, "Nothing to report", with one source line. The district table shows ten members a page, those with the most tracked bills first.
- **Dashboard maps.** Your bills by district says in a line how many districts the measure reaches and the three members with the most, each number linked; hover and the selected district name the member and party, not the district alone. Tracked bills by state puts its table before its map, and the map's mode is Your workspace, so its menu no longer says Tracked bills twice.
- **Topic comparison.** The filters and the order fold, the map's key stands above its tiles, and the example searches show only beside an empty box.
- **The followed legislators' count** stays exact (the design spec shows no cap such as "99+") and no longer holds up the page. When the feed's first page reaches what the reader has seen, it has the number. Otherwise the page shows "At least N new actions" while the exact count loads beside it. The count starts from the followed people's own sponsorships and votes, not from every event of every legislature (decision 0495's walk). Decision 0495 gave up an earlier read of that kind because it opened every monthly partition and had no index for withdrawn sponsorships: one floor now prunes the partitions, `offset 0` keeps each sponsorship an index lookup, and `k1063_removed_sponsors` adds the index.
- **The folder dot and the feed** look at the newest events first (1,000 and 5,000), which nearly always answers, and read from the people when that does not. The walk had no such bound, so a workspace whose legislators were quiet paid for every event on every page.
- **One legislator's feed** reads that legislator's own items, 100 a page, with Older activity to the end. It used to drop everyone else's items after taking the newest 100, so it hid what was older and offered no way to it.

## Measurements

`apps/web/test/k437-bench.test.ts`, warm median, on the K-430 and K-437 samples cut to four legislatures (5.2 million casts) plus 1,000,000 sponsor events since the reader's floor on bills the followed people do not sponsor. Results are equal before and after.

| Read | Before | After |
| --- | --- | --- |
| Exact count, 757 new | 2,952 ms | 138 ms |
| Exact count, none new | 2,922 ms | 109 ms |
| Exact count, looked yesterday | 6 ms | 76 ms |
| Folder dot, someone new | 6 ms | 8 ms |
| Folder dot, none new (every page) | 2,943 ms | 119 ms |
| Feed, first page | 9 ms | 9 ms |
| Feed, no recent items | 2,789 ms | 68 ms |

The Followed legislators page, served locally from that sample, answers in 0.16 s instead of 3.2 s, with the exact number at 0.42 s.

## Consequences

- The dashboard's public map reads use the copies the public dashboard keeps, so they may be as old as that page's.
- A reader who used the Slack or Alert history rows finds them one click further. No page, control, or figure is gone.
- The footer (decision 0205) and the sidebar's line (decision 0912) are unchanged.
