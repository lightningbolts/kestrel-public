# 0918 All legislatures on lobbying and rules, one source line, names in normal case

- **Date:** 2026-12-24
- **Task:** K-1049
- **Changes:** decision 0840 (a `/lobbying` address with no place meant Washington), and how decisions 0861 and 0862 cite several places on one page

## Context

`/lobbying` and `/rules` were the only lists whose legislature menu had no "All". A newly loaded
place's overview took about 5 s on its first open and 0.3 s after. An organization that reports in
several places had a stack of "As of" lines beside every section. Many sources print names all in
capitals.

## Decision

1. **All is the default.** Both pages open on "All legislatures", first in the menu.
   - An old link keeps its meaning. A `/lobbying` address with no place but a period, an issue or a
     page number still opens Washington. A `/rules` address with no legislature but an agency, a
     stage, a bill, a page or `all=1` still opens the United States, which `/rules` opened on before.
     A name, title or date alone searches every place. Kestrel's own links now name the place.
   - Lobbying shows a row for each place (its newest period, reports, organizations, total and read
     time) and up to 2 of its newest reports. The figures come from the stored totals. They are never
     added across places, because each reports different things for a different period (decisions
     0861, 0862, 0887 and 0889), and the page says so.
   - The newest reports are by the period they cover, since sources do not all give a filing date.
     Two a place, so one place with a late period does not fill the list.
   - Rules shows a row for each code (sections, read times, and whether it is still loading) and the
     newest 50 filings of every register.
   - A period, an issue, an agency and a stage belong to one place, so those menus show only once a
     place is chosen. An organization's name, and a filing's title and date, search every place, and
     a link to one legislature's rules keeps the title and the date.
   - A name searched in every place needs three letters or digits in a row, since the name index
     holds runs of three. "AT&T" has none, so it can only be searched in one legislature.
   - While a register's first load runs, its time is the latest of the last 2,000 filings stored, on
     every page (one shared read, no scan). A title search reads the filings that match when 5,000
     or fewer do; for a commoner word it passes the newest 5,000 of each register first, and reads every match when
     those hold too few or the list reaches back past the day a register's 5,000 end.
2. **A first open reads few pages.** Two statements read far more than they showed. The largest
   spenders by year read every report of the place while its new rows had no planner statistics
   (9,047 pages for Maryland on made-up data). The list of periods looked up bills and sessions for
   places that name none (409 pages). They now start from the stored totals (8 pages) and skip the
   lookup (96 pages).
3. **One source line.** Several places fold into "As of X to Y, from N sources." with "View all N
   sources", as on the bill page. Each place's own source and time, in its own time zone, is inside.
4. **Names in normal case, for display only.** `lib/nameCase.ts` changes a name only when it is all
   capitals and every word in it is a known word, a known abbreviation or plainly a name. If one word
   is in doubt, the whole name stays as printed: a word made of two others may have a capital inside
   ("LIFECENTER"), so it is in doubt unless the file lists its spelling ("FedEx"). A single letter
   stays a capital, except "a" after a word such as "for" or "of". Stored names, matching, search and the CSV file do
   not change.

## Consequence

A link to `/lobbying` with nothing after it now shows every place. A new abbreviation that should
keep its capitals goes in the list in `lib/nameCase.ts`. Names in site search, the connections page
and the CSV file stay as the source prints them.
