# 0622 Executive orders, hearings, and statutes on the dashboards maps

- Date: 2026-12-06
- Task: K-594

## Context

The owner said the non-legislation data Kestrel stores (executive orders, committee hearings, and
codified statutes) is missing from the map dashboards, and that the workspace map is far behind
the public one. Section 7 of the spec names only bill, member, and district modes on the national
map; decisions 0145 and 0527 built the workspace map on the public map's engine but with only
tracked and moved bills. The law tables (`core.executive_orders`, `core.hearings`,
`core.statute_nodes`, `core.statute_bill_links`) are large, so counting them while a reader waits
would break rule 25. Rule 10 and the design spec also require a blank state to say so, never 0,
and every panel to carry its source and as-of time.

## Decision

1. **One precomputed row per legislature.** The dashboards job writes `ml.law_counts`
   (`kestrel_ml.dashboards.law`): the legislature's own date and current session's start, orders
   signed in the last 30 days and since 1 January, orders total and newest signed date, hearings
   not cancelled in the next 14 days and held this session, people signed in at those hearings,
   code sections under every live title, the current session's distinct changed cites and bills
   that change them, and each layer's source adapter with its newest successful read. A null
   count means Kestrel stores no record of that kind: the map says "No data", never 0. A stored
   0 is shaded in the lightest step, because it is a real count.
2. **Three new public modes with a measure menu.** Executive orders offers "Signed, last 30 days"
   and "Signed this year"; Hearings offers "Next 14 days", "Held this session", and "Sign-ins this
   session"; Statutes offers "Sections stored", "Sections changed this session", and "Bills
   changing the code". The mode menu and the measure menu use the shared radix menu (`MenuSelect`,
   `drop 120ms var(--ease)`, `useExitRef`, the list glide). The measure is in the address only when
   it is not the mode's first, and it survives a switch to the Districts view and back.
3. **One measure, three places.** The measure shades the map on the `--s1` to `--s4` scale (never
   party colors), appears in the hover note and the state panel with its source and as-of time,
   and in a new sortable column in the legislature table. Each number links to the records behind
   it: orders to `/executive-orders?state=<abbr>` with the window's `from` and `to` (the orders
   list now reads `state` as the same filter as its older `j`), hearings to
   `/hearings?state=<abbr>` with `to` or `view=past&from`, and code to
   `/law/<abbr>` when Kestrel stores that code. The table's source cell adds the newest law source
   and its as-of time; the state panel names each layer's own source.
4. **No data is not zero.** `shadeLayer` gives a state with no figure a null shade and the panel
   and table write "No data". The blank-reason list under the map names each unshaded state and
   why Kestrel has no record for it. The 20-bill rule reads the whole map for the one law measure
   that counts bills (`code_bills`) and leaves the others (orders, hearings, sections) alone.
5. **The workspace map is the public map.** `WorkspaceMap` now renders `KestrelMap` with the
   public legislatures, each state's `law` counts, and its `ws` figures, the Tracked bills mode,
   and the page's own base path so its links and address keep the workspace's filters. It
   therefore has the same mode and measure menus, legend, hover note, details panel, district
   view, bill-type filter, outline switch, full screen, and time slider, rather than a second
   copy of any of them. The workspace's own measures are Tracked bills, Moved this week, Support,
   Oppose, No position, Hearings in the next 14 days, and Changing the code. Its slider counts
   the tracked bills by introduction day, as decision 0527 requires; a workspace count of 0 stays
   unshaded as decision 0145 says. Every workspace number links to the workspace bills page with
   the cut's `state`, `position`, `lean`, `law`, or `moved`, and the bills page reads the same
   precomputed rows through `inWorkspace`.
6. **The insight rows carry the overlays.** The insights job's `states` panel adds
   `hearing_bill_ids` and `code_bill_ids` per legislature and position (tracked bills on a
   non-cancelled hearing in the next 14 days, and tracked bills with a statute link). Rows written
   before this change have neither; the map then has no hearing or code figure until the next run,
   rather than a false 0.
7. **Reads.** The public page reads `ml.law_counts` once through the shared cache; the workspace
   page reads `ml.law_counts` and the public legislatures in the same `inWorkspace` transaction.
   Neither page counts `core` while a reader waits (rule 25).

## Consequence

The map answers "what else is happening in this state" without leaving the dashboards, and the
workspace map is no longer a weaker copy of the public one. The new table columns make the
legislature table wider on a narrow screen, so it scrolls as before. A database without the new
migration or before the next dashboards run draws the law modes with every state blank and "No
data", not an error or a zero. The words "Measure", "Signed, last 30 days", "Next 14 days", and
the blank-state sentences are plain words listed here for the copywriter (Neon).
