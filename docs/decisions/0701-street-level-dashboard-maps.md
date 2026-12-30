# 0701: Dashboard maps zoom to street level with building outlines

## Context

The owner asked to let readers zoom the dashboard maps all the way to street level and see building outlines. The maps (`/dashboards`, the district map pages, and the workspace dashboard's states and district maps) stopped at zoom 12, or 11 for the workspace district map. Their basemap is the United States extract of the Protomaps daily build that the tile job stores on R2 (decision 0082). That extract was cut at zoom 12 (2.1 GB).

Protomaps has a `buildings` layer from zoom 11 to 15, but it keeps only a few large buildings below 15. On one Washington, DC tile, zoom 12 had 5 buildings, zoom 14 had 35, and zoom 15 had 404. Side streets (`minor_road`) appear in number only at 14 and 15. So building outlines need the zoom-15 tiles. A dry run of `pmtiles extract` on the 2026-12-08 build gave these sizes: 2.1 GB at zoom 12, 9.7 GB at 14, and 20 GB at 15.

Three options went to the owner:
- (A) zoom 15 on R2;
- (B) zoom 14 only, where buildings are patchy;
- (C) street tiles from OpenFreeMap, which costs nothing but adds a third-party tile host and goes against decision 0082.

## Decision

- **Owner approval (2026-12-09).** The owner chose option A: the self-hosted extract goes to zoom 15. The approval covers about 20 GB per extract, about 40 GB with the previous copy that pruning keeps, and about $0.30 to $0.60 a month more in R2 storage. A larger extract, or any other cost, goes back to the owner.
- **Tile job.**
  - `BASEMAP_MAXZOOM` is 15, and the lease is 8 hours.
  - The manifest's `basemap` entry records its `maxzoom`. The schedule rebuilds at once when the stored extract stops short of `BASEMAP_MAXZOOM`. An extract without the field counts as zoom 12. So the first run after deploy builds the street-level extract without waiting 30 days.
- **Multipart upload.** A file over 5 GiB, the single-PUT limit, goes up in parts (`S3Bucket.put_file`). Each part is 128 MiB and is tried up to 3 times. If any part fails, the upload is aborted, so no partial object or orphaned parts stay in the bucket.
- **Map.**
  - Every dashboard map can zoom to 18 (`STREET_MAXZOOM`). MapLibre draws the zoom-15 tiles larger past 15. The vote maps keep 12.
  - New layers, under the shapes' fills:
    - side streets from zoom 12;
    - buildings from zoom 14, which fade in by 15. They use `--map-building` and `--map-building-line`, which have light and dark values.
  - Above the fills:
    - building outlines from zoom 15 in the edge color, the color that parts adjacent fills, at 70% opacity;
    - street names from zoom 14.
  - The fills thin to half strength at zoom 15, so the streets and buildings read under them, while the shading still marks each district.
- **No new database work.** The basemap is static tiles from R2. The figures still come from the same precomputed reads (rule 25), and zooming fetches only tiles.

## Consequence

- R2 holds about 40 GB of basemap instead of about 4 GB.
- Each monthly rebuild downloads about 22 GB to the worker server, which had 66 GB free on 2026-12-09.
- Street-level tiles are fetched only when a reader zooms in.
- The one-host rule of decision 0082 holds.
