"""2020 Census population by district, summed from census blocks (decision 0084).

Source: the 2020 Census Redistricting Data (PL 94-171), a free bulk file from the Census Bureau
with no key: one zip per state, D.C., and Puerto Rico, such as
`.../01-Redistricting_File--PL_94-171/Washington/wa2020.pl.zip`.

- Only the zip's geographic header (`wageo2020.pl`) is read, in the layout every 2020 Census
  product shares (`population.GEO_FIELDS`). Each census block (summary level 750) gives its
  POP100 count and its internal point (INTPTLAT, INTPTLON), and the state record (040) gives the
  state total. Blocks with no people are dropped. The files are Latin-1, not UTF-8: place
  names such as Española carry bytes that UTF-8 refuses.
- **Point in polygon.** Every district plan is drawn from whole 2020 census blocks, and a block's
  internal point lies inside the block, so each populated block falls in one district of each
  plan. The blocks of a state are joined to every stored base district of that state (each
  chamber, each plan year), and each district's count is the sum of its blocks. This counts any
  plan, including one drawn after the Census Bureau's own district tables (the 2025 and 2026
  redraws). A floterial district (`kind = 'floterial'`) overlaps its base districts and takes no
  blocks, so it keeps a null population (K-606).
- **Near misses.** TIGER redraws boundary lines between vintages, so a block on a state or
  district edge can have its 2020 internal point just outside the later shapes. A block that is
  in no district of a plan goes to that plan's nearest district within SNAP_METERS, and is
  counted (`population_blocks_snapped`). In the all-state dry run this was one New Mexico block
  of 17 people.
- **Checks.** For each chamber and plan year the district counts must add up to the state total.
  A plan whose sum differs, a block outside every district, and a block inside two districts of
  one plan are logged, and a plan that fails the sum check is not written.
- **The displayed figure is the Census Bureau's Vintage 2025 estimate** for July 1, 2025
  (`estimates.py`). Each block carries a fractional estimate, the districts sum them, and each
  plan is rounded by largest remainder so its districts add to the state's Vintage 2025 total.
  The 2020 count stays in `population` as the baseline; the estimate goes in
  `population_estimate`, with its date and the county estimates file it was scaled to.
- A count or estimate that is already stored is not written again, so a second run writes
  nothing (the rule 4 pattern). The run writes no events.
"""

from __future__ import annotations

import io
import re
import zipfile
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from kestrel_ingest.backfill.rawstore import RawObject
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.backfill.seed import FIPS_TO_POSTAL
from kestrel_ingest.districts.estimates import (
    AS_OF,
    COUNTIES,
    PUERTO_RICO,
    SUBCOUNTIES,
    VINTAGE,
    StateEstimates,
    block_estimates,
    largest_remainder,
    parse_vintage,
)
from kestrel_ingest.districts.estimates import URLS as ESTIMATE_URLS
from kestrel_ingest.districts.population import GEO_FIELDS, payload_problem

GEO_MEMBER = re.compile(r"^[a-z]{2}geo2020\.pl$")
_I = {name: i for i, name in enumerate(GEO_FIELDS)}
CHUNK = 50_000
SNAP_METERS = 1000


@dataclass
class StateBlocks:
    statefp: str
    total: int  # the state record's POP100
    lat: list[float] = field(default_factory=list)
    lon: list[float] = field(default_factory=list)
    pop: list[int] = field(default_factory=list)
    county: list[str] = field(default_factory=list)
    cousub: list[str] = field(default_factory=list)
    place: list[str] = field(default_factory=list)
    est: list[float] | None = None  # Vintage 2025, once `estimates.block_estimates` ran
    estimate: int | None = None  # the state's Vintage 2025 total


def parse_blocks(payload: bytes) -> StateBlocks:
    """The populated blocks and the state total in one state's PL 94-171 zip."""
    z = zipfile.ZipFile(io.BytesIO(payload))
    members = [n for n in z.namelist() if GEO_MEMBER.match(n)]
    if len(members) != 1:
        raise ValueError(f"expected one geographic header, found {members}")
    sumlev, geocomp, state = _I["SUMLEV"], _I["GEOCOMP"], _I["STATE"]
    pop100, lat, lon = _I["POP100"], _I["INTPTLAT"], _I["INTPTLON"]
    county, cousub, place = _I["COUNTY"], _I["COUSUB"], _I["PLACE"]
    out: StateBlocks | None = None
    blocks: list[tuple[str, float, float, int, str, str, str]] = []
    with z.open(members[0]) as raw:
        for n, line in enumerate(io.TextIOWrapper(raw, encoding="latin-1", newline=""), 1):
            f = line.rstrip("\r\n").split("|")
            if len(f) != len(GEO_FIELDS):
                raise ValueError(f"line {n}: {len(f)} fields, expected {len(GEO_FIELDS)}")
            if f[geocomp] != "00":
                continue
            if f[sumlev] == "040":
                if out is not None:
                    raise ValueError(f"line {n}: a second state record")
                out = StateBlocks(f[state], int(f[pop100]))
            elif f[sumlev] == "750" and int(f[pop100]) > 0:
                blocks.append(
                    (
                        f[state],
                        float(f[lat]),
                        float(f[lon]),
                        int(f[pop100]),
                        f[county],
                        f[cousub],
                        f[place],
                    )
                )
    if out is None:
        raise ValueError("no state record (summary level 040)")
    if out.statefp not in FIPS_TO_POSTAL:
        raise ValueError(f"unknown state FIPS {out.statefp}")
    for st, la, lo, p, co, cs, pl in blocks:
        if st != out.statefp:
            raise ValueError(f"a block of state {st} in the file for {out.statefp}")
        out.lat.append(la)
        out.lon.append(lo)
        out.pop.append(p)
        out.county.append(co)
        out.cousub.append(cs)
        out.place.append(pl)
    if sum(out.pop) != out.total:
        raise ValueError(f"blocks sum to {sum(out.pop)}, the state record says {out.total}")
    return out


def _load_temp(conn: Any, sb: StateBlocks) -> None:
    cur = conn.cursor()
    cur.execute("drop table if exists census_hits, census_sums, census_blocks, census_districts")
    cur.execute(
        "create temp table census_blocks"
        " (id serial, pop integer, est float8, pt geometry(Point, 4326))"
    )
    est = sb.est if sb.est is not None else [0.0] * len(sb.pop)
    for i in range(0, len(sb.pop), CHUNK):
        cur.execute(
            "insert into census_blocks (pop, est, pt)"
            " select p, e, ST_SetSRID(ST_MakePoint(lo, la), 4326)"
            " from unnest(%s::int[], %s::float8[], %s::float8[], %s::float8[]) as u(p, e, lo, la)",
            (
                sb.pop[i : i + CHUNK],
                est[i : i + CHUNK],
                sb.lon[i : i + CHUNK],
                sb.lat[i : i + CHUNK],
            ),
        )
    # Pieces of at most 256 vertices make the index useful for long, detailed shapes.
    cur.execute(
        # Only base districts take blocks: a floterial district overlaps them and has no GEOID
        # (K-606).
        "create temp table census_districts as"
        " select id, chamber_id, plan_year, ST_Subdivide(geom::geometry, 256) as g"
        " from core.districts where kind = 'base' and left(geoid, 2) = %s",
        (sb.statefp,),
    )
    cur.execute("create index on census_districts using gist (g)")
    cur.execute("analyze census_blocks")
    cur.execute("analyze census_districts")


def apply_blocks(
    conn: Any, run: Run, raw: RawObject, sb: StateBlocks, estimate_raw_id: int | None = None
) -> None:
    """Sum one state's blocks into every stored district of that state: the 2020 count and, when
    `sb.est` is set, the Vintage 2025 estimate (`estimate_raw_id` is the county estimates file)."""
    # The spatial join for California, Florida, New York or Texas runs longer than the database
    # role's default statement timeout. `set local` lasts only to the end of this transaction
    # (decision 0137).
    conn.cursor().execute("set local statement_timeout = '30min'")
    _load_temp(conn, sb)
    cur = conn.cursor()
    # One row per block, district: the pieces of one district share edges.
    cur.execute(
        "create temp table census_hits as"
        " select distinct b.id as block_id, b.pop, b.est, d.id as district_id, d.chamber_id,"
        " d.plan_year"
        " from census_blocks b join census_districts d on ST_Intersects(d.g, b.pt)"
    )
    cur.execute("create index on census_hits (block_id, chamber_id, plan_year)")
    cur.execute(
        "insert into census_hits"
        " select b.id, b.pop, b.est, n.id, p.chamber_id, p.plan_year"
        " from (select distinct chamber_id, plan_year from census_districts) p"
        " cross join census_blocks b"
        " cross join lateral (select d.id from census_districts d"
        "   where d.chamber_id = p.chamber_id and d.plan_year = p.plan_year"
        "   and ST_DWithin(d.g::geography, b.pt::geography, %s)"
        "   order by d.g <-> b.pt limit 1) n"
        " where not exists (select 1 from census_hits h where h.block_id = b.id"
        "   and h.chamber_id = p.chamber_id and h.plan_year = p.plan_year)",
        (SNAP_METERS,),
    )
    run.counts["population_blocks_snapped"] += cur.rowcount
    cur.execute(
        "select chamber_id, plan_year, count(*) from ("
        "  select block_id, chamber_id, plan_year from census_hits"
        "  group by 1, 2, 3 having count(*) > 1) x group by 1, 2"
    )
    for chamber_id, plan_year, n in cur.fetchall():
        run.counts["population_blocks_in_two"] += n
        run.error(raw.url, f"{chamber_id} {plan_year}: {n} blocks in two districts")
    cur.execute(
        "select chamber_id, plan_year, sum(pop)::bigint, count(*) from ("
        "  select distinct on (block_id, chamber_id, plan_year) chamber_id, plan_year, pop"
        "  from census_hits order by block_id, chamber_id, plan_year, district_id) x"
        " group by 1, 2 order by 1, 2"
    )
    good: list[tuple[str, int]] = []
    for chamber_id, plan_year, total, n in cur.fetchall():
        key = f"{chamber_id} {plan_year}"
        outside = sb.total - int(total)
        if outside:
            run.counts["population_plan_sum_differs"] += 1
            run.error(
                raw.url,
                f"{key}: districts sum to {total}, state {sb.total};"
                f" {len(sb.pop) - n} populated blocks outside every district",
            )
            continue
        good.append((chamber_id, plan_year))
    if not good:
        return
    # One row per district: its 2020 count and its Vintage 2025 estimate as a fraction.
    cur.execute(
        "select h.district_id, h.chamber_id, h.plan_year, sum(h.pop)::int, sum(h.est) from ("
        "  select distinct on (block_id, chamber_id, plan_year) *"
        "  from census_hits order by block_id, chamber_id, plan_year, district_id) h"
        " join unnest(%s::text[], %s::int[]) as g(c, y) on g.c = h.chamber_id and g.y = h.plan_year"
        " group by 1, 2, 3 order by 1",
        ([c for c, _ in good], [y for _, y in good]),
    )
    plans: dict[tuple[str, int], list[tuple[str, int, float]]] = defaultdict(list)
    for district_id, chamber_id, plan_year, pop, est in cur.fetchall():
        plans[(chamber_id, plan_year)].append((str(district_id), pop, float(est)))
    ids: list[str] = []
    pops: list[int] = []
    ests: list[int | None] = []
    for (chamber_id, plan_year), rows in sorted(plans.items()):
        ids += [r[0] for r in rows]
        pops += [r[1] for r in rows]
        if sb.est is None or sb.estimate is None:
            ests += [None] * len(rows)
            continue
        fractions = [r[2] for r in rows]
        if abs(sum(fractions) - sb.estimate) > 1:
            run.counts["population_estimate_sum_differs"] += 1
            run.error(
                raw.url,
                f"{chamber_id} {plan_year}: estimates sum to {sum(fractions):.1f},"
                f" state {sb.estimate}",
            )
        whole = largest_remainder(fractions, sb.estimate)
        ests += whole
        run.counts["population_estimate_plans"] += 1
    cur.execute(
        "create temp table census_sums as"
        " select * from unnest(%s::uuid[], %s::int[], %s::int[]) as s(district_id, pop, est)",
        (ids, pops, ests),
    )
    cur.execute(
        "select count(*) from core.districts d"
        " join unnest(%s::text[], %s::int[]) as g(c, y) on g.c = d.chamber_id and g.y = d.plan_year"
        " where d.kind = 'base' and left(d.geoid, 2) = %s and not exists"
        " (select 1 from census_sums s where s.district_id = d.id)",
        ([c for c, _ in good], [y for _, y in good], sb.statefp),
    )
    run.counts["population_no_blocks"] += cur.fetchone()[0]
    cur.execute(
        "update core.districts d set population = s.pop, population_raw_object_id = %s"
        " from census_sums s where d.id = s.district_id and d.population is distinct from s.pop",
        (raw.id,),
    )
    changed = cur.rowcount
    cur.execute("select count(*) from census_sums")
    run.counts["population_set"] += changed
    run.counts["population_unchanged"] += cur.fetchone()[0] - changed
    run.counts["population_plans"] += len(good)
    if sb.est is not None and estimate_raw_id is not None:
        # A state with no estimates keeps any estimate already stored rather than losing it.
        cur.execute(
            "update core.districts d set population_estimate = s.est,"
            " population_estimate_date = %s, population_estimate_raw_object_id = %s"
            " from census_sums s where d.id = s.district_id and s.est is not null"
            " and (d.population_estimate is distinct from s.est"
            "  or d.population_estimate_date is distinct from %s)",
            (AS_OF, estimate_raw_id, AS_OF),
        )
        run.counts["population_estimate_set"] += cur.rowcount
    cur.execute("drop table census_hits, census_sums, census_blocks, census_districts")


class NothingLoaded(RuntimeError):
    """A census-population run that read no state's blocks: it fails, never succeeds."""


class BlockImporter:
    """Imports one payload at a time. The three estimates files come before the state zips
    (`ESTIMATE_URLS`), and are kept parsed until the run ends.

    Every payload is checked before parsing (`payload_problem`): a Census firewall page answers
    with HTTP 200, so the status alone proves nothing (decision 0109). `finish` then logs each
    state zip that did not load and raises when none did."""

    # Its temporary tables outlive a transaction, so the run keeps the session pooler
    # (decision 0340).
    needs_session = True

    def __init__(self) -> None:
        self.files: dict[str, RawObject] = {}
        self.vintage: dict[str, StateEstimates] | None = None
        self.loaded: set[str] = set()

    def finish(self, run: Run, urls: list[str]) -> None:
        """After the last payload: every state zip in `urls` must have loaded."""
        zips = [u for u in urls if u.endswith(".zip")]
        missing = [u for u in zips if u not in self.loaded]
        run.counts["population_states_loaded"] = len(zips) - len(missing)
        run.counts["population_states_missing"] = len(missing)
        for u in missing:
            run.error(u, "state not loaded")
        if zips and not self.loaded:
            raise NothingLoaded(f"no state loaded: all {len(zips)} state zips failed")

    def _vintage(self, run: Run) -> dict[str, StateEstimates] | None:
        if self.vintage is None and COUNTIES in self.files and SUBCOUNTIES in self.files:
            pr = self.files.get(PUERTO_RICO)
            try:
                self.vintage = parse_vintage(
                    self.files[COUNTIES].payload,
                    self.files[SUBCOUNTIES].payload,
                    pr.payload if pr else None,
                )
            except (ValueError, KeyError) as err:
                run.error(COUNTIES, f"{type(err).__name__}: {err}")
                self.vintage = {}
            for fp, s in sorted(self.vintage.items()):
                counties = sum(a.est for a in s.counties.values())
                if counties != s.total.est:
                    run.counts["estimate_counties_differ"] += 1
                    run.error(
                        COUNTIES, f"state {fp}: counties sum to {counties}, state {s.total.est}"
                    )
        return self.vintage

    def __call__(self, conn: Any, run: Run, raws: list[RawObject]) -> None:
        for raw in raws:
            problem = payload_problem(raw.url, raw.payload)
            if problem:
                run.counts["refused"] += 1
                run.error(raw.url, problem)
                continue
            if raw.url in ESTIMATE_URLS:
                self.files[raw.url] = raw
                continue
            if not raw.url.endswith(".zip"):
                continue
            try:
                sb = parse_blocks(raw.payload)
            except (ValueError, zipfile.BadZipFile) as err:  # one bad state must not stop the rest
                run.error(raw.url, f"{type(err).__name__}: {err}")
                continue
            self.loaded.add(raw.url)
            run.counts["population_blocks"] += len(sb.pop)
            vintage = self._vintage(run)
            state = vintage.get(sb.statefp) if vintage else None
            if state is None or state.total.est <= 0:
                run.counts["estimate_no_state"] += 1
                run.error(raw.url, f"no Vintage {VINTAGE} estimates for state {sb.statefp}")
            else:
                sb.est, used = block_estimates(state, sb.county, sb.cousub, sb.place, sb.pop)
                sb.estimate = state.total.est
                for kind, n in used.items():
                    run.counts[f"estimate_blocks_{kind}"] += n
            with run.item(raw.url):
                apply_blocks(conn, run, raw, sb, self.files[COUNTIES].id if sb.est else None)
            if run.commit_every:
                conn.commit()


def import_blocks(conn: Any, run: Run, raws: list[RawObject]) -> None:
    """All payloads at once (the tests); the backfill passes one at a time to a BlockImporter."""
    BlockImporter()(conn, run, raws)
