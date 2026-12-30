# 0305 A roll call's District map draws district shapes

- Date: 2026-11-28
- Task: K-226 (District shapes on every roll call's District map)

## Context

The District map view on a roll call drew the K-209 tile grid: one equal tile per district. Readers asked for the real district shapes, which the dashboards already draw with MapLibre from the tile files on the tiles domain (decision 0082).

The tile grid placed each cast by `core.vote_casts.district_at_vote`, and it colored the cast by `party_at_vote`. Those columns are often empty. For example, every cast on U.S. House roll call 01a20158 is linked to a person, but none of them has a district.

## Decision

- **Shapes above, tiles below.** The view draws a MapLibre map of the chamber's shapes:
  - the `congress` layer for the U.S. House;
  - the `states` layer for the U.S. Senate;
  - `upper` or `lower` for a state chamber.

  The map fits the chamber's extent from `ml.district_maps`. The tile grid stays under the map in a closed disclosure ("Tile map, one tile per district, every seat reachable by keyboard"). The grid is the keyboard and screen-reader path to every seat. It is open, and it is the whole view, when WebGL or the tiles are not available or the map fails to load.
- **Colors.** Each shape is shaded in the seat chart's color groups (`lib/seats` `groupOf`) for Party and vote, Vote only, and Party only, so the shapes, the chart and the tile grid agree:
  - Party colors mean party only.
  - Aye and Nay use the vote colors.
  - A not-voting seat in Party and vote is paper edged in its party's color.
- **Splits.** A feature whose seats fall into more than one group is hatched in its two largest groups. Two cases arise: a multi-member district (New Hampshire, West Virginia) and a state whose two senators voted apart. This is the same way the dashboards hatch a split delegation. The legend names the hatch, and the hover note lists every member, their party and their vote.
- **Clicks.** A click opens the member in the side panel. On a feature with more than one member, a click lists them instead.
- **Where a cast goes.** A new query (`lib/data/voteMap.ts`) places each cast by the member's `core.person_roles` row in the vote's chamber whose date range holds the vote date. That row supplies the district and the party.
  - When the member has no such role, the cast's own `district_at_vote` and `party_at_vote` are the fallback.
  - When there is no party at all, the party letter Congress prints after an unlinked name is used ("Graham (R-SC)").
  - A senator's state comes from the role's seat label, or else from the printed name.
  - The district shape is the district with that code in the plan in effect on the vote date.
  - Seats the query cannot place are named under the map.
- **Index-bound.** The query runs through these indexes (rule 25): `vote_casts_vote`, the `person_roles` exclusion index on (person, chamber, date range), and `districts_chamber_id_plan_year_code_key`. EXPLAIN ANALYZE on production for a 384-cast New Hampshire House roll call: 15 ms, with no sequential scan.
- **Public route.** `/votes/<id>/map` returns the placed casts as JSON. It is public, like the vote page it serves, and goes through the shared cache tagged with the vote (decision 0036).

## Consequence

- The tiles hold only today's district plan. A roll call taken under an earlier plan cannot be shaded correctly. For such a vote, the note under the map says so and the tile grid still lists every seat.
- A cast placed by neither a role nor its own columns is left off the map and named in the note.
- The map adds one request per vote page view to the cached route. It also adds the tile reads the dashboards already make.
