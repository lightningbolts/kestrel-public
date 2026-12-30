"""K-432: the Alabama adapter reads the Legislature's documented REST API (decision 0490).

The Legislature pointed the owner to "ALISON 3rd Party Access" at https://alaleg.gov/api on
2026-12-03. The adapter now reads the sessions, the bills' own fields, the meetings and the
agendas from it, and asks GraphQL only for what it lacks: the change list (history rows, with
no REST filter by date or id), and each bill's history, roll call casts and sponsor ids
(`alBillParts`). The fixtures were recorded once from both on 2026-12-03 (rule 14; README
there). Checked here:

- each REST endpoint the adapter reads parses into its recorded snapshot
  (`expected-rest-snapshots.json`), and an answer of an unknown shape raises `ShapeChanged`;
- the equivalence: every recorded bill read both ways (REST and `alBillParts`, or the
  GraphQL-only `alBills` answer recorded the same day) makes the same snapshot, the same roll
  calls and casts, the same hearings and the same cursor digests; committed one way after the
  other, the second writes no row and no event (rule 4);
- a bill whose own fields change with no history row is read again at the daily sweep, and the
  first sweep after the switch reads no bill for it;
- a cursor saved before K-432 loads, and its next sweep reads no bill again;
- a bill REST does not hold yet is read again next run; a few bills are read one GET each, many
  from the session's list.

No test calls the live source.
"""

from __future__ import annotations

import copy
import json
from dataclasses import asdict
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.adapters.al_alison import live, rest
from kestrel_ingest.adapters.al_alison import parse as p
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.commit import commit_bill_votes, commit_snapshot
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import save_cursor

from fast.al_fake import (
    AGENDA,
    ALL_BILLS,
    FIXTURES,
    UPCOMING,
    FakeAlison,
    recorded,
    recorded_json,
    rest_agendas,
    rest_json,
    rest_meetings,
)
from fast.kit import assert_idempotent, assert_silent_backfill, count, run_events
from fast.test_k120_al_alison_db import backfill, central, cursor, run
from fast.test_k400_al_alaleg import old_cursor

SNAPSHOTS = FIXTURES / "expected-rest-snapshots.json"
SS1, RS = "2026SS1", "2026RS"
RS_BILLS = ["HB1", "HJR1", "HR1", "SB361"]
RECORDED_ON = date(2026, 12, 3)
MAY_4 = date(2026, 5, 4)


def get(path: str) -> bytes:
    return recorded("GET", {"path": path})


def sessions(today: date = RECORDED_ON) -> list[p.AlSession]:
    return rest.parse_sessions(get("sessions"), today)


def session(abbreviation: str) -> p.AlSession:
    return next(s for s in sessions() if s.abbreviation == abbreviation)


# --- the REST parsers, on their recorded snapshots ----------------------------------------------


def rest_snapshots() -> dict[str, Any]:
    """What each REST endpoint the adapter reads parses into, from the recorded answers."""
    listed = rest.parse_instruments(get(f"instruments/{SS1}"), SS1)
    regular = rest.parse_instruments(get(f"instruments/{RS}"), RS)
    meetings = rest.parse_meetings(get("meetings"), RECORDED_ON)
    may = rest.parse_meetings(json.dumps(rest_meetings()).encode(), MAY_4)
    may_meetings = {m.id: m for m in may.meetings}
    return {
        "sessions": [{**asdict(s), "start": str(s.start), "end": str(s.end)} for s in sessions()],
        f"instruments/{SS1}": {n: rest.fields(r) for n, r in sorted(listed.items())},
        f"instruments/{RS} (cut)": {
            "bills": rest.bill_ids(regular),
            "fields": {n: rest.fields(r) for n, r in sorted(regular.items())},
        },
        **{
            f"instruments/{RS}/{n}": rest.fields(
                rest.parse_instrument(get(f"instruments/{RS}/{n}"), RS, n)
            )
            for n in ("HB1", "HR1", "SB361", "SCF13")
        },
        "meetings": {"kept": [asdict(m) for m in meetings.meetings], "custom": meetings.custom},
        "agendas": [asdict(a) for a in rest.parse_agendas(get("agendas"))],
        "meetings (May, REST shape)": [
            {**asdict(m), "starts_at": m.starts_at.isoformat()} for m in may.meetings
        ],
        "agendas (May, REST shape)": [
            asdict(a) for a in rest.parse_agendas(json.dumps(rest_agendas()).encode(), may_meetings)
        ],
    }


def test_each_rest_endpoint_parses_into_its_snapshot() -> None:
    expected = json.loads(SNAPSHOTS.read_text())
    found = json.loads(json.dumps(rest_snapshots(), default=str))
    assert found == expected


def test_the_recorded_answers_say_what_the_parser_reads() -> None:
    # The session list: 2026RS flagged current, 2027RS not ended and ahead, so taking prefiles.
    found = {s.abbreviation: s for s in sessions()}
    assert found[RS].current and not found[RS].prefile
    assert found["2027RS"].prefile and not found["2027RS"].current
    assert not found[SS1].prefile and not found[SS1].current
    assert not {"2026OS", "2026OS2", "2027OS"} & set(found)  # test and organizational sessions
    # Every instrument of the special session; a null file URL is left out of the answer.
    listed = rest.parse_instruments(get(f"instruments/{SS1}"), SS1)
    assert sorted(listed) == ALL_BILLS
    assert (
        "engrossedFileUrl" not in listed["HB1"]
        and rest.fields(listed["HB1"])["engrossedFileUrl"] is None
    )
    # An instrument the API does not hold answers 204, recorded with an empty body.
    index = json.loads((FIXTURES / "index.json").read_text())
    absent = next(e for e in index.values() if e["variables"] == {"path": f"instruments/{RS}/HJR1"})
    assert absent["status"] == rest.NO_CONTENT and get(f"instruments/{RS}/HJR1") == b""
    # The meetings: on 2026-12-03 only one, made on the site, with no linxId: not read.
    meetings = rest.parse_meetings(get("meetings"), RECORDED_ON)
    assert (meetings.meetings, meetings.custom) == ([], 1)
    assert rest.parse_agendas(get("agendas")) == []
    # The 2026 Regular Session list was cut to a sample: it held 1,638 instruments.
    cut = next(e for e in index.values() if e["variables"] == {"path": f"instruments/{RS}"})
    assert cut["cut"]["of_rows"] == 1638 and len(cut["cut"]["kept"]) == 11


def test_the_rest_session_list_matches_graphql() -> None:
    """The REST list holds the same sessions, names, dates and `current` flags as GraphQL's;
    only `prefile` is taken from `ended` and the dates (decision 0490)."""
    graphql = {
        s["abbreviation"]: s for s in recorded_json("alSessions", {})["data"]["sessions"]["data"]
    }
    for r in rest_json("sessions"):
        g = graphql[r["abbreviation"]]
        assert (r["name"], r["startDate"], r["endDate"], r["current"]) == (
            g["name"], g["startDate"], g["endDate"], g["current"],
        )  # fmt: skip
    assert len(graphql) == len(rest_json("sessions"))


@pytest.mark.parametrize(
    ("body", "match"),
    [
        (b"<!DOCTYPE html>", "not JSON"),
        (b'{"data": []}', "not a list"),
        (b"[1]", "a row is not an object"),
    ],
)
def test_an_unknown_list_shape_stops_the_parser(body: bytes, match: str) -> None:
    for parse in (
        lambda b: rest.parse_sessions(b, RECORDED_ON),
        lambda b: rest.parse_instruments(b, SS1),
        lambda b: rest.parse_meetings(b, RECORDED_ON),
        rest.parse_agendas,
    ):
        with pytest.raises(p.ShapeChanged, match=match):
            parse(body)


def test_unknown_fields_stop_the_parser() -> None:
    rows = json.loads(get(f"instruments/{SS1}"))
    typed = copy.deepcopy(rows)
    typed[0]["id"] = str(typed[0]["id"])
    with pytest.raises(p.ShapeChanged, match="`id` is str, not int"):
        rest.parse_instruments(json.dumps(typed).encode(), SS1)
    gone = copy.deepcopy(rows)
    del gone[0]["instrumentNbr"]
    with pytest.raises(p.ShapeChanged, match="`instrumentNbr` is missing"):
        rest.parse_instruments(json.dumps(gone).encode(), SS1)
    with pytest.raises(p.ShapeChanged, match="HB1 is of 2026SS1"):
        rest.parse_instruments(json.dumps(rows).encode(), RS)
    with pytest.raises(p.ShapeChanged, match="HB1 twice"):
        rest.parse_instruments(json.dumps([rows[0], rows[0]]).encode(), SS1)
    with pytest.raises(p.ShapeChanged, match="the answer is 2026RS HB1"):
        rest.parse_instrument(get(f"instruments/{RS}/HB1"), RS, "HB2")
    meeting = {**rest_meetings()[0], "startDate": None}
    with pytest.raises(p.ShapeChanged, match="`startDate` is missing|`startDate` is NoneType"):
        rest.parse_meetings(json.dumps([meeting]).encode(), MAY_4)
    item = {**rest_agendas()[0], "meetingId": "2416"}
    with pytest.raises(p.ShapeChanged, match="`meetingId` is str"):
        rest.parse_agendas(json.dumps([item]).encode())


def test_a_path_is_quoted() -> None:
    assert rest.url("instruments/2026RS/HB1") == "https://alaleg.gov/api/instruments/2026RS/HB1"
    assert rest.url("instruments/2026 RS/HB1") == "https://alaleg.gov/api/instruments/2026%20RS/HB1"


# --- the equivalence: REST and GraphQL-for-casts against GraphQL only -----------------------------


def graphql_meetings() -> dict[str, p.Meeting]:
    """The May meetings read the GraphQL way: `alUpcoming`, keyed by `linxId`."""
    rows = recorded_json("alUpcoming", UPCOMING)["data"]["meetings"]["data"]
    return {m.id: m for m in (p.meeting_of(r) for r in rows)}


def graphql_agenda(meetings: dict[str, p.Meeting]) -> list[p.AgendaItem]:
    """Their agenda read the GraphQL way: `alAgenda`, an item counting only for the meeting its
    own `meetingId` names (decision 0459)."""
    out, seen = [], set()
    for m in recorded_json("alAgenda", AGENDA)["data"]["meetings"]["data"]:
        for a in m["agendaItems"]:
            if a["meetingId"] in meetings and a["id"] not in seen:
                seen.add(a["id"])
                out.append(
                    p.AgendaItem(
                        a["meetingId"],
                        a["sessionAbbreviation"],
                        a["instrumentNbr"],
                        bool(a["hasPublicHearing"]),
                    )
                )
    return out


def rest_agenda() -> tuple[dict[str, p.Meeting], list[p.AgendaItem]]:
    found = rest.parse_meetings(json.dumps(rest_meetings()).encode(), MAY_4)
    meetings = {m.id: m for m in found.meetings}
    return meetings, rest.parse_agendas(json.dumps(rest_agendas()).encode(), meetings)


def both_ways(s: p.AlSession, numbers: list[str]) -> list[tuple[Any, Any, Any, Any]]:
    """Each recorded bill read both ways: (old snapshot, new snapshot, old votes, new votes)."""
    variables = {"session": s.abbreviation, "bills": numbers}
    old = p.parse_bills(recorded("alBills", variables))
    new = p.parse_bills(recorded("alBillParts", variables))
    if s.abbreviation == SS1:
        fields = rest.parse_instruments(get(f"instruments/{SS1}"), SS1)
    else:
        fields = {
            n: rest.parse_instrument(get(f"instruments/{RS}/{n}"), RS, n)
            for n in numbers
            if get(f"instruments/{RS}/{n}")
        }
    g_meetings = graphql_meetings()
    g_items = p.agenda_by_bill(graphql_agenda(g_meetings), s.abbreviation)
    r_meetings, r_list = rest_agenda()
    r_items = p.agenda_by_bill(r_list, s.abbreviation)
    assert sorted(old.instruments) == sorted(new.instruments) == sorted(fields)
    out = []
    for n in sorted(old.instruments):
        before = old.instruments[n]
        after = rest.merge(fields[n], new.instruments[n])
        p.check_instrument(after)
        assert {k: before[k] for k in after} == after  # field for field
        assert p.history_digest(old.histories[n]) == p.history_digest(new.histories[n])
        if not p.is_bill(after):
            continue
        snaps = [
            p.bill_snapshot(s, i, h, items.get(n, []), m, MAY_4)
            for i, h, items, m in (
                (before, old.histories[n], g_items, g_meetings),
                (after, new.histories[n], r_items, r_meetings),
            )
        ]
        votes = [
            [p.vote_snap(s.abbreviation, row, p.roll_of(row), i["instrumentType"])  # type: ignore[arg-type]
             for row in p.roll_call_rows(h)]
            for i, h in ((before, old.histories[n]), (after, new.histories[n]))
        ]  # fmt: skip
        out.append((snaps[0], snaps[1], votes[0], votes[1]))
    return out


def test_every_recorded_bill_reads_the_same_both_ways() -> None:
    rs = session(RS)
    ss1 = session(SS1)
    pairs = both_ways(ss1, ALL_BILLS) + both_ways(rs, RS_BILLS) + both_ways(rs, ["SCF13"])
    assert len(pairs) == 9 + 3  # the special session, HB 1, HR 1 and SB 361; SCF13 is no bill
    for old, new, old_votes, new_votes in pairs:
        assert new == old, old.identifier
        assert new_votes == old_votes, old.identifier
    hearings = sum(len(old.hearings) for old, *_ in pairs)
    votes = sum(len(v) for *_, v in pairs)
    casts = sum(len(v.casts) for *_, vs in pairs for v in vs)
    assert hearings == 5 and votes > 20 and casts > 2000  # the comparison covered them
    # SB 361: 11 floor amendments, a substitute, a concurrence, an act and 18 roll calls.
    sb361 = next(new for _, new, _, _ in pairs if new.source_key == "2026RS/SB361")
    assert sb361.session_law_cite and len(sb361.versions) >= 2
    assert any("amendment-passage" in a.classification for a in sb361.actions)


def test_the_meeting_digests_are_the_same_both_ways() -> None:
    old = graphql_meetings()
    new, _ = rest_agenda()
    assert {i: m.digest() for i, m in old.items()} == {i: m.digest() for i, m in new.items()}
    assert {i: m.site_id for i, m in old.items()} == {i: m.site_id for i, m in new.items()}
    assert graphql_agenda(old) == rest_agenda()[1]


def rows_of(conn: Any) -> dict[str, list[Any]]:
    """The normalized Alabama rows: bills, actions with their hashes, versions, sponsors,
    hearings, votes and casts."""
    queries = {
        "bills": "select source_key, title, description, introduced_on::text, effective_on::text,"
        " session_law_cite from core.bills b join core.bill_source_ids i on i.bill_id = b.id"
        " where i.source = 'al-alison'",
        "actions": "select b.identifier, encode(a.action_hash, 'hex'), a.acted_on::text,"
        " a.description, a.classification::text from core.bill_actions a"
        " join core.bills b on b.id = a.bill_id where b.jurisdiction_id = 'ocd-jurisdiction/"
        "country:us/state:al/government'",
        "versions": "select b.identifier, v.source_version_key, v.url from core.bill_versions v"
        " join core.bills b on b.id = v.bill_id",
        "sponsors": "select b.identifier, s.name_raw, s.kind, s.ordinal, s.removed_on::text"
        " from core.bill_sponsors s join core.bills b on b.id = s.bill_id",
        "hearings": "select h.source_key, h.starts_at::text, h.location, h.agenda_url"
        " from core.hearings h",
        "votes": "select v.source_key, v.voted_on::text, v.motion, v.result"
        " from core.votes v where v.source_key like 'al-alison:%%'",
        "casts": "select v.source_key, c.name_raw, c.position from core.vote_casts c"
        " join core.votes v on v.id = c.vote_id where v.source_key like 'al-alison:%%'",
    }
    out = {}
    cur = conn.cursor()
    for name, sql in queries.items():
        cur.execute(sql)
        out[name] = sorted(tuple(r) for r in cur.fetchall())
    conn.commit()
    return out


def commit_all(conn: Any, pairs: list[tuple[Any, Any, Any, Any]], which: int, s: Any) -> int:
    """Commit one way's snapshots and roll calls; returns the events written."""
    events = 0
    for pair in pairs:
        snap, votes = pair[which], pair[2 + which]
        done = commit_snapshot(
            conn, snap, run_id=None, run_kind="backfill", raw_object_id=None, timezone=p.TZ
        )
        events += done.recorded
        result = commit_bill_votes(
            conn,
            votes,
            source=p.VOTES_SOURCE,
            jurisdiction_id=p.AL,
            session_identifier=s.identifier,
            bill_type=snap.bill_type,
            base_number=snap.base_number,
            run_id=None,
            run_kind="backfill",
            raw_object_id=None,
        )
        assert result is not None
        events += result.recorded
    return events


def test_the_rest_path_writes_nothing_over_the_graphql_path(conn: Any) -> None:
    """The recorded special session committed the GraphQL-only way, then the REST way: the
    second writes no event and changes no row, so the switch makes no duplicate bill, action,
    vote, cast or hearing (rule 4)."""
    from kestrel_ingest.backfill.seed import ensure_state

    ensure_state(conn, "al")
    conn.commit()
    ss1 = session(SS1)
    live.ensure_session(conn, ss1)
    pairs = both_ways(ss1, ALL_BILLS)
    commit_all(conn, pairs, 0, ss1)
    before = rows_of(conn)
    assert len(before["bills"]) == 9 and len(before["hearings"]) == 5 and before["casts"]
    assert commit_all(conn, pairs, 1, ss1) == 0
    assert rows_of(conn) == before


# --- the daily sweep's REST side -----------------------------------------------------------------


class LaterFiles(FakeAlison):
    """The session with HB 1's engrossed text posted and no history row to say so."""

    def instruments(self) -> list[dict[str, Any]]:
        out = super().instruments()
        for i in out:
            if i["instrumentNbr"] == "HB1":
                i["engrossedFileUrl"] = (
                    "https://alaleg.gov/files/pdf/SearchableInstruments/2026SS1/HB1-eng.pdf"
                )
        return out


def test_a_field_change_with_no_history_row_is_read_at_the_daily_sweep(
    conn: Any, store: LocalRawStore
) -> None:
    backfill(conn, store)
    value = cursor(conn)
    assert len(value["state"][SS1]["fields"]) == 8  # each bill read took its fields digest
    # The day's first live poll sweeps: no field moved, so no bill is read for it.
    first, fake = run(conn, store, MAY_4, central(4, 22))
    assert first is not None and first.counts["fields_changed"] == 0
    assert "alBillParts" not in fake.operations
    # The next day, HB 1's engrossed text is posted with no history row.
    fake = LaterFiles(MAY_4)
    later = live.run_live(conn, fake, store, now=central(5, 22))
    assert later is not None and later.status == "succeeded", later and later.errors
    assert later.counts["fields_changed"] == 1
    assert next(v for op, v in fake.requests if op == "alBillParts")["bills"] == ["HB1"]
    assert (
        count(
            conn,
            "select count(*) from core.bill_versions where url like '%%2026SS1/HB1-eng.pdf'",
        )
        == 1
    )
    # Read once: the next sweep sees no change.
    again = live.run_live(conn, LaterFiles(MAY_4), store, now=central(6, 22))
    assert again is not None and again.counts["fields_changed"] == 0
    assert_idempotent(conn, again)


def test_an_old_cursor_sweeps_and_reads_no_bill_again(conn: Any, store: LocalRawStore) -> None:
    """The cursor the adapter saved before K-432 (and before the move) has no field digests and
    keeps its meetings per session. Its next sweep takes every digest silently and reads no
    bill again."""
    backfill(conn, store)
    run(conn, store, date(2026, 5, 6), central(6, 21))
    run(conn, store, date(2026, 5, 7), central(8, 8))
    run(conn, store, date(2026, 5, 8), central(8, 21))
    run(conn, store, date(2026, 5, 12), central(12, 10))
    value = old_cursor()
    assert "fields" not in value["state"][SS1]
    value["state"][SS1]["full_on"] = "2026-05-11"  # so the next start sweeps
    save_cursor(conn, live.SOURCE, live.AL, Cursor(value))
    conn.commit()
    result, fake = run(conn, store, date(2026, 5, 12), central(12, 10, 2))
    assert_idempotent(conn, result)
    assert result is not None and result.counts.get("changed", 0) == 0
    assert result.counts["fields_changed"] == 0
    assert fake.operations == ["alChanges", f"GET /instruments/{SS1}", "GET /meetings"]
    after = cursor(conn)
    assert len(after["state"][SS1]["fields"]) == 9
    assert "meetings_seen" not in after["state"][SS1]  # kept once per run now, not per session


# --- reading the bills' fields -------------------------------------------------------------------


def test_a_few_bills_are_read_one_get_each_and_many_from_the_list(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    backfill(conn, store)
    run(conn, store, date(2026, 5, 6), central(6, 21))  # the day's sweep
    # A later poll the same day: HB 1 and SB 1 changed. Two bills: one GET each.
    _, fake = run(conn, store, date(2026, 5, 8), central(6, 23))
    gets = [op for op in fake.operations if op.startswith("GET /instruments/")]
    asked = next(v for op, v in fake.requests if op == "alBillParts")["bills"]
    assert gets == [f"GET /instruments/{SS1}/{n}" for n in asked]
    # With the bulk threshold under the bills read, the session's list instead.
    monkeypatch.setattr(live, "BULK_AT", 0)
    result, fake = run(conn, store, date(2026, 5, 12), central(6, 23, 30))
    gets = [op for op in fake.operations if op.startswith("GET /instruments/")]
    assert gets == [f"GET /instruments/{SS1}"]
    assert result is not None and result.status == "succeeded", result and result.errors
    assert result.counts["changed"] > 0 and result.counts.get("bills_missing_rest", 0) == 0


class Lagging(FakeAlison):
    """REST does not hold HR 3 yet, while GraphQL lists it."""

    def answer_rest(self, path: str) -> tuple[int, bytes]:
        if path == f"instruments/{SS1}/HR3":
            return rest.NO_CONTENT, b""
        return super().answer_rest(path)


def test_a_bill_rest_does_not_hold_yet_is_read_again_next_run(
    conn: Any, store: LocalRawStore
) -> None:
    backfill(conn, store)
    run(conn, store, date(2026, 5, 7), central(7, 21))
    fake = Lagging(date(2026, 5, 8))
    result = live.run_live(conn, fake, store, now=central(7, 23))
    assert result is not None and result.status == "succeeded", result and result.errors
    assert result.counts["bills_missing_rest"] == 1
    assert "HR3" in cursor(conn)["state"][SS1]["retry"]
    assert count(conn, "select count(*) from core.bills where identifier = 'HR 3'") == 0
    result, _ = run(conn, store, date(2026, 5, 8), central(7, 23, 2))
    assert result is not None and ("HR 3", "bill.introduced") in run_events(conn, result.run_id)
    assert cursor(conn)["state"][SS1]["retry"] == []


def test_the_backfill_is_silent_on_the_rest_path(conn: Any, store: LocalRawStore) -> None:
    result, fake = run(conn, store, MAY_4, central(4, 21))
    assert_silent_backfill(conn, result)
    assert {op for op in fake.operations if op.startswith("GET ")} == {
        "GET /sessions",
        f"GET /instruments/{SS1}",
        "GET /meetings",
        "GET /agendas",
    }


# --- meetings and agendas ------------------------------------------------------------------------


def test_an_unchanged_meeting_list_and_agenda_store_nothing(
    conn: Any, store: LocalRawStore
) -> None:
    backfill(conn, store)
    run(conn, store, MAY_4, central(4, 22))  # the day's sweep
    run(conn, store, MAY_4, central(4, 22, 2))  # the first poll since yesterday
    raw = count(conn, "select count(*) from ingest.raw_objects")
    result, fake = run(conn, store, MAY_4, central(4, 22, 4))
    assert_idempotent(conn, result)
    assert result is not None
    assert (result.counts["unchanged_meetings"], result.counts["unchanged_agendas"]) == (1, 1)
    assert result.counts["unchanged_lists"] == 1
    assert fake.operations == ["alChanges", "GET /meetings", "GET /agendas"]
    assert count(conn, "select count(*) from ingest.raw_objects") == raw  # rule 4


def test_the_snapshot_file_is_small() -> None:
    assert Path(SNAPSHOTS).stat().st_size < 100_000
