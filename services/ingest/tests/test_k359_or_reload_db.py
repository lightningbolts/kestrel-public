"""K-359 Oregon reload: the new sponsors reach stored bills with no events (decision 0430).

The six K-119 fixture bills are first stored as the parser before K-359 stored them (member
sponsors only: no committee sponsor and no requester). Then
`python -m kestrel_ingest.adapters.or_olis.live --backfill 2026R1` reads the session again,
served the recorded payloads at the runner's URLs (rule 14), as a backfill run:

* HB 4177 gains its committee sponsor (linked to the House Rules committee) and its requester,
  HB 4014 and SB 1514 their requesters; no `core.bill_events` row is written (rule 5);
* a second reload changes nothing;
* the next live run writes exactly the events K-119's live run writes, and no sponsor event.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator, Sequence
from typing import Any

import pytest
from fast.kit import assert_changes, count, run_kind
from fast.test_k119_or_olis_db import (
    BILLS,
    SESSION,
    T0,
    T1,
    backfill_http,
    live_http,
    seed,
    utc,
)
from kestrel_ingest.adapters.or_olis import live as or_live
from kestrel_ingest.adapters.or_olis import parse as or_parse
from kestrel_ingest.adapters.or_olis.live import run_live
from kestrel_ingest.adapters.or_olis.parse import OR, SOURCE
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor
from kestrel_ingest.snapshot import SponsorSnap
from wa_wslws import conftest as wa_db

from scripts.testing import scratch_db as scratch_dbs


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


_PARSER = or_parse.measure_sponsors


def members_only(measure: dict[str, Any], names: Any = None) -> Sequence[SponsorSnap]:
    """The sponsors the parser stored before K-359: member rows only, no requester."""
    rows = [r for r in measure.get("MeasureSponsors") or [] if r.get("SponsorType") == "Member"]
    return _PARSER({**measure, "MeasureSponsors": rows, "AtTheRequestOf": None}, names)


def sponsors(conn: Any) -> dict[str, list[tuple[str, str, str, bool]]]:
    cur = conn.cursor()
    cur.execute(
        "select b.identifier, s.name_raw, s.kind, s.entity, s.committee_id is not null"
        " from core.bill_sponsors s join core.bills b on b.id = s.bill_id"
        " where b.jurisdiction_id = %s and s.removed_on is null order by 1, s.ordinal",
        (OR,),
    )
    out: dict[str, list[tuple[str, str, str, bool]]] = {}
    for ident, name, kind, entity, linked in cur.fetchall():
        out.setdefault(str(ident), []).append((str(name), str(kind), str(entity), bool(linked)))
    conn.commit()
    return out


@pytest.fixture
def old_state(conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch) -> Any:
    seed(conn)
    with monkeypatch.context() as m:
        m.setattr(or_parse, "measure_sponsors", members_only)
        result = run_live(conn, backfill_http(), store, now=utc(T0))
    assert result is not None and result.status == "succeeded"
    before = sponsors(conn)
    assert "HB 4177" not in before and "SB 1514" not in before and "HB 4014" not in before
    return before


def reload(conn: Any, store: LocalRawStore) -> Any:
    result = run_live(conn, backfill_http(), store, now=utc(T0), reload=SESSION)
    assert result is not None and result.status == "succeeded", result
    return result


def hashes(conn: Any) -> list[tuple[str, bytes]]:
    cur = conn.cursor()
    cur.execute(
        "select source_key, content_hash from core.bill_source_ids where source = %s order by 1",
        (SOURCE,),
    )
    rows = [(str(k), bytes(h)) for k, h in cur.fetchall()]
    conn.commit()
    return rows


def test_a_reload_adds_the_sponsors_quietly(
    conn: Any, store: LocalRawStore, old_state: Any
) -> None:
    marks = or_live.State.load(load_cursor(conn, SOURCE, OR).value).since
    raw_before = count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE)
    result = reload(conn, store)
    assert run_kind(conn, result.run_id) == "backfill"
    assert count(conn, "select count(*) from core.bill_events") == 0
    # Read again from the source, stored raw before it is parsed (rule 3): the listing and the
    # one batch of the six bills.
    assert count(conn, "select count(*) from ingest.raw_objects where source = %s", SOURCE) == (
        raw_before + 3
    )
    after = sponsors(conn)
    assert after["HB 4177"] == [
        ("House Committee On Rules", "primary", "committee", True),
        ("Nathan Sosa", "requester", "person", False),
    ]
    assert after["SB 1514"] == [
        (
            "Senate Interim Committee on Commerce and General Government",
            "requester",
            "committee",
            False,
        )
    ]
    assert after["HB 4014"] == [
        ("House Interim Committee on Revenue", "requester", "committee", False),
        ("Nancy Nathanson", "requester", "person", False),
    ]
    for ident in ("HCR 201", "SB 1501", "HB 4145"):  # member sponsors untouched
        assert after[ident] == old_state[ident]
    state = or_live.State.load(load_cursor(conn, SOURCE, OR).value)
    assert state.backfill is None and state.since == marks  # the live marks stay put
    assert len(after) == len(BILLS)


def test_a_second_reload_changes_nothing(conn: Any, store: LocalRawStore, old_state: Any) -> None:
    reload(conn, store)
    first = sponsors(conn)
    stored = hashes(conn)
    assert len(stored) == len(BILLS)
    again = reload(conn, store)
    assert again.counts.get("changed", 0) == 0 and again.counts["unchanged"] == len(BILLS)
    assert sponsors(conn) == first
    assert hashes(conn) == stored
    assert count(conn, "select count(*) from core.bill_events") == 0


def test_the_next_live_run_alerts_only_on_news(
    conn: Any, store: LocalRawStore, old_state: Any
) -> None:
    reload(conn, store)
    http = live_http(conn, T1, [("HB", 4145), ("HB", 4177)])
    first = run_live(conn, http, store, now=utc(T1))
    assert_changes(conn, first, [("HB 4145", "action.added"), ("HB 4145", "vote.recorded")])


def test_the_command_line_takes_one_session(capsys: pytest.CaptureFixture[str]) -> None:
    assert or_live.main(["--backfill"]) == 2
    assert or_live.main(["--backfill", "2026"]) == 2
    with pytest.raises(ValueError):
        run_live(None, None, None, reload="nope")  # type: ignore[arg-type]
