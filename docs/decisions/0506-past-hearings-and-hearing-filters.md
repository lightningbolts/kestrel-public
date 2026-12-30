# 0506 Past hearings, hearing filters, and hearings in search

- Task: K-450

## Context

The owner asked that readers can see past hearings as they can see past bills, with hearings and bills linked both ways, that the hearings page filter like the bill list, and that hearings show up in the site search. The spec describes `/hearings` as upcoming hearings by day (technical spec section 17, design spec section 9) and says nothing about hearings that already happened, their filters, a hearing's own address, or a hearings group in search (decision 0041).

## Decision

- **Upcoming and Past.** `/hearings` has a When control (Upcoming, Past; `view=past` in the address). A hearing leaves the upcoming list three hours after it starts, as `upcomingHearings` already read it, and the Past list holds every hearing that started before that moment, so no hearing falls between the two (`isPastHearing`). The Past list is newest first, 50 hearings a page, paged by keyset on start time and id (`after`, as the bill list pages), with no end in time, so it reaches back through every prior session; the date fields narrow it. Past has no testimony column and no lede.
- **Status.** A row shows only the stored status: Cancelled, Schedule changed, or Held. A past hearing still stored as `scheduled` shows no status, since Kestrel does not know that it was held.
- **Filters.** The bill list's layout and controls (`BillFilters.tsx`): a search row over a folded filter column, each change sent to the new address in a transition. Filters: When, chamber (by kind; a hearing with no chamber takes its committee's), committee (those with a stored hearing), status (several), "Bills on the agenda", a date range (`from`, `to`), and search words. On the upcoming list `from` alone still picks the week; a `to` reads every day through it, at most 92 days, with no week pager. The legislature stays the page's one-legislature switch, since the list's days are in that legislature's time zone; it keeps the view and the filters that mean the same in every legislature, and drops the committee.
- **Search words** match the committee's name, or a bill on the agenda by its number (spaces and dots ignored, read by `bills_identifier_compact`) or by words in its title (`bills_title_trgm`). An agenda item's own description is not searched: it has no index, and reading every item of a legislature's hearings took over a second on the K-430 sample. Search words skip the shared cache, as on the bill list.
- **A hearing's address** is the hearings page filtered to its committee and day, with `#hearing-<id>` on its row (`hearingHref`). There is no separate hearing page.
- **Linked both ways.** A bill page has a Hearings section (only when the bill has one): every hearing ahead and up to 50 held, each with its date linked to the hearing, the committee linked to its page, what the agenda did with the bill, and the stored status. A committee page lists its 10 most recent past hearings under its upcoming ones, with their bills linked and a link to the committee's Past list; its upcoming list now reads the committee's own hearings rather than the legislature's first 300.
- **Site search** has a Hearings group after Committees: the hearings of the bills a query finds and of the committees it finds, the next ones first, then the latest held, four at most, each linking to the hearing. Bill results and their order are unchanged.
- **Index.** `hearings_committee` on `core.hearings (committee_id, starts_at) where removed_at is null` (Alembic `k450_hearings_committee`). On the K-430 sample a committee page with no past hearings read in 74.7 ms without it and 3.9 ms with it, and the committee menu's probe of a committee with no hearings in 13.6 ms and 0.4 ms (once per committee in the menu).

## Consequence

Every hearing Kestrel stores stays reachable, and a reader can move from a bill to its hearings, from a hearing to its bills and committee, and from a committee to its hearings. The new words on the page ("Past hearings in ...", the filter labels, the line over the list, and the empty-list sentences) await the owner's prose pass.
