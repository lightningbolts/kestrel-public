# 0471 Check every public page's query and path values before reading

## Context

On 2026-12-03 production answered `/hearings?from=2026-13-45` with a 500: the page checked `from`
only with `/^\d{4}-\d{2}-\d{2}$/` and passed it to `$2::date`, and Postgres refused the date. A
review (Neon) found more values that reached a `sharedRead` cache key before any check against
their allowed set: the legislature on `/civic`, `/hearings`, and `/votes`; the chamber on `/votes`;
any 40-character order number on `/executive-orders/[state]/[number]`; and an uncapped `page` on
`/dashboards/figures/[id]`, where `?page=999999` rendered "Bills 99,999,801 to 150 of 150". Every
distinct junk value made a cache entry of its own, and `sharedRead` also cached each miss (a 404).

## Decision

1. **One shared checker per kind of value**, in `apps/web/lib/params.ts`, reusing `parseDay` from
   `lib/bill-filters.ts` (which `/bills` already uses):
   - `legislatureParam`: a legislature code's shape (two letters, lower-cased), and
     `knownLegislature` (`lib/data/known.ts`): that code in `core.jurisdictions`. The list is one
     shared cache entry (`["legislature-codes"]`) that every page reads, so a junk code costs no
     entry of its own. The table, not a list in code, is the list: tests and new territories add
     rows, and a code with no row is unknown.
   - `chamberParam`: `lower` or `upper`.
   - `dayParam`: a real calendar date (`2026-02-31` fails), inside an optional window.
   - `pageParam` and `clampedPage`: a page of 1 or more; a page past the last shows the last page.
     `clampedPage` reads page 1 first (the entry most readers share, which carries the total) and
     only then the clamped page, so a page past the end never names an entry of its own.
   - `orderNumberParam`: letters, digits, and `space . - / _ ( ) # :`, at most 40 characters.
2. **An invalid query value is dropped** and the page shows as if it were absent. **An invalid path
   value is a 404** with no read. Nothing answers 500.
3. **`sharedRead` never stores a miss.** A read that returns null or undefined throws inside the
   cache, which stores nothing, and `sharedRead` returns the miss. A record published after its
   address was first opened shows at once (before, within 5 minutes), and a junk address that
   passes its shape check still makes no entry. A miss stored before this change is read again.
   `test/cache.test.ts` changed with it: its test that "a miss is cached" now checks the opposite.
4. **Searches are not cached on `/people`**, as on `/bills` (decision 0035): search words are free
   text with no allowed set, and they rarely repeat.
5. **Bill addresses check the legislature against the list**, not only its shape (adding to
   decision 0396): `loadBill` and `billTermRedirect` call `knownLegislature`, so
   `/bills/zz/2025-2026/hb-1` is a 404 before any bill read or key. An old `?version=` address of
   the right shape is still sent on to the text page with no read (decision 0413), which 404s.
6. `/hearings` asks for a week from tomorrow up to 365 days ahead; a date outside that window
   shows the first week, as a day before today already did.

### Routes and the values they read

| Route | Value | Allowed | Invalid | Test |
| --- | --- | --- | --- | --- |
| `/hearings` | `state` (and the district cookie) | `knownLegislature` | dropped: cookie state, else `wa` | k413-params |
| `/hearings` | `from` | `dayParam`, tomorrow to 365 days ahead | dropped: first week | k413-params |
| `/civic` | `state` (and the cookie) | `knownLegislature` | dropped | k413-params |
| `/votes` | `state` (and the cookie) | `knownLegislature` | dropped | k413-params |
| `/votes` | `chamber` | `chamberParam` | dropped: both chambers | k413-params |
| `/votes` | `page` | `parsePage`, then 1 to the last page | page 1, or the last page | k413-params |
| `/dashboards/figures/[id]` | `id` | UUID | 404 | k413-params |
| `/dashboards/figures/[id]` | `page` | `pageParam`, then 1 to the last page | the last page | k413-params |
| `/executive-orders/[state]/[number]` | `state` | `knownLegislature` | 404 | k413-params |
| `/executive-orders/[state]/[number]` | `number` | `orderNumberParam` | 404 | k413-params |
| `/executive-orders` | `j` | `knownLegislatures`, at most 20 | dropped | k413-params |
| `/executive-orders` | `status`, `sort`, `from`, `to` | fixed lists, `parseDay` | dropped, with a message for a date | order-filters |
| `/executive-orders` | `page` | `pageNumber`, then 1 to the last page | the last page | k413-params |
| `/dashboards/[scope]` | `scope` | `isScope`, then `knownLegislature` | 404 | k413-params |
| `/dashboards/[scope]` | `state` (the menu) | `knownLegislature` | dropped, no redirect | k413-params |
| `/people` | `leg` | `knownLegislatures`, at most 20 | dropped | k413-params |
| `/people` | `q` | free text, capped (`searchQuery`) | never a cache key | k413-params |
| `/people` | `chamber`, `party`, `status`, `sort`, `committee`, `page` | fixed lists, UUIDs, 1 to the last page | dropped, or the last page | k413-params |
| `/bills` | every filter | `parseBillFilters`, then `checkFilters` against the database's menus | dropped, with a message for a date | k413-route-sweep |
| `/bills/[state]` (redirect) | `state` | `isStateCode` or `us` | 404 | k413-route-sweep |
| `/bills/[state]/[session]/[id]`, `/text`, `/embed/bills/...` | `state`, `session`, `id` | `isBillRoute`, then `knownLegislature` | 404 | k413-route-sweep |
| `/bills/[state]/[session]/[id]/text` | `version`, `from`, `to` | `idParam` | dropped | k413-route-sweep (path) |
| `/committees/[id]` | `id` | UUID | 404 | k413-route-sweep |
| `/people/[id]` | `id`, `billsAfter`, `billsN` | UUID, UUID cursor, row number | 404, or dropped | k413-route-sweep |
| `/reps/[id]` | `id` | UUID | 404 | k413-route-sweep |
| `/votes/[id]` | `id` | UUID | 404 | k413-route-sweep |
| `/votes/[id]/map` | `id` | UUID | 404 | k413-route-sweep |
| `/dashboards/layers/[layer]` | `layer` | `isLayer` | 404 | k413-route-sweep |
| `/dashboards/districts/[map]` | `map` | `[a-z0-9-]{1,40}`; a miss is not cached | 404 | k413-route-sweep |
| `/dashboards` | `sort`, `dir` | fixed lists; no key | dropped | k413-route-sweep |
| `/compare` | `bills` | UUIDs, at most `MAX_BILLS` | dropped | k413-route-sweep |
| `/reps` | `older`, `usOlder`, `mine` | UUID cursors, page number | dropped | k413-route-sweep |
| `/api/search` | `q` | `normalizeQuery`, capped; never cached | too short: no read | k413-route-sweep |
| `/api/address-suggestions`, `/api/text-request` | JSON body | checked by the route | 400 | address-suggest, k319-honest-text |
| `/api/unsubscribe/[token]`, `/api/cache/purge`, `/api/stripe/webhook` | signed token or body | signature | 400 or 401 | unsubscribe, cache-purge, billing-webhook |
| `/`, `/bot`, `/find`, `/for-organizations` | none | | | |

## Consequence

A junk value in an address costs at most one shared entry that a valid address also uses (the
default view), never one of its own, and never a 500. A new public page reads its values through
`lib/params.ts` and adds a row here. A miss is read from the database each time; with every value
checked first, a miss is a real address of a record that does not exist (yet), and it now shows
the moment the record does. A legislature added to `core.jurisdictions` is accepted within the
list entry's five minutes. `test/hearings-home.test.tsx` changed with this decision: an unknown
legislature on `/hearings` now shows the default legislature instead of "Hearings".
