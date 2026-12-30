"""K-124 parser fixtures (decision 0165): Mississippi's sessions page, change lists, histories
and roll call PDFs, from files recorded once from billstatus.ls.state.ms.us (rule 14). No
database, no network.

`expected/snapshots.json` holds every recorded measure's BillSnapshot as plain JSON. After a
deliberate parser change, rewrite it with `KESTREL_WRITE_SNAPSHOTS=1` and read the diff.
"""

from __future__ import annotations

import dataclasses
import gzip
import json
import os
import re
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.adapters.ms_billstatus.live import latest_sessions, regular_dates, stamp_day
from kestrel_ingest.adapters.ms_billstatus.parse import (
    HOST,
    LOWER,
    UPPER,
    RollCall,
    ShapeChanged,
    classify,
    history_url,
    listing_url,
    measure_id,
    parse_history,
    parse_listing,
    parse_roll_call,
    parse_sessions,
    snapshot,
    vote_snap,
)
from kestrel_ingest.pipeline.stage import bill_state

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ms_billstatus"
EXPECTED = FIXTURES / "expected" / "snapshots.json"
SESSIONS = ("2026", "20261E")


def listing(session: str):  # type: ignore[no-untyped-def]
    body = gzip.decompress((FIXTURES / session / "allmsrs.xml.gz").read_bytes())
    return parse_listing(body, listing_url(session))


def vote_url(session: str, path: Path) -> str:
    return f"{HOST}/{session}/pdf/votes/{path.parent.name}/{path.name}"


def rolls(session: str) -> dict[str, RollCall]:
    return {
        vote_url(session, p): parse_roll_call(p.read_bytes(), vote_url(session, p))
        for p in sorted((FIXTURES / session / "votes").rglob("*.pdf"))
    }


def history(session: str, stem: str):  # type: ignore[no-untyped-def]
    url = history_url(session, stem[:2], int(stem[2:]))
    return parse_history(
        (FIXTURES / session / "history" / f"{stem}.xml").read_bytes(), url, session
    )


def all_snapshots() -> dict[str, Any]:
    out: dict[str, Any] = {}
    for session in SESSIONS:
        rc = rolls(session)
        for path in sorted((FIXTURES / session / "history").glob("*.xml")):
            snap = snapshot(history(session, path.stem), rc)
            out[snap.source_key] = snap.model_dump(mode="json")
    return out


# --- the sessions page and the change lists ----------------------------------------------------


def test_the_sessions_page_names_the_latest_year() -> None:
    found = parse_sessions((FIXTURES / "sessions.htm").read_bytes())
    assert found["2026"] == "2026 Regular Session"
    assert "20041e" in found  # old special sessions link in lower case
    assert set(latest_sessions(found)) == {"2026", "20261E"}


def test_the_change_lists_parse() -> None:
    regular, special = listing("2026"), listing("20261E")
    assert len(regular.measures) == 4116
    assert len(special.measures) == 8
    assert stamp_day(regular.changed) == date(2026, 6, 22)
    assert stamp_day(special.changed) == date(2026, 7, 17)
    sb2001 = next(m for m in special.measures if m.key == "SB2001")
    assert sb2001.history_url == f"{HOST}/20261E/pdf/history/SB/SB2001.xml"
    assert len({m.key for m in regular.measures}) == 4116
    assert {m.bill_type for m in regular.measures} <= {
        "HB",
        "SB",
        "HC",
        "SC",
        "HR",
        "SR",
        "SN",
        "JR",
    }


def test_a_change_to_any_field_changes_the_digest() -> None:
    body = gzip.decompress((FIXTURES / "20261E" / "allmsrs.xml.gz").read_bytes())
    before = {m.key: m.digest for m in parse_listing(body, listing_url("20261E")).measures}
    start = body.index(b"<MEASURE>SB2001</MEASURE>")
    end = body.index(b"</MSRGROUP>", start)
    group = body[start:end]
    edited = (
        body[:start] + re.sub(rb"<ACTION>[^<]*", b"<ACTION>07/18 (S) Other", group) + body[end:]
    )
    after = {m.key: m.digest for m in parse_listing(edited, listing_url("20261E")).measures}
    assert [k for k in before if before[k] != after[k]] == ["SB2001"]


def test_measure_names() -> None:
    assert measure_id("HB1") == ("HB", 1)
    assert measure_id("SB 2001") == ("SB", 2001)
    assert history_url("2026", "HB", 1) == f"{HOST}/2026/pdf/history/HB/HB0001.xml"


def test_a_file_of_another_shape_stops_the_parser() -> None:
    with pytest.raises(ShapeChanged):
        parse_listing(b"<?xml version='1.0'?><OTHER/>", listing_url("2026"))
    with pytest.raises(ShapeChanged):
        parse_roll_call(b"%PDF", f"{HOST}/2026/pdf/votes/other/1.pdf")


# --- histories ------------------------------------------------------------------------------------


def test_every_recorded_measure_matches_its_snapshot() -> None:
    got = all_snapshots()
    if os.environ.get("KESTREL_WRITE_SNAPSHOTS"):
        EXPECTED.parent.mkdir(exist_ok=True)
        EXPECTED.write_text(json.dumps(got, indent=1, sort_keys=True) + "\n")
    assert got == json.loads(EXPECTED.read_text())
    assert len(got) == 27


def test_wording_matches_open_states() -> None:
    # Open States strips the "(H) " mark and keeps the rest as written, so the two sources hash
    # one action the same way (rule 8) and dedupe.
    h = parse_history(
        (FIXTURES / "2025" / "HB0002.xml").read_bytes(), history_url("2025", "HB", 2), "2025"
    )
    first, last = h.actions[0], h.actions[-1]
    assert (first.chamber_id, first.description) == (LOWER, "Referred To Ways and Means")
    assert (last.chamber_id, last.description) == (LOWER, "Died In Committee")
    assert last.acted_on.year == 2025


def test_the_governor_acts_with_no_chamber() -> None:
    signed = next(a for a in history("2026", "HB0001").actions if "Governor" in a.description)
    assert signed.chamber_id is None
    assert snapshot(history("2026", "HB0001"), {}).actions[-1].actor == "executive"


def test_a_joint_resolution_belongs_to_its_owner() -> None:
    jr = history("2026", "JR0201")
    assert (jr.bill_type, jr.number, jr.chamber_id) == ("JR", 201, UPPER)


@pytest.mark.parametrize(
    ("session", "stem", "stage"),
    [
        ("2026", "HB0001", "enacted"),
        ("2026", "HB1648", "vetoed"),
        ("2026", "HB1653", "enacted"),
        ("2026", "SB2189", "enacted"),
        ("2026", "HB1153", "enacted"),
        ("2026", "SN0001", "passed_origin"),
        ("2026", "JR0201", "dead"),
        ("20261E", "SB2001", "enacted"),
    ],
)
def test_stages(session: str, stem: str, stage: str) -> None:
    snap = snapshot(history(session, stem), {})
    assert bill_state(snap, date(2026, 11, 26)).stage == stage


def test_classifications() -> None:
    assert classify("Partially Vetoed") == ("executive-signature", "executive-veto-line-item")
    assert classify("Law w/out Governor's Signature") == ("became-law",)
    assert classify("Title Suff Do Pass") == ("committee-passage", "committee-passage-favorable")
    assert classify("Veto Overridden") == ("veto-override-passage",)


def test_regular_session_dates() -> None:
    # The dates Open States lists for Mississippi, from the constitution's rule.
    assert regular_dates(2023) == (date(2023, 1, 3), date(2023, 4, 2))
    assert regular_dates(2024) == (date(2024, 1, 2), date(2024, 5, 5))
    assert regular_dates(2025) == (date(2025, 1, 7), date(2025, 4, 6))
    assert regular_dates(2026) == (date(2026, 1, 6), date(2026, 4, 5))


# --- roll calls -----------------------------------------------------------------------------------


def test_every_recorded_roll_call_adds_up() -> None:
    seen = 0
    for session in SESSIONS:
        for url, roll in rolls(session).items():
            seats = 122 if roll.chamber_id == LOWER else 52
            assert roll.sums_match, url
            assert len(roll.casts) == sum(roll.counts.values()), url
            assert sum(roll.counts.values()) <= seats, url
            assert ("/house/" in url) == (roll.chamber_id == LOWER)
            seen += 1
    assert seen == 35


def test_a_hyphen_at_a_line_end_joins_the_name() -> None:
    names = {n for session in SESSIONS for r in rolls(session).values() for n, _ in r.casts}
    assert not any(n.endswith("-") for n in names)
    assert all("Total" not in n and "Necessary" not in n for n in names)


def test_a_roll_call_that_does_not_add_up_keeps_its_totals_only() -> None:
    h = history("20261E", "SB2001")
    action = next(a for a in h.actions if a.vote_url and "/house/" in a.vote_url)
    roll = rolls("20261E")[action.vote_url]
    good = vote_snap(action, roll, "20261E", "SB2001")
    assert good.day_seq == int(good.source_key.split(":")[3])
    assert good.reported_counts == {**good.reported_counts, "aye": 69, "nay": 31}
    assert len(good.casts) == sum(good.reported_counts.values()) and not good.count_failed
    bad = vote_snap(action, dataclasses.replace(roll, sums_match=False), "20261E", "SB2001")
    assert bad.casts == () and bad.count_failed
    assert bad.reported_counts == good.reported_counts
