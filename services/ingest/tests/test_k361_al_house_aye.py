"""K-361 the missing aye on Alabama House roll calls (decision 0432; K-400, decision 0459).

Fixtures (rule 14; tests/fixtures/al_alison_k361/README.md): the 2026 Regular Session's House
roll calls 100, 300 and 600, recorded twice: on 2026-12-01 from the old site's `alRollCall`, and
on 2026-12-03 from alaleg.gov inside their bills' history rows (`alBills` for HB 130, HB 210 and
HB 491). Roll 300 (HB 130) reports 96 yeas, 0 nays, 6 abstains and 3 passes, 105 members, and
lists 104: 95 Y, 6 A and 3 P. Kristin Nelson is counted and not listed. Roll 600 (HB 491) lists
her; roll 100 (HB 210), which adds up with 104, does not. The new site prints four members'
names otherwise than the old one did (decision 0459); within each recording the names agree.

The parser names the member a short roll leaves out only when the session's later roll calls
prove who it is: exactly one member listed on a later roll of the chamber is missing from this
one, and the casts are short by exactly one in one position. The live writer takes that proof
from the roll calls core already holds. `--recount <session>` reparses the stored payloads of the
session's roll calls whose casts do not add up (rule 3), of either shape, as a backfill: no
events, no deliveries, and a second run changes nothing. No test calls the live source.
"""

from __future__ import annotations

import gzip
import json
import uuid
from collections import Counter
from collections.abc import Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from fast.al_fake import recorded as recorded_in
from fast.kit import count, run_events, run_kind
from kestrel_ingest.adapters.al_alison import live, recount, rest
from kestrel_ingest.adapters.al_alison import parse as p
from kestrel_ingest.adapters.al_alison import queries as q
from kestrel_ingest.adapters.al_alison.record import replay_key
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.fast.live import run_cycle
from kestrel_ingest.pipeline.adapter import RawPart
from kestrel_ingest.pipeline.commit import commit_snapshot
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from wa_wslws import conftest as wa_db

from scripts.testing import scratch_db as scratch_dbs

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "al_alison_k361"
SESSION = "2026RS"
NELSON = "Kristin Nelson"
BILLS = {"session": SESSION, "bills": ["HB130", "HB210", "HB491"]}
BILL_OF = {100: "HB210", 300: "HB130", 600: "HB491"}


def recorded(operation: str, variables: dict[str, Any]) -> bytes:
    return recorded_in(operation, variables, FIXTURES)


def bills_body() -> bytes:
    """The recorded `alBills` answer for the three bills, roll calls inside."""
    return recorded("alBills", BILLS)


def old_body(number: int) -> bytes:
    """The `alRollCall` response for House roll call `number`, recorded before the move."""
    variables = {"session": SESSION, "body": "House", "rollCall": number}
    index = json.loads((FIXTURES / "index.json").read_text())
    entry = index[replay_key("alRollCall", variables)]
    return gzip.decompress((FIXTURES / entry["file"]).read_bytes())


def row_of(number: int) -> dict[str, Any]:
    """The history row of House roll call `number`, with its votes."""
    batch = p.parse_bills(bills_body())
    rows = batch.histories[BILL_OF[number]]
    return dict(next(r for r in p.roll_call_rows(rows) if r["rollCallNbr"] == number))


def roll(number: int) -> p.RollCall:
    found = p.stored_roll_call(bills_body(), "House", number, BILL_OF[number])
    assert found is not None
    return found


def old_roll(number: int) -> p.RollCall:
    found = p.parse_roll_call(old_body(number))
    assert found is not None
    return found


def by_position(r: p.RollCall) -> dict[str, int]:
    got = Counter(pos for _, pos in r.casts)
    return {k: got.get(k, 0) for k in r.counts}


def listed(*numbers: int, read: Any = roll) -> dict[str, int]:
    """Each member's last listing among these rolls, as `recount.last_listed` reads core."""
    out: dict[str, int] = {}
    for n in numbers:
        for name, _ in read(n).casts:
            out[name] = max(out.get(name, 0), n)
    return out


# --- the parser, no database ---------------------------------------------------------------------


def test_the_recorded_roll_300_is_one_aye_short_and_leaves_out_kristin_nelson() -> None:
    r = roll(300)
    assert r.counts == {"aye": 96, "nay": 0, "present": 6, "not_voting": 3}
    assert by_position(r) == {"aye": 95, "nay": 0, "present": 6, "not_voting": 3}
    assert len(r.casts) == 104
    assert NELSON not in {n for n, _ in r.casts}
    assert NELSON in {n for n, _ in roll(600).casts}
    assert {n for n, _ in roll(600).casts} - {n for n, _ in r.casts} == {NELSON}


def test_the_rolls_stored_before_the_move_read_the_same() -> None:
    """The recount reads the `alRollCall` payloads stored before the move (decision 0459): the
    same counts and positions, and the same one member left out."""
    for number in (100, 300, 600):
        old, new = old_roll(number), roll(number)
        assert old.counts == new.counts
        assert by_position(old) == by_position(new)
    old = old_roll(300)
    assert {n for n, _ in old_roll(600).casts} - {n for n, _ in old.casts} == {NELSON}
    filled = p.fill_unlisted(old, 300, listed(100, 600, read=old_roll))
    assert (NELSON, "aye") in filled.casts and by_position(filled) == filled.counts


def test_a_later_roll_that_lists_the_member_fills_the_missing_aye() -> None:
    filled = p.fill_unlisted(roll(300), 300, listed(100, 600))
    assert by_position(filled) == filled.counts
    assert len(filled.casts) == 105
    assert (NELSON, "aye") in filled.casts
    assert filled.casts[:104] == roll(300).casts  # the source's list as printed, then hers


@pytest.mark.parametrize("number", [100, 600])
def test_a_roll_that_adds_up_is_left_as_printed(number: int) -> None:
    r = roll(number)
    assert by_position(r) == r.counts
    assert p.fill_unlisted(r, number, listed(100, 300, 600)) == r


def test_only_earlier_rolls_prove_nothing() -> None:
    # Roll 100 lists no one that roll 300 leaves out, and an earlier listing never counts.
    assert p.fill_unlisted(roll(300), 300, listed(100)) == roll(300)
    assert p.fill_unlisted(roll(300), 300, {NELSON: 299}) == roll(300)


def test_two_members_a_later_roll_lists_prove_nothing() -> None:
    later = {**listed(600), "Someone Else": 700}
    assert p.fill_unlisted(roll(300), 300, later) == roll(300)


def test_a_roll_short_by_more_than_one_or_in_two_positions_is_left() -> None:
    r = roll(300)
    two_ayes = p.RollCall({**r.counts, "aye": 97}, r.casts)
    assert p.fill_unlisted(two_ayes, 300, listed(600)) == two_ayes
    two_positions = p.RollCall({**r.counts, "present": 7}, r.casts)
    assert p.fill_unlisted(two_positions, 300, listed(600)) == two_positions
    over = p.RollCall({**r.counts, "aye": 95, "present": 5}, r.casts)
    assert p.fill_unlisted(over, 300, listed(600)) == over


# --- the database ------------------------------------------------------------------------------


@pytest.fixture
def scratch() -> Iterator[str]:
    """A scratch database copied from the migrated one."""
    name = f"{wa_db.DB}_t{uuid.uuid4().hex[:8]}"
    wa_db.admin_sql(f'create database "{name}" template "{wa_db.DB}"')
    try:
        yield name
    finally:
        scratch_dbs.release(name)


@pytest.fixture
def conn(scratch: str) -> Iterator[Any]:
    """The scratch database, as the normalizer."""
    c = wa_db.connect(scratch)
    try:
        yield c
    finally:
        c.close()


@pytest.fixture
def store(tmp_path: Any) -> LocalRawStore:
    return LocalRawStore(tmp_path / "raw")


class NoRequests:
    """No request is sent: since the move the roll calls come inside their bills' rows."""

    def post(self, *args: Any, **kw: Any) -> Any:
        raise AssertionError("no request expected")

    def close(self) -> None:
        pass


NOW = datetime(2026, 12, 1, 18, tzinfo=UTC)


def session() -> p.AlSession:
    # The session list comes from the REST API since K-432 (decision 0490).
    found = rest.parse_sessions(recorded_in("GET", {"path": "sessions"}), NOW.date())
    return next(s for s in found if s.abbreviation == SESSION)


def seed_bills(conn: Any, store: LocalRawStore) -> dict[str, Any]:
    """The 2026 Regular Session and the three bills, written as a silent backfill. Returns the
    snapshots by number."""
    ensure_state(conn, "al")
    conn.commit()
    s = session()
    live.ensure_session(conn, s)
    batch = p.parse_bills(bills_body())
    snaps = {
        n: p.bill_snapshot(s, i, batch.histories[n], [], {}, date(2026, 12, 1))
        for n, i in batch.instruments.items()
    }

    def work(ctx: Any) -> None:
        for snap in snaps.values():
            commit_snapshot(
                ctx.conn,
                snap,
                run_id=ctx.run_id,
                run_kind="backfill",
                raw_object_id=None,
                timezone=p.TZ,
            )

    run_cycle(
        conn,
        NoRequests(),
        store,
        source=p.SOURCE,
        jurisdiction_id=p.AL,
        kind="backfill",
        now=NOW,
        today=NOW.date(),
        session=False,
        work=work,
    )
    return snaps


def _parts(request: dict[str, Any], response: bytes) -> tuple[RawPart, ...]:
    """A request and its response, as stored raw. (`alRollCall` is no longer one of the
    module's queries, so the request is written out here.)"""
    sent = json.dumps(request, sort_keys=True).encode()
    return (
        RawPart("request", q.URL, NOW, 200, "application/json", sent),
        RawPart("response", q.URL, NOW, 200, "application/json", response),
    )


def stored_as(shape: str, number: int) -> tuple[dict[str, Any], tuple[RawPart, ...]]:
    """(the history row, the raw parts stored for its votes) as the adapter wrote a roll call:
    since the move, from the bill's row and the `alBills` answer (`new`); before it, from the
    roll call's own `alRollCall` answer (`old`), whose names the row's votes then carry."""
    row = row_of(number)
    if shape == "new":
        return row, _parts({"operationName": "alBills", "variables": BILLS}, bills_body())
    old = old_roll(number)
    votes = [{"vote": {"aye": "Y", "nay": "N", "present": "A", "not_voting": "P"}[pos],
              "member": {"id": i + 1, "fullName": name}}
             for i, (name, pos) in enumerate(old.casts)]  # fmt: skip
    row["voteSummary"] = {**row["voteSummary"], "votes": votes}
    variables = {"session": SESSION, "body": "House", "rollCall": number}
    return row, _parts({"operationName": "alRollCall", "variables": variables}, old_body(number))


def write_rolls(
    conn: Any,
    store: LocalRawStore,
    snaps: dict[str, Any],
    kind: str,
    numbers: list[int],
    shape: str = "new",
) -> int:
    """The adapter's roll call writer over these rolls, in this order, in one run."""

    def work(ctx: Any) -> None:
        runner = live.Runner(ctx, {}, NOW)
        for n in numbers:
            row, parts = stored_as(shape, n)
            votes = live.VotesRaw(runner, f"{SESSION}/votes/{n}", parts)
            snap = snaps[BILL_OF[n]]
            runner.commit_roll_call(session(), row, snap, "B", kind, votes)  # type: ignore[arg-type]

    result = run_cycle(
        conn,
        NoRequests(),
        store,
        source=p.SOURCE,
        jurisdiction_id=p.AL,
        kind=kind,  # type: ignore[arg-type]
        now=NOW,
        today=NOW.date(),
        session=False,
        work=work,
    )
    assert result.status == "succeeded", result.errors
    return result.run_id


def key(number: int) -> str:
    return p.vote_key(SESSION, "House", number, BILL_OF[number])


def vote(conn: Any, number: int) -> tuple[bool | None, dict[str, int], list[tuple[str, str]]]:
    """(counts_match, casts by position, every cast) of one stored roll call."""
    cur = conn.cursor()
    cur.execute("select id, counts_match from core.votes where source_key = %s", (key(number),))
    vote_id, matched = cur.fetchone()
    cur.execute(
        "select name_raw, position from core.vote_casts where vote_id = %s order by name_raw",
        (vote_id,),
    )
    casts = [(str(n), str(pos)) for n, pos in cur.fetchall()]
    conn.commit()
    got = Counter(pos for _, pos in casts)
    return matched, {k: got.get(k, 0) for k in ("aye", "nay", "present", "not_voting")}, casts


def deliveries(scratch_db: str) -> int:
    """app.deliveries, read as the local superuser: the normalizer cannot see the app schema."""
    admin = pg8000.dbapi.connect(
        host=wa_db.HOST, database=scratch_db, user="kestrel", password="kestrel"
    )
    try:
        return count(
            admin,
            "select case when to_regclass('app.deliveries') is null then 0 else (xpath('/row/c/text()', query_to_xml('select count(*) as c from app.deliveries', false, true, '')))[1]::text::int end",  # noqa: E501
        )
    finally:
        admin.close()


def test_the_live_writer_fills_the_aye_when_core_holds_a_later_roll(
    conn: Any, store: LocalRawStore
) -> None:
    snaps = seed_bills(conn, store)
    write_rolls(conn, store, snaps, "backfill", [600, 300])
    matched, positions, casts = vote(conn, 300)
    assert positions == {"aye": 96, "nay": 0, "present": 6, "not_voting": 3}
    assert matched is True
    assert (NELSON, "aye") in casts


@pytest.mark.parametrize("shape", ["new", "old"])
@pytest.mark.parametrize("first_kind", ["live", "backfill"])
def test_recount_fills_the_stored_short_roll_silently_and_once(
    conn: Any, store: LocalRawStore, scratch: str, first_kind: str, shape: str
) -> None:
    snaps = seed_bills(conn, store)
    # As stored before K-361: roll 300 first, with no later roll in core to prove who is missing.
    write_rolls(conn, store, snaps, first_kind, [300, 600], shape)
    matched, positions, _ = vote(conn, 300)
    assert matched is False
    assert positions == {"aye": 95, "nay": 0, "present": 6, "not_voting": 3}
    announced = count(conn, "select count(*) from core.bill_events where type = 'vote.recorded'")
    assert announced == (2 if first_kind == "live" else 0)
    events_before = count(conn, "select count(*) from core.bill_events")

    dry = recount.run_recount(conn, store, SESSION, dry_run=True)
    assert dry.counts["casts_added"] == 1
    assert vote(conn, 300)[1]["aye"] == 95  # the dry run wrote nothing

    result = recount.run_recount(conn, store, SESSION)
    assert result.status == "succeeded", result.errors
    assert run_kind(conn, result.run_id) == "backfill"
    assert result.counts["casts_added"] == 1
    assert run_events(conn, result.run_id) == []
    assert count(conn, "select count(*) from core.bill_events") == events_before
    assert deliveries(scratch) == 0
    matched, positions, casts = vote(conn, 300)
    assert positions == {"aye": 96, "nay": 0, "present": 6, "not_voting": 3}
    assert (NELSON, "aye") in casts and len(casts) == 105
    # A vote that announced its alert keeps the hold for a person (decision 0025): a catch-up
    # never sends an old alert. One that announced nothing now adds up.
    assert matched is (first_kind == "backfill")
    assert vote(conn, 600)[0] is True

    stored = [vote(conn, n) for n in (300, 600)]
    again = recount.run_recount(conn, store, SESSION)
    assert again.status == "succeeded", again.errors
    assert again.counts["casts_added"] == 0
    # A held vote is read again and found filled; one that now adds up is not short at all.
    assert again.counts["votes_already_filled"] == (1 if first_kind == "live" else 0)
    assert run_events(conn, again.run_id) == []
    assert [vote(conn, n) for n in (300, 600)] == stored
    assert count(conn, "select count(*) from core.bill_events") == events_before


def test_the_command_line_takes_one_session_and_a_dry_run() -> None:
    assert live.main(["--recount"]) == 2
    assert live.main(["--recount", "2026RS", "extra"]) == 2
    assert live.main(["--recount", "2026RS", "--dry-run", "extra"]) == 2
