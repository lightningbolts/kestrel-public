"""K-151 parser fixtures (decision 0152): the Senate Periodical Press Gallery floor log, from
posts recorded once (tests/fixtures/us_senate_press, rule 14), and the official BILLSTATUS text
the hints are matched against. No database, no network."""

from __future__ import annotations

import gzip
from datetime import date, datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from kestrel_ingest.adapters.us_senate_press.parse import (
    LIST_URL,
    congress_of,
    hints,
    parse_posts,
)

try:
    from kestrel_ingest.alerts.message import EventLine, describe
except ModuleNotFoundError:
    EventLine = describe = None  # type: ignore[assignment]
from kestrel_ingest.congress import billstatus
from kestrel_ingest.pipeline.early import FloorKind, differs, floor_kind

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
PRESS = FIXTURES / "us_senate_press"


def post(name: str):  # type: ignore[no-untyped-def]
    return parse_posts(gzip.decompress((PRESS / name).read_bytes()))


def brief(name: str) -> list[tuple[str, str, bool, int | None, int | None]]:
    return [
        (h.bill.identifier, h.family, h.prevailed, h.yeas, h.nays)
        for p in post(name)
        for h in hints(p)
    ]


def test_the_list_url_asks_for_the_floor_logs_last_edited() -> None:
    assert "categories=37" in LIST_URL and "orderby=modified" in LIST_URL
    assert "per_page=2" in LIST_URL


def test_each_day_of_hr_2347_gives_its_one_vote() -> None:
    assert brief("post-91347.json.gz") == [("H.R. 2347", "cloture_proceed", True, 73, 25)]
    assert brief("post-91355.json.gz") == [("H.R. 2347", "proceed", True, 62, 21)]
    # The waiver and the substitute amendment vote that day are not votes on the bill itself.
    assert brief("post-91392.json.gz") == [("H.R. 2347", "cloture", True, 65, 31)]


def test_the_post_date_is_the_senates_own_day() -> None:
    (p,) = post("post-91347.json.gz")
    assert p.acted_on == date(2026, 11, 9)  # posted 4:05 PM Eastern, 21:05 UTC
    assert p.modified_gmt == "2026-11-10T00:21:42"  # edited after midnight UTC
    assert [h.congress for h in hints(p)] == [119]


def test_a_full_day_reads_votes_and_unanimous_consent_blocks() -> None:
    found = brief("post-91402.json.gz")
    assert found[0] == ("H.Con.Res. 93", "final", False, 48, 51)  # Not adopted, 48-51
    assert found[-1] == ("H.R. 2347", "final", True, 62, 33)
    block = [f[0] for f in found[1:-1]]
    assert block == [
        "S. 1135",
        "S. 4538",
        "S. 1288",
        "S. 4238",
        "H.R. 4624",
        "H.R. 973",
        "S.Res. 858",
        "S.Res. 964",
        "S.Res. 965",
        "S.Res. 966",
        "S. 2479",
    ]
    assert all(f[1:] == ("final", True, None, None) for f in found[1:-1])
    # The nomination cloture vote of the same day is not about a bill.
    assert not any(
        "Executive Calendar" in h.description for p in post("post-91402.json.gz") for h in hints(p)
    )


def test_a_block_line_says_how_it_passed() -> None:
    (p,) = post("post-91402.json.gz")
    said = {h.bill.identifier: h.description for h in hints(p)}
    assert said["S. 1135"].startswith("Passed by unanimous consent: S.1135, Bonneville")
    assert said["S.Res. 964"] == "Adopted by unanimous consent: S.Res.964"


def test_the_first_published_post_lacks_the_later_line() -> None:
    (first,) = post("post-91402.first.json.gz")
    (final,) = post("post-91402.json.gz")
    assert first.id == final.id and first.modified_gmt < final.modified_gmt
    assert ("H.R. 2347", "final", True, 62, 33) not in brief("post-91402.first.json.gz")
    assert len(hints(first)) == len(hints(final)) - 1


def test_the_list_holds_the_two_last_edited_posts() -> None:
    posts = post("list.json.gz")
    assert [p.id for p in posts] == [91417, 91402]
    assert ("S.Res. 967", "final", True, None, None) in brief("list.json.gz")


def test_congress_numbers_turn_on_january_3() -> None:
    assert congress_of(date(2026, 11, 19)) == 119
    assert congress_of(date(2027, 1, 2)) == 119
    assert congress_of(date(2027, 1, 3)) == 120


# --- the official side ---------------------------------------------------------------------------


def official_kinds() -> list[tuple[date, FloorKind]]:
    xml = gzip.decompress(
        (FIXTURES / "k07" / "billstatus" / "BILLSTATUS-119hr2347.xml.gz").read_bytes()
    )
    snap = billstatus.parse_bill(xml, date(2026, 11, 26))
    out = []
    for a in snap.actions:
        kind = floor_kind(a.description, a.classification)
        if kind is not None and a.chamber_id == "us-upper":
            out.append((a.acted_on, kind))
    return out


def test_floor_kind_reads_the_same_four_votes_from_billstatus() -> None:
    assert official_kinds() == [
        (date(2026, 11, 9), FloorKind("cloture_proceed", True, 73, 25)),
        (date(2026, 11, 10), FloorKind("proceed", True, 62, 21)),
        (date(2026, 11, 18), FloorKind("cloture", True, 65, 31)),
        # The LOC row and the Senate row both record passage.
        (date(2026, 11, 19), FloorKind("final", True, 62, 33)),
        (date(2026, 11, 19), FloorKind("final", True, 62, 33)),
    ]


def test_floor_kind_reads_failures_and_skips_other_actions() -> None:
    no = floor_kind(
        "Cloture on the motion to proceed to the measure not invoked in Senate by "
        "Yea-Nay Vote. 55 - 45. Record Vote Number: 12.",
        (),
    )
    assert no == FloorKind("cloture_proceed", False, 55, 45)
    assert floor_kind("Failed of passage in Senate by Yea-Nay Vote. 48 - 51.", ()) == FloorKind(
        "final", False, 48, 51
    )
    assert floor_kind(
        "Resolution agreed to in Senate without amendment by Unanimous Consent.", ()
    ) == FloorKind("final", True)
    for other in (
        "Motion to proceed to measure considered in Senate.",
        "Motion to waive all applicable budgetary discipline with respect to H.R. 2347 agreed to"
        " in Senate by Yea-Nay Vote. 70 - 26.",
        "Cloture motion on the measure presented in Senate.",
        "Considered by Senate.",
    ):
        assert floor_kind(other, ()) is None, other


def test_a_hint_differs_only_on_outcome_or_a_known_tally() -> None:
    official = FloorKind("final", True, 62, 33)
    assert not differs(official, True, 62, 33)
    assert not differs(official, True, None, None)  # unanimous consent: no tally to compare
    assert differs(official, True, 61, 34)
    assert differs(official, False, 62, 33)


# --- the alert words -----------------------------------------------------------------------------


def line(payload: dict[str, object]) -> Any:
    if EventLine is None or describe is None:
        pytest.skip("open-core mode")
    return EventLine(
        1,
        "action.added",
        payload,
        date(2026, 11, 19),
        datetime(2026, 11, 19, 20, 0, tzinfo=ZoneInfo("UTC")),
        "Senate",
    )


def test_a_hint_alert_names_its_source_and_says_it_is_not_official() -> None:
    text = describe(
        line(
            {
                "description": "Passed, 62-33: Passage of Cal. #453, H.R.2347",
                "official": False,
                "source": "us-senate-press",
                "source_label": "Senate Periodical Press Gallery",
                "note": "Not yet the official record",
            }
        ),
        "us",
        ZoneInfo("America/New_York"),
    )
    assert text == (
        "Passed, 62-33: Passage of Cal. #453, H.R.2347 (from the Senate Periodical Press"
        " Gallery; not yet the official record)"
    )


def test_a_correction_says_what_the_hint_had_reported() -> None:
    text = describe(
        line(
            {
                "description": "Passed Senate with an amendment by Yea-Nay Vote. 62 - 33.",
                "corrects": {
                    "source_label": "Senate Periodical Press Gallery",
                    "description": "Passed, 61-34: Passage of H.R.2347",
                },
            }
        ),
        "us",
        ZoneInfo("America/New_York"),
    )
    assert text.startswith("Correction: Passed Senate with an amendment")
    assert text.endswith(
        "the Senate Periodical Press Gallery had reported: Passed, 61-34: Passage of H.R.2347)"
    )
