"""The session a figure describes, and a stated reason for every missing map score (K-173,
docs/decisions/0266-the-session-a-figure-describes.md).

Runs over the dashboard seed (fixtures/dashboards_seed.sql and national_seed.sql) in a scratch
database copied from the migrated one (KESTREL_DB_NAME). The seed is loaded as the local
superuser, standing in for the normalizer; the job runs as kestrel_ml (AGENTS.md rule 2).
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
from kestrel_ml.dashboards.audit import audit_sql
from kestrel_ml.dashboards.figures import BILLS, VOTES, figure_session
from kestrel_ml.dashboards.maps import REASONS, SCORE_MEASURES
from kestrel_ml.dashboards.refresh import refresh_all

from scripts.testing import scratch_db as scratch_dbs

FIXTURES = Path(__file__).resolve().parent / "fixtures"
SEEDS = (FIXTURES / "dashboards_seed.sql", FIXTURES / "national_seed.sql")
HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
DB = os.environ.get("KESTREL_DB_NAME", "kestrel")
TODAY = date(2026, 11, 20)

WA = "ocd-jurisdiction/country:us/state:wa/government"
US = "ocd-jurisdiction/country:us/government"
WA_NOW = "00000000-0000-7000-8000-000000000a25"
SPECIAL = "00000000-0000-7000-8000-00000000a261"
NEXT = "00000000-0000-7000-8000-00000000a271"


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
    name = f"{DB}_k173{uuid.uuid4().hex[:8]}"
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


def _seed(db: str, sql: str) -> None:
    su = _connect(db, "kestrel")
    try:
        su.cursor().execute(sql)
        su.commit()
    finally:
        su.close()


def rows(conn: Any, sql: str, params: tuple[Any, ...] = ()) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, params) if params else cur.execute(sql)
    out = list(cur.fetchall())
    conn.commit()
    return out


def map_facts(conn: Any) -> dict[str, dict[str, Any]]:
    return {
        k: f
        for k, f in rows(
            conn, "select scope, facts from ml.dashboard_panels where panel = 'district_map'"
        )
    }


def measures(conn: Any, scope: str) -> set[str]:
    return {
        m
        for (m,) in rows(
            conn,
            "select distinct measure from ml.dashboard_figures where scope = %s"
            " and panel = 'district_map'",
            (scope,),
        )
    }


def _session(conn: Any, jur: str, basis: str, chamber: str | None = None) -> str | None:
    found = figure_session(conn, jur, TODAY, basis, chamber)
    conn.commit()
    return found.identifier if found else None


# A Washington special session named an extraordinary session but stored 'regular' (as
# Mississippi's 2026 1st Extraordinary Session is), with two bills and one House floor roll call,
# and the next regular session seeded ahead of its start with bills of its own.
SPECIAL_SQL = f"""
insert into core.sessions (id, jurisdiction_id, identifier, name, kind, bill_numbering, start_date,
                           end_date) values
  ('{SPECIAL}', '{WA}', '2026E1', '2026 First Extraordinary Session', 'regular', true,
   '2026-07-14', '2026-07-17'),
  ('{NEXT}', '{WA}', '2027-2028', '2027-28 session', 'biennium', true, '2027-01-11', null);
insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number,
                        identifier, title, stage, introduced_on, last_action_on, content_hash,
                        changed_at, last_run_id)
select '{WA}', s, 'wa-lower', 'HB', 9000 + n, 'HB ' || (9000 + n), 'Relating to a test ' || n,
       'in_committee', d::date, d::date, '\\x00', now(), 901
  from (values ('{SPECIAL}'::uuid, '2026-07-14'), ('{NEXT}'::uuid, '2026-11-15')) as x(s, d),
       generate_series(1, 2) as n;
"""


def _roll_call(session: str, chamber: str, key: str, people: tuple[str, ...]) -> str:
    """One floor roll call with an aye from each of `people` (two-digit seed person numbers)."""
    vote = f"00000000-0000-7000-8000-0000000e{uuid.uuid4().hex[:4]}"
    casts = ", ".join(
        f"('{vote}', '00000000-0000-7000-8000-0000000001{p}', 'Member', 'aye', null)"
        for p in people
    )
    return f"""
    insert into core.votes (id, session_id, chamber_id, bill_id, committee_id, voted_on, motion,
                            motion_kind, threshold, record_kind, result, source_key, last_run_id)
    values ('{vote}', '{session}', '{chamber}', null, null, '2026-07-15', 'On passage', 'passage',
            'majority_voting', 'roll_call', 'pass', 'test/k173/{key}', 901);
    insert into core.vote_casts (vote_id, person_id, name_raw, position, party_at_vote)
    values {casts};
    """


def test_every_map_score_has_figures_or_a_reason(ml: Any) -> None:
    """For every map and every legislator measure there is a figure or a stated reason, never
    both and never neither, so no state is ever drawn blank without a line saying why."""
    refresh_all(ml, today=TODAY)
    found = map_facts(ml)
    assert sorted(found) == ["us-lower-wa", "wa-lower", "wa-upper"]
    for scope, facts in found.items():
        present = measures(ml, scope)
        reasons = facts["reasons"]
        for m in SCORE_MEASURES:
            assert (m in present) != (m in reasons), (scope, m)
            if m in reasons:
                assert reasons[m] in REASONS, (scope, m)
    # The Washington chambers have bills but no floor roll calls in the seed.
    assert map_facts(ml)["wa-lower"]["reasons"]["unity"] == "no_roll_calls"
    assert map_facts(ml)["wa-lower"]["reasons"]["missed_rate"] == "no_roll_calls"
    assert map_facts(ml)["wa-lower"]["sessions"] == {
        "votes": None,
        "bills": {"id": WA_NOW, "name": "2025-26 session"},
    }
    # The U.S. House votes come from the 119th Congress, not the seeded 120th that has not begun.
    assert found["us-lower-wa"]["sessions"]["votes"]["name"] == "119th Congress"
    assert {"unity", "missed_rate", "sponsored"} <= measures(ml, "us-lower-wa")


def test_nonpartisan_chamber_says_unity_does_not_apply(db: str, ml: Any) -> None:
    """Nebraska's legislature is nonpartisan: missed votes count, party unity has no parties."""
    _seed(
        db,
        "update core.person_roles set party = 'Nonpartisan'"
        " where chamber_id in ('us-lower', 'us-upper');"
        " update core.vote_casts set party_at_vote = null;",
    )
    refresh_all(ml, today=TODAY)
    facts = map_facts(ml)["us-lower-wa"]
    assert "missed_rate" in measures(ml, "us-lower-wa")
    assert facts["reasons"]["unity"] == "nonpartisan"
    assert "cosponsor_bipartisan" not in measures(ml, "us-lower-wa")
    assert facts["reasons"]["cosponsor_bipartisan"] == "nonpartisan"


def test_chamber_with_no_democrats_or_republicans(db: str, ml: Any) -> None:
    """Puerto Rico's parties are not Democrats or Republicans: the reason says so, not that the
    chamber is nonpartisan."""
    _seed(
        db,
        "update core.person_roles set party = 'New Progressive' where chamber_id = 'us-lower';"
        " update core.vote_casts set party_at_vote = null;",
    )
    refresh_all(ml, today=TODAY)
    assert map_facts(ml)["us-lower-wa"]["reasons"]["unity"] == "no_major_parties"


def test_roll_calls_without_member_votes(db: str, ml: Any) -> None:
    _seed(db, "delete from core.vote_casts;")
    refresh_all(ml, today=TODAY)
    reasons = map_facts(ml)["us-lower-wa"]["reasons"]
    assert reasons["unity"] == "no_casts" and reasons["missed_rate"] == "no_casts"


def test_member_votes_not_matched_to_legislators(db: str, ml: Any) -> None:
    _seed(db, "update core.vote_casts set person_id = null;")
    refresh_all(ml, today=TODAY)
    reasons = map_facts(ml)["us-lower-wa"]["reasons"]
    assert reasons["unity"] == "casts_unlinked" and reasons["missed_rate"] == "casts_unlinked"


def test_member_votes_by_former_members_only(db: str, ml: Any) -> None:
    _seed(
        db,
        "update core.person_roles set end_date = '2026-01-01', end_reason = 'resigned'"
        " where chamber_id = 'us-lower';",
    )
    refresh_all(ml, today=TODAY)
    reasons = map_facts(ml)["us-lower-wa"]["reasons"]
    assert reasons["unity"] == "casts_not_current"


def test_a_session_not_yet_started_is_never_chosen(db: str, ml: Any) -> None:
    _seed(db, SPECIAL_SQL)
    assert _session(ml, US, VOTES) == "119"
    assert _session(ml, US, BILLS) == "119"
    # Washington's 2027-28 session has bills already but starts in January.
    assert _session(ml, WA, BILLS) == "2025-2026"


def test_a_special_session_counts_only_when_its_regular_session_has_none(db: str, ml: Any) -> None:
    """The extraordinary session's two bills never replace the biennium's 30, but its House roll
    call is the House's only one, so the House vote scores read it. The Senate has none."""
    _seed(db, SPECIAL_SQL + _roll_call(SPECIAL, "wa-lower", "special", ("01", "03")))
    assert _session(ml, WA, BILLS) == "2025-2026"
    assert _session(ml, WA, VOTES, "wa-lower") == "2026E1"
    assert _session(ml, WA, VOTES, "wa-upper") is None
    refresh_all(ml, today=TODAY)
    facts = map_facts(ml)
    assert facts["wa-lower"]["sessions"]["votes"]["name"] == "2026 First Extraordinary Session"
    assert facts["wa-lower"]["sessions"]["bills"]["name"] == "2025-26 session"
    assert "missed_rate" in measures(ml, "wa-lower")
    assert facts["wa-upper"]["reasons"]["missed_rate"] == "no_roll_calls"


def test_a_special_session_never_replaces_a_regular_session_with_roll_calls(
    db: str, ml: Any
) -> None:
    _seed(
        db,
        SPECIAL_SQL
        + _roll_call(SPECIAL, "wa-lower", "special", ("01", "03"))
        + _roll_call(WA_NOW, "wa-lower", "regular", ("01", "02", "03")),
    )
    assert _session(ml, WA, VOTES, "wa-lower") == "2025-2026"
    assert _session(ml, WA, VOTES) == "2025-2026"
    refresh_all(ml, today=TODAY)
    # The legislature's party unity panel reads the same session as the map.
    (sid,) = rows(
        ml,
        "select session_id::text from ml.dashboard_panels where scope = 'wa' and panel = 'unity'",
    )[0]
    assert sid == WA_NOW


@pytest.mark.parametrize(
    "change",
    [
        "",
        "update core.vote_casts set person_id = null;",
        "delete from core.vote_casts;",
        "update core.person_roles set party = 'Nonpartisan'"
        " where chamber_id in ('us-lower', 'us-upper');"
        " update core.vote_casts set party_at_vote = null;",
        SPECIAL_SQL + _roll_call(SPECIAL, "wa-lower", "special", ("01", "03")),
    ],
)
def test_the_audit_dry_run_matches_the_job(db: str, ml: Any, change: str) -> None:
    """The audit's dry run of the session rule gives, for every map and measure, what the job
    then writes, and the job leaves no cell blank without a reason."""
    refresh_all(ml, today=date.today())  # the maps exist before the change
    if change:
        _seed(db, change)
    cur = ml.cursor()
    cur.execute(audit_sql())
    dry = {r[1]: r for r in cur.fetchall()}
    ml.commit()
    refresh_all(ml, today=date.today(), everything=True)
    cur.execute(audit_sql())
    real = {r[1]: r for r in cur.fetchall()}
    ml.commit()
    n = len(SCORE_MEASURES)
    assert sorted(dry) == sorted(real)
    for key, r in real.items():
        before = list(r[4 : 4 + n])
        assert "missing" not in before, key
        assert before == list(dry[key][4 + n : 4 + 2 * n]), key
