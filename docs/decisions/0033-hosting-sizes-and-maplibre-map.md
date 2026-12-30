# 0033 Hosting sizes and the MapLibre map

- Date: 2026-11-21
- Task: none (spec update before K-27)

## Context
Two parts of the spec no longer matched reality.

- **Hosting.** Sections 3 and 14 planned a Large Supabase compute size (about $110 a month) on Postgres 16, and they did not size the worker server. The project actually runs Postgres 17 on Micro compute. The Azure worker server has 2 vCPU, 8 GB RAM, and a 128 GiB disk. Section 14's "leaner option" (self-hosted Postgres) gave no conditions for when to take it.
- **Maps.** The old StatePulse dashboard map, built on MapLibre GL, had nine state modes and three nationwide district layers with overlays, plus pan, zoom, popups, an address pin, and light and dark basemaps. Kestrel draws one flat PostGIS SVG per state chamber with two modes (decision 0016), and its national map waits for ten live states. The owner wants parity. StatePulse took its basemap from Carto's hosted tiles. That is a third-party host at run time, and Carto's free basemaps are not licensed for commercial use.

## Decision
- **Database:** Supabase Micro for the pilot. Section 14 now gives the steps up within Supabase, and the six conditions that must all hold before Postgres moves onto the Azure server (Medium-or-larger need, 4 GB free RAM, disk headroom, point-in-time recovery, a Cloudflare Tunnel for Hyperdrive, and the K-25 check on the self-hosted image).
- **Budget:** about $50 a month instead of $150.
- **Map:** full StatePulse parity, specified in section 7 under "Maps":
  - The nine state modes and the three district layers with Party, Bills sponsored, Legislator score, and District shape overlays.
  - Every StatePulse mode is mapped onto Kestrel data and the design rules: party colors only for party, the `--s` scale for everything else, figure links, the 20-bill rule, and a table below the map.
  - StatePulse's "Voting power" becomes the spec's existing Representation measure. "Bill velocity" becomes "Time to passage" and uses the median.
- **Tiles:** self-hosted PMTiles in R2.
  - The basemap is a United States Protomaps (OpenStreetMap) extract to zoom 12.
  - District and state layers are built by a worker job with `tippecanoe` from `core.districts`.
  - Tiles carry only ids. Figures are joined in the browser from precomputed rows.
- **National map before ten live states:** it now ships. Each state shows its as-of time, a state past its freshness target is marked "Not current", and mode totals count only states with a live source. This replaces the K-11 rule that the national map waits for ten live states.
- **True shapes:** section 15's "later" true-shape view (mapshaper and TopoJSON) is replaced by the section 7 map.

## Consequence
- Sections 3, 7, 14, and 15 of the technical spec and the design spec's map components change. Decision 0016's SVG maps stay as the table-only fallback source until K-27 replaces them.
- K-27 adds `maplibre-gl` and `pmtiles` to `apps/web`. Both are BSD-3, but `maplibre-gl` is over 1 MB, so AGENTS.md section 7 requires the K-27 pull request to name it for approval.
- K-27 adds `tippecanoe` and the `pmtiles` CLI (both BSD) to the worker image. They are not in any Kestrel lockfile.
- The map shows "© OpenStreetMap contributors" (ODbL).
- The tile files are R2 objects, not repo files, so the 1 MB file check is unaffected.
- No run-time third-party tile host. Carto is ruled out.
- Moving Postgres off Supabase is a recorded decision for later, not a default.
