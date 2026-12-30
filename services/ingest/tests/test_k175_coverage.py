"""K-175 coverage grid (decision 0265): the capability registry, and the nightly job against the
all-jurisdiction fixture (fixtures/k175).

The registries the grid loops over must match the ones the dashboards and the map draw from, so a
new panel, map mode, or score cannot ship without a coverage cell. The job tests start from a
healthy fixture for every jurisdiction in the seed, then remove rows to make a gap. Alerts go to a
fake channel; no test reaches a live service (rule 14, AGENTS.md section 7 Safety).
"""

from __future__ import annotations

import os
import re
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.seed import STATES
from kestrel_ingest.coverage import capabilities as caps
from kestrel_ingest.coverage.job import (
    MEASURE_TIMEOUT,
    SCORE_ACCEPTED,
    SCORE_DATA,
    read_cells,
    run,
)
from kestrel_ingest.coverage.measures import DASHBOARD_PANELS, LAW_MAP_MODES, MAP_MODES, SCORES
from kestrel_ingest.fast.registry import FAST_ADAPTERS
from kestrel_ingest.health.notify import Notice
from kestrel_ml.dashboards.maps import REASONS
from kestrel_ml.dashboards.panels import STATE_PANELS
from kestrel_ml.dashboards.refresh import refresh_all

from scripts.testing import scratch_db as scratch_dbs

ROOT = Path(__file__).resolve().parents[3]
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "k175" / "all_jurisdictions.py"
MIGRATION = ROOT / "packages/schema/alembic/versions/k175_coverage.sql"
MODES_TS = ROOT / "apps/web/lib/map/modes.ts"
HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
DB = os.environ.get("KESTREL_DB_NAME", "kestrel")
TODAY = date(2026, 11, 20)
NOW = datetime(2026, 11, 20, 11, 31, tzinfo=UTC)
AL = "ocd-jurisdiction/country:us/state:al/government"


# --- Registries -------------------------------------------------------------------------------


def test_every_fast_adapter_is_in_the_registry() -> None:
    ids = {s.id for s in caps.SOURCES}
    missing = sorted({a.source for a in FAST_ADAPTERS} - ids)
    assert missing == []


def test_every_missing_capability_has_a_reason() -> None:
    assert caps.unexplained() == []


def test_every_seeded_jurisdiction_has_a_capability_row() -> None:
    abbrs = {s.abbr for s in STATES} | {"us"}
    rows = caps.registry_rows()
    assert {r["jurisdiction"] for r in rows} == abbrs
    assert {r["capability"] for r in rows} == set(caps.CAPABILITIES)


def test_panels_match_the_dashboard_job() -> None:
    assert set(DASHBOARD_PANELS) == set(STATE_PANELS) | {"unity", "summary"}


def _ts_keys(name: str) -> set[str]:
    """The top-level keys of `export const NAME = { ... }` in modes.ts."""
    text = MODES_TS.read_text()
    start = text.index(f"export const {name} = {{")
    depth, i, keys = 0, text.index("{", start), set()
    body_start = i
    for j in range(i, len(text)):
        if text[j] == "{":
            depth += 1
        elif text[j] == "}":
            depth -= 1
            if depth == 0:
                body = text[body_start + 1 : j]
                break
    depth = 0
    for line in body.splitlines():
        if depth == 0:
            m = re.match(r"\s*([a-z_]+):\s*\{", line)
            if m:
                keys.add(m.group(1))
        depth += line.count("{") - line.count("}")
    return keys


def test_map_modes_and_scores_match_the_map() -> None:
    assert not set(MAP_MODES) & set(LAW_MAP_MODES)
    assert set(MAP_MODES) | set(LAW_MAP_MODES) == _ts_keys("MODES")
    assert set(SCORES) == _ts_keys("SCORES")


def test_every_score_reason_is_judged() -> None:
    """Each of the district map's reason codes (decision 0266) is either accepted or follows a
    data cell, never passed through unread."""
    assert set(SCORE_ACCEPTED) | set(SCORE_DATA) == set(REASONS)
    assert not set(SCORE_ACCEPTED) & set(SCORE_DATA)


def test_committee_rosters_have_a_source_everywhere() -> None:
    """K-171: every jurisdiction's committee members come from a roster source."""
    for abbr in {s.abbr for s in STATES} | {"us"}:
        assert caps.jurisdiction_capabilities(abbr)["committee_members"].sources, abbr


# --- The job on the all-jurisdiction fixture -------------------------------------------------


def _connect(database: str, user: str) -> Any:
    return pg8000.dbapi.connect(host=HOST, database=database, user=user, password=user)


def _admin(database: str, sql: str) -> None:
    conn = _connect(database, "kestrel")
    try:
        conn.autocommit = True
        conn.cursor().execute(sql)
    finally:
        conn.close()


def _fixture_sql() -> str:
    import runpy

    return str(runpy.run_path(str(FIXTURE))["sql"]())


@pytest.fixture(scope="module")
def base() -> Iterator[str]:
    """A database with only the fixture in core and its dashboards counted. The superuser stands
    in for the normalizer (rule 2); the ml role counts the dashboards, as the worker does."""
    name = f"{DB}_k175b{uuid.uuid4().hex[:6]}"
    _admin("postgres", f'create database "{name}" template "{DB}"')
    try:
        _admin(
            name,
            "truncate core.jurisdictions, ml.dashboard_panels, ml.dashboard_figures,"
            " ml.district_maps cascade",
        )
        # A local template built before this branch lacks the revision; CI migrates to head.
        conn = _connect(name, "kestrel")
        try:
            cur = conn.cursor()
            cur.execute("select to_regclass('ingest.coverage') is null")
            if cur.fetchone()[0]:
                cur.execute(MIGRATION.read_text())
            cur.execute(_fixture_sql())
            conn.commit()
        finally:
            conn.close()
        ml = _connect(name, "kestrel_ml")
        try:
            result = refresh_all(ml, force_geometry=True, today=TODAY, everything=True)
            assert result.failed == []
        finally:
            ml.close()
        yield name
    finally:
        scratch_dbs.release(name)


@pytest.fixture
def db(base: str) -> Iterator[str]:
    name = f"{DB}_k175{uuid.uuid4().hex[:8]}"
    _admin("postgres", f'create database "{name}" template "{base}"')
    try:
        yield name
    finally:
        scratch_dbs.release(name)


@pytest.fixture
def ingest(db: str) -> Iterator[Any]:
    conn = _connect(db, "kestrel_ingest")
    try:
        yield conn
    finally:
        conn.close()


class FakeChannel:
    name = "ntfy"
    kind = "push"

    def __init__(self) -> None:
        self.sent: list[Notice] = []

    def send(self, notice: Notice) -> None:
        self.sent.append(notice)


def _rows(conn: Any, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, params)
    out = [tuple(r) for r in cur.fetchall()]
    conn.commit()
    return out


def test_healthy_fixture_has_no_gap_without_a_reason(ingest: Any) -> None:
    ch = FakeChannel()
    counts = run(ingest, [ch], NOW, TODAY)
    assert counts["missing"] == 0, _rows(
        ingest,
        "select jurisdiction_id, chamber_id, measure, item from ingest.coverage"
        " where status = 'missing'",
    )
    assert ch.sent == []
    # Every seeded jurisdiction has a row, and every gap is an accepted one with its reason.
    jurs = _rows(ingest, "select count(distinct jurisdiction_id) from ingest.coverage")[0][0]
    assert jurs == len(STATES) + 1
    gaps = _rows(ingest, "select reason from ingest.coverage where status = 'gap'")
    assert gaps and all(r for (r,) in gaps)


def test_unlinked_casts_alert_once_and_recover(db: str, ingest: Any) -> None:
    ch = FakeChannel()
    run(ingest, [ch], NOW, TODAY)
    _admin(
        db,
        "create table public.k175_casts as select vc.* from core.vote_casts vc"
        " join core.votes v on v.id = vc.vote_id where v.chamber_id = 'al-lower';"
        " update core.vote_casts vc set person_id = null from core.votes v"
        " where v.id = vc.vote_id and v.chamber_id = 'al-lower'",
    )
    later = NOW + timedelta(days=1)
    counts = run(ingest, [ch], later, TODAY)
    assert counts["missing"] >= 1
    open_ = _rows(
        ingest,
        "select reason from ingest.coverage_incidents where closed_at is null"
        " and jurisdiction_id = %s and chamber_id = 'al-lower' and measure = 'casts_linked'",
        (AL,),
    )
    # Short with no reason, and fell from 100% to 0: one incident for each.
    assert sorted(r for (r,) in open_) == ["drop", "missing"]
    assert len(ch.sent) == 1
    assert ch.sent[0].kind == "alert"
    line = "al-lower: Share of roll call casts linked to a member: 0% (needs 95%)"
    assert line in ch.sent[0].text
    assert "fell from 100% to 0%" in ch.sent[0].text

    # A second run the same day sends nothing new.
    again = run(ingest, [ch], later + timedelta(hours=1), TODAY)
    assert again["opened"] == 0 and len(ch.sent) == 1

    # The casts are linked again: both incidents close, and one recovery notice goes out.
    _admin(
        db,
        "update core.vote_casts vc set person_id = k.person_id from public.k175_casts k"
        " where k.id = vc.id",
    )
    back = run(ingest, [ch], later + timedelta(days=1), TODAY)
    assert back["closed"] == 2
    assert len(ch.sent) == 2 and ch.sent[1].kind == "recovery"
    assert (
        _rows(ingest, "select count(*) from ingest.coverage_incidents where closed_at is null")[0][
            0
        ]
        == 0
    )


def test_a_drop_with_a_reason_still_alerts(db: str, ingest: Any) -> None:
    """Colorado's missing text is an accepted gap, but text that was there and vanished is news."""
    ch = FakeChannel()
    run(ingest, [ch], NOW, TODAY)
    _admin(
        db,
        "update core.bill_versions bv set text_object_key = null, text_sha256 = null"
        " from core.bills b where b.id = bv.bill_id and b.origin_chamber_id = 'co-lower'",
    )
    run(ingest, [ch], NOW + timedelta(days=1), TODAY)
    cell = _rows(
        ingest,
        "select status, reason, previous_value from ingest.coverage"
        " where chamber_id = 'co-lower' and measure = 'versions_text'",
    )[0]
    assert cell[0] == "gap" and cell[1] and cell[2] == 1.0
    reasons = _rows(
        ingest,
        "select reason from ingest.coverage_incidents where chamber_id = 'co-lower'"
        " and closed_at is null",
    )
    assert reasons == [("drop",)]
    assert len(ch.sent) == 1


def test_an_accepted_gap_never_alerts(db: str, ingest: Any) -> None:
    """A capability with a reason (Puerto Rico's seat count) stays quiet however often it runs."""
    ch = FakeChannel()
    for d in range(3):
        run(ingest, [ch], NOW + timedelta(days=d), TODAY)
    pr = _rows(
        ingest,
        "select status, reason from ingest.coverage where chamber_id = 'pr-lower'"
        " and measure = 'seats_sitting'",
    )[0]
    assert pr[0] == "gap" and "seat" in pr[1]
    assert ch.sent == []


def test_a_figure_follows_its_upstream_gap(db: str, ingest: Any) -> None:
    """With no roll calls in Alabama, the unity panel is short, but the alert is raised once, on
    the roll-call cells, and the panel carries the reason."""
    _admin(
        db,
        "delete from core.votes where chamber_id like 'al-%';"
        " delete from ml.dashboard_figures where scope = 'al' and panel = 'unity'",
    )
    ch = FakeChannel()
    run(ingest, [ch], NOW, TODAY)
    unity = _rows(
        ingest,
        "select status, reason from ingest.coverage where jurisdiction_id = %s"
        " and measure = 'panel' and item = 'unity'",
        (AL,),
    )[0]
    assert unity[0] == "gap" and unity[1].startswith("Follows roll_calls")
    missing = _rows(
        ingest,
        "select chamber_id, measure from ingest.coverage where status = 'missing'"
        " and jurisdiction_id = %s order by 1, 2",
        (AL,),
    )
    # The casts and the days since a vote follow the roll calls too: one cell per chamber alerts.
    assert missing == [("al-lower", "roll_calls"), ("al-upper", "roll_calls")]


def test_delegates_are_not_sitting_members(db: str, ingest: Any) -> None:
    """K-174: a member without a floor vote (core.person_roles.voting false) holds no seat, so a
    chamber whose members are all seated but one is a delegate counts one short."""
    _admin(
        db,
        "update core.person_roles set voting = false where id = (select id from"
        " core.person_roles where chamber_id = 'al-lower' and end_date is null limit 1)",
    )
    run(ingest, [FakeChannel()], NOW, TODAY)
    value, detail = _rows(
        ingest,
        "select value, detail from ingest.coverage where chamber_id = 'al-lower'"
        " and measure = 'seats_sitting'",
    )[0]
    assert value == 104 and detail["non_voting"] == 1


def test_an_accepted_score_reason_never_alerts(db: str, ingest: Any) -> None:
    """A district map that says its chamber has no Democrat or Republican (Puerto Rico's case,
    decision 0266) is an accepted gap; one that says its casts are unlinked while they are linked
    disagrees with the grid and alerts."""
    _admin(
        db,
        "delete from ml.dashboard_figures f using ml.district_maps m where f.scope = m.map_key"
        " and f.panel = 'district_map' and f.measure in ('unity', 'missed_rate')"
        " and m.chamber_id in ('al-lower', 'al-upper');"
        " update ml.dashboard_panels p set facts = jsonb_set(coalesce(p.facts, '{}'),"
        " '{reasons}', case when m.chamber_id = 'al-lower'"
        ' then \'{"unity": "no_major_parties", "missed_rate": "no_major_parties"}\''
        ' else \'{"unity": "casts_unlinked", "missed_rate": "casts_unlinked"}\' end::jsonb)'
        " from ml.district_maps m where p.scope = m.map_key and p.panel = 'district_map'"
        " and m.chamber_id in ('al-lower', 'al-upper')",
    )
    run(ingest, [FakeChannel()], NOW, TODAY)
    cells = _rows(
        ingest,
        "select chamber_id, item, status, reason from ingest.coverage where measure = 'score'"
        " and chamber_id in ('al-lower', 'al-upper') and item in ('unity', 'missed_rate')"
        " order by 1, 2",
    )
    assert [(c, i, st) for c, i, st, _ in cells] == [
        ("al-lower", "missed_rate", "gap"),
        ("al-lower", "unity", "gap"),
        ("al-upper", "missed_rate", "missing"),
        ("al-upper", "unity", "missing"),
    ]
    assert "Democrat or a Republican" in cells[0][3]


# --- The query on a large database (K-1172, decision 0958) -----------------------------------


def test_the_grid_has_its_own_time_limit(ingest: Any) -> None:
    """The measures query outgrew the connection's limit once. It runs under its own, and the
    statements after it are back under the connection's."""
    seen: list[str] = []

    class Cursor:
        def __init__(self, cur: Any) -> None:
            self.cur = cur

        def execute(self, sql: str, params: tuple[Any, ...] = ()) -> None:
            if "actions_c" in sql:
                self.cur.execute("select current_setting('statement_timeout')")
                seen.append(self.cur.fetchone()[0])
            self.cur.execute(sql, params)

        def __getattr__(self, name: str) -> Any:
            return getattr(self.cur, name)

    class Conn:
        def cursor(self) -> Cursor:
            return Cursor(ingest.cursor())

    ingest.cursor().execute("set statement_timeout = '2min'")
    assert read_cells(Conn(), TODAY)
    assert seen == [MEASURE_TIMEOUT]
    cur = ingest.cursor()
    cur.execute("select current_setting('statement_timeout')")
    assert cur.fetchone()[0] == "2min"


def test_actions_count_bills_and_skip_removed_and_future_ones(db: str, ingest: Any) -> None:
    """A bill whose only actions were removed has none, and a future action is not the last one."""
    chamber, n = _rows(
        ingest,
        "select b.origin_chamber_id, count(*) from core.bills b"
        " join ml.dashboard_panels dp on dp.session_id = b.session_id and dp.panel = 'summary'"
        " where b.removed_at is null and b.origin_chamber_id is not null"
        " group by 1 having count(*) > 1 order by 1 limit 1",
    )[0]
    bills = (
        "select b.id from core.bills b join ml.dashboard_panels dp"
        " on dp.session_id = b.session_id and dp.panel = 'summary'"
        f" where b.origin_chamber_id = '{chamber}' and b.removed_at is null"
    )

    def cell(measure: str) -> Any:
        return next(
            c for c in read_cells(ingest, TODAY) if c.chamber_id == chamber and c.measure == measure
        )

    before = cell("actions")
    assert before.detail["bills"] == n
    _admin(
        db,
        "update core.bill_actions set removed_at = now() where bill_id ="
        f" (select a.bill_id from core.bill_actions a where a.bill_id in ({bills})"
        " and a.removed_at is null order by 1 limit 1)",
    )
    ingest.commit()
    after = cell("actions")
    assert after.detail["bills"] == n
    assert after.detail["with_action"] == before.detail["with_action"] - 1
    # Every action left in the jurisdiction moves past today: there is no last action to report.
    jid = after.jurisdiction_id
    _admin(
        db,
        f"update core.bill_actions a set acted_on = date '{TODAY}' + 30 from core.bills b"
        " join core.chambers c on c.id = b.origin_chamber_id"
        f" where b.id = a.bill_id and c.jurisdiction_id = '{jid}'",
    )
    ingest.commit()
    cells = read_cells(ingest, TODAY)
    last = next(c for c in cells if c.jurisdiction_id == jid and c.measure == "days_since_action")
    assert last.value is None
    still = next(c for c in cells if c.chamber_id == chamber and c.measure == "actions")
    assert still.detail["with_action"] == after.detail["with_action"]
