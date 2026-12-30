# 0875: State lobbying on every page

## Context

K-959 (decision 0861) can load Colorado, Illinois and Texas lobbying, but the pages were written for
Washington and Congress, so its schedule stayed off. K-972 (decision 0869) made the lobbying pages
general. This decision covers what a state's lobbying looks like everywhere else, and what a reader
sees while the rollup is being written.

## Decision

**Names come from the data.** A place is named by `core.jurisdictions` and its source by the adapter of
its `core.lobby_sources` row. What a place reports is read from its own totals, never from a list of
states: exact amounts, ranges (any period with a `spend_low`), or none (every report of every period
gave no amount). Two things about a source are still written down once, because no row holds them: its
filing calendar (`FILING_CALENDARS`) and its published name (`lib/sources.ts`). A state with neither
gets the default calendar and a general name.

**Amounts.**

| The place's totals | Shown | Order of the list | Left out |
| --- | --- | --- | --- |
| Exact (Washington, Congress, Colorado) | `$1,234` | by amount | nothing |
| Ranges (Texas) | `$10,000 to $24,999`, or `$X or more` | low end, then high end ("or more" first), name, id | What changed, the bars |
| None (Illinois) | "Registrations only" and one sentence | lobbyists or firms registered, name, id | every amount column, What changed, the bars |

- The high end of a published band is `$24,999.99`; its cents are dropped, never rounded up into the
  next band. "Not reported" and "n reports gave no amount" follow the table in decision 0861.
- Where every amount was a firm's pay to its own people, the page says that it is in the firm's reports.
- Colorado's total says that pay from a firm to its own people is not counted.
- A column that would be empty for a whole place is not drawn: bills where no period names one, the
  Issue filter where a state's reports name no issue, the source link where no filing has one.
- The CSV gives the low and high ends in their own columns, and no amount column for registrations.
  Washington's and Congress's files are unchanged.

**Positions.** A state's reports can state a position (Colorado). It is shown as reported, in navy for
support, amber for oppose and plain ink for the rest, with the reports' own words folded under it. An
organization that changed its position shows each one with the month it was last reported. The rollup
stores positions with the filings they come from: in `core.lobby_org_bills.positions`, in a lobbyist's
bills, and in a bill's first organizations. So a position never disagrees with the filings beside it
between a load and its rollup, and a page reads no report to show one. In words ("supporting, earlier
opposing"), "earlier" is said only of a position last reported in an earlier month. Two positions of one
month are joined by "and", because the reports do not say which came first.

**What a place reports is unknown until its totals exist.** During a state's first rollup its
organizations commit before its totals. Until the totals exist, no page says that a source gives no
amounts or names no bills, and none promises amounts: each says only what the rows it holds show.

**One report behind most of a total.** Beside an organization's exact total for one period, the page says
"$10,000,286 of this is one report, September 2026", with a link to the report, when that report is more
than half of the total. The total is never corrected. It is said only where the total is $10,000 or more
and at least three reports add to it: with one or two reports, one of them is nearly always more than
half, and under $10,000 it helps nobody. It is never said of:

- a range, or a total that is an organization's own reported lobbying expenses, which is one figure
  already (it is said of Oregon's, which are filed each quarter: decision 0890);
- a report that was removed, that an amendment replaced, or that changed after the source's stated read
  time (the total may not hold it yet);
- a lobbyist's own funds, or pay a firm passed to its own people, which are not in the total.

The report is found by a bounded read by key of that organization's reports for that period, made only for
the rows on the page whose stored figures allow it. Nothing is stored for it.

**A firm that filed more than once on a bill** is named once with its count ("Busy Bill Firm, 2 reports"),
in every place. Where reports have links, up to three firms show, each linked to its newest report, and
"Show all n filings" lists the rest with their months, so every link stays on the page.

**The line above an organization's name** separates places with " · ": "Organization · Washington 2025 ·
Colorado 2023 to 2026". This is the one exception to decision 0394, which uses commas in these lines. With
commas, a place and its years could not be told from the next place.

**Two sources in one section** are stacked, right-aligned under each other. Up to 1,024 px wide they do
not fit beside a heading, so they go under it, flush left, in every section alike.

**The bill page's one rule.** The Lobbying section shows only where the place's source names bills:
Washington, Congress, and any state with a period in `core.lobby_jurisdiction_periods` whose `bills` is
above 0. For every other state (no source, Texas, Illinois) it shows nothing, as the page's other
sections do when no source covers them. "No report names this bill" would be true of every bill there,
and would read as if nobody lobbied. An organization's or a lobbyist's page follows the same rule: where
every place it reports in names no bills, it says "Lobbying reports in Texas do not name bills".

**Search** says "Lobbying in Colorado" or "Colorado lobbyist or firm". Several places are named in one
order (Washington, Congress, then by name), and more than four become three "and n more".

**Connections.** Nodes, labels and proofs name the state. An organization is one item however many places
it reports in. A lobbying line keeps the number of filings on it, and no amount sizes a line. It is navy
or amber only when the state's reports state support or oppose and nothing else.

**Follows.** A state's lobbyist or firm can be followed, but the state loaders write no follow events
(decision 0861), so the page says that no alert is sent for it. An organization's alert says that it
covers Washington and federal reports.

**While a rollup is being written.** Each batch of 1,500 organizations commits with its periods, bills
and summaries, so an organization's page is always whole; so is a lobbyist's and a bill's. The totals used
to commit last, after every organization, lobbyist and bill batch. For those minutes the overview could
show a list that was ahead of the total above it, with nothing said. That is wrong, not only old. Now:

- The totals commit with the last batch of organizations. An ordinary day has one batch, so the list and
  its totals always move together.
- A run of more than one batch first writes a mark (`'\x00'`) over the digest of each period whose rows
  moved, and the overview reads it by primary key and says that newer reports are being added up. The
  totals replace it in their own commit. A run that stops leaves the mark, so the next run rebuilds that
  period. This is at most one row per moved period, and none on an ordinary day.
- The count over an unfiltered list is the period's stored one (K-982), so it moves with the totals. A
  list filtered by an issue takes its count from the period's issues, which now store how many
  organizations report each one. Until a period is refilled, the page counts the rows as before.
- Each lobbying page, and the CSV, reads all of its statements in one snapshot (`repeatable read`, read
  only), so a commit between two statements cannot put an old total over a new list.
- "Not added up yet" shows only on an organization with no lobbying found. Before, one new state's first load would have put it on every organization's page.

What can still show is older and consistent: a lobbyist's or bill's page can be a few minutes behind an
organization's. The read time is written last, so a page may state an older read time than its figures
have, never a newer one.

**The one-time refill.** `PERIOD_VERSION` is part of each period's digest only. Changing it makes the next
run rewrite the period rows and recompute no organization, lobbyist or bill. Colorado's rows gain
positions, so any already rolled up are recomputed once; Colorado is not loaded in production yet.

**Order of a long list.** Texas (by range) and Illinois (by lobbyists registered) each have a partial index
in the order of their list, so a page reads its own rows. The two indexes leave out Washington and
Congress, whose list already has one. A page far into the list still reads every row before it.

**Ask** joins a report to a bill only when the bill link's evidence names that report. Before, it matched
the organization and the period, so a Texas report could be shown for a Washington bill.

**Caches.** The keys of the five lobbying entries were raised, because their shapes changed. Entries are
fresh for five minutes, then served while they are read again, so the overview's list of places, a
search and a graph show a new state within a visit of its load. Two answers are not stored at all: a
place with no lobbying, and a bill whose legislature has no lobbying that names bills.

## Consequence

A new state needs a loader, a calendar if its reports are not monthly, and a name for its source. The
schedule can start after this is deployed. Colorado's first load should be watched.
