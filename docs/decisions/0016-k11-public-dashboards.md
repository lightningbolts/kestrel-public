# 0016 Public dashboards and the district map

- Date: 2026-11-20
- Task: K-11

## Context
K-11 builds the dashboards in spec section 7: the Washington dashboard, the Congress dashboard, and the district map. Pages must read only precomputed tables (AGENTS.md rule 25), and a worker job must fill those tables (rule 24). Every panel must show its as-of time and source, and every number must link to its bills. The spec leaves these points open:

- which schema holds the tables, and which role writes them;
- how a number keeps the bills behind it;
- which district map to draw: spec section 7 names TIGER shapes, but section 15 describes a tile map;
- what to do with panels that need data Kestrel does not load.

## Decision

### Where the tables live
- **The tables live in `ml`.** Spec section 7 calls dashboards "precomputed tables," and `ml` is the schema for derived rows. Its only writer is `kestrel_ml` (rule 2). The job is `kestrel_ml.dashboards` in `services/ml`. The web app reads the tables with `select` only.
- **The four tables** (Alembic revision `k11_public_dashboards`):
  - `ml.dashboard_panels`: one row per panel. It holds the session counted, `computed_at`, the sources with their as-of times, and `facts`, the words a panel states that are not counts, such as the majority party.
  - `ml.dashboard_figures`: one row per number. It holds the value and either `bill_ids` or, for a seat count, `person_ids`. The figure page at `/dashboards/figures/<id>` lists exactly those rows, so the count and the list always agree.
  - `ml.district_maps` and `ml.district_shapes`: the map outlines as SVG path data, and who holds each seat.
- **Figure ids are stable.** An id is the md5 of the figure's scope, panel, chamber, group, and measure, so a link stays the same from one refresh to the next.
- **`kestrel_ml` may read `ingest.runs`.** A panel's sources are the adapters whose runs last wrote its bills and members, plus votes (unity) and `census-tiger` (maps). Each source's as-of time is the finish time of its newest succeeded or partial run. This needed a new grant.

### When the job runs
- **Hourly, at 41 minutes past the hour.** Cron runs `python -m kestrel_ml.dashboards` through `infra/worker/run.sh` with `KESTREL_ML_DATABASE_URL`. An hourly run covers both the "nightly" and the "hourly in session" refresh with one entry. A full run on the loaded Washington and Congress data takes about 35 seconds.
- **Each dashboard and each map is replaced in one transaction.** A reader never sees half a refresh. An advisory lock makes a second copy of the job exit at once.
- **Outlines are redrawn only when needed:** when a map is missing, when its districts changed, when it is over 20 hours old, or when `--maps` is passed. Members and counts are recomputed on every run.

### The district map
- **The map is geographic: one per state chamber, and one per state for the U.S. House.** Spec section 7 names Census TIGER shapes for this dashboard. The section 15 tile map belongs to K-15, the vote pages, and K-15 builds it.
- **PostGIS draws the paths, not mapshaper or TopoJSON.** It projects longitude × cos(middle latitude), scales the longer side to 1,000 units, simplifies to half a unit with `ST_SimplifyPreserveTopology`, and writes `ST_AsSVG` relative paths. This adds no dependency, and the page draws plain `<path>` elements.
- **The map has two color modes:**
  - **Party** uses party colors. A district split between parties uses a hatch, and a vacant one uses the sunk color.
  - **Bills sponsored** uses four bins of the navy scale. With fewer than 20 bills behind it, the map is left unshaded and the table carries the counts. This follows the chart rule.
- **The table below the map carries every number as a link.**

### What a panel does not show
- **Trifecta status is not shown.** Kestrel does not load governors. The makeup panel says so and shows nothing in its place.
- **Party unity is on the Congress dashboard only,** as spec section 7 lists it. Each party's figure is the mean of its members' scores under the section 15 formula, over floor roll calls only. A second figure counts the roll calls where the party had a majority. Both link to the bills voted on. A number measured in roll calls links to their bills, since spec section 7 requires every number to link to bills.
- **Seat counts link to members, not bills.** No bills stand behind a seat. The figure page lists the members instead.
- **Top topics count `core.bill_topics` directly.** `ml.topic_trends` belongs to the ML work, which is deferred until after the pilot.
- **These items are not built:**
  - The national map waits for ten live states. `/dashboards` says so and shows nothing in its place.
  - The Representation and District shape (compactness) rows in spec section 7 are outside K-11's Build line. A compactness score has no bills to link to.
- **Edge caching is deferred.** The dashboard pages render on each request, like the other public pages (decision 0009). Each read is a few indexed lookups of precomputed rows. Caching at the edge can come once the pages are live.

## Consequence
- The web app runs no aggregate query for a dashboard. Opening a panel reads one panel row and its figures.
- A number cannot drift from its list, because both come from the same row.
- Adding a state means adding it to `DASHBOARDS` in `kestrel_ml/dashboards/refresh.py` and in `apps/web/lib/data/dashboards.ts`. Its district maps appear once its districts are loaded.
- The tests run the real job on a seed (`services/ml/tests/fixtures/dashboards_seed.sql`):
  - `services/ml/tests/test_dashboards.py` checks the counts.
  - `apps/web/test/dashboards.test.tsx` renders every panel and map and checks the as-of line, the links, and the absence of bare numbers.
  - Vitest's global setup copies the migrated database for the web test.
