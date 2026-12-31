"""The dashboard job (K-11, spec section 7) against the seed in fixtures/dashboards_seed.sql.

Each test runs in a scratch database copied from the migrated one (KESTREL_DB_NAME). The seed
is loaded as the local superuser, standing in for the normalizer; the job runs as kestrel_ml,
the only writer of `ml` (AGENTS.md rule 2). Local passwords are in
docs/decisions/0001-k01-local-database.md.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ml.dashboards.figures import VOTES, figure_session
from kestrel_ml.dashboards.panels import seat_counts
from kestrel_ml.dashboards.refresh import (
    CURRENT_SESSION,
    LOCK_KEY,
    SUBJECT_MENU_SIZE,
    TOPIC_NEWEST,
    refresh_all,
)
from kestrel_ml.dashboards.stem_collision import collides, collision_case, topic_key
from kestrel_ml.dashboards.topics import TOPICS

from scripts.testing import scratch_db as scratch_dbs

FIXTURES = Path(__file__).resolve().parent / "fixtures"
# K-11's Washington and Congress, then K-51's Oregon (loaded, not current) and Idaho (empty).
SEEDS = (FIXTURES / "dashboards_seed.sql", FIXTURES / "national_seed.sql")
HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
DB = os.environ.get("KESTREL_DB_NAME", "kestrel")
TODAY = date(2026, 11, 20)

WA_NOW = "00000000-0000-7000-8000-000000000a25"


def _connect(database: str, user: str) -> Any:
    return pg8000.dbapi.connect(host=HOST, database=database, user=user, password=user)


def _admin(sql: str) -> None:
    conn = _connect("postgres", "kestrel")
    try:
        conn.autocommit = True
        conn.cursor().execute(sql)
    finally:
        conn.close()


@pytest.fixture
def db() -> Iterator[str]:
    name = f"{DB}_dash{uuid.uuid4().hex[:8]}"
    _admin(f'create database "{name}" template "{DB}"')
    try:
        su = _connect(name, "kestrel")
        try:
            for seed in SEEDS:
                su.cursor().execute(seed.read_text())
            su.commit()
        finally:
            su.close()
        yield name
    finally:
        scratch_dbs.release(name)


@pytest.fixture
def ml(db: str) -> Iterator[Any]:
    conn = _connect(db, "kestrel_ml")
    try:
        yield conn
    finally:
        conn.close()


def rows(conn: Any, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, params) if params else cur.execute(sql)
    out = list(cur.fetchall())
    conn.commit()
    return out


def figures(conn: Any, scope: str, panel: str) -> dict[tuple[str | None, str, str], float]:
    """(chamber, group label, measure) -> value."""
    return {
        (ch, label, measure): value
        for ch, label, measure, value in rows(
            conn,
            "select chamber_id, label, measure, value from ml.dashboard_figures"
            " where scope = %s and panel = %s",
            (scope, panel),
        )
    }


def facts(conn: Any, scope: str, panel: str) -> dict[str, Any]:
    (f,) = rows(
        conn,
        "select facts from ml.dashboard_panels where scope = %s and panel = %s",
        (scope, panel),
    )[0]
    return f  # type: ignore[no-any-return]


def test_washington_dashboard(ml: Any) -> None:
    result = refresh_all(ml, today=TODAY)
    assert result.dashboards == ["us", "id", "or", "wa"]
    assert result.maps == ["us-lower-wa", "wa-lower", "wa-upper"]

    makeup = figures(ml, "wa", "makeup")
    assert makeup[("wa-lower", "Democratic", "seats")] == 3  # the former member is not counted
    assert makeup[("wa-lower", "Republican", "seats")] == 3
    assert makeup[("wa-lower", "All members", "seats")] == 6
    assert makeup[("wa-upper", "Democratic", "seats")] == 2
    control = facts(ml, "wa", "makeup")["control"]
    assert control["wa-lower"]["majority"] is None  # a tie holds no majority
    assert control["wa-upper"]["majority"] == "Democratic"
    assert facts(ml, "wa", "makeup")["governorLoaded"] is False

    pace = figures(ml, "wa", "pace")
    assert pace == {
        (None, "2025-26 session", "introduced"): 30,
        (None, "2025-26 session", "passed"): 6,
        (None, "2023-24 session", "introduced"): 5,
        (None, "2023-24 session", "passed"): 2,
    }
    assert facts(ml, "wa", "pace")["cutoffs"]["2023-2024"] == "2024-11-15"

    # Topics come from the fixed word lists since K-59 (decision 0070), and these titles name
    # none; test_dashboard_metrics.py counts topics in Montana.
    assert figures(ml, "wa", "topics") == {}
    sponsors = figures(ml, "wa", "sponsors")
    assert sorted(v for (ch, _, _), v in sponsors.items() if ch == "wa-lower") == [6, 6, 6, 6]
    assert sorted(v for (ch, _, _), v in sponsors.items() if ch == "wa-upper") == [2, 2, 2]
    assert figures(ml, "wa", "committees") == {
        ("wa-lower", "Appropriations", "bills"): 12,
        ("wa-lower", "Education", "bills"): 12,
        ("wa-upper", "Ways and Means", "bills"): 6,
    }
    # Bills behind each chart, for the "fewer than 20 bills shows a table" rule.
    assert facts(ml, "wa", "sponsors")["billCounts"] == {
        "wa-lower|sponsored": 24,
        "wa-upper|sponsored": 6,
    }
    assert facts(ml, "wa", "topics")["billCounts"] == {}
    assert facts(ml, "wa", "pace")["billCounts"] == {"|introduced": 35, "|passed": 8}


def test_congress_dashboard(ml: Any) -> None:
    refresh_all(ml, today=TODAY)
    makeup = figures(ml, "us", "makeup")
    assert makeup[("us-lower", "Democratic", "seats")] == 3
    assert makeup[("us-lower", "Republican", "seats")] == 2
    assert makeup[("us-upper", "Democratic", "seats")] == 2
    control = facts(ml, "us", "makeup")["control"]
    assert control["us-lower"]["majority"] == "Democratic"

    # The 120th Congress has not started, so the 119th is current; the 118th is the prior one.
    assert figures(ml, "us", "pace") == {
        (None, "119th Congress", "introduced"): 8,
        (None, "119th Congress", "passed"): 2,
        (None, "118th Congress", "introduced"): 3,
        (None, "118th Congress", "passed"): 1,
    }
    # Spec section 15: a tie is no majority, and the committee vote is left out.
    assert figures(ml, "us", "unity") == {
        ("us-lower", "Democratic", "unity"): 83.3,
        ("us-lower", "Democratic", "unity_votes"): 2,
        ("us-lower", "Republican", "unity"): 100.0,
        ("us-lower", "Republican", "unity_votes"): 2,
    }
    (bills,) = rows(
        ml,
        "select array(select b.identifier from unnest(f.bill_ids) x(id)"
        "  join core.bills b on b.id = x.id order by 1)"
        " from ml.dashboard_figures f where scope = 'us' and panel = 'unity'"
        " and label = 'Democratic' and measure = 'unity'",
    )[0]
    assert bills == ["H.R. 1", "H.R. 2"]
    sources = {
        s["adapter"]
        for s in rows(
            ml, "select sources from ml.dashboard_panels where scope = 'us' and panel = 'unity'"
        )[0][0]
    }
    assert sources == {"govinfo-billstatus", "us-votes"}


def test_every_number_has_its_bills_and_every_panel_its_sources(ml: Any) -> None:
    """The Done-when, on the job's side: each figure carries the bills (or members) behind it,
    as many as the number says, and each panel names its sources with an as-of time."""
    result = refresh_all(ml, today=TODAY)
    expected = {(scope, p) for scope, ps in result.panels.items() for p in ps}
    expected |= {(k, "district_map") for k in ("us-lower-wa", "wa-lower", "wa-upper")}
    panels = rows(ml, "select scope, panel, sources from ml.dashboard_panels")
    assert {(s, p) for s, p, _ in panels} == expected
    for scope, panel, sources in panels:
        if scope == "id":
            continue  # nothing is loaded for Idaho, so its summary names no source
        assert sources, (scope, panel)
        for s in sources:
            assert s["adapter"] and s["asOf"], (scope, panel, s)
    figs = rows(
        ml,
        "select scope, panel, measure, value, cardinality(bill_ids), cardinality(person_ids)"
        " from ml.dashboard_figures",
    )
    assert len(figs) > 40
    for scope, panel, measure, value, n_bills, n_people in figs:
        if measure == "unity":
            assert n_bills, (scope, panel)
        elif measure == "unity_votes":
            assert n_bills and value >= 1, (scope, panel)
        elif measure in (
            "enactment_rate",
            "actions_per_week",
            "median_days",
            "share_change",
            "bipartisan_share",
            "reported_share",
            "passed_share",
            "top_topic",
            "missed_rate",
            "cosponsor_bipartisan",
        ):
            assert n_bills is not None, (scope, panel, measure)
        elif measure in ("polsby_popper", "residents_per_seat"):
            # A shape score and a population ratio stand on the district's or chamber's members.
            assert n_people is not None, (scope, panel, measure)
        else:
            assert value == (n_bills if n_bills is not None else n_people), (scope, panel, measure)
    # The sources are the newest successful run of each adapter; the failed run is ignored.
    (wa,) = rows(
        ml, "select sources from ml.dashboard_panels where scope = 'wa' and panel = 'pace'"
    )[0]
    assert wa == [{"adapter": "wa-wslws", "asOf": "2026-11-19T18:00:00+00:00"}]


def test_district_maps(ml: Any) -> None:
    refresh_all(ml, today=TODAY)
    maps = rows(ml, "select map_key, name, bbox from ml.district_maps order by 1")
    assert [(k, n) for k, n, _ in maps] == [
        ("us-lower-wa", "Washington, U.S. House districts"),
        ("wa-lower", "Washington, House of Representatives"),
        ("wa-upper", "Washington, Senate"),
    ]
    # Each box is west, south, east, north, inside Washington.
    for _, _, (w, s, e, n) in maps:
        assert -125 < w < e < -116 and 45 < s < n < 49.5
    shapes = rows(
        ml,
        "select s.code, jsonb_array_length(s.members), s.figures, cardinality(s.bbox)"
        " from ml.district_shapes s where s.map_key = 'wa-lower' order by s.code",
    )
    # The retired 2012 plan is not on the map; each current district has its members and box.
    assert [(c, n, f["sponsored"]["value"]) for c, n, f, _ in shapes] == [
        ("1", 2, 12),
        ("2", 2, 12),
        ("3", 2, 0),
    ]
    assert all(b == 4 for *_, b in shapes)
    # Every district has a shape score in (0, 1], and its figure row is the one the shape names.
    for _, _, f, _ in shapes:
        assert 0 < f["polsby_popper"]["value"] <= 1 and f["polsby_popper"]["bills"] == 0
        (value,) = rows(
            ml,
            "select value from ml.dashboard_figures where id = %s",
            (f["sponsored"]["id"],),
        )[0]
        assert value == f["sponsored"]["value"]
    seats = figures(ml, "us-lower-wa", "district_map")
    assert seats[("us-lower", "Democratic", "seats")] == 3
    assert seats[("us-lower", "Republican", "seats")] == 2


def test_a_failed_map_leaves_the_others_refreshed(ml: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """A map whose refresh raises (a statement timeout, say) is rolled back alone and reported,
    and the maps after it still refresh, so one slow chamber cannot leave the whole map stale."""
    from kestrel_ml.dashboards import refresh

    real = refresh.refresh_map

    def flaky(conn: Any, spec: Any, *args: Any) -> None:
        if spec.key == "us-lower-wa":
            raise RuntimeError("canceling statement due to statement timeout")
        real(conn, spec, *args)

    monkeypatch.setattr(refresh, "refresh_map", flaky)
    result = refresh_all(ml, today=TODAY)
    assert result.failed == ["us-lower-wa"]
    assert result.maps == ["wa-lower", "wa-upper"]
    members = rows(
        ml,
        "select count(*) from ml.district_shapes where map_key = 'wa-lower'"
        " and jsonb_array_length(members) > 0",
    )
    assert members[0][0] == 3


def test_a_failed_dashboard_leaves_the_others_counted(
    ml: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A legislature whose dashboard raises (a statement timeout, say) keeps its last count and
    is reported, and the legislatures and maps after it still count."""
    from kestrel_ml.dashboards import refresh

    real = refresh.refresh_dashboard
    found = [abbr for abbr, _ in refresh.legislatures(ml)]
    ml.rollback()
    assert len(found) >= 2
    bad = found[0]

    def flaky(conn: Any, abbr: str, *args: Any) -> tuple[str, ...]:
        if abbr == bad:
            raise RuntimeError("canceling statement due to statement timeout")
        return real(conn, abbr, *args)

    monkeypatch.setattr(refresh, "refresh_dashboard", flaky)
    result = refresh_all(ml, today=TODAY)
    assert result.failed == [bad]
    assert result.dashboards == found[1:]
    assert result.maps
    assert rows(ml, "select count(*) from ml.dashboard_panels where scope = %s", (bad,))[0][0] == 0


def test_district_scores(ml: Any) -> None:
    """The Legislator score overlay: party unity and missed votes from floor roll calls, and the
    bipartisan cosponsor rate from sponsors, per district (spec sections 7, 8, and 15)."""
    refresh_all(ml, today=TODAY)
    out = rows(
        ml,
        "select s.code, f.measure, f.value, cardinality(f.bill_ids)"
        " from ml.district_shapes s join ml.dashboard_figures f"
        "   on f.scope = s.map_key and f.panel = 'district_map' and f.grp = s.district_id::text"
        " where s.map_key = 'us-lower-wa'"
        "   and f.measure in ('unity', 'missed_rate', 'cosponsor_bipartisan')"
        " order by 1, 2",
    )
    got = {(c, m): (v, n) for c, m, v, n in out}
    assert got, "the House roll calls in the seed give each voting district a score"
    for (_, m), (v, n) in got.items():
        assert 0 <= v <= 100 and n > 0, m
    # A committee vote never counts: the bills behind unity are floor roll call bills only.
    floor = {
        b
        for (b,) in rows(
            ml,
            "select distinct bill_id::text from core.votes where chamber_id = 'us-lower'"
            " and committee_id is null and record_kind = 'roll_call'",
        )
    }
    for (b,) in rows(
        ml,
        "select unnest(bill_ids)::text from ml.dashboard_figures"
        " where scope = 'us-lower-wa' and measure in ('unity', 'missed_rate')",
    ):
        assert b in floor


def test_district_scores_match_the_casts(ml: Any) -> None:
    """Party unity and the missed-vote rate per district equal the section 15 formula worked out
    here from the casts one by one (K-202 counts each cast's party majority in one pass)."""
    refresh_all(ml, today=TODAY)
    key = "us-lower-wa"
    (jur,) = rows(ml, "select id from core.jurisdictions where abbr = 'us'")[0]
    session = figure_session(ml, jur, TODAY, VOTES, chamber_id="us-lower")
    assert session is not None
    casts = rows(
        ml,
        "with rp as (select distinct on (person_id) person_id, party from core.person_roles"
        "  where chamber_id = 'us-lower' order by person_id, start_date desc)"
        " select vc.vote_id::text, vc.person_id::text, vc.position,"
        "   coalesce(vc.party_at_vote, rp.party)"
        " from core.vote_casts vc join core.votes v on v.id = vc.vote_id"
        " left join rp on rp.person_id = vc.person_id"
        " where v.session_id = %s and v.chamber_id = 'us-lower' and v.record_kind = 'roll_call'"
        "   and v.committee_id is null and v.removed_at is null and vc.person_id is not null"
        "   and vc.position in ('aye', 'nay', 'present', 'not_voting', 'excused', 'absent',"
        "                       'paired_aye', 'paired_nay')",
        (session.id,),
    )

    def letter(p: str | None) -> str:
        p = p or ""
        if p.lower().startswith("dem") or p == "D":
            return "D"
        if p.lower().startswith("rep") or p == "R":
            return "R"
        return "O"

    tally: dict[tuple[str, str], int] = {}
    for vote, _, pos, party in casts:
        if letter(party) in ("D", "R") and pos in ("aye", "nay"):
            k = (vote, letter(party))
            tally[k] = tally.get(k, 0) + (1 if pos == "aye" else -1)
    members: dict[str, set[str]] = {}
    for d, person in rows(
        ml,
        "select s.district_id::text, r.person_id::text from ml.district_shapes s"
        " join core.person_roles r on r.district_id = s.district_id"
        " and r.start_date <= %s and (r.end_date is null or r.end_date > %s)"
        " where s.map_key = %s",
        (TODAY, TODAY, key),
    ):
        members.setdefault(d, set()).add(person)
    want: dict[tuple[str, str], float] = {}
    for d, people in members.items():
        mine = [c for c in casts if c[1] in people]
        unity = [
            (pos == ("aye" if tally[(v, letter(p))] > 0 else "nay"))
            for v, _, pos, p in mine
            if letter(p) in ("D", "R") and pos in ("aye", "nay") and tally[(v, letter(p))] != 0
        ]
        if unity:
            want[(d, "unity")] = round(100.0 * sum(unity) / len(unity), 1)
        if mine:
            missed = sum(1 for c in mine if c[2] in ("absent", "excused", "not_voting"))
            want[(d, "missed_rate")] = round(100.0 * missed / len(mine), 1)
    got = {
        (g, m): v
        for g, m, v in rows(
            ml,
            "select grp, measure, value from ml.dashboard_figures"
            " where scope = %s and panel = 'district_map'"
            "   and measure in ('unity', 'missed_rate')",
            (key,),
        )
    }
    assert want and any(m == "unity" for _, m in want)
    assert got == want


def test_district_activity(ml: Any) -> None:
    """The state map's bill measures per district (K-182): over the bills each district's current
    members sponsor, the same definitions as the summary panel, so every state mode has a
    district version (Rising topic aside, decision 0270)."""
    refresh_all(ml, today=TODAY)
    shapes = rows(
        ml,
        "select s.code, s.figures from ml.district_shapes s where s.map_key = 'wa-lower'"
        " order by s.code",
    )
    for code, f in shapes:
        sponsored = f["sponsored"]["value"]
        for m in ("acted_7d", "actions_per_week", "enacted"):
            assert m in f, (code, m)
        assert f["acted_7d"]["value"] <= sponsored and f["enacted"]["value"] <= sponsored
        if sponsored:
            assert f["enactment_rate"]["value"] == round(100 * f["enacted"]["value"] / sponsored, 1)
        else:
            # No sponsored bills: no rate (not 0%), and no median.
            assert "enactment_rate" not in f and "median_days" not in f, code
    # The bills behind each district figure are bills that district's members sponsor.
    for measure in ("acted_7d", "actions_per_week", "enacted", "median_days"):
        for code, extra in rows(
            ml,
            "select s.code, cardinality(array(select unnest(f.bill_ids) except"
            "   select unnest(p.bill_ids)))"
            " from ml.district_shapes s"
            " join ml.dashboard_figures f on f.scope = s.map_key and f.panel = 'district_map'"
            "  and f.grp = s.district_id::text and f.measure = %s"
            " join ml.dashboard_figures p on p.scope = s.map_key and p.panel = 'district_map'"
            "  and p.grp = s.district_id::text and p.measure = 'sponsored'"
            " where s.map_key = 'wa-lower'",
            (measure,),
        ):
            assert extra == 0, (code, measure)
    # A map gives every new measure a figure or a reason (K-173): none is silently blank.
    reasons = facts(ml, "wa-lower", "district_map")["reasons"]
    present = {
        m
        for (m,) in rows(
            ml,
            "select distinct measure from ml.dashboard_figures"
            " where scope = 'wa-lower' and panel = 'district_map'",
        )
    }
    for m in ("acted_7d", "actions_per_week", "enacted", "enactment_rate", "median_days"):
        assert m in present or m in reasons, m


def test_refresh_is_stable(ml: Any) -> None:
    """Figure ids come from their keys, so links stay the same across refreshes."""
    refresh_all(ml, today=TODAY)
    first = rows(ml, "select id, value from ml.dashboard_figures order by id")
    shapes = rows(
        ml, "select map_key, district_id, figures, bbox from ml.district_shapes order by 1, 2"
    )
    refresh_all(ml, today=TODAY)
    assert rows(ml, "select id, value from ml.dashboard_figures order by id") == first
    assert (
        rows(ml, "select map_key, district_id, figures, bbox from ml.district_shapes order by 1, 2")
        == shapes
    )


def test_national_row(ml: Any) -> None:
    """Each run replaces the national table's one row (K-188, decision 0278) with what
    ml.national_legislatures() reads: every legislature, its summary figures, its chambers, its
    makeup, and its seats, in the order the web app lists them."""
    refresh_all(ml, today=TODAY)
    ((payload, computed),) = rows(ml, "select payload, computed_at from ml.dashboard_national")
    assert computed is not None
    assert [r["abbr"] for r in payload["rows"]] == [
        a
        for (a,) in rows(
            ml,
            "select abbr from core.jurisdictions"
            " where kind in ('federal', 'state', 'district', 'territory') order by name",
        )
    ]
    assert {"us", "wa", "or", "id"} <= {r["abbr"] for r in payload["rows"]}
    wa = next(r for r in payload["rows"] if r["abbr"] == "wa")
    assert wa["facts"] == facts(ml, "wa", "summary")
    ((n_summary,),) = rows(ml, "select count(*) from ml.dashboard_figures where panel = 'summary'")
    assert len(payload["figures"]) == n_summary > 0
    assert {
        (f["label"], f["measure"]): f["value"] for f in payload["figures"] if f["scope"] == "wa"
    } == {
        (label, measure): value
        for (_, label, measure), value in figures(ml, "wa", "summary").items()
    }
    seats = [f for f in payload["seats"] if f["scope"] == "or"]
    assert seats and all(f["measure"] == "seats" and f["grp"] != "*" for f in seats)
    assert {m["scope"] for m in payload["makeup"]} >= {"wa", "or", "us"}
    assert any(c["abbr"] == "wa" for c in payload["chambers"])
    # A second run replaces the row; it never adds one.
    refresh_all(ml, today=TODAY)
    assert rows(ml, "select count(*) from ml.dashboard_national")[0][0] == 1
    (same,) = rows(ml, "select payload = ml.national_legislatures() from ml.dashboard_national")[0]
    assert same


def test_home_row_is_the_home_lists(ml: Any) -> None:
    """Each run replaces ml.dashboard_home's one row (decision 0289) with ml.home_national(): the
    week's bill actions, the newest floor roll calls, and how many floor roll calls there are."""
    refresh_all(ml, today=TODAY)
    ((payload, computed),) = rows(ml, "select payload, computed_at from ml.dashboard_home")
    assert computed is not None
    assert set(payload) == {"actions", "votes", "voteTotal"}
    assert len(payload["votes"]) <= 6 and len(payload["actions"]) <= 12
    assert payload["voteTotal"] >= len(payload["votes"])
    refresh_all(ml, today=TODAY)
    assert rows(ml, "select count(*) from ml.dashboard_home")[0][0] == 1
    (same,) = rows(ml, "select payload = ml.home_national() from ml.dashboard_home")[0]
    assert same


def test_second_copy_exits(db: str, ml: Any) -> None:
    other = _connect(db, "kestrel_ml")
    try:
        other.cursor().execute("select pg_advisory_lock(%s)", (LOCK_KEY,))
        other.commit()
        result = refresh_all(ml, today=TODAY)
        assert result.dashboards == [] and result.skipped == ["another refresh is running"]
    finally:
        other.close()


def test_job_role_writes_only_ml(ml: Any) -> None:
    """kestrel_ml reads core and ingest.runs but cannot write them (AGENTS.md rule 2), and the
    web role can only read the dashboard tables."""
    (ok,) = rows(
        ml,
        "select bool_and(not has_table_privilege('kestrel_ml', t, 'insert')"
        "  and not has_table_privilege('kestrel_ml', t, 'update')"
        "  and not has_table_privilege('kestrel_ml', t, 'delete'))"
        " from unnest(array['core.bills', 'core.people', 'core.districts', 'ingest.runs']) t",
    )[0]
    assert ok
    (web,) = rows(
        ml,
        "select bool_and(has_table_privilege('kestrel_web', t, 'select')"
        "  and not has_table_privilege('kestrel_web', t, 'insert'))"
        " from unnest(array['ml.dashboard_panels', 'ml.dashboard_figures', 'ml.district_maps',"
        "                   'ml.district_shapes', 'ml.bill_counts', 'ml.dashboard_national',"
        "                   'ml.dashboard_home', 'ml.bill_menus', 'ml.bill_facet_counts',"
        "                   'ml.bill_topic_counts']) t",
    )[0]
    assert web


@pytest.mark.skipif(
    not (Path(__file__).resolve().parents[3] / "infra/cron").exists(),
    reason="open-core mode: requires infra/cron",
)
def test_cron_runs_the_job() -> None:
    """The job is scheduled on the worker server (AGENTS.md rule 24)."""
    crontab = (Path(__file__).resolve().parents[3] / "infra" / "cron" / "crontab").read_text()
    line = next(x for x in crontab.splitlines() if "kestrel_ml.dashboards" in x)
    assert line.split()[:5] == ["41", "*", "*", "*", "*"]
    assert "/srv/kestrel/infra/worker/run.sh python -m kestrel_ml.dashboards" in line


# K-51: a dashboard for every legislature, and the national map's figures.


def test_every_legislature_gets_its_panels(ml: Any) -> None:
    """Each legislature gets the panels its data supports: unity only with floor roll calls
    (always for Congress), and only a summary when nothing is loaded yet."""
    result = refresh_all(ml, today=TODAY)
    state = (
        "makeup",
        "pace",
        "topics",
        "bottlenecks",
        "passage_time",
        "sponsors",
        "sponsor_success",
        "bipartisan",
        "committees",
    )
    assert result.panels == {
        "us": (*state, "unity", "summary"),
        "id": ("summary",),
        "or": (*state, "summary"),
        "wa": (*state, "summary"),
    }
    # An Open States state with one session a year: this year's session, against last year's.
    assert figures(ml, "or", "pace") == {
        (None, "2026 Regular Session", "introduced"): 25,
        (None, "2026 Regular Session", "passed"): 5,
        (None, "2025 Regular Session", "introduced"): 4,
        (None, "2025 Regular Session", "passed"): 0,
    }
    makeup = figures(ml, "or", "makeup")
    assert makeup[("or-lower", "All members", "seats")] == 2
    assert facts(ml, "id", "summary") == {
        "loaded": False,
        "notCurrent": [],
        "topTopic": None,
        "reasons": {},
        "billCounts": {},
    }


def test_national_map_figures(ml: Any) -> None:
    refresh_all(ml, today=TODAY)
    assert figures(ml, "or", "summary") == {
        (None, "Bills this session", "introduced"): 25,
        (None, "Enacted", "enacted"): 5,
        (None, "Enactment rate", "enactment_rate"): 20.0,
        (None, "Bills acted on in the last 7 days", "acted_7d"): 3,
        (None, "Actions per week, last 28 days", "actions_per_week"): 2.0,
    }
    # The rate links to the bills enacted, and actions per week to the 6 bills acted on.
    behind = dict(
        rows(
            ml,
            "select measure, cardinality(bill_ids) from ml.dashboard_figures"
            " where scope = 'or' and panel = 'summary'",
        )
    )
    assert behind["enactment_rate"] == 5 and behind["actions_per_week"] == 6
    # Washington's 2025-26 session: 30 bills, none enacted yet, no recent actions.
    wa = figures(ml, "wa", "summary")
    assert wa[(None, "Bills this session", "introduced")] == 30
    assert wa[(None, "Enactment rate", "enactment_rate")] == 0
    assert wa[(None, "Bills acted on in the last 7 days", "acted_7d")] == 0
    # Oregon's source is past its freshness target; Washington's has no health row.
    assert facts(ml, "or", "summary")["notCurrent"] == [
        {"adapter": "openstates", "lastSuccess": "2026-11-10T06:30:00+00:00"}
    ]
    assert facts(ml, "wa", "summary")["notCurrent"] == []
    # Nothing to count for Idaho: no figures, and the panel says it is not loaded.
    assert figures(ml, "id", "summary") == {}


def _seed(db: str, sql: str) -> None:
    su = _connect(db, "kestrel")
    try:
        su.cursor().execute(sql)
        su.commit()
    finally:
        su.close()


OR = "ocd-jurisdiction/country:us/state:or/government"


def test_as_of_is_the_legislatures_own_run(db: str, ml: Any) -> None:
    """Open States logs each state as its own run under one adapter: a later Idaho run must not
    date Oregon's figures."""
    _seed(
        db,
        "insert into ingest.runs (id, adapter, jurisdiction_id, kind, status, started_at,"
        " finished_at, code_version) overriding system value values (912, 'openstates',"
        " 'ocd-jurisdiction/country:us/state:id/government', 'live', 'succeeded',"
        " '2026-11-15 06:00Z', '2026-11-15 06:30Z', 'test')",
    )
    refresh_all(ml, today=TODAY)
    for panel in ("summary", "pace", "makeup"):
        (sources,) = rows(
            ml,
            "select sources from ml.dashboard_panels where scope = 'or' and panel = %s",
            (panel,),
        )[0]
        assert sources == [{"adapter": "openstates", "asOf": "2026-11-10T06:30:00+00:00"}], panel


def test_majority_of_seats_filled_without_a_seat_total(db: str, ml: Any) -> None:
    """Open States rosters record no seat total; the majority is then of the seats filled."""
    _seed(
        db,
        "update core.chambers set seats = null where id = 'or-upper';"
        " insert into core.people (id, full_name, sort_name, last_run_id) values"
        "  ('00000000-0000-7000-8000-000000000f03', 'Tess Hale', 'Hale, Tess', 911);"
        " insert into core.person_roles (person_id, chamber_id, party, start_date) values"
        "  ('00000000-0000-7000-8000-000000000f03', 'or-upper', 'Democratic', '2025-01-13');",
    )
    refresh_all(ml, today=TODAY)
    control = facts(ml, "or", "makeup")["control"]
    assert control["or-upper"]["majority"] == "Democratic"
    assert control["or-lower"]["majority"] is None  # one each of two seats: a tie


def test_a_fusion_label_counts_for_its_first_party(db: str, ml: Any) -> None:
    """K-92 (decision 0109): New York's rosters name every ballot line, as in
    "Democratic/Working Families". Three Democrats under two labels against two Republicans
    under one is a Democratic majority, not no majority."""
    people = [
        ("f11", "Democratic/Working Families"),
        ("f12", "Democratic/Working Families"),
        ("f13", "Democratic"),
        ("f14", "Republican/Conservative"),
        ("f15", "Republican/Conservative"),
    ]
    _seed(
        db,
        "update core.chambers set seats = null where id = 'or-upper';"
        + "".join(
            f" insert into core.people (id, full_name, sort_name, last_run_id) values"
            f" ('00000000-0000-7000-8000-000000000{k}', 'Member {k}', 'Member, {k}', 911);"
            f" insert into core.person_roles (person_id, chamber_id, party, start_date) values"
            f" ('00000000-0000-7000-8000-000000000{k}', 'or-upper', '{party}', '2025-01-13');"
            for k, party in people
        ),
    )
    refresh_all(ml, today=TODAY)
    assert facts(ml, "or", "makeup")["control"]["or-upper"]["majority"] == "Democratic"
    seats = {
        label: value
        for (ch, label, measure), value in figures(ml, "or", "makeup").items()
        if ch == "or-upper" and measure == "seats"
    }
    assert seats == {"Democratic": 3, "Republican": 2, "All members": 5}


def test_a_special_session_never_replaces_its_regular_session(db: str, ml: Any) -> None:
    """A special session with its own bill numbers does not replace the regular session it
    follows, open or closed: the regular session has bills, so its figures stay (decision 0266)."""
    _seed(
        db,
        "insert into core.sessions (id, jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date, end_date) values ('00000000-0000-7000-8000-00000000f0a1', "
        f"'{OR}', '2026S1', '2026 First Special Session', 'special', true,"
        " '2026-11-16', '2026-11-25');"
        " insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
        "  base_number, identifier, title, stage, introduced_on, last_action_on, content_hash,"
        "  changed_at, last_run_id)"
        f" select '{OR}', '00000000-0000-7000-8000-00000000f0a1', 'or-lower', 'HB',"
        "  4900 + n, 'HB ' || (4900 + n), 'Relating to special subject ' || n, 'in_committee',"
        "  '2026-11-16', '2026-11-16', '\\x00', now(), 911 from generate_series(1, 12) as n;",
    )
    refresh_all(ml, today=TODAY)
    assert figures(ml, "or", "summary")[(None, "Bills this session", "introduced")] == 25
    refresh_all(ml, today=date(2026, 11, 30))
    assert figures(ml, "or", "summary")[(None, "Bills this session", "introduced")] == 25


def test_job_reads_freshness() -> None:
    """The national map's "Not current" mark reads ingest.adapter_health (decision 0061)."""
    schema = (
        Path(__file__).resolve().parents[3] / "packages" / "schema" / "schema.sql"
    ).read_text()
    assert "grant select on ingest.adapter_health to kestrel_ml;" in schema


def test_representation(db: str, ml: Any) -> None:
    """Residents per seat in each chamber, once every district's Vintage 2025 estimate is loaded
    (the Representation mode); a chamber missing any district's estimate gets no figure, and the
    2020 count alone gives none."""
    refresh_all(ml, today=TODAY)
    assert not rows(ml, "select 1 from ml.dashboard_figures where measure = 'residents_per_seat'")
    su = _connect(db, "kestrel")
    try:
        su.cursor().execute("update core.districts set population = 100000 where valid_to is null")
        su.cursor().execute(
            "update core.districts set population_estimate = 120000,"
            " population_estimate_date = '2025-07-01' where chamber_id = 'wa-lower'"
            " and valid_to is null"
        )
        su.cursor().execute(
            "insert into ingest.runs (adapter, kind, status, started_at, finished_at,"
            " code_version) values ('census-population', 'backfill', 'succeeded',"
            " now(), now(), 'test')"
        )
        su.commit()
    finally:
        su.close()
    refresh_all(ml, today=TODAY)
    got = rows(
        ml,
        "select scope, chamber_id, grp, value, cardinality(person_ids) from ml.dashboard_figures"
        " where measure = 'residents_per_seat'",
    )
    # Three two-seat districts of 120,000 people: 60,000 residents per seat. The Senate's
    # districts have only a 2020 count, so it has no figure.
    assert [(s, c, g, v) for s, c, g, v, _ in got] == [("wa", "wa-lower", "lower", 60000)]
    assert got[0][4] > 0
    # The panel that shows the figure cites the Census estimates; one without it does not.
    cited = rows(
        ml,
        "select scope from ml.dashboard_panels, jsonb_array_elements(sources) s"
        " where panel = 'summary' and s->>'adapter' = 'census-population'",
    )
    assert [r[0] for r in cited] == ["wa"]


# The hourly job recounts a legislature or a map only when something it reads may have changed
# (decisions 0146 and 0373): a live run for its jurisdiction that recorded an event, a backfill
# for it (or for every jurisdiction) that ended, a new local day, or a change in which of its
# sources are not current.

OR_JUR = "ocd-jurisdiction/country:us/state:or/government"


def _run(
    db: str,
    adapter: str,
    jurisdiction: str | None,
    status: str = "succeeded",
    kind: str = "live",
    event: bool = False,
) -> None:
    """One run; with `event`, it recorded an event on one of its jurisdiction's bills."""
    su = _connect(db, "kestrel")
    try:
        cur = su.cursor()
        cur.execute(
            "insert into ingest.runs (adapter, jurisdiction_id, kind, status, started_at,"
            " finished_at, code_version) values (%s, %s, %s, %s, now(),"
            " case when %s = 'running' then null else now() end, 'test') returning id",
            (adapter, jurisdiction, kind, status, status),
        )
        run_id = cur.fetchone()[0]
        if event:
            cur.execute(
                "select core.record_event(b.id, 'action.added', 'test:' || b.id, current_date,"
                " '{}'::jsonb, %s) from core.bills b join core.sessions s on s.id = b.session_id"
                " where s.jurisdiction_id = %s limit 1",
                (run_id, jurisdiction),
            )
            assert cur.fetchone() is not None, "the seed has a bill for the jurisdiction"
        su.commit()
    finally:
        su.close()


def test_unchanged_legislature_is_not_recounted(ml: Any) -> None:
    first = refresh_all(ml, today=TODAY)
    computed = rows(ml, "select scope, panel, computed_at from ml.dashboard_panels order by 1, 2")
    again = refresh_all(ml, today=TODAY)
    assert again.dashboards == [] and again.maps == []
    assert again.unchanged == [*first.dashboards, *first.maps]
    assert (
        rows(ml, "select scope, panel, computed_at from ml.dashboard_panels order by 1, 2")
        == computed
    )


def test_a_run_with_an_event_recounts_only_its_legislature(db: str, ml: Any) -> None:
    refresh_all(ml, today=TODAY)
    _run(db, "openstates", OR_JUR, event=True)
    again = refresh_all(ml, today=TODAY)
    assert again.dashboards == ["or"] and again.maps == []


def test_a_live_run_with_no_event_recounts_nothing(db: str, ml: Any) -> None:
    """Live runs poll every few minutes and most find nothing new (decision 0373)."""
    refresh_all(ml, today=TODAY)
    _run(db, "openstates", OR_JUR)
    _run(db, "openstates", OR_JUR, status="running")
    again = refresh_all(ml, today=TODAY)
    assert again.dashboards == [] and again.maps == []


def test_a_running_live_run_with_an_event_recounts_its_legislature(db: str, ml: Any) -> None:
    """A live run commits each bill as it goes, so its events count before it ends."""
    refresh_all(ml, today=TODAY)
    _run(db, "openstates", OR_JUR, status="running", event=True)
    assert refresh_all(ml, today=TODAY).dashboards == ["or"]


def test_a_backfill_recounts_its_legislature_once_it_ends(db: str, ml: Any) -> None:
    """A backfill writes no events (rule 5), so it counts when it ends, not every hour while it
    runs."""
    refresh_all(ml, today=TODAY)
    _run(db, "openstates", OR_JUR, status="running", kind="backfill")
    assert refresh_all(ml, today=TODAY).dashboards == []
    _run(db, "openstates", OR_JUR, kind="backfill")
    assert refresh_all(ml, today=TODAY).dashboards == ["or"]
    assert refresh_all(ml, today=TODAY).dashboards == []


def test_a_multi_jurisdiction_backfill_recounts_everything(db: str, ml: Any) -> None:
    first = refresh_all(ml, today=TODAY)
    _run(db, "congress-legislators", None, kind="backfill")
    again = refresh_all(ml, today=TODAY)
    assert again.dashboards == first.dashboards and again.maps == first.maps


def test_the_text_worker_recounts_nothing(db: str, ml: Any) -> None:
    """bill-text writes summaries, diffs, and related bills, which no dashboard reads."""
    refresh_all(ml, today=TODAY)
    _run(db, "bill-text", None)
    _run(db, "bill-text", None, kind="backfill")
    again = refresh_all(ml, today=TODAY)
    assert again.dashboards == [] and again.maps == []


def test_a_new_day_recounts_everything(ml: Any) -> None:
    first = refresh_all(ml, today=TODAY)
    again = refresh_all(ml, today=date(2026, 11, 21))
    assert again.dashboards == first.dashboards and again.maps == first.maps


def test_a_change_in_sources_not_current_recounts_its_legislature(db: str, ml: Any) -> None:
    """The seed has Oregon's Open States source past its target. A later health check that finds
    it current again clears the "Not current" mark, though no run for Oregon finished."""
    refresh_all(ml, today=TODAY)
    assert facts(ml, "or", "summary")["notCurrent"][0]["adapter"] == "openstates"
    su = _connect(db, "kestrel")
    try:
        su.cursor().execute(
            "update ingest.adapter_health set checked_at = checked_at + interval '5 minutes',"
            " lag = null, status = 'ok' where jurisdiction_id = %s",
            (OR_JUR,),
        )
        su.commit()
    finally:
        su.close()
    again = refresh_all(ml, today=TODAY)
    assert again.dashboards == ["or"]
    assert facts(ml, "or", "summary")["notCurrent"] == []


def test_everything_recounts_on_request(ml: Any) -> None:
    first = refresh_all(ml, today=TODAY)
    again = refresh_all(ml, today=TODAY, everything=True)
    assert again.dashboards == first.dashboards and again.maps == first.maps


def test_bill_counts_match_the_bills(ml: Any) -> None:
    """Each session's stored count, bill types, and enacted count are its bills that are not
    removed (decisions 0148 and 0616), for every legislature the job counted."""
    refresh_all(ml, today=TODAY)
    stored = rows(
        ml,
        "select session_id::text, jurisdiction_id, bills, bill_types, enacted from ml.bill_counts"
        " order by 1",
    )
    live = rows(
        ml,
        "select b.session_id::text, b.jurisdiction_id, count(*)::int,"
        "  coalesce((select array_agg(distinct t order by t) from core.bills x"
        "    cross join lateral unnest(x.classification) t"
        "    where x.session_id = b.session_id and x.removed_at is null), '{}'),"
        "  count(*) filter (where b.stage = 'enacted')::int"
        " from core.bills b where b.removed_at is null"
        " group by b.session_id, b.jurisdiction_id order by 1",
    )
    assert stored and [tuple(r) for r in stored] == [tuple(r) for r in live]


def test_bill_facet_counts_match_the_bills(ml: Any) -> None:
    """Each session's bills by origin chamber kind, classification, and stage are its bills that
    are not removed (K-647), and they add up to the session's stored count."""
    refresh_all(ml, today=TODAY)
    stored = rows(
        ml,
        "select session_id::text, jurisdiction_id, chamber, classification, stage, bills"
        " from ml.bill_facet_counts order by 1, 3, 4, 5",
    )
    live = rows(
        ml,
        "select b.session_id::text, b.jurisdiction_id, c.kind, b.classification, b.stage,"
        "  count(*)::int"
        " from core.bills b left join core.chambers c on c.id = b.origin_chamber_id"
        " where b.removed_at is null"
        " group by b.session_id, b.jurisdiction_id, c.kind, b.classification, b.stage"
        " order by 1, 3, 4, 5",
    )
    assert stored and [tuple(r) for r in stored] == [tuple(r) for r in live]
    sums = rows(
        ml,
        "select f.session_id, sum(f.bills)::int, c.bills from ml.bill_facet_counts f"
        " join ml.bill_counts c using (session_id) group by f.session_id, c.bills",
    )
    assert all(total == counted for _, total, counted in sums)


def test_a_legislature_without_bill_facet_counts_is_recounted(ml: Any) -> None:
    """The first hour after K-647, a legislature with bills and no stored facet counts is
    recounted even when nothing else changed."""
    refresh_all(ml, today=TODAY)
    ml.cursor().execute("delete from ml.bill_facet_counts where jurisdiction_id = %s", (OR_JUR,))
    ml.commit()
    again = refresh_all(ml, today=TODAY)
    assert again.dashboards == ["or"]
    count = "select count(*) from ml.bill_facet_counts where jurisdiction_id = %s"
    assert rows(ml, count, (OR_JUR,))[0][0] > 0


def test_bill_topic_counts_match_the_bills(db: str, ml: Any) -> None:
    """Each legislature's topic counts are the bills the bill list's topic filter lists (K-1033):
    no removed bill and no appointment, with the days of the newest ones."""
    su = _connect(db, "kestrel")
    try:
        # Oregon bills on farms: 70 dated, one without an action, one removed, one appointment.
        # Also a House-and-public bill the Housing topic must not count, a public housing bill it
        # must count, and two that say House but match by other words (K-1045, decision 0916).
        su.cursor().execute(
            "insert into core.bills (jurisdiction_id, session_id, bill_type, base_number,"
            "  identifier, title, classification, stage, last_action_on, removed_at,"
            "  content_hash, changed_at)"
            " select %s, (select id from core.sessions where jurisdiction_id = %s limit 1), 'ZZ',"
            "   n, 'ZZ ' || n, 'Relating to a farm',"
            "   case when n = 73 then array['appointment'] else array['bill'] end, 'introduced',"
            "   case when n <> 71 then date '2025-01-01' + n end, case when n = 72 then now() end,"
            "   '', now() from generate_series(1, 73) n",
            (OR_JUR, OR_JUR),
        )
        su.cursor().execute(
            "insert into core.bills (jurisdiction_id, session_id, bill_type, base_number,"
            "  identifier, title, classification, stage, last_action_on, content_hash, changed_at)"
            " select %s, (select id from core.sessions where jurisdiction_id = %s limit 1), 'ZZ',"
            "   n, 'ZZ ' || n, title, array['bill'], 'introduced', date '2025-04-01', '', now()"
            " from (values (201, 'House rules for public records'),"
            "              (202, 'Public housing program'),"
            "              (203, 'House and public housing policy'),"
            "              (204, 'Tenant protections; Speaker of the House')) as x(n, title)",
            (OR_JUR, OR_JUR),
        )
        su.commit()
    finally:
        su.close()
    refresh_all(ml, today=TODAY)
    stored = rows(
        ml,
        "select topic, jurisdiction_id, query, bills, newest from ml.bill_topic_counts"
        " order by jurisdiction_id, topic",
    )
    assert len(stored) % len(TOPICS) == 0
    words = {t[0]: t[2] for t in TOPICS}
    seen = 0
    for topic, jur, query, bills, newest in stored:
        assert query == topic_key(words[topic])
        q = "to_tsquery('english', %s)"
        match = (
            f"(case when b.search @@ {q} then (not %s or {collision_case('b', q)}) else false end)"
            if collides(words[topic])
            else f"b.search @@ {q}"
        )
        params: tuple[Any, ...] = (
            (jur, words[topic], True, words[topic])
            if collides(words[topic])
            else (jur, words[topic])
        )
        live = rows(
            ml,
            "select b.last_action_on from core.bills b where b.jurisdiction_id = %s"
            " and b.removed_at is null"
            " and not coalesce(b.classification && array['appointment'], false)"
            f" and {match}"
            " order by b.last_action_on desc nulls last",
            params,
        )
        assert bills == len(live), (topic, jur)
        assert newest == [d for (d,) in live if d is not None][:TOPIC_NEWEST], (topic, jur)
        if (topic, jur) == ("housing", OR_JUR):
            assert bills == 3 and len(newest) == 3
        seen += bills
        if (topic, jur) == ("agriculture", OR_JUR):
            assert bills >= 71 and len(newest) == TOPIC_NEWEST
    assert seen > 0


def test_a_legislature_with_an_old_topic_count_is_recounted(ml: Any) -> None:
    """A topic counted with other words, or not at all, is counted again on the next run."""
    refresh_all(ml, today=TODAY)
    for change in (
        "update ml.bill_topic_counts set query = 'old' where topic = 'tribal'"
        " and jurisdiction_id = %s",
        "delete from ml.bill_topic_counts where jurisdiction_id = %s",
    ):
        ml.cursor().execute(change, (OR_JUR,))
        ml.commit()
        assert refresh_all(ml, today=TODAY).dashboards == ["or"]
        kept = "select count(*) from ml.bill_topic_counts where jurisdiction_id = %s"
        assert rows(ml, kept + " and query <> 'old'", (OR_JUR,))[0][0] == len(TOPICS)
    assert refresh_all(ml, today=TODAY).dashboards == []


def test_bill_menus_match_the_bills(ml: Any) -> None:
    """Each legislature's stored menus are the counts the bill list read live (decision 0275):
    the most used subjects of its current session, and each person's live sponsorships."""
    refresh_all(ml, today=TODAY)
    stored = rows(ml, "select jurisdiction_id, session_id, subjects, sponsors from ml.bill_menus")
    assert stored
    for jur, session_id, subjects, sponsors in stored:
        current = rows(ml, CURRENT_SESSION, (jur,))
        assert session_id == (current[0][0] if current else None)
        live_subjects = rows(
            ml,
            "select s, count(*)::int from core.bills b cross join lateral unnest(b.subjects) s"
            " where b.session_id = %s and b.removed_at is null"
            " group by s order by count(*) desc, s limit %s",
            (session_id, SUBJECT_MENU_SIZE),
        )
        assert [(x["name"], x["bills"]) for x in subjects] == [tuple(r) for r in live_subjects]
        live_sponsors = rows(
            ml,
            "select sp.person_id::text,"
            "  count(*) filter (where sp.kind = 'primary')::int,"
            "  count(*) filter (where sp.kind = 'cosponsor')::int"
            " from core.bill_sponsors sp join core.bills b on b.id = sp.bill_id"
            " where b.jurisdiction_id = %s and b.removed_at is null and sp.person_id is not null"
            "   and sp.kind in ('primary', 'cosponsor') and sp.removed_on is null"
            " group by sp.person_id order by 1",
            (jur,),
        )
        assert [(x["id"], x["bills"], x["cosponsored"]) for x in sponsors] == [
            tuple(r) for r in live_sponsors
        ]
    assert any(sponsors for *_, sponsors in stored)


def test_a_legislature_without_bill_menus_is_recounted(ml: Any) -> None:
    """A legislature with bills and no stored menus (the first hour after decision 0275) is
    recounted even when nothing else changed."""
    refresh_all(ml, today=TODAY)
    ml.cursor().execute("delete from ml.bill_menus where jurisdiction_id = %s", (OR_JUR,))
    ml.commit()
    again = refresh_all(ml, today=TODAY)
    assert again.dashboards == ["or"]
    count = "select count(*) from ml.bill_menus where jurisdiction_id = %s"
    assert rows(ml, count, (OR_JUR,))[0][0] == 1


def test_a_legislature_without_bill_counts_is_recounted(ml: Any) -> None:
    """The first hour after decision 0148, or after its rows are lost, a legislature with bills
    and no stored count is recounted even when nothing else changed."""
    refresh_all(ml, today=TODAY)
    ml.cursor().execute("delete from ml.bill_counts where jurisdiction_id = %s", (OR_JUR,))
    ml.commit()
    again = refresh_all(ml, today=TODAY)
    assert again.dashboards == ["or"]
    assert (
        rows(ml, "select count(*) from ml.bill_counts where jurisdiction_id = %s", (OR_JUR,))[0][0]
        > 0
    )


def test_seats_are_voting_seats(db: str, ml: Any) -> None:
    """K-174 (decision 0263): the total is the chamber's stated voting seats; a delegate is
    counted apart, never in a party's seats or the majority; vacancies are seats less voting
    members sitting; a chamber with no stated total counts the seats filled."""
    su = _connect(db, "kestrel")
    try:
        cur = su.cursor()
        # The House has 7 seats, 5 members sitting (2 vacant), and a Democratic delegate.
        cur.execute("update core.chambers set seats = 7 where id = 'us-lower'")
        cur.execute(
            "insert into core.people (id, full_name, sort_name) values"
            " ('00000000-0000-7000-8000-000000000174', 'Del Norte', 'Norte, Del')"
        )
        cur.execute(
            "insert into core.person_roles (person_id, chamber_id, party, start_date, voting)"
            " values ('00000000-0000-7000-8000-000000000174', 'us-lower', 'Democratic',"
            " '2025-01-03', false)"
        )
        # The Senate's total is not recorded.
        cur.execute("update core.chambers set seats = null where id = 'us-upper'")
        su.commit()
    finally:
        su.close()
    refresh_all(ml, today=TODAY)
    makeup = figures(ml, "us", "makeup")
    assert makeup[("us-lower", "Democratic", "seats")] == 3
    assert makeup[("us-lower", "All members", "seats")] == 5
    assert makeup[("us-lower", "Delegates (non-voting)", "delegates")] == 1
    control = facts(ml, "us", "makeup")["control"]
    # With the delegate, Democrats would hold 4 of 7; without, 3 of 7 is no majority.
    assert control["us-lower"] == {
        "name": "House of Representatives",
        "majority": None,
        "seats": 7,
        "filled": 5,
        "vacant": 2,
        "needed": 4,
        "delegates": 1,
    }
    assert control["us-upper"]["seats"] is None
    assert control["us-upper"]["vacant"] is None
    assert control["us-upper"]["filled"] == 2
    assert control["us-upper"]["majority"] == "Democratic"
    # Washington's House: 3 two-member districts, 6 seats, all filled.
    wa = facts(ml, "wa", "makeup")["control"]["wa-lower"]
    assert (wa["seats"], wa["filled"], wa["vacant"], wa["needed"]) == (6, 6, 0, 4)
    # The national map reads party seats only, never the delegates row.
    assert ("us-lower", "Delegates (non-voting)", "seats") not in makeup


def test_seat_counts() -> None:
    assert seat_counts(435, 433, 6) == {
        "seats": 435,
        "filled": 433,
        "vacant": 2,
        "needed": 218,
        "delegates": 6,
    }
    assert seat_counts(None, 53, 0)["vacant"] is None
    assert seat_counts(400, 382, 0)["needed"] == 201


def test_summary_reasons(db: str, ml: Any) -> None:
    """The national map names why a state has no bipartisan or passage-time figure (K-182): the
    reason follows the sponsors the session has."""
    refresh_all(ml, today=TODAY)
    # A source that lists only prime sponsors: no bill can have two.
    _seed(db, "delete from core.bill_sponsors where kind <> 'primary';")
    refresh_all(ml, today=TODAY, everything=True)
    assert not [k for k in figures(ml, "wa", "summary") if k[2] == "bipartisan_share"]
    assert facts(ml, "wa", "summary")["reasons"]["bipartisan_share"] == "prime_only"
    # Sponsors stored but not matched to members.
    _seed(db, "update core.bill_sponsors set person_id = null;")
    refresh_all(ml, today=TODAY, everything=True)
    assert facts(ml, "wa", "summary")["reasons"]["bipartisan_share"] == "sponsors_unlinked"
    # No session with bills: the panel says it is not loaded, and gives no other reason.
    assert facts(ml, "id", "summary")["reasons"] == {}
