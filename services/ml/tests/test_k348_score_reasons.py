"""K-348: the true reason a chamber or a state has no sponsorship score.

A session with bills and no sponsor row says no_sponsors, one whose primary sponsors are mostly
committees says committee_sponsors, and prime_only holds only when no bill has two sponsor rows.
Each case is its own Washington session, seeded here over the K-11 and K-51 seeds.
docs/decisions/0419-honest-sponsorship-score-reasons.md
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from kestrel_ml.dashboards.figures import FigureSession
from kestrel_ml.dashboards.maps import ACTIVITY_MEASURES, MapSpec, score_reasons
from kestrel_ml.dashboards.metrics import summary_reasons
from kestrel_ml.dashboards.refresh import refresh_all
from test_dashboards import DB, SEEDS, TODAY, _admin, _connect

from scripts.testing import scratch_db as scratch_dbs

WA = "ocd-jurisdiction/country:us/state:wa/government"
SPEC = MapSpec(
    key="wa-lower",
    chamber_id="wa-lower",
    state=None,
    jurisdiction_id=WA,
    name="Washington House",
    bills_jurisdiction_id=WA,
)
# The sponsorship measures a chamber map can leave blank.
SPONSOR_MEASURES = ("cosponsor_bipartisan", *ACTIVITY_MEASURES)


@pytest.fixture(scope="module")
def su() -> Iterator[Any]:
    """A refreshed seed, so the Washington House map has current members of both parties; then
    its map and state figures are dropped, so every reason is worked out from the seeded facts."""
    name = f"{DB}_dash{uuid.uuid4().hex[:8]}"
    _admin(f'create database "{name}" template "{DB}"')
    try:
        conn = _connect(name, "kestrel")
        try:
            for seed in SEEDS:
                conn.cursor().execute(seed.read_text())
            conn.commit()
            ml = _connect(name, "kestrel_ml")
            try:
                refresh_all(ml, today=TODAY)
            finally:
                ml.close()
            cur = conn.cursor()
            cur.execute(
                "delete from ml.dashboard_figures where (scope = 'wa-lower' and panel ="
                " 'district_map') or (scope = 'wa' and panel = 'summary')"
            )
            conn.commit()
            yield conn
        finally:
            conn.close()
    finally:
        scratch_dbs.release(name)


def _members(su: Any) -> list[str]:
    cur = su.cursor()
    cur.execute(
        "select distinct r.person_id::text from core.person_roles r join ml.district_shapes s"
        " on s.district_id = r.district_id and s.map_key = 'wa-lower'"
        " where r.start_date <= %s and (r.end_date is null or r.end_date > %s) order by 1",
        (TODAY, TODAY),
    )
    return [p for (p,) in cur.fetchall()]


def _session(su: Any, bills: int, sponsors: list[tuple[int, str | None, str, str, str]]) -> str:
    """A new Washington session with `bills` House bills and sponsor rows given as (bill number,
    person id, printed name, kind, entity)."""
    sid = str(uuid.uuid4())
    cur = su.cursor()
    cur.execute(
        "insert into core.sessions (id, jurisdiction_id, identifier, name, kind, bill_numbering,"
        " start_date) values (%s, %s, %s, %s, 'regular', true, '2026-01-12')",
        (sid, WA, f"k348-{sid[:8]}", f"K-348 {sid[:8]}"),
    )
    cur.execute(
        "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
        " base_number, identifier, title, stage, introduced_on, last_action_on, content_hash,"
        " changed_at, last_run_id)"
        " select %s, %s, 'wa-lower', 'HB', n, 'HB ' || n, 'K-348 bill ' || n, 'in_committee',"
        " '2026-01-12', '2026-02-01', '\\x00', now(), 901 from generate_series(1, %s) as n",
        (WA, sid, bills),
    )
    for ordinal, (n, person, raw, kind, entity) in enumerate(sponsors):
        cur.execute(
            "insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal, entity)"
            " select id, %s, %s, %s, %s, %s from core.bills"
            " where session_id = %s and base_number = %s",
            (person, raw, kind, ordinal, entity, sid, n),
        )
    su.commit()
    return sid


def _reasons(su: Any, sid: str) -> tuple[dict[str, str], dict[str, str]]:
    fs = FigureSession(id=sid, identifier="k348", name="K-348")
    chamber = score_reasons(su, SPEC, TODAY, None, fs)
    state = summary_reasons(su, "wa", sid)
    su.commit()
    return chamber, state


def test_no_sponsor_rows_says_no_sponsors(su: Any) -> None:
    """Arizona's 57th-2nd: bills stored, not one sponsor row. Not 'not yet matched'."""
    chamber, state = _reasons(su, _session(su, 5, []))
    for m in SPONSOR_MEASURES:
        assert chamber[m] == "no_sponsors", m
    assert state["bipartisan_share"] == "no_sponsors"
    # The median still says no bill passed its first chamber.
    assert state["median_days"] == "no_passed_bills"


def test_unmatched_people_still_say_sponsors_unlinked(su: Any) -> None:
    """Sponsor rows naming people no one has matched yet keep the old reason."""
    rows = [(n, None, f"Rep. Unknown {n}", "primary", "person") for n in range(1, 5)]
    chamber, state = _reasons(su, _session(su, 4, rows))
    for m in SPONSOR_MEASURES:
        assert chamber[m] == "sponsors_unlinked", m
    assert state["bipartisan_share"] == "sponsors_unlinked"


def test_mostly_committee_primaries_say_committee_sponsors(su: Any) -> None:
    """Idaho 2026: most primary sponsors are committees, a few are legislators."""
    a, b = _members(su)[:2]
    rows = [(n, None, "Judiciary Committee", "primary", "committee") for n in range(1, 8)]
    rows += [(8, a, "Rep. A", "primary", "person"), (9, b, "Rep. B", "primary", "person")]
    chamber, state = _reasons(su, _session(su, 9, rows))
    for m in SPONSOR_MEASURES:
        assert chamber[m] == "committee_sponsors", m
    assert state["bipartisan_share"] == "committee_sponsors"


def test_all_committee_primaries_say_committee_sponsors(su: Any) -> None:
    """No legislator sponsor at all: the committees are the reason, not unmatched sponsors."""
    rows = [(n, None, "Committee on Rules", "primary", "committee") for n in range(1, 4)]
    chamber, state = _reasons(su, _session(su, 3, rows))
    assert chamber["cosponsor_bipartisan"] == "committee_sponsors"
    assert state["bipartisan_share"] == "committee_sponsors"


def test_half_committee_primaries_is_not_most(su: Any) -> None:
    """Exactly half is not more than half: the usual reasons follow."""
    a, b = _members(su)[:2]
    rows = [
        (1, None, "Rules Committee", "primary", "committee"),
        (2, a, "Rep. A", "primary", "person"),
    ]
    rows += [
        (3, None, "Rules Committee", "primary", "committee"),
        (4, b, "Rep. B", "primary", "person"),
    ]
    chamber, state = _reasons(su, _session(su, 4, rows))
    assert chamber["cosponsor_bipartisan"] == "prime_only"
    assert state["bipartisan_share"] == "prime_only"


def test_joint_primaries_say_no_cosponsored_bills(su: Any) -> None:
    """A bill with two primary sponsors and no cosponsor row has two sponsors to compare."""
    a, b = _members(su)[:2]
    rows = [(1, a, "Rep. A", "primary", "person"), (1, b, "Rep. B", "primary", "person")]
    rows += [(2, a, "Rep. A", "primary", "person"), (3, b, "Rep. B", "primary", "person")]
    chamber, state = _reasons(su, _session(su, 3, rows))
    assert chamber["cosponsor_bipartisan"] == "no_cosponsored_bills"
    assert state["bipartisan_share"] == "no_cosponsored_bills"


def test_one_sponsor_per_bill_says_prime_only(su: Any) -> None:
    """Each bill lists one sponsor: no bill has two to compare."""
    a, b = _members(su)[:2]
    rows = [(1, a, "Rep. A", "primary", "person"), (2, b, "Rep. B", "primary", "person")]
    chamber, state = _reasons(su, _session(su, 2, rows))
    assert chamber["cosponsor_bipartisan"] == "prime_only"
    assert state["bipartisan_share"] == "prime_only"
    # The activity measures keep the passed-bill reasons.
    assert chamber["median_days"] == "no_passed_bills"
