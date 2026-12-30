# 0041. Global search and keyboard shortcuts

Task K-34. Design spec sections 4 (Search) and 10 (Motion, Keyboard).

## Context

The design spec asks for Cmd-K or / to open a search with grouped results (bills, votes,
legislators, committees, PACs), and for J and K, Enter, and G sequences. It does not say where
results come from, how bill numbers match, what G then V opens when no vote list exists, or what
happens to PACs before any PAC data does.

## Decision

- **Route.** `GET /api/search?q=` is public (`route.public`, listed in `PUBLIC_ROUTES`), so the
  public site can use it. The middleware's per-IP public limit (120 a minute) is its rate limit.
  It reads `core` through `withPublic` in a read-only transaction with `set local
  statement_timeout = '3s'`. It does not use `sharedRead`: every distinct query would become its
  own cache entry in R2, so the response carries `cache-control: public, max-age=30` instead.
- **Query.** `normalizeQuery` folds full-width forms (NFKC), drops control and invisible
  characters, collapses spaces, and caps the query at 100 characters. Under 2 characters, the route
  answers with no groups and no database read.
- **Bill numbers first.** `billKeys` reads "hb 1427", "HB1427", "H.B. 1427", and "ESSB 5001" with
  `parseIdentifier` from `lib/identifiers.ts`. Washington version labels come off for Washington
  rows only (AGENTS.md rule 6), and other legislatures match their own type whole. A bare number
  matches any bill with that number. Exact key matches come first; a phrase that ends in a year
  ("affordable housing 2025") is not read as a bill number.
- **Words and names.** Bill words use the `core.bills.search` tsvector with a prefix query
  (`affordable:* & hous:*`) so results come while typing; only letters and digits reach
  `to_tsquery`. Legislators and committees use `pg_trgm`: ILIKE on any part of the name, or word
  similarity (`<%`) for a close spelling. Votes are the roll calls on the bills a number named (or
  on the bills the words matched). A committee report says "committee report", never ayes and nays.
- **Indexes.** Alembic revision `k34_search` adds `bills_base_number` (a number matches across every
  session and state, and the unique key leads on session) and `committees_name_trgm`.
- **PACs are left out.** `core.pacs` exists, but no adapter writes it and there is no PAC page to
  open, so the search has no PAC group. Add one when a PAC source and page exist.
- **Workspace links.** The dialog opens a bill or vote result at the workspace's own bill and vote
  pages when it is open inside a workspace, and at the public pages otherwise. People and
  committees always open their shared pages.
- **Keyboard.** One document listener reads keys through `lib/keys.ts`. Nothing fires while focus
  is in a text field, select, or editable region, except Cmd-K or Ctrl-K, which is not typing.
  G waits 1.2 seconds for its second key. G then W and G then T go to the current workspace home
  (its activity feed, which is Today), or the workspace picker outside one. There is no list of
  votes yet, so G then V goes to the recent floor votes on the public home (`/#votes`). G then H
  goes to the public home. J and K move focus to the first link of each row in a page's tables
  (`table.t`) or any `[data-row]` element, and Enter follows that link. ? opens a help dialog.
- **Dialogs** are native modal `<dialog>` elements on `--raised`: the page behind is inert, Esc
  closes on the first press, and focus returns to where it was. They fade and drop 4 px in 120 ms
  and do not move with reduced motion. Matches are bold, never yellow.

## Consequence

- Search answers without any new service, and a bill number never depends on ranking.
- A PAC group, a votes list for G then V, and a Today page need their own tasks; each is a small
  change to `lib/data/search.ts` or `lib/keys.ts`.
- Anyone can query the search at the public rate limit; the statement timeout and the small group
  limits bound what one request can cost.
