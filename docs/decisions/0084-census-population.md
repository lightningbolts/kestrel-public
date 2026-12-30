# 0084 Census population by district

## Context

The Representation map mode and the `residents_per_seat` measure (decision 0082) need each district's population. Technical spec section 7 names "Census population files" as the source but not which file, and `core.districts.population` had no loader. The owner approved Census population data as a new source on 2026-11-23, and on 2026-11-24 approved TIGER and PL 94-171 for counting every loaded plan, including plans redrawn after the Census Bureau's own district tables. Decision 0083 is left for the K-76 typography and mobile work running at the same time.

On 2026-11-24 the owner also ruled that the displayed figure must be the Census Bureau's Vintage 2025 population estimate, not the 2020 count: a 2020 figure is six years old and misstates current representation. American Community Survey district tables are not to be the main figure.

The first version of this decision read the 119th Congressional District Summary File (CD119). That file covers only the 119th Congress and the 2024 state legislative plans. There is no file for the 120th Congress, and none for plans redrawn in 2025 and 2026, such as Mississippi's remedial maps. In a sample of Washington and Mississippi, 17 of Mississippi's 174 districts got no count.

## Decision

- **Displayed figure: the Vintage 2025 estimate.** Residents per seat uses `core.districts.population_estimate`, the Census Bureau's Vintage 2025 estimate for July 1, 2025, summed from 2020 blocks. `population` keeps the 2020 count as the baseline. The method is below under **Vintage 2025 estimate**.
- **Source.** Every count is summed from 2020 census blocks in the 2020 Census Redistricting Data (PL 94-171) on www2.census.gov.
  - There is one zip per state, D.C., and Puerto Rico: 52 in all, 1.33 GB. It is a free bulk file with no key (AGENTS.md rule 1).
  - Only the zip's geographic header is read: each block's POP100 count and internal point, and the state record's total. The files are Latin-1.
  - The keyed Census API is not used. American Community Survey estimates are not used: their district tables cover only the plans the Census Bureau tabulated, and they average five years.
  - The island areas (American Samoa, Guam, the Northern Mariana Islands, and the U.S. Virgin Islands) are not in PL 94-171, so their chambers get no figure.
- **Method.** Every district plan is drawn from whole 2020 census blocks, so each populated block falls in one district of each plan.
  - The blocks of a state are joined in PostGIS to every stored district of that state: each chamber and each plan year, upcoming plans included (decision 0085).
  - The district shapes are subdivided and indexed for the join.
  - Each district's count is the sum of its blocks.
- **Near misses.** TIGER moves boundary lines between vintages, so a block on an edge can have its 2020 internal point just outside the later shapes. A block in no district of a plan goes to that plan's nearest district within 1 km.
- **Checks.**
  - The blocks must add up to the state record, or the state is not loaded.
  - For each chamber and plan, the district counts must add up to the state total, or that plan is not written and the run logs it.
  - A block that falls inside two districts of one plan is logged.
- **Vintage 2025 estimate.** Three free bulk files from the Census Bureau's population estimates program (`programs-surveys/popest/datasets/2020-2025/`), fetched before the state zips, stored raw first, at 1 request per second with the Kestrel User-Agent:
  - `counties/totals/co-est2025-alldata.csv` (2.0 MB): states and counties, with the April 1, 2020 estimates base (ESTIMATESBASE2020) and POPESTIMATE2025.
  - `cities/totals/sub-est2025.csv` (7.1 MB, Latin-1): place parts within a county (summary level 157), minor civil divisions (061), and place parts within an MCD (071).
  - `puerto-rico/asrh/cc-est2025-agesex-72.csv` (250 KB): Puerto Rico's 78 municipios, which neither file above has. YEAR 1 is the April 1, 2020 base and YEAR 7 is July 1, 2025.
  - **Areas.** Each populated 2020 block gets the finest Vintage 2025 area that holds it and has an estimate. In the 20 states with minor civil divisions, a block in an estimated MCD gets the place part within that MCD (071), or else the rest of the MCD. Every other block gets the place part within its county (157), or else the rest of the county. In an MCD state that covers places outside every MCD, such as St. Louis and the New York City boroughs, and townships the Census Bureau does not estimate. "The rest" is the parent minus its named parts; it equals the file's own "Balance of" row (place 99990). A census designated place has no estimate, so its blocks count as the rest.
  - **Across county lines.** An MCD or place part that spans counties has one row per county under one code (Chicago has a Cook County row and an empty DuPage County row). The rows are added together, and an MCD's county is the one with most of its people.
  - **Ratio.** The block's 2020 count is multiplied by that area's POPESTIMATE2025 ÷ ESTIMATESBASE2020. The base, not the 2020 count, is the denominator: the base adds the Census Bureau's corrections since the count, and it is what the estimate grows from.
  - **Places across a county line.** The owner's brief asked that a sub-county area crossing a county line fall back to the county ratio. Kestrel reads the place parts (157 and 071) instead of whole places (162), and a part never crosses a county line, so no fallback is needed for that case. An area with no base, a base of 0, or a rest whose base or estimate falls below 0 uses its parent's ratio: the MCD, then the county.
  - **Counties.** The block estimates are scaled within each county to the county's Vintage 2025 estimate, and the counties add to the state. Connecticut's Vintage 2025 counties are its nine planning regions (county codes 110 to 190), which the 2020 blocks do not carry; a Connecticut block's county is found through its county subdivision, whose code is unique within the state.
  - **Rounding.** Each district sums its blocks' fractional estimates. Each plan is rounded by largest remainder, so its districts add exactly to the state's Vintage 2025 total; a plan whose fractions miss the state by more than 1 is logged.
  - **Stored.** Migration 0019 adds `population_estimate`, `population_estimate_date` (2025-07-01), and `population_estimate_raw_object_id` (the county estimates file). A run with no estimates files writes the 2020 counts, logs each state, and keeps any estimate already stored.
  - **Wording.** The figure says it is an estimate and gives its date, and the source line cites "the Census Bureau Vintage 2025 population estimates, by 2020 census block". The words are Gemini 4 Neon's, applied as written.
- **Cross-check, kept and not written.** `census-population-check --congress 119` reads CD119 (52 zips, 2.55 GB) and compares it with the stored block sums. It writes nothing but its run log.
  - A district is compared only when its chamber, its GEOID, and its area match the CD119 record. ST_Area of the stored shape must be within 0.1% of the record's land plus water area. That leaves out districts redrawn since CD119.
  - Small differences are expected where a later TIGER vintage moved a boundary across a block's internal point. A gap over 1.5%, or a matched district with no stored count, is logged.
  - The check does not run on the worker; run it on a lab database when the method changes.
- **Writes.** The loader writes `core` as the normalizer role, as the TIGER loader does (rule 2).
  - It stores each payload in R2 with an `ingest.raw_objects` row before parsing (rule 3).
  - Migration 0018 adds `core.districts.population_raw_object_id`, which records the payload each count came from.
  - A count that is already stored is not written again, so a second run writes nothing.
  - The run writes no events (rule 5).
- **Running it.** `python -m kestrel_ingest.backfill census-population [--state wa]` is one `census-population` backfill run. It imports each state's zip as soon as it is fetched, so it holds one zip in memory at a time.
  - It runs once on the worker server through the `worker-job` workflow (`census-population-start`, then `census-population-status`) after merge.
  - It needs the districts loaded first. After any new TIGER plan, run it again with `--offline`, which reuses the stored zips with no new crawl.
- **Citation.** A legislature's summary panel cites `census-population` once it shows a residents-per-seat figure.

## All-state dry run (2026-11-24, archbox lab database)

The run loaded TIGER CD119 (2025), CD120 (2026), and the TIGER 2026 SLD plans, then PL 94-171 for the 50 states, D.C., and Puerto Rico: 5,806,512 populated blocks.

- **Plans.** Of 214 plans, 206 were counted, and each one summed exactly to its state's 2020 count. The other 8 are the island areas' two congressional plans each, which have no PL file.
- **Districts.** Of 7,713 districts, 7,705 have a count. The 8 without one are the island areas' districts.
- **Near misses.** One New Mexico block of 17 people was outside every district in all four of its plans, so it was assigned 4 times.
- **Second run.** A second run wrote nothing.
- **Cross-check.** The CD119 cross-check compared 7,234 districts whose shapes match:
  - 6,913 are exact.
  - 321 differ by at most 1.08%. The largest gaps are a Minnesota House district (1.08%), a Wyoming House district (1.01%), two Louisiana House districts (0.75%), and a West Virginia House district (0.65%).
  - 12,516 people in all are placed differently than CD119 places them, out of 331 million.
  - 471 districts were skipped as redrawn since CD119.
- **Encoding.** Six states (Arizona, California, Colorado, New Mexico, Puerto Rico, and Texas) first failed on UTF-8. Their files carry Latin-1 place names.

## Vintage 2025 dry run (2026-11-24, archbox lab database)

The same lab database, after migration 0019: the three estimates files fetched (9.8 MB), then `census-population --offline` twice over the stored PL zips.

- **2020 counts unchanged.** All 7,713 districts' `population` values were compared before and after: none changed, and the 7,705 counted districts still sum exactly to their state's 2020 count in every plan.
- **Estimates.** 7,705 districts got a Vintage 2025 estimate dated 2025-07-01. In all 206 plans with blocks, the districts add exactly to the Census Bureau's Vintage 2025 state estimate, for all 50 states, D.C., and Puerto Rico. The 8 island-area plans have neither.
- **Areas used,** of 5,806,512 populated blocks: 2,842,427 a place part of an MCD or county; 2,658,662 the rest of an MCD or county; 191,752 a place outside every MCD in an MCD state; 109,549 the rest of a county outside every estimated MCD; 378 a whole MCD whose places cover it; 3,744 the county ratio. The last are Kentucky blocks (246,161 people) in counties whose estimated places cover the whole county, so no rest is left. No block was without a county.
- **First pass.** A first run keyed MCDs by code alone. It sent 348,696 blocks to the county ratio, among them all of New York City, St. Louis, and Chicago (whose empty DuPage County row replaced its Cook County row). The method above fixes that, and the second pass changed 1,378 district estimates.
- **Second run.** A second run wrote nothing.
- **Largest changes.** The largest district change from 2020 to 2025 in each chamber is in the pull request description. The biggest gains are in Arkansas (+39.1%, House District 14), Texas (+34.8%, House District 4), and North Carolina (+33.0%, House District 17).

## Consequence

- Every state and plan has residents per seat from the Vintage 2025 estimate, including redrawn plans and the 120th Congress plan before it takes effect.
- When the Census Bureau publishes Vintage 2026, the URLs and the column names change (`popest/datasets/2020-2026/`, POPESTIMATE2026), and the estimate date with them: a one-line change in `estimates.py` and a new run.
- The island areas have no Vintage 2025 estimate in these files, as they have no PL 94-171 file, so their chambers still get no figure.
- R2 holds about 1.3 GB more of raw payloads, or 3.9 GB if the cross-check is run against production storage, which it need not be.
