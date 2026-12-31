"""K-151 parser fixtures (decision 0244): the Senate LIS daily floor activity file, from files
recorded once (tests/fixtures/us_senate_floor, rule 14), and the Senate wording `floor_kind`
reads from LIS and from BILLSTATUS alike. No database, no network."""

from __future__ import annotations

import gzip
from datetime import UTC, date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.us_senate_floor.live import _days
from kestrel_ingest.adapters.us_senate_floor.parse import (
    SOURCE,
    floor_url,
    hints,
    is_floor_file,
    parse_floor,
)

try:
    from kestrel_ingest.alerts.message import EventLine, describe
except ModuleNotFoundError:
    EventLine = describe = None  # type: ignore[assignment]
from kestrel_ingest.pipeline.early import FloorKind, HintRow, floor_kind, hint_payload

FLOOR = Path(__file__).resolve().parents[1] / "fixtures" / "us_senate_floor"
DAYS = ("20261109", "20261110", "20261118", "20261119", "20261120", "20261121")


def raw(name: str) -> bytes:
    return gzip.decompress((FLOOR / name).read_bytes())


def day(name: str):  # type: ignore[no-untyped-def]
    return parse_floor(raw(f"floor-{name}.xml.gz"))


def brief(name: str) -> list[tuple[str, str, bool, int | None, int | None]]:
    return [(h.bill.identifier, h.family, h.prevailed, h.yeas, h.nays) for h in hints(day(name))]


def test_the_url_names_the_day() -> None:
    assert floor_url(date(2026, 11, 19)) == (
        "https://www.senate.gov/legislative/LIS/floor_activity/11_19_2026_Senate_Floor.xml"
    )
    # Files through 2025 sit in a year folder (decision 0151).
    assert floor_url(date(2025, 12, 30)) == (
        "https://www.senate.gov/legislative/LIS/floor_activity/2025/12_30_2025_Senate_Floor.xml"
    )


def test_each_recorded_day_parses() -> None:
    for name in DAYS:
        floor = day(name)
        assert floor.day.strftime("%Y%m%d") == name
        assert (floor.congress, floor.session) == (119, 2)
        assert floor.last_updated is not None
    assert day("20261119").last_updated == "2026-11-20T09:32-05:00"
    # A day the Senate did not sit still has a file, with nothing in it.
    assert day("20261121").lines == ()


def test_a_day_not_posted_yet_is_the_not_found_page() -> None:
    page = raw("missing-20261127.htm.gz")
    assert not is_floor_file(page)
    assert all(is_floor_file(raw(f"floor-{name}.xml.gz")) for name in DAYS)


def test_the_four_h_r_2347_votes() -> None:
    assert ("H.R. 2347", "cloture_proceed", True, 73, 25) in brief("20261109")
    assert ("H.R. 2347", "proceed", True, 62, 21) in brief("20261110")
    assert ("H.R. 2347", "cloture", True, 65, 31) in brief("20261118")
    assert ("H.R. 2347", "final", True, 62, 33) in brief("20261119")
    assert day("20261119").votes == (269, 270)
    (hint,) = [h for h in hints(day("20261119")) if h.bill.identifier == "H.R. 2347"]
    assert hint.acted_on == date(2026, 11, 19)
    assert hint.description == (
        "Passed Senate with an amendment by Yea-Nay Vote. 62 - 33. Record Vote Number: 270"
    )


def test_a_failed_passage_and_unanimous_consent() -> None:
    found = brief("20261119")
    assert ("H.Con.Res. 93", "final", False, 48, 51) in found
    assert ("H.R. 973", "final", True, None, None) in found  # unanimous consent: no tally
    assert ("S. 3321", "final", True, None, None) in found  # a voice vote
    assert ("S.Res. 964", "final", True, None, None) in found  # submitted and agreed to at once
    assert len(found) == 18


def test_amendments_nominations_and_procedure_are_skipped() -> None:
    floor = day("20261119")
    bills = {line.bill.identifier for line in floor.lines}
    # The nomination PN1272-4 (its cloture vote, 271) and the amendments are not measures.
    assert not any(b.startswith("PN") or "Amdt" in b for b in bills)
    assert 271 not in floor.votes
    texts = [line.description for line in floor.lines]
    assert not any(t.startswith("Amendment SA") for t in texts)
    skipped = [h for h in hints(floor) if h.description.startswith("Considered by Senate")]
    assert skipped == []
    # The prefix LIS prints is not the bill type: S. 3589 carries 'SN', S.Res. 952 'SE'.
    assert ("S. 3589", "final", True, None, None) in brief("20261109")
    assert ("S.Res. 952", "final", True, None, None) in brief("20261109")


def test_the_senate_wording() -> None:
    cases = [
        (
            "Submitted in the Senate, considered, and agreed to without amendment and with a"
            " preamble by Unanimous Consent.",
            FloorKind("final", True),
        ),
        # BILLSTATUS's LOC row of the same resolution.
        (
            "Passed/agreed to in Senate: Submitted in the Senate, considered, and agreed to"
            " without amendment by Unanimous Consent.",
            FloorKind("final", True),
        ),
        (
            "Failed of passage in Senate by Yea-Nay Vote. 48 - 51. Record Vote Number: 269",
            FloorKind("final", False, 48, 51),
        ),
        # BILLSTATUS adds the Congressional Record pages; LIS does not.
        (
            "Cloture on the measure invoked in Senate by Yea-Nay Vote. 65 - 31. Record Vote"
            " Number: 268. (CR S5736)",
            FloorKind("cloture", True, 65, 31),
        ),
    ]
    for text, kind in cases:
        assert floor_kind(text, ()) == kind, text
    for skipped in (
        "Motion to proceed to measure considered in Senate.",
        "Measure laid before Senate by unanimous consent.",
        "Senate Committee on the Judiciary discharged by Unanimous Consent.",
    ):
        assert floor_kind(skipped, ()) is None, skipped


def test_an_lis_alert_names_lis_and_no_caveat() -> None:
    (hint,) = [h for h in hints(day("20261119")) if h.bill.identifier == "H.R. 2347"]
    row = HintRow(
        bill_id=1,
        identifier="H.R. 2347",
        source=SOURCE,
        chamber_id="us-upper",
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
    assert payload["counts"] == {"yea": 62, "nay": 33}
    if EventLine is not None and describe is not None:
        line = EventLine(
            1,
            "action.added",
            payload,
            date(2026, 11, 19),
            datetime(2026, 11, 20, 14, 35, tzinfo=UTC),
            "Senate",
        )
        text = describe(line, "us", ZoneInfo("America/New_York"))
        assert text.endswith("Record Vote Number: 270 (from the Senate floor activity file)")
        assert "not yet" not in text


def test_the_days_the_runner_reads() -> None:
    # Never today (LIS posts a day's file the next morning); back far enough for a weekend.
    assert _days(date(2026, 11, 23)) == [
        date(2026, 11, 19),
        date(2026, 11, 20),
        date(2026, 11, 21),
        date(2026, 11, 22),
    ]
