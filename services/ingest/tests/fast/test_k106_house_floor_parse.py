"""K-106 parser fixtures (decision 0153): the House Clerk floor summary, from files recorded once
(tests/fixtures/us_house_floor, rule 14), and the House wording `floor_kind` reads from the Clerk
and from BILLSTATUS alike. No database, no network."""

from __future__ import annotations

import gzip
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.us_house_floor.live import _days
from kestrel_ingest.adapters.us_house_floor.parse import (
    SOURCE,
    floor_url,
    hints,
    parse_floor,
)

try:
    from kestrel_ingest.alerts.message import EventLine, describe
except ModuleNotFoundError:
    EventLine = describe = None  # type: ignore[assignment]
from kestrel_ingest.pipeline.early import FloorKind, HintRow, floor_kind, hint_payload

FLOOR = Path(__file__).resolve().parents[1] / "fixtures" / "us_house_floor"


def day(name: str):  # type: ignore[no-untyped-def]
    return parse_floor(gzip.decompress((FLOOR / f"floor-{name}.xml.gz").read_bytes()))


def brief(name: str) -> list[tuple[str, str, bool, int | None, int | None]]:
    return [(h.bill.identifier, h.family, h.prevailed, h.yeas, h.nays) for h in hints(day(name))]


def test_the_url_names_the_day() -> None:
    assert floor_url(date(2026, 11, 19)) == "https://clerk.house.gov/floor/20261119.xml"


def test_each_recorded_day_parses() -> None:
    for name in ("20261112", "20261117", "20261118", "20261119"):
        floor = day(name)
        assert floor.day.strftime("%Y%m%d") == name
        assert (floor.congress, floor.session, floor.finished) == (119, 2, True)
        assert floor.actions == tuple(
            sorted(floor.actions, key=lambda a: (a.acted_at, a.unique_id))
        )


def test_a_rule_and_a_passage() -> None:
    assert brief("20261112") == [
        ("H.Res. 1247", "final", True, 271, 135),
        ("H.R. 2102", "final", True, 392, 18),
    ]
    assert day("20261112").rolls == ((2026, 322), (2026, 323))


def test_a_suspension_passage_names_its_roll_call() -> None:
    assert brief("20261119") == [("H.R. 4464", "final", True, 401, 0)]
    floor = day("20261119")
    assert floor.rolls == ((2026, 327),)
    (hint,) = hints(floor)
    assert hint.acted_on == date(2026, 11, 19)
    assert hint.description.startswith("On motion to suspend the rules and pass the bill")
    assert "(Roll no. 327)" in hint.description


def test_voice_votes_and_recorded_votes() -> None:
    found = brief("20261118")
    assert ("H.R. 9640", "final", True, 396, 14) in found
    assert ("H.R. 7934", "final", True, None, None) in found  # a voice vote has no tally
    assert day("20261118").rolls == ((2026, 326),)


def test_a_concurrence_in_the_senate_amendment() -> None:
    found = brief("20261117")
    assert len(found) == 8
    assert any(bill == "H.R. 2400" and family == "concur" for bill, family, *_ in found)
    assert day("20261117").rolls == ((2026, 324), (2026, 325))


def test_the_house_wording() -> None:
    cases = [
        (
            "On passage Passed by the Yeas and Nays: 392 - 18 (Roll no. 323).",
            FloorKind("final", True, 392, 18),
        ),
        (
            "On motion to suspend the rules and pass the bill, as amended Agreed to by voice vote.",
            FloorKind("final", True),
        ),
        (
            "On motion to suspend the rules and agree to the resolution Failed by the Yeas and"
            " Nays: (2/3 required): 250 - 170 (Roll no. 300).",
            FloorKind("final", False, 250, 170),
        ),
        (
            "On agreeing to the resolution Agreed to by recorded vote: 220 - 205 (Roll no. 301).",
            FloorKind("final", True, 220, 205),
        ),
        (
            "On motion to recommit with instructions Failed by the Yeas and Nays: 200 - 215.",
            FloorKind("recommit", False, 200, 215),
        ),
        (
            "On motion that the House agree to the Senate amendment Agreed to by voice vote.",
            FloorKind("concur", True),
        ),
        (
            "On motion that the House suspend the rules and concur in the Senate amendments"
            " Agreed to by the Yeas and Nays: (2/3 required): 380 - 30.",
            FloorKind("concur", True, 380, 30),
        ),
        (
            "On agreeing to the conference report Agreed to by the Yeas and Nays: 300 - 120.",
            FloorKind("concur", True, 300, 120),
        ),
        # BILLSTATUS's LOC row of the same passage reads alike.
        (
            "Passed/agreed to in House: On motion to suspend the rules and pass the bill Agreed to"
            " by the Yeas and Nays: (2/3 required): 401 - 0 (Roll no. 327).",
            FloorKind("final", True, 401, 0),
        ),
    ]
    for text, kind in cases:
        assert floor_kind(text, ()) == kind, text
    for skipped in (
        "On agreeing to the Smith amendment (A001) Agreed to by voice vote.",
        "On ordering the previous question Agreed to by the Yeas and Nays: 215 - 205.",
        "Motion to reconsider laid on the table Agreed to without objection.",
        "Considered as unfinished business.",
        "DEBATE - The House proceeded with forty minutes of debate on H.R. 4464.",
    ):
        assert floor_kind(skipped, ()) is None, skipped


def test_an_official_early_alert_names_the_clerk_and_no_caveat() -> None:
    (hint,) = hints(day("20261119"))
    row = HintRow(
        bill_id=1,
        identifier="H.R. 4464",
        source=SOURCE,
        chamber_id="us-lower",
        acted_on=hint.acted_on,
        family=hint.family,
        prevailed=hint.prevailed,
        yeas=hint.yeas,
        nays=hint.nays,
        description=hint.description,
        source_ref=hint.unique_id,
    )
    payload = hint_payload(row, 7)
    assert payload["official"] is True and "note" not in payload
    if EventLine is not None and describe is not None:
        line = EventLine(
            1,
            "action.added",
            payload,
            date(2026, 11, 19),
            datetime(2026, 11, 19, 16, 0, tzinfo=UTC),
            "House",
        )
        text = describe(line, "us", ZoneInfo("America/New_York"))
        assert text.endswith("(Roll no. 327). (from the House Clerk floor summary)")
        assert "not yet" not in text


def test_the_days_the_runner_reads() -> None:
    today = date(2026, 11, 20)
    held = {
        "2026-11-19": {"finished": False},  # still sitting after midnight
        "2026-11-18": {"finished": True},
        "2026-11-16": {"finished": False},  # past the window
    }
    assert _days(today, held) == [date(2026, 11, 19), today]
    assert _days(today, {}) == [today]
    assert _days(today + timedelta(days=1), held) == [date(2026, 11, 19), today + timedelta(days=1)]
