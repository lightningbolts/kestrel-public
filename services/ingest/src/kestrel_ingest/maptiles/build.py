"""Map tiles for the dashboards' MapLibre map (K-27, spec section 7 "Maps", decision 0082).

Two jobs in ingest.jobs, run on the worker server:

- `build_shape_tiles`: the state and district outlines from core.districts, one PMTiles file
  per layer (states, congress, upper, lower). `states`, with `state_points` (one point inside
  each state, for the bill bubbles), is the congressional districts merged per state, or the
  state's upper chamber where no congressional map is loaded. `congress`, `upper` and `lower`
  are the districts in effect today; a unicameral legislature is in both `upper` and `lower`.
  A feature carries only its id (the state abbreviation, or the district's uuid) and its
  chamber, so the page joins the figures from ml.dashboard_figures by id.
  Rebuilt only when the districts in effect change.
- `build_basemap`: the land, water, roads, borders and place names under the shapes, a United
  States extract of the Protomaps daily build of OpenStreetMap, plus the label glyphs. Rebuilt
  every BASEMAP_DAYS days, and at once when the stored extract stops short of BASEMAP_MAXZOOM.
  It goes to zoom 15, the zoom where Protomaps keeps every building and side street, so the map
  can zoom to street level and show building outlines (K-723, decision 0701).

Both write versioned files to the tiles store (the R2 bucket R2_TILES_BUCKET, or TILES_LOCAL_DIR
on a laptop) and then `current.json`, the manifest the page reads first, so a reader never sees a
half-written set. The map loads every tile, glyph and manifest from this store and nothing else.

The basemap is a derived map product, not a source record, so it does not go through
ingest.raw_objects (rule 3 covers payloads Kestrel parses into core).
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import tempfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import quote

from kestrel_ingest.jobs import Job, PermanentJobError

SHAPES_KIND = "build_shape_tiles"
BASEMAP_KIND = "build_basemap"
KINDS = (SHAPES_KIND, BASEMAP_KIND)
# A basemap extract downloads about 22 GB (zoom 15, December 2026); tippecanoe on every district
# in the country takes minutes. Either can outlast the default 30-minute lease.
LEASE = timedelta(hours=8)
MANIFEST = "current.json"
BASEMAP_DAYS = 30
# About 20 GB for the US at zoom 15, 2.1 GB at 12. The owner approved the R2 cost of zoom 15
# (about 40 GB with the previous copy) on 2026-12-09; a larger extract goes back to them.
BASEMAP_MAXZOOM = 15
SHAPES_MAXZOOM = 10
BUILDS_URL = "https://build-metadata.protomaps.dev/builds.json"
BUILD_URL = "https://build.protomaps.com/{key}"
FONT = "Noto Sans Regular"
# The font name has spaces, so the URL takes it quoted; the store keeps the plain name, which is
# the key MapLibre's quoted request for {fontstack} resolves to.
GLYPHS_URL = "https://protomaps.github.io/basemaps-assets/fonts/{font}/{range}.pbf"
# Latin, Latin Extended, Greek, Cyrillic and the punctuation blocks: every place name the US
# extract labels. MapLibre asks for a range only when a label needs one.
GLYPH_RANGES = [f"{n}-{n + 255}" for n in range(0, 8448, 256)]
REGION = Path(__file__).with_name("us_region.geojson")
IMMUTABLE = "public, max-age=31536000, immutable"
SHORT = "public, max-age=300"
ATTRIBUTION = "U.S. Census Bureau TIGER/Line"


class TileStore(Protocol):
    def put(self, key: str, path: Path, content_type: str, cache_control: str) -> None: ...
    def read_json(self, key: str) -> dict[str, Any] | None: ...
    def keys(self, prefix: str) -> list[str]: ...
    def delete(self, key: str) -> None: ...


class LocalTileStore:
    """A directory laid out like the bucket; the web app's dev route serves it."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def put(self, key: str, path: Path, content_type: str, cache_control: str) -> None:
        dest = self.root / key
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + ".part")
        shutil.copyfile(path, tmp)
        tmp.replace(dest)

    def read_json(self, key: str) -> dict[str, Any] | None:
        path = self.root / key
        if not path.exists():
            return None
        return json.loads(path.read_text())  # type: ignore[no-any-return]

    def keys(self, prefix: str) -> list[str]:
        base = self.root / prefix
        if not base.exists():
            return []
        return sorted(str(p.relative_to(self.root)) for p in base.rglob("*") if p.is_file())

    def delete(self, key: str) -> None:
        (self.root / key).unlink(missing_ok=True)


class R2TileStore:
    def __init__(self, bucket: Any) -> None:
        self.bucket = bucket  # kestrel_ingest.backup.s3.S3Bucket

    def put(self, key: str, path: Path, content_type: str, cache_control: str) -> None:
        self.bucket.put_file(key, path, content_type, cache_control=cache_control)

    def read_json(self, key: str) -> dict[str, Any] | None:
        if self.bucket.head(key) is None:
            return None
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "m.json"
            self.bucket.get_file(key, path)
            return json.loads(path.read_text())  # type: ignore[no-any-return]

    def keys(self, prefix: str) -> list[str]:
        return list(self.bucket.list(prefix))

    def delete(self, key: str) -> None:
        self.bucket.delete(key)


Runner = Callable[[list[str]], None]


def run_command(argv: list[str]) -> None:
    subprocess.run(argv, check=True)


class Fetcher(Protocol):
    def get(self, url: str) -> Any: ...  # kestrel_ingest.http.Response


# Districts in effect on a day (pass the day twice). us-upper has no districts. Only base
# districts are drawn: a New Hampshire floterial district overlaps the base districts it spans
# and would hide them (decision 0634).
_CURRENT = """
  select d.id, d.chamber_id, d.geom, c.kind, j.abbr, j.kind as jkind, d.code, d.valid_from,
         d.valid_to
    from core.districts d
    join core.chambers c on c.id = d.chamber_id
    join core.jurisdictions j on j.id = c.jurisdiction_id
   where d.valid_from <= %s::date and (d.valid_to is null or d.valid_to > %s::date)
     and d.kind = 'base'
"""


# Raised when the shape files change for the same districts, so the next run rebuilds them.
# 2: no per-feature minzoom, which made tippecanoe keep one feature per tile (decision 0082).
SHAPES_FORMAT = 2


def shapes_hash(conn: Any, today: date) -> str:
    """A fingerprint of the districts in effect (their ids, dates and outlines) and of the
    shape file format."""
    cur = conn.cursor()
    cur.execute(
        "select md5(coalesce(string_agg(id::text || ':' || valid_from || ':'"
        " || coalesce(valid_to::text, '') || ':' || md5(st_asbinary(geom)), ',' order by id),"
        f" '')) from ({_CURRENT}) cur",
        (today, today),
    )
    districts = str(cur.fetchone()[0])
    return hashlib.md5(f"{SHAPES_FORMAT}:{districts}".encode()).hexdigest()


def _feature(geometry: str, props: dict[str, str]) -> str:
    # No per-feature "tippecanoe" object: with a minzoom on each feature, tippecanoe 2.49 keeps
    # one feature per tile. A layer's first zoom is its file's -Z instead (LAYER_MINZOOM).
    head = json.dumps({"type": "Feature", "properties": props}, separators=(",", ":"))
    return head[:-1] + ',"geometry":' + geometry + "}"


# Layer name -> (where clause on the current districts, minimum zoom).
DISTRICT_LAYERS = {
    "congress": ("cur.chamber_id = 'us-lower'", 0),
    "upper": ("cur.jkind <> 'federal' and cur.kind in ('upper', 'unicameral')", 2),
    "lower": ("cur.jkind <> 'federal' and cur.kind in ('lower', 'unicameral')", 2),
}


def export_layers(conn: Any, today: date, out: Path) -> dict[str, Path]:
    """Write one GeoJSON-sequence file per layer and return them by layer name."""
    cur = conn.cursor()
    files: dict[str, Path] = {}
    for layer, (where, _) in DISTRICT_LAYERS.items():
        path = out / f"{layer}.geojsons"
        cur.execute(
            f"select cur.id::text, cur.chamber_id, st_asgeojson(cur.geom::geometry, 6)"
            f" from ({_CURRENT}) cur where {where} order by cur.chamber_id, cur.code",
            (today, today),
        )
        with path.open("w") as f:
            for did, chamber, geometry in cur.fetchall():
                f.write(_feature(geometry, {"id": did, "c": chamber}) + "\n")
        files[layer] = path
    # A state is its congressional districts merged; a state with no congressional map loaded
    # falls back to its upper (or only) chamber.
    cur.execute(
        f"""with cur as ({_CURRENT}),
          parts as (
            select lower(split_part(code, '-', 1)) as abbr, geom::geometry as g
              from cur where chamber_id = 'us-lower'
            union all
            select abbr, geom::geometry from cur
             where jkind <> 'federal' and kind in ('upper', 'unicameral')
               and abbr not in (select lower(split_part(code, '-', 1)) from cur
                                 where chamber_id = 'us-lower')),
          states as (select abbr, st_union(g) as g from parts group by abbr)
        select abbr, st_asgeojson(g, 6), st_asgeojson(st_pointonsurface(g), 6)
          from states order by abbr""",
        (today, today),
    )
    rows = cur.fetchall()
    files["states"] = out / "states.geojsons"
    files["state_points"] = out / "state_points.geojsons"
    with files["states"].open("w") as s, files["state_points"].open("w") as p:
        for abbr, geometry, point in rows:
            s.write(_feature(geometry, {"id": abbr}) + "\n")
            p.write(_feature(point, {"id": abbr}) + "\n")
    return files


# One PMTiles file per layer (spec section 7, "Tiles"); the states file also holds the points.
TILE_FILES = {
    "states": ("states", "state_points"),
    "congress": ("congress",),
    "upper": ("upper",),
    "lower": ("lower",),
}


# The first zoom of each layer; a file starts at the lowest of its layers.
LAYER_MINZOOM = {"states": 0, "state_points": 0} | {k: v[1] for k, v in DISTRICT_LAYERS.items()}


def tippecanoe_argv(files: dict[str, Path], layers: Iterable[str], output: Path) -> list[str]:
    argv = [
        "tippecanoe",
        "-o",
        str(output),
        "--force",
        "--quiet",
        f"-Z{min(LAYER_MINZOOM[layer] for layer in layers)}",
        f"-z{SHAPES_MAXZOOM}",
        # Every district stays at every zoom: the map shades each one by id, so none may be
        # dropped or merged into a neighbor.
        "--no-feature-limit",
        "--no-tile-size-limit",
        "--detect-shared-borders",
        "-r1",
        "--attribution",
        ATTRIBUTION,
    ]
    for layer in layers:
        argv += ["-L", f"{layer}:{files[layer]}"]
    return argv


@dataclass
class Context:
    conn: Any
    store: TileStore
    run: Runner
    fetcher: Fetcher
    now: Callable[[], datetime]


def _manifest(store: TileStore) -> dict[str, Any]:
    return store.read_json(MANIFEST) or {}


def _write_manifest(store: TileStore, manifest: dict[str, Any], work: Path) -> None:
    path = work / MANIFEST
    path.write_text(json.dumps(manifest, indent=2, sort_keys=True))
    store.put(MANIFEST, path, "application/json", SHORT)


def _prune(store: TileStore, prefix: str, keep: Iterable[str]) -> None:
    keep = set(keep)
    for key in store.keys(prefix):
        if key not in keep:
            store.delete(key)


def build_shapes(ctx: Context, job: Job) -> None:
    today = ctx.now().date()
    digest = shapes_hash(ctx.conn, today)
    ctx.conn.rollback()
    manifest = _manifest(ctx.store)
    old = manifest.get("shapes") or {}
    if old.get("hash") == digest:
        return
    with tempfile.TemporaryDirectory() as d:
        work = Path(d)
        files = export_layers(ctx.conn, today, work)
        ctx.conn.rollback()
        if files["states"].stat().st_size == 0:
            raise PermanentJobError("no districts in effect: load the TIGER shapes first")
        prefix = f"shapes/{digest[:16]}/"
        keys = {}
        for name, layers in TILE_FILES.items():
            output = work / f"{name}.pmtiles"
            ctx.run(tippecanoe_argv(files, layers, output))
            keys[name] = f"{prefix}{name}.pmtiles"
            ctx.store.put(keys[name], output, "application/vnd.pmtiles", IMMUTABLE)
        manifest = _manifest(ctx.store)
        previous = (manifest.get("shapes") or {}).get("layers") or {}
        manifest["shapes"] = {"layers": keys, "hash": digest, "built_at": ctx.now().isoformat()}
        _write_manifest(ctx.store, manifest, work)
    # Keep the file before this one: a page opened a minute ago still reads it.
    _prune(ctx.store, "shapes/", [*keys.values(), *previous.values()])


def latest_build(fetcher: Fetcher, now: datetime) -> str:
    """The newest Protomaps build uploaded at least a day ago (a newer one may be incomplete)."""
    builds = json.loads(fetcher.get(BUILDS_URL).body)
    ready = [
        b["key"]
        for b in builds
        if datetime.fromisoformat(b["uploaded"].replace("Z", "+00:00")) <= now - timedelta(days=1)
    ]
    if not ready:
        raise RuntimeError("no Protomaps build is a day old yet")
    return str(max(ready))


def extract_argv(build_key: str, output: Path) -> list[str]:
    return [
        "pmtiles",
        "extract",
        BUILD_URL.format(key=build_key),
        str(output),
        f"--region={REGION}",
        f"--maxzoom={BASEMAP_MAXZOOM}",
        # One connection, and large ranges: a few hundred requests for the whole extract.
        "--download-threads=1",
        "--overfetch=0.5",
        "--quiet",
    ]


def build_basemap(ctx: Context, job: Job) -> None:
    build_key = latest_build(ctx.fetcher, ctx.now())
    stamp = build_key.removesuffix(".pmtiles")
    with tempfile.TemporaryDirectory() as d:
        work = Path(d)
        glyph_prefix = f"fonts/{FONT}/"
        # Each missing range by its own key, so a run that failed partway fetches only the rest. An
        # error status raises before anything is stored, and the manifest waits for every range.
        stored = set(ctx.store.keys(glyph_prefix))
        for r in GLYPH_RANGES:
            glyph_key = f"{glyph_prefix}{r}.pbf"
            if glyph_key in stored:
                continue
            resp = ctx.fetcher.get(GLYPHS_URL.format(font=quote(FONT), range=r))
            if resp.status != 200:
                raise RuntimeError(f"glyph range {r}: HTTP {resp.status}")
            path = work / f"{r}.pbf"
            path.write_bytes(resp.body)
            ctx.store.put(glyph_key, path, "application/x-protobuf", IMMUTABLE)
        output = work / "basemap.pmtiles"
        ctx.run(extract_argv(build_key, output))
        key = f"basemap/{stamp}.pmtiles"
        ctx.store.put(key, output, "application/vnd.pmtiles", IMMUTABLE)
        manifest = _manifest(ctx.store)
        previous = (manifest.get("basemap") or {}).get("key")
        manifest["basemap"] = {
            "key": key,
            "build": stamp,
            "built_at": ctx.now().isoformat(),
            "maxzoom": BASEMAP_MAXZOOM,
        }
        manifest["glyphs"] = "fonts/{fontstack}/{range}.pbf"
        _write_manifest(ctx.store, manifest, work)
    _prune(ctx.store, "basemap/", [key, previous] if previous else [key])


def _enqueue(conn: Any, kind: str, payload: dict[str, Any]) -> bool:
    cur = conn.cursor()
    cur.execute(
        "insert into ingest.jobs (kind, payload, dedupe_key, max_attempts) values (%s, %s, %s, 3)"
        " on conflict (kind, dedupe_key) where dedupe_key is not null"
        " and status in ('pending', 'running') do nothing returning id",
        (kind, json.dumps(payload), kind),
    )
    added = cur.fetchone() is not None
    conn.commit()
    return added


def schedule(conn: Any, store: TileStore, now: datetime) -> list[str]:
    """Queue a shapes build when the districts changed, and a basemap build when it is old."""
    manifest = _manifest(store)
    queued = []
    digest = shapes_hash(conn, now.date())
    conn.rollback()
    if (manifest.get("shapes") or {}).get("hash") != digest:
        if _enqueue(conn, SHAPES_KIND, {"hash": digest}):
            queued.append(SHAPES_KIND)
    basemap = manifest.get("basemap") or {}
    built = basemap.get("built_at")
    # An extract made before K-723 has no maxzoom: it stops at 12.
    short = int(basemap.get("maxzoom") or 12) < BASEMAP_MAXZOOM
    if not built or short or datetime.fromisoformat(built) <= now - timedelta(days=BASEMAP_DAYS):
        if _enqueue(conn, BASEMAP_KIND, {}):
            queued.append(BASEMAP_KIND)
    return queued


def handlers(ctx: Context) -> dict[str, Callable[[Job], None]]:
    return {
        SHAPES_KIND: lambda job: build_shapes(ctx, job),
        BASEMAP_KIND: lambda job: build_basemap(ctx, job),
    }


def now_utc() -> datetime:
    return datetime.now(UTC)
