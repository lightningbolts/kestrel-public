"""K-113 parser snapshots on fixtures recorded once from docs.house.gov and senate.gov
(tests/fixtures/us_schedules, decision 0253). No test calls a live source (rule 14)."""

from __future__ import annotations

import gzip
import json
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from kestrel_ingest.adapters.us_schedules.live import is_missing_week
from kestrel_ingest.adapters.us_schedules.parse import (
    HOUSE_COMMITTEES,
    SENATE_URL,
    ShapeChanged,
    cites,
    feed_url,
    mondays,
    parse_feed,
    parse_meeting,
    parse_senate,
    parse_week,
    week_url,
)

try:
    from kestrel_ingest.alerts.message import EventLine, describe
except ModuleNotFoundError:
    EventLine = describe = None  # type: ignore[assignment]
from kestrel_ingest.fast.live import part_of
from kestrel_ingest.http import Response

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "us_schedules"


def body(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.gz").read_bytes())


def manifest() -> dict[str, dict[str, object]]:
    data: dict[str, dict[str, object]] = json.loads((FIXTURES / "manifest.json").read_text())
    return data


def ids(items: object) -> list[str | None]:
    return [i.bill.identifier if i.bill else None for i in items]  # type: ignore[attr-defined]


def test_the_recording_covers_every_url_the_runner_reads() -> None:
    m = manifest()
    for monday in (date(2026, 11, 23), date(2026, 11, 30)):
        assert week_url(monday) in m
    for code in HOUSE_COMMITTEES:
        assert m[feed_url(code)]["status"] == 200
    assert m[SENATE_URL]["etag"]


def test_bills_this_week() -> None:
    week = parse_week(body("week-20261130"))
    assert week.source_key == "us-schedules:house-floor:2026-11-30"
    assert week.kind == "floor" and week.chamber_id == "us-lower" and week.congress == 119
    assert week.starts_at == datetime(2026, 11, 30, 5, 0, tzinfo=UTC)  # midnight Eastern
    assert week.title == "House floor, week of Nov 30, 2026"
    assert len(week.items) == 23
    assert ids(week.items)[:3] == ["H.R. 2332", "S. 3296", "H.R. 4624"]
    assert ids(week.items)[-4:] == ["H.R. 2347", "H.R. 11142", "H.R. 3495", "H.R. 5267"]
    assert week.items[0].description == (
        "H.R. 2332 – SHARE Act of 2026, as amended"
        " (Items that may be considered under suspension of the rules)"
    )
    assert week.items[-4].description.startswith("Senate amendment to H.R. 2347 – Bipartisan")
    assert week.items[-4].description.endswith("(Items that may be considered pursuant to a rule)")
    assert not any(i.removed for i in week.items)


def test_an_unposted_week_is_a_file_not_found_page() -> None:
    url = week_url(date(2026, 12, 7))
    missing = part_of("week", Response(url, 200, "text/html", body("week-20261207")))
    posted = part_of("week", Response(url, 200, "text/xml", body("week-20261130")))
    assert is_missing_week(missing) and not is_missing_week(posted)
    with pytest.raises(ShapeChanged):
        parse_week(body("week-20261207"))


def test_mondays() -> None:
    assert mondays(date(2026, 11, 27)) == (date(2026, 11, 23), date(2026, 11, 30))
    assert mondays(date(2026, 11, 30)) == (date(2026, 11, 30), date(2026, 12, 7))


def test_a_committee_feed() -> None:
    items = parse_feed(body("feed-RU00"))
    first = items[0]
    assert first.event_id == "118863"
    assert first.published == "Wed, 25 Nov 2026 16:59:27 GMT"
    assert first.meeting_on == date(2026, 11, 30)
    assert first.xml_url == (
        "https://docs.house.gov/Meetings/RU/RU00/20261130/118863/HMTG-119-RU00-20261130.xml"
    )
    assert len(items) > 20  # the feed keeps the committee's recent meetings
    assert [i.event_id for i in parse_feed(body("feed-QJ00"))] == ["118824"]  # one meeting


def test_a_rules_meeting_names_its_bills() -> None:
    m = parse_meeting(body("meeting-118863"), "118863")
    assert m.source_key == "us-schedules:house:118863"
    assert m.committee_code == "hsru00" and m.committee_name == "Committee on Rules"
    assert m.starts_at == datetime(2026, 11, 30, 21, 0, tzinfo=UTC)  # 4:00 PM Eastern
    assert m.location == "H-313 CAPITOL" and m.status == "scheduled"
    assert m.agenda_url == "https://docs.house.gov/Committee/Calendar/ByEvent.aspx?EventID=118863"
    # The documents' legis-num is only an ordinal here; the descriptions name the bills, and the
    # committee report lines ("::") are not measures of their own.
    assert ids(m.items) == ["H.R. 2347", "H.R. 11142", "H.R. 3495", "H.R. 5267"]
    assert {i.item_kind for i in m.items} == {"other"}


def test_meeting_statuses_and_subcommittees() -> None:
    rescheduled = parse_meeting(body("meeting-119601"), "119601")
    assert rescheduled.status == "changed"
    assert rescheduled.committee_code == "hsju03"
    assert rescheduled.committee_name.startswith("Subcommittee on Courts")  # type: ignore[union-attr]
    assert rescheduled.items == ()  # a hearing on a subject, no measure
    assert parse_meeting(body("meeting-119610"), "119610").status == "cancelled"  # postponed
    assert parse_meeting(body("meeting-119614"), "119614").status == "scheduled"


def test_an_unknown_status_stops_the_meeting() -> None:
    raw = body("meeting-119614").replace(
        b"<current-status>S</current-status>", b"<current-status>X</current-status>"
    )
    with pytest.raises(ShapeChanged, match="status"):
        parse_meeting(raw, "119614")


def test_the_senate_list() -> None:
    meetings = parse_senate(body("senate-hearings"))
    assert len(meetings) == 15  # the "No committee hearings scheduled" row is skipped
    by_id = {s.identifier: s for s in meetings}
    judiciary = by_id["338905"]
    assert judiciary.last_update == "11-24-2026 08:20:47 PM"
    m = judiciary.meeting
    assert m.source_key == "us-schedules:senate:338905"
    assert m.committee_code == "ssju00" and m.chamber_id == "us-upper"
    assert m.starts_at == datetime(2026, 12, 1, 15, 15, tzinfo=UTC)  # 10:15 AM Eastern
    assert m.location is not None
    assert ids(m.items) == ["S. 5289"]  # the nominations on the same agenda are not measures
    assert m.items[0].item_kind == "executive_action"  # a business meeting votes
    energy = by_id["338909"].meeting
    assert len(energy.items) == 20 and "H.R. 2709" in ids(energy.items)
    # A hearing on nominations names PN documents only.
    assert by_id["338860"].meeting.items == ()
    assert by_id["338906"].meeting.committee_code == "jcse00"


def test_citations() -> None:
    found = cites("S.4103, and H.R.2709, bills to improve ... H. J. Res. 210 and S. 4103")
    assert [b.identifier for b in found] == ["S. 4103", "H.R. 2709", "H.J.Res. 210"]
    assert cites("Senate amendment to H.R. 2347 – Bipartisan")[0].identifier == "H.R. 2347"


def say(kind: str, payload: dict[str, Any]) -> str:
    if EventLine is None or describe is None:
        pytest.skip("open-core mode")
    line = EventLine(1, kind, payload, None, datetime(2026, 11, 27, tzinfo=UTC), None)
    return describe(line, "US", ZoneInfo("America/New_York"))


def test_alert_wording() -> None:
    floor = {"kind": "floor", "starts_at": "2026-11-30T00:00:00-05:00", "status": "scheduled"}
    assert say("hearing.scheduled", floor) == (
        "On the House floor schedule for the week of Nov 30, 2026"
    )
    assert say("hearing.changed", {**floor, "removed": True}) == (
        "Taken off the House floor schedule for the week of Nov 30, 2026"
    )
    dropped = {
        "kind": "committee",
        "committee": "Committee on Rules",
        "starts_at": "2026-11-30T16:00:00-05:00",
        "location": "H-313 CAPITOL",
        "status": "scheduled",
        "removed": True,
    }
    assert say("hearing.changed", dropped).startswith(
        "Taken off a hearing agenda: Committee on Rules, Nov 30, 2026, 4:00 PM"
    )


def test_each_senate_measure_keeps_its_own_clause() -> None:
    by_id = {s.identifier: s.meeting for s in parse_senate(body("senate-hearings"))}
    energy = {i.bill.identifier: i.description for i in by_id["338909"].items if i.bill}
    assert energy["S. 2968"] == "S.2968, to ensure access to certain public land"
    assert energy["S. 462"] == (
        "S.462, to provide for economic development and conservation in Washoe County, Nevada"
    )
    # "S.4103, and H.R.2709, bills to improve ..." gives both bills the shared clause.
    assert (
        energy["S. 4103"]
        == energy["H.R. 2709"]
        == ("H.R.2709, bills to improve the health and resiliency of giant sequoias")
    )
    # A clause that runs on into the nominees is cut at a word.
    judiciary = by_id["338905"].items[0].description
    assert judiciary.startswith("S.5289, to protect the right to the free exercise of religion")
    assert judiciary.endswith(" …") and len(judiciary) <= 302
