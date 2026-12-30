"""The map tile jobs (K-27, decision 0082): the layers exported from core.districts, the rebuild
only on change, the manifest, the pruning, and the basemap build. tippecanoe, pmtiles and the
network are stubs; the database is a scratch copy of the migrated one."""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.jobs import Job, run_pending
from kestrel_ingest.maptiles import build as tiles

from scripts.testing import scratch_db as scratch_dbs

HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
DB = os.environ.get("KESTREL_DB_NAME", "kestrel")
NOW = datetime(2026, 11, 23, 12, tzinfo=UTC)


def admin(database: str, sql: str, params: tuple[Any, ...] = ()) -> None:
    conn = pg8000.dbapi.connect(host=HOST, database=database, user="kestrel", password="kestrel")
    try:
        conn.autocommit = True
        conn.cursor().execute(sql, params)
    finally:
        conn.close()


def square(x: float, y: float) -> str:
    return (
        f"st_geogfromtext('MULTIPOLYGON((({x} {y},{x + 1} {y},{x + 1} {y + 1},{x} {y + 1},"
        f"{x} {y})))')"
    )


@pytest.fixture
def db() -> Iterator[str]:
    name = f"{DB}_t{uuid.uuid4().hex[:8]}"
    admin("postgres", f'create database "{name}" template "{DB}"')
    try:
        for jid, abbr, kind in [
            ("ocd-jurisdiction/country:us/government", "us", "federal"),
            ("ocd-jurisdiction/country:us/state:wa/government", "wa", "state"),
            ("ocd-jurisdiction/country:us/state:ne/government", "ne", "state"),
        ]:
            admin(
                name,
                "insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)"
                " values (%s, %s, %s, %s, 'America/Chicago', 'Legislature')",
                (jid, kind, abbr, abbr),
            )
        for cid, jur, kind in [
            ("us-lower", "us", "lower"),
            ("wa-upper", "wa", "upper"),
            ("wa-lower", "wa", "lower"),
            ("ne-legislature", "ne", "unicameral"),
        ]:
            jid = (
                "ocd-jurisdiction/country:us/government"
                if jur == "us"
                else f"ocd-jurisdiction/country:us/state:{jur}/government"
            )
            admin(
                name,
                "insert into core.chambers (id, jurisdiction_id, kind, name, member_title)"
                " values (%s, %s, %s, %s, 'Member')",
                (cid, jid, kind, cid),
            )
        yield name
    finally:
        scratch_dbs.release(name)


def add_district(db: str, chamber: str, code: str, x: float, valid_to: str | None = None) -> None:
    admin(
        db,
        "insert into core.districts (chamber_id, plan_year, valid_from, valid_to, code, name,"
        f" geom, centroid) values (%s, 2022, '2023-01-01', %s, %s, %s, {square(x, 0)},"
        f" st_centroid({square(x, 0)}))",
        (chamber, valid_to, code, f"District {code}"),
    )


def seed(db: str) -> None:
    # Washington has a congressional map; Nebraska does not, so its state outline comes from its
    # one chamber. One Washington district has an old map that ended.
    add_district(db, "us-lower", "WA-1", 0)
    add_district(db, "us-lower", "WA-2", 1)
    add_district(db, "wa-upper", "1", 0)
    add_district(db, "wa-upper", "2", 1)
    add_district(db, "wa-lower", "1", 0)
    add_district(db, "wa-lower", "9", 5, valid_to="2024-01-01")
    add_district(db, "ne-legislature", "1", 10)


@pytest.fixture
def conn(db: str) -> Iterator[Any]:
    c = pg8000.dbapi.connect(
        host=HOST, database=db, user="kestrel_normalizer", password="kestrel_normalizer"
    )
    try:
        yield c
    finally:
        c.close()


def read_layer(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_export_layers(db: str, conn: Any, tmp_path: Path) -> None:
    seed(db)
    files = tiles.export_layers(conn, date(2026, 11, 23), tmp_path)
    chambers = {
        layer: sorted(f["properties"]["c"] for f in read_layer(files[layer]))
        for layer in ("congress", "upper", "lower")
    }
    assert chambers == {
        "congress": ["us-lower", "us-lower"],
        "upper": ["ne-legislature", "wa-upper", "wa-upper"],
        # The ended map is left out; the unicameral legislature is in both layers.
        "lower": ["ne-legislature", "wa-lower"],
    }
    states = read_layer(files["states"])
    assert [f["properties"] for f in states] == [{"id": "ne"}, {"id": "wa"}]
    # Washington is its two congressional districts merged into one outline.
    assert states[1]["geometry"]["type"] == "Polygon"
    points = read_layer(files["state_points"])
    assert [p["geometry"]["type"] for p in points] == ["Point", "Point"]
    first = read_layer(files["congress"])[0]
    assert set(first["properties"]) == {"id", "c"}
    uuid.UUID(first["properties"]["id"])
    # A per-feature minzoom makes tippecanoe keep one feature per tile; the file's -Z sets it.
    assert "tippecanoe" not in first


@dataclass
class FakeRunner:
    calls: list[list[str]] = field(default_factory=list)

    def __call__(self, argv: list[str]) -> None:
        self.calls.append(argv)
        out = Path(argv[argv.index("-o") + 1]) if argv[0] == "tippecanoe" else Path(argv[3])
        out.write_bytes(b"PMTiles" + str(len(self.calls)).encode())


@dataclass
class FakeResponse:
    body: bytes
    status: int = 200


@dataclass
class FakeFetcher:
    builds: list[dict[str, str]]
    urls: list[str] = field(default_factory=list)
    # Glyph requests that fail: an int is that HTTP status, an exception is raised (a dropped link).
    failures: dict[int, int | Exception] = field(default_factory=dict)

    def get(self, url: str) -> FakeResponse:
        self.urls.append(url)
        if url == tiles.BUILDS_URL:
            return FakeResponse(json.dumps(self.builds).encode())
        failure = self.failures.pop(sum("/fonts/" in u for u in self.urls), None)
        if isinstance(failure, Exception):
            raise failure
        if failure is not None:
            return FakeResponse(b"<html>unavailable</html>", failure)
        return FakeResponse(b"glyphs")


def context(conn: Any, root: Path, fetcher: Any = None) -> tuple[tiles.Context, FakeRunner]:
    runner = FakeRunner()
    store = tiles.LocalTileStore(root)
    return tiles.Context(conn, store, runner, fetcher, lambda: NOW), runner


def job(kind: str) -> Job:
    return Job(1, kind, {}, 1, 3)


def test_shapes_rebuild_only_on_change(db: str, conn: Any, tmp_path: Path) -> None:
    seed(db)
    ctx, runner = context(conn, tmp_path)
    tiles.build_shapes(ctx, job(tiles.SHAPES_KIND))

    def current() -> dict[str, str]:
        return json.loads((tmp_path / "current.json").read_text())["shapes"]["layers"]  # type: ignore[no-any-return]

    first = current()
    assert sorted(first) == ["congress", "lower", "states", "upper"]
    assert (tmp_path / first["states"]).read_bytes().startswith(b"PMTiles")
    layers = [[a[i + 1].split(":")[0] for i, x in enumerate(a) if x == "-L"] for a in runner.calls]
    assert layers == [["states", "state_points"], ["congress"], ["upper"], ["lower"]]
    # Each file starts at its layers' first zoom (no per-feature minzoom).
    assert [[x for x in a if x.startswith("-Z")] for a in runner.calls] == [
        ["-Z0"],
        ["-Z0"],
        ["-Z2"],
        ["-Z2"],
    ]
    # Nothing changed: no new build.
    tiles.build_shapes(ctx, job(tiles.SHAPES_KIND))
    assert len(runner.calls) == 4
    # A new shape file format rebuilds the same districts.
    format_hash = tiles.shapes_hash(conn, NOW.date())
    tiles.SHAPES_FORMAT += 1
    try:
        assert tiles.shapes_hash(conn, NOW.date()) != format_hash
    finally:
        tiles.SHAPES_FORMAT -= 1
    # A new district: new files, the old ones kept for pages already open.
    add_district(db, "wa-lower", "2", 1)
    tiles.build_shapes(ctx, job(tiles.SHAPES_KIND))
    second = current()
    assert second["lower"] != first["lower"]
    assert sorted(ctx.store.keys("shapes/")) == sorted([*first.values(), *second.values()])
    # A third build drops the oldest.
    add_district(db, "wa-lower", "3", 2)
    tiles.build_shapes(ctx, job(tiles.SHAPES_KIND))
    third = current()
    assert sorted(ctx.store.keys("shapes/")) == sorted([*second.values(), *third.values()])


def test_no_districts_is_permanent(conn: Any, tmp_path: Path) -> None:
    ctx, runner = context(conn, tmp_path)
    with pytest.raises(tiles.PermanentJobError):
        tiles.build_shapes(ctx, job(tiles.SHAPES_KIND))
    assert runner.calls == []


BUILDS = [
    {"key": "20261101.pmtiles", "uploaded": "2026-11-01T09:00:00Z"},
    {"key": "20261122.pmtiles", "uploaded": "2026-11-22T09:00:00Z"},
    # Uploaded under a day ago: it may still be incomplete.
    {"key": "20261123.pmtiles", "uploaded": "2026-11-23T09:00:00Z"},
]


def test_basemap(conn: Any, tmp_path: Path) -> None:
    fetcher = FakeFetcher(BUILDS)
    ctx, runner = context(conn, tmp_path, fetcher)
    tiles.build_basemap(ctx, job(tiles.BASEMAP_KIND))
    argv = runner.calls[0]
    assert argv[:3] == ["pmtiles", "extract", "https://build.protomaps.com/20261122.pmtiles"]
    assert f"--region={tiles.REGION}" in argv and "--download-threads=1" in argv
    manifest = json.loads((tmp_path / "current.json").read_text())
    assert manifest["basemap"]["key"] == "basemap/20261122.pmtiles"
    assert manifest["glyphs"] == "fonts/{fontstack}/{range}.pbf"
    glyphs = ctx.store.keys("fonts/")
    assert len(glyphs) == len(tiles.GLYPH_RANGES)
    assert "fonts/Noto Sans Regular/0-255.pbf" in glyphs
    # The request quotes the space in the font name; an unquoted one is not a valid URL.
    glyph_urls = [u for u in fetcher.urls if "/fonts/" in u]
    assert glyph_urls[0] == (
        "https://protomaps.github.io/basemaps-assets/fonts/Noto%20Sans%20Regular/0-255.pbf"
    )
    assert not any(" " in u for u in fetcher.urls)
    # The glyphs are fetched once, not on every basemap build.
    fetched = len(fetcher.urls)
    tiles.build_basemap(ctx, job(tiles.BASEMAP_KIND))
    assert len(fetcher.urls) == fetched + 1  # builds.json only


@pytest.mark.parametrize("failure", [503, ConnectionError("reset")])
def test_basemap_glyph_failure_then_retry(
    conn: Any, tmp_path: Path, failure: int | Exception
) -> None:
    # The second glyph request fails: nothing bad is stored, no manifest is written, and the retry
    # fetches only the ranges still missing.
    fetcher = FakeFetcher(BUILDS, failures={2: failure})
    ctx, runner = context(conn, tmp_path, fetcher)
    with pytest.raises((RuntimeError, ConnectionError)):
        tiles.build_basemap(ctx, job(tiles.BASEMAP_KIND))
    assert ctx.store.keys("fonts/") == ["fonts/Noto Sans Regular/0-255.pbf"]
    assert not (tmp_path / "current.json").exists() and runner.calls == []
    fetcher.urls.clear()
    tiles.build_basemap(ctx, job(tiles.BASEMAP_KIND))
    assert len([u for u in fetcher.urls if "/fonts/" in u]) == len(tiles.GLYPH_RANGES) - 1
    glyphs = ctx.store.keys("fonts/")
    assert len(glyphs) == len(tiles.GLYPH_RANGES)
    assert all((tmp_path / g).read_bytes() == b"glyphs" for g in glyphs)
    assert json.loads((tmp_path / "current.json").read_text())["glyphs"]


def test_schedule_and_run(db: str, conn: Any, tmp_path: Path) -> None:
    seed(db)
    store = tiles.LocalTileStore(tmp_path)
    assert tiles.schedule(conn, store, NOW) == [tiles.SHAPES_KIND, tiles.BASEMAP_KIND]
    # A job already queued is not queued twice.
    assert tiles.schedule(conn, store, NOW) == []
    ctx, runner = context(conn, tmp_path, FakeFetcher(BUILDS))
    counts = run_pending(conn, tiles.handlers(ctx), lease=tiles.LEASE)
    assert counts == {"done": 2}
    assert len(runner.calls) == 5  # four shape files and the basemap
    # Both are current now: nothing to queue.
    assert tiles.schedule(conn, store, NOW) == []
    # The basemap is due again after BASEMAP_DAYS.
    later = NOW.replace(month=12, day=24)
    assert tiles.schedule(conn, store, later) == [tiles.BASEMAP_KIND]


def test_basemap_goes_to_street_level(db: str, conn: Any, tmp_path: Path) -> None:
    # K-723: the extract reaches zoom 15, where every building and side street is, and a stored
    # extract that stops short (one built before K-723 has no maxzoom) is rebuilt at once.
    assert tiles.BASEMAP_MAXZOOM == 15
    assert "--maxzoom=15" in tiles.extract_argv("20261208.pmtiles", tmp_path / "b.pmtiles")
    seed(db)
    store = tiles.LocalTileStore(tmp_path)
    ctx, _ = context(conn, tmp_path, FakeFetcher(BUILDS))
    tiles.build_basemap(ctx, job(tiles.BASEMAP_KIND))
    manifest = json.loads((tmp_path / "current.json").read_text())
    assert manifest["basemap"]["maxzoom"] == 15
    assert tiles.BASEMAP_KIND not in tiles.schedule(conn, store, NOW)
    del manifest["basemap"]["maxzoom"]
    (tmp_path / "current.json").write_text(json.dumps(manifest))
    assert tiles.BASEMAP_KIND in tiles.schedule(conn, store, NOW)


def test_store_from_env(tmp_path: Path) -> None:
    from kestrel_ingest.maptiles.__main__ import store_from_env

    creds = {"R2_ACCOUNT_ID": "acct", "R2_ACCESS_KEY_ID": "id", "R2_SECRET_ACCESS_KEY": "secret"}
    # No bucket set: the production bucket, so the worker server needs no new setting.
    default = store_from_env(creds)
    assert isinstance(default, tiles.R2TileStore)
    assert default.bucket.bucket == "kestrel-tiles"
    assert default.bucket.host == "acct.r2.cloudflarestorage.com"
    named = store_from_env({**creds, "R2_TILES_BUCKET": "other"})
    assert isinstance(named, tiles.R2TileStore) and named.bucket.bucket == "other"
    local = store_from_env({**creds, "TILES_LOCAL_DIR": str(tmp_path)})
    assert isinstance(local, tiles.LocalTileStore)
