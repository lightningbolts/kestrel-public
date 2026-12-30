# 0598 Executive orders in the site menu and in search

- Date: 2026-12-05
- Task: K-560

## Context

The owner found executive orders hard to find. The only links to `/executive-orders` were the site footer and each legislature's dashboard (decision 0071). The global search (decision 0041) read bills, votes, legislators, committees and hearings, and not orders. The order list had filters but no way to look up an order by number or by the words in its title, unlike the bill list.

## Decision

- **Menu.** The public header and the site menu gain "Executive orders" after "Hearings", so there are nine sections. The breakpoint where the links move behind the Menu button moves from 1120 px to 1240 px: at 1125 px the nine links and Sign in ran 54 px past the screen, and Workspace is wider than Sign in.
- **Global search.** A new group, "Executive orders", follows Hearings and holds up to 4 orders, newest first. An order matches when the query names its number exactly, or when every word of the query (up to 8) appears in its title. A number is read with or without a prefix: "14439", "26-07", "EO 26-07", "E.O. 26-07", "Executive Order No. 26-07", "#26-07". A query that names a bill by type and number ("SB 5001") skips the order lookup. Each result shows the issuer ("The President" or the state), the date signed and the status. When the group has results, the dialog adds "See all executive order results", which opens `/executive-orders?q=`.
- **Order list search.** `/executive-orders` gains a search box above its filters, as the bill list has. The search is `q` in the address, up to 100 characters, with spaces collapsed. It uses the same match as the global search, and the other filters narrow it (AND). It counts as a filter for "Clear filters", and it is part of the shared cache key.
- **No new index.** The table holds about 2,100 orders (1,550 federal, 534 Washington), so a scan with `ilike` costs a few milliseconds, and the global search's 3-second statement timeout still bounds it. When K-169 adds enough states to pass about 20,000 orders, add a `pg_trgm` index on `title` in that task's migration.

## Consequence

A reader can reach orders from every page header and find one from Cmd-K by its number or its title. The design spec's list of public sections now names nine. A test that counted eight links is updated.

## Addendum: the signed-in header

PR 599 adds the alert bell and the avatar menu next to Workspace for a signed-in reader. With nine links, that header measured 1333 px in a row capped at 1240 px, so it overflowed at every screen width (main plus PRs 599, 602 and 604, measured 2026-12-05). A signed-in reader already has an account, so the row hides "For organizations" whenever the avatar menu is present: `.pub-nav:has(.avatar-menu)`. The link stays in the Menu and the footer. The signed-in row then measures 1240 px with about 50 px to spare. The rule changes nothing until PR 599's avatar menu ships.
