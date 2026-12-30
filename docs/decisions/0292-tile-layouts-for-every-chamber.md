# 0292 Tile layouts for every chamber

- Date: 2026-11-28
- Task: K-209

## Context

Production's `core.district_tiles` was empty, so every vote page's District map said "No tile layout has been loaded for this chamber yet" and then showed "0 districts with at least one aye" and "0 split districts". Only `wa-lower.json` and `wa-upper.json` existed (decision 0012), and nothing ran `load_tiles` on a schedule. The U.S. Senate has no districts: senators represent states, and their roles hold only a seat label such as "WA, Class 1" (decision 0005).

## Decision

1. **Every chamber with districts has a layout file**, 103 in all: both chambers of 49 states, Nebraska, D.C. (`dc-council`), both chambers of Puerto Rico, and one national `us-lower` layout of 441 seats. `python -m kestrel_ingest.districts.tiles build <zip>...` built them from the TIGER internal points of the real TIGER2026 SLDU and SLDL zips and the TIGER2025 CD119 zips (fetched once to a scratch folder at 1 request per second with the rule 13 User-Agent; 240 MB, never committed). The Washington files were kept as they were.
   - **Grid size.** `grid_size` gives about 1.45 cells per district (Washington's 49 on 70), shaped like the area: longitude is shrunk by the cosine of the mean latitude, and the shape is held between 1 to 2 and 2 to 1. The rank spread and the Hungarian assignment are unchanged from decision 0012.
   - **The national House layout** moves Alaska, Hawaii, Puerto Rico, and the four island areas onto stand-in points in a row under the lower 48, as printed maps inset them (`INSETS`), on a 34 by 19 grid.
   - **District codes** are the ones `tiger.parse_sld` and `tiger.parse_cd` give, because they are the only writer of `core.districts`. Multi-member and lettered codes (Minnesota "01A", Maryland "44B", North Dakota "04A", Vermont "A-1" and "ADD", Alaska "00A") are kept as parsed. A read-only check on 2026-11-28 found that every chamber's codes in effect in production match its layout's codes exactly, and so do the 120th Congress codes that take effect on 2027-01-03. No chamber with districts was left without a layout.
   - New layout files keep one tile per line, so a review diff shows each moved district. `checked_by` stays empty until a person reviews a layout (spec section 15).
2. **The daily cron line loads every layout** (`python -m kestrel_ingest.districts.tiles load`, 5:17 UTC, `infra/cron/crontab`), as `kestrel_normalizer`, the writer of `core`. It writes the districts in effect that day (decision 0085), so a plan that takes effect gets its tiles the next morning, and it writes one statement per chamber. An unchanged tile is not written, and a moved one loses its review, as before. It exits 1 and names the chamber when a district in effect has no cell. Production gets its tiles through the normal deploy path: the worker server picks up the crontab line on deploy, and the archbox stand-in timers pick it up on its next `kestrel-cron-units install` after a pull.
3. **The U.S. Senate draws the state tile map** of decision 0061 (`lib/stateTiles.ts`, written for Kestrel), without D.C. and Puerto Rico, which have no senators. Each state's tile is split between its two senators. The web app places a senator by the state in their role's seat label on the vote date (for a cast linked to no person, the "(D-WA)" in the printed name). These tiles are a presentation of a fixed list of states, so they live in the web app and not in `core.district_tiles`. The side figures say "states with at least one aye" and "split delegations" (a state whose senators voted aye and nay), counted from the 100 seats on the page; `core.vote_split_districts` keys on districts and has no Senate rows.
4. **A chamber with no tile layout shows only the empty-state line.** The side figures appear only when the map has tiles, so a missing layout never reads as zero ayes (`components/DistrictMapPanel.tsx`).

## Consequence

- Votes on a plan older than the one in effect when the layouts were loaded (for example the 118th Congress) still show the empty state: the loader writes only the plan in effect.
- A new TIGER plan with new codes makes the cron line exit 1 until the layout is rebuilt with `tiles build --force <zips>` and reviewed.
- `tests/test_k209_tile_layouts.py` checks every layout against `tests/fixtures/k209/district-codes.json` (codes only, 39 KB) and loads the K-04 fixtures through the daily loader. `apps/web/test/tileMaps.test.tsx` checks the Senate grid and the empty state.
