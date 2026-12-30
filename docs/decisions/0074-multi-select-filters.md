# 0074: Filters that take several values

## Context

On 2026-11-23 the owner asked that the list filters on the bills, people, and executive order
pages take several values ("Washington and Oregon", "in committee or passed committee"). The spec
describes each filter with one value and is silent on several.

## Decision

- **Address.** Several values of one filter go in one comma-separated parameter
  (`state=wa,or`); a repeated parameter (`state=wa&state=or`), which a form without scripts
  sends, means the same. Subjects use `|` instead (`subject=A|B`), because a subject may contain a
  comma; an old link with one subject that has a comma still names that one subject. Each filter
  keeps at most 20 values. Old single-value links work unchanged.
- **Matching.** Values within one filter are OR; different filters are AND. Each value list goes
  into SQL as one array parameter (`= any($n)`, `&&`), so a statement's shape depends only on which
  filters are set. Several topics join their fixed BILL_TOPICS queries with `|` into one tsquery.
- **Order.** The menu keeps values in the order the reader chose them, so the first choice stays
  first (the people page's chart shows the first legislature chosen). The bill list puts values in
  menu order (sponsors sorted by id), and the bill and executive order cache keys sort them, so one
  set of choices gives one address and one cache entry there.
- **Limit.** At 20 values the menu dims the items not chosen and refuses them, rather than letting
  the address drop an earlier choice.
- **Single-valued filters stay single.** Chamber, sponsor role, session, party, the dates, and the
  sort take one value. A bill session needs exactly one legislature; with several it is dropped and
  the page says "Choose one legislature to see session X." With several legislatures, House and
  Senate mean that kind of chamber in each.
- **Bill menus with several legislatures.** Bill types and subjects combine the chosen
  legislatures' menus (subject counts added); sponsors are listed together, each help line naming
  the legislature. Changing legislatures drops the session; it keeps subjects and sponsors when
  legislatures are only added and drops them when any is removed.
- **People.** The committee menu lists each chosen legislature's committees in the order chosen.
  The party makeup chart shows the first chosen legislature and highlights a committee only when
  exactly one is chosen and it sits in that legislature. Switching the chart's chamber drops the committee
  filter only when the chart highlights it.
- **Executive orders.** The "Issued by" column hides only when exactly one jurisdiction is chosen.
  The page says a jurisdiction is not covered only when every chosen value is unknown.
- **Wording.** A summary names up to two or three values of a filter and then counts ("in 4
  legislatures", "at 3 stages", "on any of 4 committees").
- **Without scripts.** Each multi-select menu falls back to a native single select that shows and
  submits the first chosen value (decision 0067). A link with several values still loads and
  filters correctly.

## Consequence

The menu (`components/MultiMenuSelect.tsx`) stays open while the reader toggles values, and each
toggle applies at once, as other filters do (decision 0067). Several legislatures in a date order
read the all-legislature index and skip other legislatures' rows; the plan test covers two
legislatures, and no new index is needed. A subject that contains `|` cannot be chosen; no source
subject does today.
