"""K-1040 (decision 0910), second round: the housing/house rule in the worker's topic alerts.

The same cases in packages/schema/fixtures/stem_collision_cases.json run here through
alerts.match.topic_hits on Postgres and in apps/web/test/k1040-stem-collision.test.ts, so the
Python and TypeScript copies of the rule cannot drift. An alert for "housing" must not fire on a
House-only bill.
"""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.alerts import match

from .conftest import HOST

FIXTURE = (
    Path(__file__).resolve().parents[4]
    / "packages"
    / "schema"
    / "fixtures"
    / "stem_collision_cases.json"
)
CASES: list[dict[str, Any]] = json.loads(FIXTURE.read_text())["cases"]


def _quote_array(values: list[str]) -> str:
    return (
        "{"
        + ",".join('"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"' for v in values)
        + "}"
    )


class DB:
    def __init__(self, name: str) -> None:
        self.c = pg8000.dbapi.connect(host=HOST, database=name, user="kestrel", password="kestrel")
        self.cur = self.c.cursor()

    def execute(self, sql: str, params: tuple[Any, ...] = ()) -> None:
        self.cur.execute(sql, params)

    def scalar(self, sql: str, params: tuple[Any, ...] = ()) -> Any:
        self.cur.execute(sql, params)
        row = self.cur.fetchone()
        return None if row is None else row[0]

    def commit(self) -> None:
        self.c.commit()

    def close(self) -> None:
        self.c.close()


@pytest.fixture
def db(scratch_db: str) -> Any:
    d = DB(scratch_db)
    try:
        yield d
    finally:
        d.close()


def _seed(db: DB) -> tuple[str, str, list[str]]:
    tag = uuid.uuid4().hex[:8]
    jid = f"ocd-jurisdiction/test:k1040-{tag}/government"
    abbr = f"z{tag[:4]}"
    cid = f"k1040-{tag}-lower"
    db.execute(
        "insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)"
        " values (%s, 'territory', %s, %s, 'America/Chicago', 'Test Legislature')",
        (jid, f"K1040 {tag}", abbr),
    )
    db.execute(
        "insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats)"
        " values (%s, %s, 'lower', 'House', 'Representative', 99)",
        (cid, jid),
    )
    db.execute(
        "insert into core.sessions (jurisdiction_id, identifier, name, kind,"
        " bill_numbering, start_date)"
        " values (%s, '2027-2028', '2027-28', 'biennium', true, '2027-01-11') returning id",
        (jid,),
    )
    sid = db.scalar("select id from core.sessions where jurisdiction_id = %s", (jid,))
    ids: list[str] = []
    for i, case in enumerate(CASES):
        n = 3000 + i
        db.execute(
            "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
            " base_number, identifier, title, description, subjects, stage, introduced_on,"
            " last_action_on, content_hash, changed_at)"
            " values (%s, %s, %s, 'HB', %s, %s, %s, %s, %s::text[], 'in_committee',"
            " '2027-02-01', '2027-02-01', %s, now()) returning id",
            (
                jid,
                sid,
                cid,
                n,
                f"HB {n}",
                case["title"],
                case["description"],
                _quote_array(case["subjects"]),
                b"\x00",
            ),
        )
        ids.append(str(db.scalar("select id from core.bills where base_number = %s", (n,))))
    db.commit()
    return jid, abbr, ids


def _rule(rid: str, q: str) -> match.Rule:
    return match.Rule(
        rid, "w1", "u1", {"filter": {"q": q}}, None, "in_app", "instant", "editor", None
    )


def test_topic_hits_agrees_with_every_case_on_one_seed(db: DB) -> None:
    jid, abbr, ids = _seed(db)
    for case, bill_id in zip(CASES, ids, strict=True):
        hits = match.topic_hits(db.cur, bill_id, (jid, abbr), [_rule("r", case["query"])])
        assert hits == (frozenset({"r"}) if case["expected"] else frozenset()), case["name"]


def test_housing_alert_does_not_fire_on_a_house_only_bill(db: DB) -> None:
    jid, abbr, ids = _seed(db)
    house_only = ids[
        next(i for i, c in enumerate(CASES) if c["name"] == "housing skips House Bill")
    ]
    housing_bill = ids[next(i for i, c in enumerate(CASES) if c["name"] == "housing finds housing")]
    tag = uuid.uuid4().hex[:8]
    user = str(
        db.scalar(
            "insert into app.users (auth_user_id, email, name)"
            " values (%s, %s, 'Pat Lobbyist') returning id",
            (f"user_{tag}", f"k1040-{tag}@example.test"),
        )
    )
    ws = str(
        db.scalar(
            "insert into app.workspaces (slug, name, created_by)"
            " values (%s, 'K1040', %s) returning id",
            (f"k1040-{tag}", user),
        )
    )
    db.execute(
        "insert into app.memberships (user_id, workspace_id, role) values (%s, %s, 'editor')",
        (user, ws),
    )
    scope = json.dumps({"filter": {"q": "housing", "said": "housing"}})
    db.execute(
        "insert into app.alert_rules (workspace_id, user_id, scope, event_types, channel, cadence)"
        " values (%s, %s, %s::jsonb, %s, 'in_app', 'instant')",
        (ws, user, scope, _quote_array(["stage.changed"])),
    )
    run = str(
        db.scalar(
            "insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)"
            " values ('k1040-test', %s, 'live', 'succeeded', 'test') returning id",
            (jid,),
        )
    )
    db.commit()

    def make_event(bill_id: str, key: str) -> int:
        event_key = int(
            db.scalar(
                "insert into core.event_keys (bill_id, type, dedupe_key)"
                " values (%s, 'stage.changed', %s) returning id",
                (bill_id, key),
            )
        )
        db.execute(
            "insert into core.bill_events"
            " (event_id, bill_id, type, occurred_on, detected_at, payload, run_id)"
            " values (%s, %s, 'stage.changed', current_date, now(), '{}', %s)",
            (event_key, bill_id, run),
        )
        db.commit()
        return event_key

    house_event = make_event(house_only, f"k1040-{tag}-house")
    assert match.match_event(db.c, house_event) == 0
    db.cur.execute("select count(*) from app.deliveries where event_id = %s", (house_event,))
    assert db.cur.fetchone()[0] == 0

    housing_event = make_event(housing_bill, f"k1040-{tag}-housing")
    assert match.match_event(db.c, housing_event) == 1
    db.cur.execute("select count(*) from app.deliveries where event_id = %s", (housing_event,))
    assert db.cur.fetchone()[0] == 1
