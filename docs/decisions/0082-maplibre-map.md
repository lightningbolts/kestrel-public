# 0082 MapLibre map

## Context

K-27 replaces the SVG tile map on `/dashboards` and the SVG district maps with one MapLibre GL map, as technical spec section 7 "Maps" and the design spec "Geographic map" describe (decision 0033 chose MapLibre and PMTiles). Several points were left open by the spec.

## Decision

### Tiles

- **One tile host.** Every file the map loads (basemap, district shapes, glyphs, and the manifest `current.json`) comes from `TILES_URL`, a custom domain on the R2 bucket. In production that is `https://tiles.joinclick.co`, set in `apps/web/wrangler.jsonc`. The tile job writes to `R2_TILES_BUCKET`, or to `kestrel-tiles` when that is unset. The bucket name is not a secret, so the worker server needs no new setting, and `TILES_LOCAL_DIR` still overrides both for local work. The bucket needs a CORS rule that allows GET and HEAD with a `Range` header from the site, because PMTiles reads byte ranges. The style has no sprite, since the map draws no icons. A test checks that every URL a style can fetch starts with the tiles host. With no `TILES_URL`, the map is off and the page shows the table.
- **Tile job.** `python -m kestrel_ingest.maptiles` runs daily from cron on the worker server and queues two `ingest.jobs` kinds:
  - **Shapes.** Exports the current `core.districts` as newline-delimited GeoJSON, one layer each for states, congress, upper and lower. The states layer is the merged congressional districts, or the one chamber for a state without a congressional map, plus a point per state for bubbles. `tippecanoe` builds one PMTiles file per layer. A feature carries only its id, and its chamber for district layers. The build runs only when the export's hash changes.
  - **Basemap.** Runs every 30 days. It uses `pmtiles extract` to take the US region of the newest Protomaps daily build that is at least a day old, since a newer one may still be uploading. It runs single-threaded, up to zoom 12. The Noto Sans glyph ranges are copied beside it once.
  - **Versions.** Each build writes new versioned keys and then the manifest. Pruning keeps the previous version, so a page that is already open keeps working.
- **The basemap is not a source.** It is a map background, and no figure or event comes from it. So it is not stored in `ingest.raw_objects`, and the free-data rule holds, because Protomaps builds are free public files with no key. The district shapes come from `core.districts`, which K-15 already loads from TIGER/Line. The map credits "U.S. Census Bureau TIGER/Line" and "© OpenStreetMap contributors".

### Figures

- **New measures.** Migration 0017 adds four measures to `ml.dashboard_figures`: `missed_rate`, `cosponsor_bipartisan`, `polsby_popper` and `residents_per_seat`. The hourly dashboard job computes them.
  - **District scores.** Party unity, missed votes and bipartisan cosponsorship are pooled over each district's members.
  - **Shape.** Polsby–Popper comes from the district geometry.
- **The 20-bill rule.**
  - A rate shades a district only when the district has 20 bills or votes behind it.
  - A count shades only when the map as a whole has 20 bills.
  - District shape is a measure of geometry, not bills, so it always shades.
  - A district below the line shows in the legend as not shaded, and its figure still appears in the table.
- **Representation waits.** Residents per seat needs Census population, which is a new source and needs the owner's approval. Until it is loaded, the mode shades nothing, the panel and table say "not loaded", and the measure exists so that nothing changes later except the job.
- **The SVG outlines are gone.** `ml.district_maps` and `ml.district_shapes` drop their SVG paths and viewBox, and keep a bounding box for each map and district. `ml.district_shapes.figures` holds each district's figure ids by overlay.

### Interface

- **Bins from live states only.** The state-mode bins and totals count only legislatures whose sources are current. A state past its freshness target is drawn with a dashed outline and marked "Not current" in its panel.
- **No reloads on a mode change.** Changing the mode, layer, overlay or score changes the map in the browser and updates the address with `replaceState`, so the view can be shared and the page does not reload. The table under the map is rendered on the server from the same address.
  - **Layer route.** The district layers' figures come from a public JSON route, `/dashboards/layers/[layer]`, which is a shared cached read.
- **The table covers everything.**
  - The figures table under the national map lists every figure each mode shades.
  - The seats-by-party table moved into a `<details>` under it.
  - Each district map page has a table of every district with all five overlay figures.
  - With WebGL off, with no tiles, or after a load error, the map area says so and the tables carry the page.
- **Gestures.** The map uses cooperative gestures, so scrolling the page on a phone does not pan the map. Rotation is off.
- **`figureHref` moved.** It now lives in `lib/figureHref.ts`, because the map is a client component and `lib/data/dashboards.ts` imports the database driver.
- **Local development.** `next dev` reads Hyperdrive's local connection string from Wrangler. To point it at another database, set `CLOUDFLARE_HYPERDRIVE_LOCAL_CONNECTION_STRING_HYPERDRIVE_WEB`.

## Consequence

- The map loads nothing from a third-party host, and the tile job builds again only when the districts change.
- `maplibre-gl` (over 1 MB) and `pmtiles` are new web dependencies and are named in the pull request for approval.
- The bucket `kestrel-tiles`, its domain and CORS rule, and the worker server's R2 key access were set up on 2026-11-23.
- Representation shades once Census population is approved and loaded.
