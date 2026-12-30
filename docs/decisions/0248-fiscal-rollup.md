# 0248 Fiscal roll-up

- Date: 2026-11-26
- Task: K-66

## Context

Spec section 18 (B5) asks for total cost by biennium, fund, and agency for one list, one client, or the whole session, with each figure linked to its notes, and a bill whose note has not parsed counted as "not parsed", never as zero. The design spec (section 11) puts it on the workspace insights and the client page, as a table by biennium and fund with totals. Dashboards read precomputed tables (AGENTS.md rule 25), and B5 reads workspace data, so its rows need row-level security (spec section 18, rules for part B). The input is the Washington OFM fiscal notes from K-94 (decision 0112): `core.fiscal_note_packages` and `core.fiscal_notes`.

The spec does not say which of a bill's notes to add up, how to treat a package where some notes parsed and some did not, or where the precomputed rows live.

## Decision

1. **Which notes count.** Per bill, one package: the newest by publish date (then package id) that OFM still lists and that costs a bill version, not an amendment or a proposed substitute. OFM publishes Partial, Final, and Revised packages as successive estimates of the same cost, and amendments may never pass, so adding them would count one cost several times.
2. **Per note, not per package.** Inside the counted package, each agency note stands alone. A parsed note with an estimated cost or no impact adds its amounts. A note that did not parse (`needs_review`, `failed`), and a package with no notes that is pending or failed, goes on the `not_parsed` line. A bill can be in both: a package where three agencies parsed and the local government note did not adds the three and lists the bill as not parsed, so the reader sees that its total is incomplete. A parsed note whose cost is indeterminate is its own `indeterminate` line. Parsed notes reporting no impact are counted on `no_impact`. Washington bills with no counted package are `no_note`, and bills of other legislatures, which OFM does not cover, are `outside`. Lines that only count bills have no amount (null), never zero.
3. **Lines.** `total` (per biennium), `fund` (per biennium and account, as printed, with spaces collapsed), and `agency` (per biennium and agency) carry whole dollars. Every line carries its notes as `"<packageId>:<page>"` (or `"<packageId>"` for a package with no notes) and its bills, so every figure links to the notes behind it. Accounts are not merged across spellings ("General Fund-State 001-1" and "GF-STATE-State 001-1" stay apart): merging would be a guess.
4. **Where the rows live.**
   - A session: `core.fiscal_rollups` (Alembic `k66_fiscal_rollups`), one row per line, keyed by session, line, biennium, and label. `kestrel_ingest.fiscal.rollup.write_sessions()` rewrites it after each fiscal note read (`python -m kestrel_ingest.fiscal.live` calls it) or on its own (`python -m kestrel_ingest.fiscal.rollup`). It runs as `kestrel_normalizer`, in the fiscal package, the only writer of the fiscal tables (rule 2; a test checks the source tree). A session whose lines come out the same is left alone, so a read that changed nothing writes nothing (rule 4's intent).
   - A workspace, its lists, and its clients: a seventh panel, `fiscal`, in `app.ws_panels` (Drizzle 0013 widens the check), which the insights job writes every 10 minutes with the other panels, under the same `app.can_read` policy (rule 15). The null-client row holds `workspace` (every bill on a live list) and one `list` entry per live list; members alone read it. Each client's row holds `client` (every bill the client holds a position on or is tracked for, decision 0143) and `client_lists` (only the bills on the client's own list items, the bills a guest can open, decision 0147). A guest reads only `client_lists`.
5. **Screens.** `/w/[ws]/insights/fiscal` shows one roll-up at a time (the workspace, a list, a client, or a session; a guest only their client): a table by fund with each biennium as a column and a Total row, the same by agency, then the bills with no amount counted, "Not parsed" first. Every amount and count links to `/w/[ws]/insights/fiscal/notes`, which lists the notes behind it from the same precomputed line, each linked to its page in OFM's PDF; lines with no notes list their bills. The dashboard shows each biennium's total and the counts for the selected scope, with a link on; the client page links to the client's roll-up. Team and Firm only (spec section 11 tiers), like the dashboard (decision 0122). The pages are tables, so the 20-bill chart rule does not apply.

## Consequence

- A firm sees the cost of a list, a client, or the session without opening each bill, and never mistakes an unread note for a zero.
- The session roll-up fills on the next fiscal note read after deploy (the daily cron in decision 0112) and the workspace roll-ups on the next insights run; until then the page says "Not counted yet".
- Only Washington has fiscal notes, so for another legislature's bills the roll-up shows only the `outside` count.
- The copy on these screens was written without Neon (no `agy` on the box that built it); a later copy pass can replace it word for word.
