# 0655 Load a national district layer in parts, with a longer ceiling for its reads

- Date: 2026-12-07
- Task: K-643. Builds on decision 0500 (a 2 s ceiling on every web statement).

## Context

A national state layer (`/dashboards/layers/upper` or `lower`) is about 5,000 districts, each
with its members and its figures, about 5 MB. Read as one statement it ran past the 2 s statement
ceiling under load: the database finished in under 0.4 s, but the statement stays open while its
rows cross Hyperdrive to the Worker. Every fresh read of those layers failed with a 503, so the
national map's state house and senate districts did not load.

The first fix read the districts in batches of whole maps of at most 750 rows (PR 703). Under load
the rows crossed at as little as 0.4 MB/s and a 750-row batch took 1.9 s in production
(`pg_stat_statements`, 2026-12-07), so the house layer still failed. The owner decided that the
2 s ceiling need not be a strict limit for the dashboards, as long as the reader sees the
districts load progressively.

## Decision

1. **Batches.** A layer is cut into parts: batches of whole maps of at most 250 base districts
   (about 250 KB), in the order the maps are listed (by name, then key). A map is never split, so
   a part can pass 250 by one map's districts. A layer with no maps has one empty part.
2. **A longer ceiling for these reads only.** `layerData` and `layerPart`
   (`apps/web/lib/data/dashboards.ts`) set `set local statement_timeout = '10s'`
   (`LAYER_STATEMENT_TIMEOUT`) in their own transaction, as search and phrase search do. The
   global 2 s ceiling (`STATEMENT_TIMEOUT`) and every other read are unchanged, and a district
   map's own page keeps the 2 s ceiling.
3. **Parts on the route.** `GET /dashboards/layers/<layer>?part=<n>` returns part `n` (from 0):
   its maps and their districts, with `part`, `parts` (the part count), and `mapCount` (the
   layer's maps). Each part is its own shared cache entry (`["map-layer", layer, type?, "part",
   n]`). A part past the last, or one that is not 0 to 999, is a 404. With no `part` the route
   returns the whole layer, the parts joined in order, so existing callers keep working.
4. **The map loads the parts.** When the reader opens the Districts view on the national map
   (public dashboards and the workspace Insights map, both `KestrelMap`), it fetches part 0, then
   the rest three at a time (`lib/map/layerParts.ts`). Each part's districts are drawn as the part
   arrives. A status over the map's top says "Loading districts: 18 of 52 legislatures." Before
   the first part it says "Loading districts." in the middle of the empty map, as before. A part
   that fails is named ("Part 3 of 21 did not load.") with a Try again button that fetches only
   the failed parts; the parts in stay on the map. When every part is in, the status goes away.
5. **Nothing moves.** The status floats over the map frame, which keeps its height. The list of
   maps with no figure under the map waits for the whole layer, so it does not grow, and push the
   page down, part by part.

## Consequence

A state layer is about 20 parts, each three statements (its maps, their feed checks, and their
districts) plus one light count of the layer's maps. The whole-layer address runs every part in
one request, so it can take several seconds on a fresh read; the map no longer uses it. The parts
are recounted at most daily, so two parts read either side of a recount could disagree: the map
takes each map once, from the first part that has it. A map with more than 250 base districts is
a part of its own; the largest today, Pennsylvania's House, has 203.
