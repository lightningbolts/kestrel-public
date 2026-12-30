"""K-374 Maine citizen-initiated bills (paper type IB), decision 0444.

`k374_me_initiated/initiated.json.gz` is the real Bill Tracker read of LD 1149 and LD 2239 by
item id (record.py --initiated). Sessions and members are the K-139 recordings. No test here
calls the live backend (rule 14).
"""

from __future__ import annotations

import copy
import gzip
import json
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.adapters.me_legislature import parse
from wa_wslws.conftest import conn, scratch_db, store  # noqa: F401  (pytest fixtures)

FIXTURES = Path(__file__).resolve().parent / "fixtures"
K139 = FIXTURES / "me_legislature"
K374 = FIXTURES / "k374_me_initiated"


def _body(path: Path) -> bytes:
    return gzip.decompress(path.read_bytes())


def _items() -> list[Any]:
    return parse.items(_body(K374 / "initiated.json.gz"))


def _snap(item: Any) -> parse.BillSnapshot:
    return parse.snapshot(
        item,
        parse.sessions(_body(K139 / "sessions.json.gz")),
        parse.members(_body(K139 / "members.json.gz")),
    )


def _by_ld(ld: int) -> Any:
    return next(i for i in _items() if i["LDNum"] == ld)


def test_ld_1149_is_a_bill_whose_origin_is_its_first_stamps_chamber() -> None:
    item = _by_ld(1149)
    assert item["PaperType"] == "IB" and item["LegislativeItemID"] == 280097656
    snap = _snap(item)
    assert (snap.session_identifier, snap.bill_type, snap.base_number, snap.identifier) == (
        "132",
        "LD",
        1149,
        "LD 1149",
    )
    assert snap.source_key == "132/LD 1149"
    # The Secretary of State transmits it to the House clerk; the House refers it first and
    # sends it for concurrence, the Senate refers it "in concurrence" (decision 0444).
    assert snap.origin_chamber_id == "me-lower"
    assert [(a.acted_on.isoformat(), a.chamber_id) for a in snap.actions] == [
        ("2025-03-20", "me-lower"),
        ("2025-03-25", "me-upper"),
        ("2025-05-14", "me-upper"),
    ]
    assert snap.actions[0].description.startswith("Transmitted to the Clerk of the 132nd")
    assert "Placed in Legislative Files (DEAD)" in snap.actions[-1].description
    assert snap.introduced_on.isoformat() == "2025-03-20"  # type: ignore[union-attr]
    assert snap.title.startswith("An Act to Require an Individual to Present Photographic")
    assert snap.sponsors == () and snap.votes == ()


def test_ld_2239_parses_the_same_way() -> None:
    snap = _snap(_by_ld(2239))
    assert snap.identifier == "LD 2239" and snap.origin_chamber_id == "me-lower"
    assert len(snap.actions) == 3


def test_an_initiated_bill_with_no_chambered_stamp_has_no_origin() -> None:
    item = copy.deepcopy(_by_ld(1149))
    for s in item["Stamps"]:
        s["Chamber"] = None
    assert _snap(item).origin_chamber_id is None
    item["Stamps"] = []
    snap = _snap(item)
    assert snap.origin_chamber_id is None and snap.actions == ()


def test_the_earliest_stamp_names_the_origin_not_the_first_listed() -> None:
    item = copy.deepcopy(_by_ld(1149))
    item["Stamps"].reverse()
    assert _snap(item).origin_chamber_id == "me-lower"


@pytest.mark.parametrize("paper", ["XP", "", None])
def test_an_unknown_paper_type_still_fails_that_bill(paper: str | None) -> None:
    item = copy.deepcopy(_by_ld(1149))
    item["PaperType"] = paper
    with pytest.raises(ValueError, match=r"LD 1149: paper type .* names no chamber"):
        _snap(item)


def test_house_and_senate_papers_keep_their_chamber() -> None:
    item = copy.deepcopy(_by_ld(1149))
    item["PaperType"] = "SP"  # the first stamp is a House stamp; SP still means the Senate
    assert _snap(item).origin_chamber_id == "me-upper"


def test_the_fixture_manifest_names_the_runner_url() -> None:
    manifest = json.loads((K374 / "manifest.json").read_text())
    assert "280097656" in manifest["initiated"]["read"]


# --- the reread command, against a scratch database -----------------------------------------


def _replay() -> Any:
    from fast.kit import Recorded, ReplayHttp
    from kestrel_ingest.adapters.me_legislature import endpoints

    initiated = {i["LegislativeItemID"]: i for i in _items()}
    routes = {
        endpoints.sessions(): Recorded(_body(K139 / "sessions.json.gz")),
        endpoints.members(): Recorded(_body(K139 / "members.json.gz")),
    }
    for item_id, item in initiated.items():
        routes[endpoints.items_by_id([item_id])] = Recorded(json.dumps([item]).encode())
    return ReplayHttp(routes)


def test_reread_stores_both_initiated_bills_as_a_silent_backfill(
    conn: Any,  # noqa: F811
    store: Any,  # noqa: F811
) -> None:
    from datetime import UTC, datetime

    from fast.kit import count, run_events, run_kind
    from kestrel_ingest.adapters.me_legislature import reread

    now = datetime(2026, 12, 2, 17, 0, tzinfo=UTC)
    result = reread.reread(conn, _replay(), store, [280097656, 280102063], now=now)
    assert result.status == "succeeded", result.errors
    assert run_kind(conn, result.run_id) == "backfill"
    assert run_events(conn, result.run_id) == []  # no event, so no delivery (rule 5)
    cur = conn.cursor()
    cur.execute(
        "select b.identifier, b.origin_chamber_id, b.stage,"
        " (select count(*) from core.bill_actions a where a.bill_id = b.id)"
        " from core.bills b join core.sessions s on s.id = b.session_id"
        " where s.identifier = '132' and b.bill_type = 'LD' order by b.base_number"
    )
    assert [list(r) for r in cur.fetchall()] == [
        ["LD 1149", "me-lower", "dead", 3],
        ["LD 2239", "me-lower", "dead", 3],
    ]
    conn.commit()
    # Each read was stored raw first (rule 3): sessions, members, and one read per bill.
    raw = count(conn, "select count(*) from ingest.raw_objects where run_id = %s", result.run_id)
    assert raw == 4
    # Read again: nothing changes and nothing alerts.
    again = reread.reread(conn, _replay(), store, [280097656, 280102063], now=now)
    assert again.status == "succeeded" and run_events(conn, again.run_id) == []
    assert again.counts["unchanged"] == 2


def test_reread_dry_run_writes_nothing() -> None:
    from kestrel_ingest.adapters.me_legislature import reread

    lines = reread.dry_run(_replay(), [280097656, 280102063])
    assert lines == [
        "item 280097656: 132/LD 1149 origin me-lower actions 3 sponsors 0 votes 0",
        "item 280102063: 132/LD 2239 origin me-lower actions 3 sponsors 0 votes 0",
    ]


def test_reread_usage() -> None:
    from kestrel_ingest.adapters.me_legislature import reread

    assert reread.main([]) == 2
    assert reread.main(["--dry-run", "LD1149"]) == 2
