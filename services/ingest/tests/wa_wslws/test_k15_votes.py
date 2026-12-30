"""K-15 votes and chamber views on the recorded Washington payloads (spec section 15).

One load per module: the 2026 TIGER district points, every recorded bill (backfill then one
replay run), the WSLWS member and committee rosters, and the committee reports for the sampled
bills. Then the vote sums test (AGENTS.md section 6), rule 9 for signatures, the derived views,
and the tile layouts.
"""

from __future__ import annotations

import gzip
import json
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.adapters.wa_wslws.record import REPORT_SAMPLE
from kestrel_ingest.adapters.wa_wslws.replay import FixtureClient, single_load
from kestrel_ingest.adapters.wa_wslws.reports import (
    parse_sections,
    position_of,
    report_vote,
    reported_docs,
    run_reports,
)
from kestrel_ingest.adapters.wa_wslws.roster import parse_members, run_roster
from kestrel_ingest.districts.tiles import build_layout, hungarian, load_tiles, read_layout
from kestrel_ingest.pipeline.raw_store import LocalRawStore

from scripts.testing import scratch_db as scratch_dbs

from .conftest import DB, FIXTURES, admin_sql, connect

POINTS = json.loads(
    (Path(__file__).resolve().parent.parent / "fixtures" / "k15" / "wa-sld-points.json").read_text()
)


def _districts(conn: Any) -> None:
    """The 49 Washington districts in both chambers, as small circles around the TIGER internal
    points (the full boundary file is over the repo's 1 MB limit; only codes matter here)."""
    cur = conn.cursor()
    for chamber_id, seats in (("wa-upper", 1), ("wa-lower", 2)):
        for code, (lon, lat) in POINTS["points"].items():
            cur.execute(
                "insert into core.districts (chamber_id, plan_year, valid_from, code, name, seats,"
                " geom, centroid) values (%s, %s, '2026-01-01', %s, %s, %s,"
                " ST_Multi(ST_Buffer(ST_MakePoint(%s, %s)::geography, 500)::geometry)::geography,"
                " ST_MakePoint(%s, %s)::geography)",
                (
                    chamber_id,
                    POINTS["plan_year"],
                    code,
                    f"Legislative District {code}",
                    seats,
                    lon,
                    lat,
                    lon,
                    lat,
                ),
            )
    conn.commit()


@pytest.fixture(scope="module")
def loaded(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Any]:
    name = f"{DB}_t{uuid.uuid4().hex[:8]}"
    admin_sql(f'create database "{name}" template "{DB}"')
    conn = connect(name)
    try:
        store = LocalRawStore(tmp_path_factory.mktemp("raw"))
        result = single_load(conn, FIXTURES, store)
        assert result.errors == []
        _districts(conn)
        client = FixtureClient(FIXTURES)
        roster = run_roster(conn, client, store, "2025-26", kind="replay")
        assert roster["members"] > 0
        totals = run_reports(conn, client, store, REPORT_SAMPLE, "2025-26", kind="replay")
        assert totals["reports"] > 0
        for chamber_id in ("wa-lower", "wa-upper"):
            load_tiles(conn, chamber_id)
        yield conn
    finally:
        conn.close()
        scratch_dbs.release(name)


def _rows(conn: Any, sql: str, args: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, args)
    rows = [tuple(r) for r in cur.fetchall()]
    conn.commit()
    return rows


# --- Vote sums (AGENTS.md section 6) ---------------------------------------------------------


def test_every_roll_call_casts_equal_reported_counts(loaded: Any) -> None:
    rows = _rows(
        loaded,
        "select t.casts_match, count(*) from core.vote_tallies t"
        " where t.record_kind = 'roll_call' group by 1",
    )
    by = dict(rows)
    assert by.get(True, 0) == 88  # every recorded roll call
    assert by.get(False, 0) == 0, "a roll call's casts differ from its reported counts"
    assert by.get(None, 0) == 0, "a roll call has no reported counts to check"


def test_committee_reports_with_printed_counts_add_up(loaded: Any) -> None:
    rows = _rows(
        loaded,
        "select casts_match, count(*) from core.vote_tallies"
        " where record_kind = 'committee_report' group by 1",
    )
    by = dict(rows)
    assert by.get(True, 0) > 0
    assert by.get(False, 0) == 0


# --- Rule 9: a signature is a signature ------------------------------------------------------


def test_report_signatures_are_never_aye_or_nay(loaded: Any) -> None:
    rows = _rows(
        loaded,
        "select c.position, count(*) from core.vote_casts c join core.votes v on v.id = c.vote_id"
        " where v.record_kind = 'committee_report' group by 1",
    )
    positions = dict(rows)
    assert set(positions) <= {"do_pass", "do_not_pass", "without_recommendation", "refer"}
    assert positions["do_pass"] > 0 and positions["do_not_pass"] > 0
    # And no roll call carries a signature.
    assert _rows(
        loaded,
        "select count(*) from core.vote_casts c join core.votes v on v.id = c.vote_id"
        " where v.record_kind <> 'committee_report'"
        " and c.position in ('do_pass', 'do_not_pass', 'without_recommendation', 'refer')",
    ) == [(0,)]
    # Reports never appear among the roll call flags or party unity.
    assert _rows(
        loaded,
        "select count(*) from core.vote_cast_flags f join core.votes v on v.id = f.vote_id"
        " where v.record_kind = 'committee_report'",
    ) == [(0,)]


def test_reports_write_no_events(loaded: Any) -> None:
    assert _rows(
        loaded,
        "select count(*) from core.bill_events e join ingest.runs r on r.id = e.run_id"
        " where r.adapter = 'wa-wslws' and r.counts ? 'reports'",
    ) == [(0,)]


def test_appropriations_report_on_1710(loaded: Any) -> None:
    """1710 HBR APP 25: 18 do pass, 12 do not pass, 1 without recommendation, chair Ormsby."""
    rows = _rows(
        loaded,
        "select c.position, count(*), count(c.person_id) from core.vote_casts c"
        " join core.votes v on v.id = c.vote_id"
        " where v.source_key = 'wa-wslws:report:2025-26:1710 HBR APP 25' group by 1 order by 1",
    )
    assert rows == [
        # Caldier signed but is in neither the WSLWS member list nor any recorded roll call, so
        # her signature keeps its printed name with no person.
        ("do_not_pass", 12, 11),
        ("do_pass", 18, 18),
        ("without_recommendation", 1, 1),
    ]
    chair = _rows(
        loaded,
        "select p.family_name from core.committee_members m"
        " join core.people p on p.id = m.person_id"
        " join core.committees k on k.id = m.committee_id"
        " where k.chamber_id = 'wa-lower' and k.name ilike 'appropriations' and m.role = 'chair'",
    )
    assert chair == [("Ormsby",)]


def test_position_of_reads_the_first_recommendation() -> None:
    assert position_of("do pass") == "do_pass"
    assert position_of("Do not pass.") == "do_not_pass"
    assert (
        position_of(
            "The second substitute bill be substituted therefor and the second substitute bill"
            " do pass and do not pass the substitute bill by Committee on State Government"
        )
        == "do_pass"
    )
    assert position_of("Without recommendation.") == "without_recommendation"
    assert position_of("Be referred without recommendation to Committee on Rules.") == (
        "without_recommendation"
    )
    assert position_of("And refer to Appropriations.") == "refer"


def test_report_vote_snapshot_keeps_signatures() -> None:
    folder = FIXTURES / "reports" / "1710"
    docs = reported_docs((folder / "listing.xml").read_bytes())
    doc = next(d for d in docs if d.name == "1710 HBR APP 25")
    sections = parse_sections(gzip.decompress((folder / f"{doc.name}.htm.gz").read_bytes()))
    section = next(s for s in sections if s.committee == "APPROPRIATIONS")
    snap = report_vote(section, "2025-26", doc.name, doc.reported_on)
    assert snap.record_kind == "committee_report"
    assert {c.position for c in snap.casts} == {"do_pass", "do_not_pass", "without_recommendation"}
    assert snap.reported_counts == {"do_pass": 18, "do_not_pass": 12, "without_recommendation": 1}


# --- People, roles, and casts ----------------------------------------------------------------


def test_current_members_fill_every_seat(loaded: Any) -> None:
    rows = _rows(
        loaded,
        "select chamber_id, count(*), count(distinct district_id) from core.person_roles"
        " where end_date is null group by 1 order by 1",
    )
    assert rows == [("wa-lower", 98, 49), ("wa-upper", 49, 49)]
    per_district = _rows(
        loaded,
        "select count(*) from (select district_id from core.person_roles"
        " where end_date is null and chamber_id = 'wa-lower' group by 1 having count(*) <> 2) x",
    )
    assert per_district == [(0,)]


def test_roll_call_casts_carry_person_party_and_district(loaded: Any) -> None:
    rows = _rows(
        loaded,
        "select count(*), count(c.person_id), count(c.party_at_vote), count(c.district_at_vote)"
        " from core.vote_casts c join core.votes v on v.id = c.vote_id"
        " where v.record_kind = 'roll_call'",
    )
    total, person, party, district = rows[0]
    assert total > 1000
    assert person == party == district == total


def test_parse_members_skips_blank_stub_records() -> None:
    house = parse_members((FIXTURES / "roster" / "house-members.xml").read_bytes(), "wa-lower")
    assert all(m.family_name.strip() for m in house)
    assert {m.party for m in house} <= {"Democratic", "Republican"}


# --- Derived views ---------------------------------------------------------------------------


def test_needed_counts_follow_the_threshold(loaded: Any) -> None:
    rows = _rows(
        loaded,
        "select chamber_id, threshold, min(needed), max(needed) from core.vote_tallies"
        " where record_kind = 'roll_call' and threshold = 'majority_elected'"
        " group by 1, 2 order by 1",
    )
    assert rows == [
        ("wa-lower", "majority_elected", 50, 50),
        ("wa-upper", "majority_elected", 25, 25),
    ]


def test_party_majorities_and_breaks(loaded: Any) -> None:
    # Every party majority is aye or nay or a tie; every break is an aye or nay against it.
    bad = _rows(
        loaded,
        "select count(*) from core.vote_cast_flags where broke_with_party"
        " and (position not in ('aye', 'nay') or position = party_majority)",
    )
    assert bad == [(0,)]
    breaks = _rows(loaded, "select count(*) from core.vote_cast_flags where broke_with_party")
    assert breaks[0][0] > 0
    # The count agrees with party_unity.
    assert _rows(loaded, "select sum(broke_with_party) from core.party_unity") == breaks


def test_party_unity_is_with_party_over_eligible(loaded: Any) -> None:
    rows = _rows(
        loaded,
        "select count(*) from core.party_unity"
        " where unity <> round(with_party::numeric / eligible, 4)"
        " or with_party + broke_with_party <> eligible or unity < 0 or unity > 1",
    )
    assert rows == [(0,)]
    members = _rows(loaded, "select count(distinct person_id) from core.party_unity")
    assert members[0][0] >= 140


def test_changed_sides_and_split_districts(loaded: Any) -> None:
    changed = _rows(
        loaded,
        "select count(*) from core.vote_changed_sides"
        " where with_bill = 0 or against_bill = 0 or with_bill + against_bill > roll_calls",
    )
    assert changed == [(0,)]
    split = _rows(
        loaded,
        "select count(*), count(*) filter (where v.chamber_id <> 'wa-lower')"
        " from core.vote_split_districts s join core.votes v on v.id = s.vote_id",
    )
    total, outside_house = split[0]
    assert total > 0, "no House district split its two votes on any recorded roll call"
    assert outside_house == 0, "a Senate district has one member and cannot split"


# --- Tile layouts ----------------------------------------------------------------------------


def test_hungarian_finds_the_cheapest_assignment() -> None:
    cost = [[4.0, 1.0, 3.0], [2.0, 0.0, 5.0], [3.0, 2.0, 2.0]]
    assert hungarian(cost) == [1, 0, 2]
    assert hungarian([[5.0, 1.0, 9.0], [1.0, 5.0, 9.0]]) == [1, 0]


@pytest.mark.parametrize("chamber_id", ["wa-lower", "wa-upper"])
def test_tile_layout_is_complete_and_rebuilds_the_same(chamber_id: str) -> None:
    layout = read_layout(chamber_id)
    tiles = layout["tiles"]
    assert set(tiles) == set(POINTS["points"])
    cells = [tuple(c) for c in tiles.values()]
    assert len(set(cells)) == len(cells) == 49
    assert all(0 <= c < layout["cols"] and 0 <= r < layout["rows"] for c, r in cells)
    points = {k: (v[0], v[1]) for k, v in POINTS["points"].items()}
    assert build_layout(points, layout["cols"], layout["rows"]) == tiles


def test_tiles_loaded_for_every_district(loaded: Any) -> None:
    rows = _rows(
        loaded,
        "select d.chamber_id, count(t.district_id), count(t.checked_by) from core.districts d"
        " left join core.district_tiles t on t.district_id = d.id group by 1 order by 1",
    )
    assert rows == [("wa-lower", 49, 0), ("wa-upper", 49, 0)]


# --- Committee titles from the committee pages (K-750, decision 0714) ------------------------


def _titled(conn: Any, acronym: str) -> list[tuple[str, str]]:
    return _rows(
        conn,
        "select m.role, p.family_name from core.committee_members m"
        " join core.committees c on c.id = m.committee_id join core.people p on p.id = m.person_id"
        " join core.sessions s on s.id = m.session_id"
        " where c.short_name = %s and s.identifier = '2025-2026' and m.role <> 'member'"
        " order by 1, 2",
        (acronym,),
    )


def test_every_washington_committee_has_its_chair(loaded: Any) -> None:
    rows = _rows(
        loaded,
        "select c.short_name from core.committees c where c.jurisdiction_id = %s"
        " and exists (select 1 from core.committee_members m where m.committee_id = c.id)"
        " and not exists (select 1 from core.committee_members m where m.committee_id = c.id"
        "   and m.role = 'chair')",
        ("ocd-jurisdiction/country:us/state:wa/government",),
    )
    # The Lieutenant Governor chairs Senate Rules and is no member of the Legislature, so the
    # roster has no person for him (decision 0714); its vice chair is stored.
    assert rows == [("RULE",)]
    assert ("vice_chair", "Conway") in _titled(loaded, "RULE")
    assert ("chair", "Reeves") in _titled(loaded, "AGNR")
    assert {("vice_chair", "Stanford"), ("vice_chair", "Trudeau"), ("vice_chair", "Frame")} <= set(
        _titled(loaded, "WM")
    )


def test_page_titles_replace_the_stored_ones(loaded: Any) -> None:
    """A new chair on the page replaces the stored titles; the member rows stay. Rolled back."""
    from kestrel_ingest.adapters.wa_wslws.roster import _titles

    cur = loaded.cursor()
    try:
        cur.execute(
            "select m.committee_id, m.session_id, m.person_id from core.committee_members m"
            " join core.committees c on c.id = m.committee_id"
            " join core.people p on p.id = m.person_id join core.sessions s on s.id = m.session_id"
            " where c.short_name = 'AGNR' and s.identifier = '2025-2026' and m.role = 'member'"
            " and p.family_name = 'Springer'"
        )
        committee_id, session_id, springer = cur.fetchone()
        _titles(cur, str(committee_id), str(session_id), [("chair", str(springer))])
        cur.execute(
            "select m.role, p.family_name from core.committee_members m"
            " join core.people p on p.id = m.person_id where m.committee_id = %s"
            " and m.session_id = %s and m.role <> 'member'",
            (committee_id, session_id),
        )
        assert [tuple(r) for r in cur.fetchall()] == [("chair", "Springer")]
        cur.execute(
            "select count(*) from core.committee_members where committee_id = %s"
            " and session_id = %s and role = 'member'",
            (committee_id, session_id),
        )
        assert cur.fetchone()[0] == 11
    finally:
        loaded.rollback()


def test_settling_a_past_biennium_leaves_the_next_ones_roles_open(loaded: Any) -> None:
    """A 2025-26 roster run ended the roles the 2027-28 run had opened for members-elect,
    because no 2026 roll call names them (K-750). Rolled back."""
    from datetime import date

    from kestrel_ingest.adapters.wa_wslws.roster import settle_roles

    cur = loaded.cursor()
    try:
        cur.execute(
            "insert into core.people (full_name, given_name, family_name, sort_name)"
            " values ('Pat Elect', 'Pat', 'Elect', 'Elect, Pat') returning id"
        )
        person = cur.fetchone()[0]
        cur.execute(
            "insert into core.person_source_ids (person_id, source, source_id)"
            " values (%s, 'wa-wslws', 'k750-elect')",
            (person,),
        )
        cur.execute(
            "insert into core.person_roles (person_id, chamber_id, district_id, party, start_date)"
            " select %s, 'wa-lower', id, 'Democratic', '2027-01-01' from core.districts"
            " where chamber_id = 'wa-lower' and code = '1' returning id",
            (person,),
        )
        role = cur.fetchone()[0]
        settle_roles(cur, date(2025, 1, 1))
        cur.execute("select end_date from core.person_roles where id = %s", (role,))
        assert cur.fetchone()[0] is None
    finally:
        loaded.rollback()
