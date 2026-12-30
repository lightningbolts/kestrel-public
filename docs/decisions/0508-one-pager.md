# 0508 One pager for every long list

- Date: 2026-12-04
- Task: K-452

## Context

The design spec (section 4, "Pages and lists") gives every long list a pager line: what the page holds, then First, Previous, and Next links where they exist. `components/Pager.tsx` drew that line, but the site drew it four ways:

- Public lists showed it as small underlined text links; the workspace restyled the same links as 44 px pills in navy body type (`.ws-area .pager a`); the hearings foot restyled them again in `styles/votes.css`.
- Three workspace pages and the bill text page built their own `<nav className="pager">`: Recently viewed ("Newest", "Older"), the lobbying log and the firm roll-up (months, with arrows after the link text), and the steps between versions.
- A link that did not exist was dropped, so Next moved sideways from the first page to the second, and "First page" appeared only from page 3.
- The workspace bill tables are meant to page by number (spec table), but showed only First, Previous, and Next.
- No pager link marked a current page, and none fetched its page ahead of the click.

## Decision

- **One component.** Every pager is `Pager`, and its rules live in `styles/controls.css`. A test fails on any `className="pager` outside the component.
- **Look.** The summary on the left in small muted type, the links on the right as small plain pills (`.btn small`: 36 px, 44 px at 900 px and below). The pill rules are specific enough to win over the older per-page rules, so the hearings foot matches without editing its files.
- **Stable places.** A link given as `null` is drawn disabled in its place (`aria-disabled`, 60% opacity); a link left out is one the list never uses (keyset lists have no Previous). A list with one page shows only its summary. On offset lists "First page" is live from page 2.
- **Page numbers** for the workspace tables, as the spec's table says (tracked bills, a list, a client, conflicts): Previous, the first and last pages and one on each side of the current page with gaps between, then Next. The current page is the one filled navy pill, with `aria-current="page"`. On a phone the numbers give way to "Page 2 of 9".
- **Phone.** At 640 px and below the summary sits over the links, and the links share the row.
- **Speed.** Links move in place through the router (no reload; filters in the address stay; `scroll={false}` where the list is one section of a page). The Next link fetches its whole page as soon as the pager is on screen; the other links fetch theirs when the pointer or focus reaches them. Row links in long lists still do not prefetch (decision 0473).
- **Query cost.** The lists that can grow without bound already page by keyset (decision 0034). The offset lists that remain are bounded: the people directory, a legislature's floor votes in one session, executive orders, a dashboard figure's rows, and ranked text search, where a rank has no keyset. They are left as they are.

## Consequence

- The month pager in the lobbying log loses its arrows (spec section 2: no arrows after link text) and puts the month on the left as the summary.
- Every pager on the site moves and looks the same; a new list gets the same line by passing hrefs.
