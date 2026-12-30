"""K-929 (decision 0829): the cutoff rules exist twice, here (insights/cutoffs.py with
compute.py's `_cutoff_panel`) and in apps/web/lib/data/triage.ts. Both test suites run the one
fixture, packages/schema/fixtures/cutoff_cases.json, so the two cannot drift: a case added or
changed there is checked on both sides (apps/web/test/k929-cutoff-cases.test.ts is the other).

The rules and panel cases need no database. The `days` cases run the production SQL itself
(compute.CUTOFF_TODAY_SQL and CUTOFF_DAYS_LEFT_SQL, which the cutoffs query uses) in Postgres at
each case's fixed instant, zone and date, so a change to that expression (UTC, say) fails here.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from k16_seed import DB, connect
from kestrel_ingest.insights import compute
from kestrel_ingest.insights import cutoffs as rules

FIXTURE = (
    Path(__file__).resolve().parents[3] / "packages" / "schema" / "fixtures" / "cutoff_cases.json"
)
CASES = json.loads(FIXTURE.read_text())
WARN_DAYS = 3  # design spec section 11: "Days left use --warn at 3 or fewer"
TODAY = date(2027, 2, 10)


def facts(f: dict[str, Any]) -> rules.Facts:
    return rules.Facts(
        stage=f["stage"],
        origin=f["origin"],
        passed={(c, k) for c, k in f.get("passed", [])},
        referred={(c, k) for c, k in f.get("referred", [])},
    )


def test_the_fixture_has_the_cases() -> None:
    names = [c["name"] for c in CASES["rules"]]
    assert len(names) > 50
    assert len(set(names)) == len(names)
    assert CASES["panel"] and CASES["days"]


@pytest.mark.parametrize("case", CASES["rules"], ids=lambda c: c["name"])
def test_rule(case: dict[str, Any]) -> None:
    f = facts(case["facts"])
    assert rules.applies(case["kind"], case["chamber"], f) is case["applies"]
    if case["applies"]:
        assert rules.cleared(case["kind"], case["chamber"], f) is case["cleared"]
    assert rules.bound(case["kind"], case["chamber"], f) is case["bound"]


def watched(b: dict[str, Any]) -> compute.Watched:
    return compute.Watched(
        client_id=None,
        bill_id=b["id"],
        position="support",
        stage=b["facts"]["stage"],
        identifier=b["id"],
        title=b["id"],
        last_action_on=None,
        session_id=b["session"],
        in_session=b["in_session"],
        adapter=None,
        as_of=None,
        today=TODAY,
    )


@pytest.mark.parametrize("case", CASES["panel"], ids=lambda c: c["name"])
def test_near_and_missed(case: dict[str, Any]) -> None:
    group = [watched(b) for b in case["bills"]]
    by_bill = {b["id"]: facts(b["facts"]) for b in case["bills"]}
    cutoff_rows: dict[str, list[dict[str, Any]]] = {}
    for i, c in enumerate(case["cutoffs"]):
        cutoff_rows.setdefault(c["session"], []).append(
            {
                "id": f"c{i}",
                "cutoff_kind": c["kind"],
                "chamber": c["chamber"],
                "chamber_name": None,
                "on": c["on"],
                "label": c["label"],
                "exempt_note": c["exempt_note"],
                "url": None,
                "days_left": c["days_left"],
                "live": c["live"],
                "abbr": "wa",
                "legislature": "Washington",
            }
        )
    upcoming, late = compute._cutoff_panel(group, cutoff_rows, by_bill)

    missed = sorted(
        (
            {
                "bill": r["bill_id"],
                "label": r["label"],
                "on": r["on"],
                "exempt_note": r["exempt_note"],
            }
            for r in late
        ),
        key=lambda r: r["bill"],
    )
    assert missed == sorted(case["missed"], key=lambda r: r["bill"])

    # The worker lists every cutoff in the next 14 days; the web app's caught-up line keeps the
    # soonest one per bill within WARN_DAYS. Derive that from the worker's rows.
    near: dict[str, dict[str, Any]] = {}
    for u in upcoming:
        if not 0 <= u["days_left"] <= WARN_DAYS:
            continue
        for bill in {*u["risk_bill_ids"], *u["threat_bill_ids"], *u["other_bill_ids"]}:
            if bill not in near or u["on"] < near[bill]["on"]:
                near[bill] = u
    got = sorted(
        (
            {"bill": b, "label": u["label"], "on": u["on"], "exempt_note": u["exempt_note"]}
            for b, u in near.items()
        ),
        key=lambda r: r["bill"],
    )
    assert got == sorted(case["near"], key=lambda r: r["bill"])


@pytest.fixture(scope="module")
def db() -> Iterator[Any]:
    conn = connect(DB)
    try:
        yield conn
    finally:
        conn.close()


@pytest.mark.parametrize("case", CASES["days"], ids=lambda c: c["name"])
def test_days_left(case: dict[str, Any], db: Any) -> None:
    # The production expressions themselves (compute.py's cutoffs query), run by Postgres with the
    # case's fixed instant, zone and cutoff date.
    sql = (
        f"select {compute.CUTOFF_DAYS_LEFT_SQL}"
        " from (select %s::date as cutoff_on) c"
        " cross join (select %s::text as timezone) j"
        f"{compute.CUTOFF_TODAY_SQL}"
    )
    cur = db.cursor()
    cur.execute(sql, (case["cutoff_on"], case["zone"], case["now"]))
    assert cur.fetchone()[0] == case["days_left"]
    db.rollback()
