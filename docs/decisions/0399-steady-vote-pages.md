# 0399 Vote pages switch views in place and keep still

- Date: 2026-11-30
- Task: K-326

## Context

The owner: changing filter settings makes components move and flicker, on the vote pages too. On production (2026-11-30, HB 2034 final passage, 98 seats), every switch on `/votes/<id>` was a server round trip for rows the page already had, and each measured a layout shift: the roll call filter 0.35 to 0.77, the seat view 0.19. The committee picker and the roll call search were plain GET forms that reloaded the whole document. On `/votes?state=wa`, the Senate switch took about 3 s and shifted the rows 0.10.

In the code:

- Each seat view, color, roll call filter, and search was a link or form to a new address, and the server rendered the page again.
- The roll call table had no fixed column widths, and React kept the rows that stayed in a filter as the same nodes, so they slid to new places.
- The color and committee row disappeared in Grouped by party, and each view had its own height, so the sections below moved.
- The floor vote list counted one chamber's roll calls through `chamber_id in (select ... from core.chambers ...)`. The chamber was unknown at plan time, so the planner read every roll call of the chamber through `votes_chamber_date`, committee votes included, and dropped the committee ones row by row.

## Decision

- **Switch in place.** A new client component, `VoteViews`, draws Every seat and the Full roll call from the rows on the page. The seat view, the seat color, the highlighted committee, the roll call filter, the name search, and the Clear search and Show all members links redraw with no request and write the new settings into the address with `history.replaceState(null, ...)`, as `LengthSwitch` does. Every control is still a link with its `href` or a GET form, so a modified click opens a new tab and the server render is the no-script page. The server page and the client read the address with one parser, `parseVoteQuery`, so a shared or reloaded link opens the same view. The address leaves out the defaults (Chamber, All, and the Party and vote color) and the `#roll-call` and `#seats` anchors, which stay on the links for readers without scripts.
- **The state argument is null.** Next.js 15.5 keeps `useSearchParams` in step with `history.replaceState` only when the state passed in is not already its own history entry's (`__NA`); it then copies its own state in. Passing `window.history.state` changes the address but never redraws. (`LengthSwitch` still passes `window.history.state`; it is outside this task.)
- **Committees from the page's rows.** `voteBody` reads the vote's members' seats on the chamber's committees this session (`committeeSeats`, a few hundred rows at most), so the page highlights any committee in place and rings its chair. The public vote page's shared-cache entry is now one per vote, `vote-page-2`, with no committee in its key.
- **One reserved seat height.** The seat views share one box, `.seat-stage`, with a minimum height of the district map's frame plus its notes, `calc(clamp(360px, 62vh, 640px) + 5rem)`, and a switch holds the box at least as tall as it was. This chose a reserved height over anchoring the scroll to the switch: anchoring keeps the switch still but not the sections below it, which is what moved. The cost is blank space under a short chart. The color and committee controls keep their row in every view, hidden where they do not apply, and the committee count line stays in every view.
- **The roll call keeps its columns and its height.** The table has `table-layout: fixed`, with District 7rem and Vote 14rem; Member takes the rest. The District header has `.num` over the right-aligned cells, on the public and workspace vote pages. A filter or search holds the rows' box at its height until the reader scrolls and the rows reach below the window's bottom edge, so the box shrinks only out of sight. The table is keyed by the filter and search, so a new filter draws new rows rather than sliding the members both filters keep.
- **The floor vote list.** The chamber switch moves inside a transition with no scroll (decision 0390's pattern), so the old rows stay, dimmed, until the new ones arrive. The Chamber column stays when one chamber is chosen, the narrow columns have set widths, and the table is keyed by chamber and page so a new list replaces the old one. A row shows the counted casts, or the chamber's reported totals for a roll call with no names, and where both exist and differ it adds "reported A to N".
- **The list query.** `floorVotePage` reads the chamber ids first and passes them as a constant (an equality for one chamber), and a new partial index `votes_floor_roll_calls (chamber_id, voted_on desc, voted_at desc nulls last, id desc) where committee_id is null and record_kind = 'roll_call' and removed_at is null` (migration `k326_votes_list_idx`) holds only floor roll calls.

On 288,000 seeded votes in 20 legislatures (two in three in committee), one chamber's 2,400 floor roll calls (local Postgres 17, vacuumed):

| Query | Before | After |
| --- | --- | --- |
| Chamber count | Bitmap Heap Scan on votes via votes_chamber_date, 7,200 rows read and 4,800 dropped, 902 buffers, 3.1 ms | Index Only Scan using votes_floor_roll_calls, 0 heap fetches, 24 buffers, 0.4 to 1.3 ms |
| Page 1 | Index Scan using votes_chamber_roll_calls, 98 rows dropped, 153 buffers | Index Only Scan using votes_floor_roll_calls, 50 rows, 6 buffers |
| Page 21 (offset 1,000) | Index Scan, 2,098 rows dropped, 3,194 buffers, 0.85 ms | Index Only Scan, 14 buffers, 0.16 ms |

The test for the plan reads it with sequential and bitmap scans off: on the shared local cluster another database's open transaction can hold the vacuum horizon back, which leaves the visibility map unset and lets a bitmap scan of every chamber row look cheap.

Local production build, 1280 x 900, the reader at the control, every layout-shift entry summed (input or not), a 98-seat House vote and 1,200 floor roll calls:

| Page and control | Before: wait, shift, page requests | After: wait, shift, page requests |
| --- | --- | --- |
| `/votes`, Chamber: Senate | 26 ms, 0.388, 1 | 40 ms, 0.000, 1 |
| `/votes/<id>`, Filter: Aye | 35 ms, 0.223, 1 | 15 ms, 0.000, 0 |
| `/votes/<id>`, Filter: Broke with party | 28 ms, 0.554, 1 | 7 ms, 0.000, 0 |
| `/votes/<id>`, Filter: All | 33 ms, 0.657, 1 | 13 ms, 0.000, 0 |
| `/votes/<id>`, Seat view: Grouped by party | 58 ms, 0.117, 2 | 8 ms, 0.003, 0 |
| `/votes/<id>`, Seat view: Chamber | 31 ms, 0.117, 2 | 10 ms, 0.003, 0 |
| `/votes/<id>`, Seat view: District map | 15 ms, 0.122, 2 | 10 ms, 0.001, 0 |
| `/votes/<id>`, Color seats by: Vote only | 30 ms, 0.001, 1 | 13 ms, 0.001, 0 |

The local waits are short because the database is on the same machine; on production each "before" request was a round trip of 0.3 to 3 s, and each "after" vote page switch makes none. The local district map shows the tile grid alone (no `TILES_URL`).

## Consequence

- The vote page sends its seats, tiles, and the committee seats to the browser once, in the page's payload. A 435-seat House adds on the order of 100 KB to it (an estimate, not measured).
- A vote page with a short chart shows blank space below it, up to the district map's height.
- A screen reader hears the roll call as a new table after a filter, which it was before, when the page reloaded.
- `votes_floor_roll_calls` costs a little on every vote write; it holds a third as many rows as `votes_chamber_roll_calls` where two in three roll calls are in committee, as on the seeded data.
- A new switch on the vote page belongs in `VoteViews` and `parseVoteQuery`, not in a new address the server must render.
