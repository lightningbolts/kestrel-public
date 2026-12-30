"""K-862 (decision 0772): early floor-vote hints and corrections match vote.recorded rules."""

from __future__ import annotations

import json
import uuid
from contextlib import closing
from datetime import date
from typing import Any

import pg8000.dbapi
from kestrel_ingest.alerts import match
from kestrel_ingest.backfill.seed import US, ensure_congress
from kestrel_ingest.pipeline.commit import Event, record_events
from kestrel_ingest.pipeline.runs import start_run

from .conftest import HOST


def _connect(db: str, role: str) -> pg8000.dbapi.Connection:
    password = "kestrel" if role == "kestrel" else role
    return pg8000.dbapi.connect(host=HOST, database=db, user=role, password=password)


def test_early_floor_vote_hint_matches_vote_recorded_rule(conn: Any, scratch_db: str) -> None:
    """A default bill/watchlist rule watching vote.recorded (without action.added) receives
    early floor-vote hints and their corrections, while regular actions and people-scoped
    follow rules do not."""
    ensure_congress(conn, 119)
    cur = conn.cursor()
    cur.execute(
        "select id from core.sessions where jurisdiction_id = %s and identifier = '119'",
        (US,),
    )
    session_id = cur.fetchone()[0]
    cur.execute(
        "insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type,"
        " base_number, identifier, title, stage, content_hash, changed_at)"
        " values (%s, %s, 'us-lower', 'hr', 11270, 'H.R. 11270',"
        " 'Farm, Food, and National Security Act of 2026', 'passed_origin',"
        " '\\x01'::bytea, now())"
        " returning id::text",
        (US, session_id),
    )
    bill_id = cur.fetchone()[0]
    run_id = start_run(conn, "us-senate-press", US, "live")
    early_payload = {
        "identifier": "H.R. 11270",
        "source": "us-senate-press",
        "source_label": "Senate Periodical Press Gallery",
        "official": False,
        "note": "Not yet the official record",
        "description": "Invoked, 83-6: Cloture on the motion to proceed to H.R. 11270.",
        "chamber_id": "us-upper",
        "classification": [],
        "family": "cloture_proceed",
        "early_action_id": str(uuid.uuid4()),
        "counts": {"yea": 83, "nay": 6},
    }
    correction_payload = {
        "identifier": "H.R. 11270",
        "description": (
            "Cloture on the motion to proceed invoked in Senate by Yea-Nay Vote. 83 - 6."
        ),
        "chamber_id": "us-upper",
        "corrects": {
            "early_action_id": early_payload["early_action_id"],
            "source": "us-senate-press",
            "source_label": "Senate Periodical Press Gallery",
            "description": early_payload["description"],
        },
    }
    regular_payload = {
        "identifier": "H.R. 11270",
        "description": "Referred to the Committee on Agriculture.",
        "chamber_id": "us-lower",
    }
    day = date(2026, 12, 14)
    record_events(
        cur,
        bill_id,
        [
            Event(
                "action.added",
                "early:us-senate-press:2026-12-14:cloture_proceed:yes",
                day,
                early_payload,
            ),
            Event(
                "action.added",
                f"early-correction:{early_payload['early_action_id']}",
                day,
                correction_payload,
            ),
            Event("action.added", "regular-action-hash", day, regular_payload),
        ],
        run_id,
    )
    cur.execute(
        "select dedupe_key, id from core.event_keys where bill_id = %s",
        (bill_id,),
    )
    event_ids = {str(k): int(eid) for k, eid in cur.fetchall()}
    conn.commit()

    ws_id = str(uuid.uuid4())
    user_votes = str(uuid.uuid4())
    user_both = str(uuid.uuid4())
    user_follow = str(uuid.uuid4())
    person_id = str(uuid.uuid4())

    with closing(_connect(scratch_db, "kestrel")) as admin:
        admin.autocommit = True
        ac = admin.cursor()
        for uid, email_addr in (
            (user_votes, "votes@example.test"),
            (user_both, "both@example.test"),
            (user_follow, "follow@example.test"),
        ):
            ac.execute(
                "insert into app.users (id, auth_user_id, email) values (%s, %s, %s)",
                (uid, f"auth-{uid}", email_addr),
            )
        ac.execute(
            "insert into app.workspaces (id, name, slug, plan, created_by)"
            " values (%s, 'Firm', 'firm', 'firm', %s)",
            (ws_id, user_votes),
        )
        for uid in (user_votes, user_both, user_follow):
            ac.execute(
                "insert into app.memberships (workspace_id, user_id, role)"
                " values (%s, %s, 'owner')",
                (ws_id, uid),
            )
        # Default bill alert: vote.recorded only (no action.added).
        ac.execute(
            "insert into app.alert_rules"
            " (workspace_id, user_id, scope, event_types, channel, cadence)"
            " values (%s, %s, %s::jsonb, array['vote.recorded'], 'in_app', 'instant')",
            (ws_id, user_votes, json.dumps({"bills": [bill_id]})),
        )
        # User with both action.added and vote.recorded gets only one delivery.
        ac.execute(
            "insert into app.alert_rules"
            " (workspace_id, user_id, scope, event_types, channel, cadence)"
            " values (%s, %s, %s::jsonb, array['vote.recorded', 'action.added'],"
            " 'in_app', 'instant')",
            (ws_id, user_both, json.dumps({"bills": [bill_id]})),
        )
        # Followed-legislator rule watching vote.recorded must NOT fire on early hints.
        ac.execute(
            "insert into app.alert_rules"
            " (workspace_id, user_id, scope, event_types, channel, cadence)"
            " values (%s, %s, %s::jsonb, array['vote.recorded'], 'in_app', 'instant')",
            (ws_id, user_follow, json.dumps({"people": [person_id]})),
        )

    with closing(_connect(scratch_db, "kestrel_ingest")) as disp:
        early_id = event_ids["early:us-senate-press:2026-12-14:cloture_proceed:yes"]
        corr_id = event_ids[f"early-correction:{early_payload['early_action_id']}"]
        reg_id = event_ids["regular-action-hash"]

        assert match.match_event(disp, early_id) == 2
        assert match.match_event(disp, corr_id) == 2
        assert match.match_event(disp, reg_id) == 1

        dc = disp.cursor()
        dc.execute("select event_id, user_id::text from app.deliveries order by event_id, user_id")
        got = {(int(eid), str(uid)) for eid, uid in dc.fetchall()}
        assert got == {
            (early_id, user_votes),
            (early_id, user_both),
            (corr_id, user_votes),
            (corr_id, user_both),
            (reg_id, user_both),
        }
