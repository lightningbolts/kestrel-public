# 0634 New Hampshire House floterial districts link their members

## Context

Production on 2026-12-06 held 382 sitting New Hampshire House members in `core.person_roles`
(`chamber_id = 'nh-lower'`, `end_date is null`). 327 had a `district_id` and 55 had none; every
linked one pointed at the 2026 map.

The Census TIGER SLDL file for New Hampshire carries 164 base House districts and no floterial
districts. A floterial district spans several base districts and elects its own members, so its
shape overlaps the base districts' shapes and the Census file leaves it out to keep the shapes
from overlapping. Open States labels 55 sitting members with one of the 39 floterial districts
(for example "Merrimack 29"), and `backfill.roles.resolve_district` only links a role to a row
already in `core.districts`. With no row, the role stayed null. The label is never a bare code
like "618": every current New Hampshire label is a county-and-number name, and "House District
618" is the web page's fallback for a missing name, not a source value (finding F18 is a web
display fix outside this task).

The official sources are free:

- NH GRANIT, the state's GIS office, publishes the 2022 House floterial boundaries as an ArcGIS
  layer (`APB_ElectoralDistricts/FeatureServer/9`). Its labels are the same county-and-number
  names Open States uses (`ME29`, `BE8`).
- RSA 662:5 (2022, 9:1) lists every House district and the number of representatives it elects.

## Decision

- A new `python -m kestrel_ingest.backfill nh-floterial` command fetches the RSA 662:5 page and
  the GRANIT layer as GeoJSON in NAD83, stores both payloads first (rule 3), and adds one
  `core.districts` row for each of the 39 floterial features. It runs after `tiger-sld`, because
  it joins the plan year and `valid_from` of the New Hampshire House map already stored.
- `core.districts.kind` (migration `k606_district_kind`) is `'base'` for every Census district and
  `'floterial'` for these 39 rows. It is `text` with a `CHECK` (rule 27), not an enum.
- A floterial row has `kind = 'floterial'`, `geoid` null, and `population` null. It has no Census
  GEOID, and a made-up one (`'33' || code`) would let `districts/blocks.py`, which selects
  districts by `left(geoid, 2) = statefp`, count the same census blocks into the floterial shape
  as well as its base districts. The block loader now also filters `kind = 'base'` so the intent
  does not depend on the null alone. A floterial row is never large enough to end a base plan:
  `chain_plans` considers only `kind = 'base'` rows with a state GEOID, and `upsert_district`
  clears any population on a floterial row.
- A district's code follows the TIGER SLDLST field: the county prefix times 100 plus the number
  (`629` for Merrimack 29, `008` for Belknap 8), so it cannot collide with a base district. Its
  name is the TIGER form, "New Hampshire State House District Merrimack 29". Its `seats` come
  from RSA 662:5; the floterial districts elect 58 seats in all.
- The address lookup keeps the first district for each chamber and district kind, base first, so a
  New Hampshire point returns its base and floterial House district. The finder's cookie may carry
  two codes of one kind, and `/reps` lists both districts' members (the heading names both). The
  vote map and the dashboards' district data join only `kind = 'base'` shapes, so a member whose
  district is floterial has no shape to shade. The PMTiles builder
  (`services/ingest/src/kestrel_ingest/maptiles/build.py`) also draws only `kind = 'base'`
  districts, so the shape tiles never put floterial outlines over the base districts.
- The shared `resolve_district` name matcher already turns "Merrimack 29" into the name key of
  "New Hampshire State House District Merrimack 29", so no matcher change is needed. A label
  with no district row still resolves to null and the import never guesses.

## Consequence

Offline, against the recorded real sources, all 39 labels resolve and all 382 current New
Hampshire House members link: the 327 base members stay as they were and all 55 floterial
members gain their district. The production counts move only after the next people import; a
backfill (`nh-floterial`, then `people --state nh`) runs through CI or the standing run approval,
not from this task.

`nh-floterial` is now in the `census-population-start` worker job after
`tiger-sld --year 2026 --state nh`, so the runbook that loads districts also loads the floterial
rows before it counts population. The web page's district name (F18) is a separate change.
