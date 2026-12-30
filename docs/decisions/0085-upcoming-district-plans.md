# 0085 Upcoming district plans

- Date: 2026-11-24
- Task: K-77 follow-up

## Context

TIGER2026 publishes the congressional districts of the 120th Congress (`tl_2026_<fips>_cd120.zip`). Under decision 0005 that plan takes effect on 2027-01-03, the first day of the 120th Congress. `tiger-cd --year 2026 --congress 120` loads it now and closes the 119th plan on the day before: its `valid_to` is set to 2027-01-03, which is exclusive. So for about six weeks the database holds a plan that is not in force yet. The spec does not say whether the map or the district finder should show a plan before it takes effect.

## Decision

- **Every read of "the current districts" picks the plan in effect on a date** (`valid_from <= day and (valid_to is null or valid_to > day)`), normally today. None of them treats `valid_to is null` as current, because the newest plan can still be upcoming.
  - The following reads already did this: the district finder (`districts/lookup.py`, `apps/web/lib/data/districts.ts`), the map tiles build (`maptiles/build.py`), the dashboard maps and the residents-per-seat figure (`kestrel_ml.dashboards`), the vote page's district tiles, and the role backfill.
  - Two reads used `valid_to is null` and now pick by date. The first is the tile layout loader (`districts/tiles.py`, new `districts_in_effect`). The second is the Washington roster's role district (`adapters/wa_wslws/roster.py`), which uses the plan in effect when the role starts.
- **The map, the finder, the directory, and the dashboards do not preview an upcoming plan.** They show the 119th districts through 2027-01-02 and the 120th districts from 2027-01-03. Adding a preview would be new interface, which the design spec does not describe.
- **Population is counted for every loaded plan,** upcoming ones included (decision 0084). The 120th plan's residents-per-seat figure is ready on its first day.
- `test_plan_boundary.py` loads the WA-7 and WA-9 records of the real `tl_2026_53_cd120.zip` on top of the K-04 fixtures. It checks the plan dates, the finder, the tile query, and the map tiles fingerprint on 2027-01-02 and 2027-01-03.

## Consequence

- The 120th plan can be loaded in production any time before 2027-01-03, and nothing changes for users until that day. The `census-population-start` worker job loads it (`tiger-cd --year 2026 --congress 120`) just before it counts population, so one dispatch after merge does both. On that day the map tiles fingerprint changes, so the next map tiles build redraws the House map.
- Any new read of current districts must take a date. A review should reject `valid_to is null` used to mean "current".
