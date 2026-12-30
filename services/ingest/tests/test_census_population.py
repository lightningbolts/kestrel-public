"""K-77 Census population by district (decision 0084), from recorded fixtures only (rule 14).

The writer sums 2020 census blocks (PL 94-171) into the stored districts; the cross-check reads
the 119th Congressional District Summary File and writes nothing. The parser tests need no
database. The database tests run as kestrel_normalizer in one transaction that is rolled back,
after loading the K-04 TIGER fixtures (WA-7, WA-9, and Legislative District 34 in both
chambers), and cover: block sums stored with their raw object, the state-total check,
idempotency (a second run writes nothing), backfill silence (no events), and the cross-check.

The Vintage 2025 estimate tests read trimmed copies of the Census Bureau's estimates files
(`fixtures/census/popest/`): Washington, Adams and King counties, Seattle, Bellevue, and the
"Balance of" rows; Hartford, Connecticut, as a town in a planning region; and Puerto Rico's
Adjuntas municipio.
"""

from __future__ import annotations

import io
import os
import re
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill import sources
from kestrel_ingest.backfill.rawstore import DirStore, RawObject, record_raw
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.districts import estimates
from kestrel_ingest.districts.blocks import (
    BlockImporter,
    NothingLoaded,
    import_blocks,
    parse_blocks,
)
from kestrel_ingest.districts.estimates import (
    AS_OF,
    block_estimates,
    largest_remainder,
    parse_vintage,
)
from kestrel_ingest.districts.population import (
    Count,
    check_population,
    parse_geo,
    payload_problem,
)
from test_k04_backfill_db import load_all

FIXTURES = Path(__file__).parent / "fixtures" / "census"
ZIP_URL = sources.census_cd_index(119) + "Washington/wa2020.cd19.zip"
PL_URL = sources.CENSUS_PL + "Washington/wa2020.pl.zip"
# What the worker got from Census instead of a listing (decision 0109; see the fixture README).
REJECTED_PAGE = FIXTURES / "rejected" / "request-rejected.html"
# The fixture's populated blocks: six in WA-7 and three in WA-9, all in District 34, then one
# in WA-9 outside District 34.
IN_34 = [192, 191, 168, 176, 22, 102, 50, 227, 778]
OUTSIDE_34 = 32


def wa_zip(geo: bytes | None = None) -> bytes:
    """The fixture geographic header in a zip under its real member name. The real zip also
    holds 44 data segments, which the parser does not read."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("wageo2020.cd19", geo or (FIXTURES / "wageo2020.cd19").read_bytes())
        z.writestr("wa000012020.cd19", b"")
    return buf.getvalue()


def pl_zip(outside: bool = False, encode: Any = None) -> bytes:
    """The PL fixture in a zip under its real member name. The fixture keeps a few of the
    state's blocks, so the state record's POP100 is set to their sum, as it is for the whole
    file; `outside` keeps the block outside District 34."""
    lines = (FIXTURES / "pl" / "wageo2020.pl").read_text().splitlines()
    if not outside:
        lines = lines[:-1]
    total = sum(IN_34) + (OUTSIDE_34 if outside else 0)
    state = lines[0].split("|")
    state[90] = str(total)
    lines[0] = "|".join(state)
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("wageo2020.pl", (encode or str.encode)("\n".join(lines) + "\n"))
        z.writestr("wa000012020.pl", b"")
    return buf.getvalue()


# --- Listings and parser ------------------------------------------------------------------


def listed_dirs(index: bytes) -> list[str]:
    """The state directories a recorded 2020 Census index lists, as the old scraper read them."""
    return sorted(set(re.findall(r'href="([A-Z][A-Za-z_]+/)"', index.decode())) - {"National/"})


def test_summary_file_urls_match_the_recorded_index() -> None:
    # The URLs are built from the fixed path; the recorded index shows the path is right.
    index = (FIXTURES / "index.html").read_bytes()
    urls = sources.census_cd_zip_urls(119, None)
    assert len(urls) == 52  # 50 states, D.C., and Puerto Rico
    base = sources.census_cd_index(119)
    assert sorted({u[len(base) :].split("/")[0] + "/" for u in urls}) == listed_dirs(index)
    assert sources.census_cd_zip_urls(119, {"wa", "dc"}) == [
        base + "District_of_Columbia/dc2020.cd19.zip",
        ZIP_URL,
    ]
    assert 'href="wa2020.cd19.zip"' in (FIXTURES / "Washington.html").read_text()


def test_pl_urls_match_the_recorded_index() -> None:
    index = (FIXTURES / "pl" / "index.html").read_bytes()
    urls = sources.census_pl_zip_urls(None)
    assert len(urls) == 52
    dirs = {u[len(sources.CENSUS_PL) :].split("/")[0] + "/" for u in urls}
    assert sorted(dirs) == listed_dirs(index)
    assert sources.census_pl_zip_urls({"wa"}) == [PL_URL]
    assert sources.census_pl_zip_urls({"pr"}) == [sources.CENSUS_PL + "Puerto_Rico/pr2020.pl.zip"]
    assert 'href="wa2020.pl.zip"' in (FIXTURES / "pl" / "Washington.html").read_text()


def test_a_firewall_page_is_not_a_census_file() -> None:
    page = REJECTED_PAGE.read_bytes()
    for url in (PL_URL, estimates.COUNTIES, ZIP_URL):
        problem = payload_problem(url, page)
        assert problem is not None and "Request Rejected" in problem
    assert payload_problem(PL_URL, b"<html><body>Maintenance</body></html>") is not None
    assert payload_problem(estimates.COUNTIES, b"<html></html>") is not None
    assert payload_problem(PL_URL, pl_zip()) is None
    assert payload_problem(estimates.COUNTIES, popest("co-est2025-alldata.csv")) is None


def test_block_parser_keeps_populated_blocks() -> None:
    sb = parse_blocks(pl_zip())
    assert sb.statefp == "53"
    assert sb.total == sum(IN_34)
    assert sb.pop == IN_34  # the empty block and the block group are left out
    assert (sb.lat[0], sb.lon[0]) == (47.6066328, -122.339176)


def test_block_parser_reads_latin_1() -> None:
    # The real files are Latin-1: New Mexico's block records name Española.
    def latin(text: str) -> bytes:
        return text.replace("Washington", "Española").encode("latin-1")

    assert parse_blocks(pl_zip(encode=latin)).pop == IN_34


def test_block_parser_checks_the_state_total() -> None:
    lines = (FIXTURES / "pl" / "wageo2020.pl").read_text()  # the real state total
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("wageo2020.pl", lines)
    with pytest.raises(ValueError, match="the state record says 7705281"):
        parse_blocks(buf.getvalue())


def test_parser_keeps_whole_districts() -> None:
    rows = list(parse_geo(wa_zip()))
    # The state row and the district-by-county part (510) are left out.
    assert rows == [
        Count("us-lower", "5307", "Congressional District 7", 769663, 355417157 + 299921579),
        Count("us-lower", "5309", "Congressional District 9", 768838, 472713858 + 80528298),
        Count("wa-upper", "53014", "Legislative (Senate) District 14", 156731, 10204150621),
        Count("wa-upper", "53034", "Legislative (Senate) District 34", 156743, 339424027),
        Count("wa-lower", "53014", "Legislative (House) District 14", 156731, 10204150621),
        Count("wa-lower", "53034", "Legislative (House) District 34", 156743, 339424027),
    ]


def test_parser_refuses_a_changed_layout() -> None:
    line = (FIXTURES / "wageo2020.cd19").read_bytes().splitlines()[0] + b"|extra\n"
    with pytest.raises(ValueError, match="fields"):
        list(parse_geo(wa_zip(line)))


def test_parser_needs_the_geographic_header() -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("wa000012020.cd19", b"")
    with pytest.raises(ValueError, match="geographic header"):
        list(parse_geo(buf.getvalue()))


# --- Database -----------------------------------------------------------------------------


@pytest.fixture
def conn() -> Iterator[Any]:
    c = pg8000.dbapi.connect(
        host=os.environ.get("KESTREL_DB_HOST", "localhost"),
        database=os.environ.get("KESTREL_DB_NAME", "kestrel"),
        user="kestrel_normalizer",
        password="kestrel_normalizer",
    )
    try:
        yield c
    finally:
        c.rollback()
        c.close()


POPEST = FIXTURES / "popest"
VINTAGE_FILES = {
    estimates.COUNTIES: "co-est2025-alldata.csv",
    estimates.SUBCOUNTIES: "sub-est2025.csv",
    estimates.PUERTO_RICO: "cc-est2025-agesex-72.csv",
}
# The fixture keeps a few counties of each state, so each state row is set to the sum of its
# counties, as it is for the whole file (Washington's real figures are a base of 7,707,519 and an
# estimate of 8,001,020).
WA_BASE = 20_610 + 2_269_668
WA_2025 = 21_488 + 2_344_939


def popest(name: str) -> bytes:
    data = (POPEST / name).read_bytes()
    if name != "co-est2025-alldata.csv":
        return data
    lines = data.decode("latin-1").splitlines(keepends=True)
    header = lines[0].split(",")
    base, est, state = (header.index(c) for c in ("ESTIMATESBASE2020", "POPESTIMATE2025", "STATE"))
    rows = [line.split(",") for line in lines[1:]]
    for f in rows:
        if f[0] == "040":
            counties = [g for g in rows if g[0] == "050" and g[state] == f[state]]
            f[base] = str(sum(int(g[base]) for g in counties))
            f[est] = str(sum(int(g[est]) for g in counties))
    return "".join([lines[0], *(",".join(f) for f in rows)]).encode("latin-1")


def vintage() -> dict[str, estimates.StateEstimates]:
    return parse_vintage(*(popest(f) for f in VINTAGE_FILES.values()))


def load_blocks(
    conn: Any, store: DirStore, outside: bool = False, with_vintage: bool = True
) -> tuple[Run, RawObject]:
    run = Run(conn, "census-population", "backfill", commit_every=None)
    raws = [
        record_raw(conn, store, run.id, "census-population", url, popest(f))
        for url, f in VINTAGE_FILES.items()
        if with_vintage
    ]
    raw = record_raw(conn, store, run.id, "census-population", PL_URL, pl_zip(outside))
    import_blocks(conn, run, [*raws, raw])
    run.finish()
    return run, raw


def estimates_stored(conn: Any) -> dict[tuple[str, str], tuple[int | None, Any, int | None]]:
    cur = conn.cursor()
    cur.execute(
        "select chamber_id, code, population_estimate, population_estimate_date,"
        " population_estimate_raw_object_id from core.districts"
        " where geoid in ('5307', '5309', '53034')"
    )
    return {(r[0], r[1]): (r[2], r[3], r[4]) for r in cur.fetchall()}


def populations(conn: Any) -> dict[tuple[str, str], tuple[int | None, int | None]]:
    cur = conn.cursor()
    cur.execute(
        "select chamber_id, code, population, population_raw_object_id from core.districts"
        " where geoid in ('5307', '5309', '53034')"
    )
    return {(r[0], r[1]): (r[2], r[3]) for r in cur.fetchall()}


def test_block_sums_are_stored_with_their_source(conn: Any, tmp_path: Path) -> None:
    load_all(conn, tmp_path)
    run, raw = load_blocks(conn, DirStore(tmp_path))
    assert run.errors == []
    assert populations(conn) == {
        ("us-lower", "WA-7"): (sum(IN_34[:6]), raw.id),
        ("us-lower", "WA-9"): (sum(IN_34[6:]), raw.id),
        ("wa-upper", "34"): (sum(IN_34), raw.id),
        ("wa-lower", "34"): (sum(IN_34), raw.id),
    }
    assert run.counts["population_set"] == 4
    assert run.counts["population_plans"] == 3


def test_a_plan_that_misses_the_state_total_is_not_written(conn: Any, tmp_path: Path) -> None:
    load_all(conn, tmp_path)
    run, raw = load_blocks(conn, DirStore(tmp_path), outside=True)
    # The congressional plan holds every block; District 34 alone does not hold the state.
    got = populations(conn)
    assert got[("us-lower", "WA-9")] == (sum(IN_34[6:]) + OUTSIDE_34, raw.id)
    assert got[("wa-upper", "34")] == (None, None)
    assert got[("wa-lower", "34")] == (None, None)
    assert run.counts["population_plan_sum_differs"] == 2
    assert len(run.errors) == 2
    assert "1 populated blocks outside every district" in run.errors[0]["message"]


def test_second_block_run_writes_nothing(conn: Any, tmp_path: Path) -> None:
    load_all(conn, tmp_path)
    store = DirStore(tmp_path)
    _, first = load_blocks(conn, store)
    again, _ = load_blocks(conn, store)
    assert again.counts["population_set"] == 0
    assert again.counts["population_unchanged"] == 4
    assert again.counts["population_estimate_set"] == 0
    assert {v[1] for v in populations(conn).values()} == {first.id}


def test_population_run_writes_no_events(conn: Any, tmp_path: Path) -> None:
    load_all(conn, tmp_path)
    cur = conn.cursor()
    cur.execute("select count(*) from core.bill_events")
    before = cur.fetchone()[0]
    load_blocks(conn, DirStore(tmp_path))
    cur.execute("select count(*) from core.bill_events")
    assert cur.fetchone()[0] == before


def test_a_bad_zip_is_logged_and_skipped(conn: Any, tmp_path: Path) -> None:
    run = Run(conn, "census-population", "backfill", commit_every=None)
    raw = record_raw(conn, DirStore(tmp_path), run.id, "census-population", PL_URL, b"not a zip")
    import_blocks(conn, run, [raw])
    assert [e["where"] for e in run.errors] == [PL_URL]


def test_a_rejected_run_fails_and_writes_nothing(conn: Any, tmp_path: Path) -> None:
    # The production failure: every Census URL answered HTTP 200 with the firewall page. The run
    # must fail, not report success, and must write no count.
    load_all(conn, tmp_path)
    before = populations(conn)
    store = DirStore(tmp_path)
    run = Run(conn, "census-population", "backfill", commit_every=None)
    page = REJECTED_PAGE.read_bytes()
    urls = [*estimates.URLS, PL_URL]
    blocks = BlockImporter()
    for u in urls:
        blocks(conn, run, [record_raw(conn, store, run.id, "census-population", u, page)])
    with pytest.raises(NothingLoaded):
        blocks.finish(run, urls)
    run.finish("failed")
    assert run.counts["refused"] == 4
    assert run.counts["population_states_missing"] == 1
    assert [e["where"] for e in run.errors] == [*urls, PL_URL]
    assert all("Request Rejected" in e["message"] for e in run.errors[:4])
    assert populations(conn) == before
    cur = conn.cursor()
    cur.execute("select status from ingest.runs where id = %s", (run.id,))
    assert cur.fetchone()[0] == "failed"


def test_a_refused_state_is_logged(conn: Any, tmp_path: Path) -> None:
    # Washington loads; a second state's zip came back refused, so the run is not a success.
    load_all(conn, tmp_path)
    store = DirStore(tmp_path)
    run = Run(conn, "census-population", "backfill", commit_every=None)
    other = sources.census_pl_zip_urls({"id"})[0]
    raws = [
        *(
            record_raw(conn, store, run.id, "census-population", u, popest(f))
            for u, f in VINTAGE_FILES.items()
        ),
        record_raw(conn, store, run.id, "census-population", PL_URL, pl_zip()),
        record_raw(conn, store, run.id, "census-population", other, REJECTED_PAGE.read_bytes()),
    ]
    blocks = BlockImporter()
    blocks(conn, run, raws)
    blocks.finish(run, [r.url for r in raws])
    assert run.counts["population_states_loaded"] == 1
    assert run.counts["population_states_missing"] == 1
    assert [e["where"] for e in run.errors] == [other, other]
    assert populations(conn)[("wa-upper", "34")][0] == sum(IN_34)


# --- Vintage 2025 estimates ---------------------------------------------------------------


def test_vintage_reads_the_finest_area() -> None:
    v = vintage()
    wa = v["53"]
    assert (wa.total.base, wa.total.est) == (WA_BASE, WA_2025)
    assert not wa.mcd
    # Seattle's part of King County, by the estimates base, not the 2020 count.
    assert wa.area("033", "92928", "63000") == ("033", 784_777 / 737_103, "part")
    # Outside every place: the rest of King County outside Seattle and Bellevue (the fixture's
    # only places), which ignores the file's own "Balance of" row.
    rest = (2_344_939 - 784_777 - 154_193) / (2_269_668 - 737_103 - 151_866)
    assert wa.area("033", "92928", "99999") == ("033", rest, "rest")
    # A county with no place parts: the whole county.
    assert wa.area("001", "92800", "99999") == ("001", 21_488 / 20_610, "rest")


def test_vintage_finds_a_connecticut_planning_region_by_town() -> None:
    ct = vintage()["09"]
    assert ct.mcd
    # The 2020 block says Hartford County (003); Vintage 2025 puts the town in the Capitol
    # Planning Region (110).
    assert ct.area("003", "37070", "37000") == ("110", 121_981 / 121_657, "part")


def test_vintage_adds_the_pieces_of_an_mcd_across_a_county_line() -> None:
    # Chicago is an MCD with a row in Cook County and an empty one (base 0) in DuPage County.
    il = vintage()["17"]
    assert il.area("031", "14000", "14000") == ("031", 2_731_585 / 2_748_333, "part")


def test_vintage_reads_a_place_outside_every_mcd() -> None:
    # Missouri has MCDs, but St. Louis city is in none of them: its place part in its county.
    mo = vintage()["29"]
    assert mo.mcd
    assert mo.area("510", "93880", "65000") == ("510", 278_144 / 301_349, "place")


def test_vintage_reads_puerto_rico_municipios() -> None:
    pr = vintage()["72"]
    assert (pr.total.base, pr.total.est) == (18_018, 17_994)
    # No parts, so the rest of the municipio is the whole municipio.
    assert pr.area("001", "00000", "99999") == ("001", 17_994 / 18_018, "rest")


def test_block_estimates_add_to_the_county_and_state() -> None:
    wa = vintage()["53"]
    # Two Seattle blocks and one Adams County block.
    est, used = block_estimates(
        wa,
        ["033", "033", "001"],
        ["92928", "92928", "92800"],
        ["63000", "63000", "99999"],
        [100, 300, 50],
    )
    assert used["part"] == 2 and used["rest"] == 1
    assert sum(est) == pytest.approx(WA_2025)
    # Within King County the blocks keep their 2020 shares.
    assert est[1] / est[0] == pytest.approx(3)


def test_largest_remainder_adds_to_the_target() -> None:
    assert largest_remainder([1.4, 1.4, 1.2], 4) == [2, 1, 1]
    assert largest_remainder([0.5, 0.5], 1) == [1, 0]
    assert sum(largest_remainder([100.3, 200.3, 300.4], 601)) == 601


def test_estimates_are_stored_and_add_to_the_state(conn: Any, tmp_path: Path) -> None:
    load_all(conn, tmp_path)
    run, raw = load_blocks(conn, DirStore(tmp_path))
    assert run.errors == []
    got = estimates_stored(conn)
    cur = conn.cursor()
    cur.execute("select id from ingest.raw_objects where url = %s", (estimates.COUNTIES,))
    county_file = cur.fetchone()[0]
    assert {v[1] for v in got.values()} == {AS_OF}
    assert {v[2] for v in got.values()} == {county_file}
    # The fixture blocks are all in Seattle, so every plan holds Washington's whole estimate.
    assert got[("us-lower", "WA-7")][0] + got[("us-lower", "WA-9")][0] == WA_2025
    assert got[("wa-upper", "34")][0] == got[("wa-lower", "34")][0] == WA_2025
    share = sum(IN_34[:6]) / sum(IN_34)
    assert abs(got[("us-lower", "WA-7")][0] - WA_2025 * share) < 1
    assert run.counts["population_estimate_plans"] == 3
    # The 2020 counts are unchanged by the estimate: the blocks still sum exactly.
    assert populations(conn)[("wa-upper", "34")] == (sum(IN_34), raw.id)


def test_no_estimates_file_keeps_the_count_and_logs(conn: Any, tmp_path: Path) -> None:
    load_all(conn, tmp_path)
    store = DirStore(tmp_path)
    load_blocks(conn, store)
    before = estimates_stored(conn)
    run, _ = load_blocks(conn, store, with_vintage=False)
    assert run.counts["estimate_no_state"] == 1
    assert "no Vintage 2025 estimates" in run.errors[0]["message"]
    assert estimates_stored(conn) == before
    assert populations(conn)[("wa-upper", "34")][0] == sum(IN_34)


# --- The cross-check against the summary file ---------------------------------------------


def run_check(conn: Any, store: DirStore) -> Run:
    run = Run(conn, "census-population-check", "backfill", commit_every=None)
    raw = record_raw(conn, store, run.id, "census-population-check", ZIP_URL, wa_zip())
    check_population(conn, run, [raw])
    run.finish()
    return run


def set_population(conn: Any, chamber_id: str, geoid: str, value: int | None) -> None:
    conn.cursor().execute(
        "update core.districts set population = %s where chamber_id = %s and geoid = %s",
        (value, chamber_id, geoid),
    )


def test_check_compares_and_writes_nothing(conn: Any, tmp_path: Path) -> None:
    load_all(conn, tmp_path)
    set_population(conn, "us-lower", "5307", 769663)  # the file's count
    set_population(conn, "us-lower", "5309", 768838 + 70)  # a boundary block moved
    set_population(conn, "wa-upper", "53034", 150000)  # far off
    set_population(conn, "wa-lower", "53034", None)  # not counted
    before = populations(conn)
    run = run_check(conn, DirStore(tmp_path))
    assert populations(conn) == before
    assert run.counts["check_same"] == 1
    assert run.counts["check_close"] == 1
    assert run.counts["check_far"] == 1
    assert run.counts["check_no_count"] == 1
    assert run.counts["check_people_moved"] == 70 + 6743
    assert sorted(e["where"] for e in run.errors) == ["wa-lower 53034", "wa-upper 53034"]


def test_check_skips_a_redrawn_district(conn: Any, tmp_path: Path) -> None:
    load_all(conn, tmp_path)
    cur = conn.cursor()
    # A new plan keeps the district number but not the shape: here, District 34 shrunk.
    cur.execute(
        "update core.districts set geom = ST_Multi(ST_Buffer(centroid, 2000)::geometry)::geography"
        " where chamber_id = 'wa-upper' and geoid = '53034'"
    )
    run = run_check(conn, DirStore(tmp_path))
    assert run.counts["check_plan_differs"] == 1
    assert "wa-upper 53034" not in [e["where"] for e in run.errors]
