"""K-359 Oregon sponsors: committee sponsors and requesters (decision 0430).

The production audit found 132 of Oregon 2026R1's 304 bills with no sponsor. OLIS names two
kinds of sponsor the parser dropped (tests/fixtures/or_olis, recorded once from the API):

* a committee bill's sponsor row has `SponsorType` 'Committee' and a `CommitteeCode` ('HRULES'
  on HB 4177) and no member; it is the bill's sponsor, stored as primary under the committee's
  name, and the bill sponsor linker sets `entity = 'committee'` (decisions 0111 and 0306);
* a presession-filed bill has only a 'Presession' row, and the measure's `AtTheRequestOf` names
  who asked for it ('(at the request of Senate Interim Committee on Commerce and General
  Government)'); that is stored as a `requester`, as on any other bill that prints it.

Members keep their kinds: 'Chief' is primary and 'Regular' is a cosponsor.
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Any

from kestrel_ingest.adapters.or_olis.parse import parse_batch, parse_measure, requesters

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "or_olis"


def read(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.json.gz").read_bytes())


def sponsors() -> dict[str, list[tuple[str, str, str | None]]]:
    snaps, _ = parse_batch(read("measures"), read("agenda"))
    return {s.identifier: [(x.name_raw, x.kind, x.chamber_id) for x in s.sponsors] for s in snaps}


def test_a_committee_bill_is_sponsored_by_its_committee() -> None:
    assert sponsors()["HB 4177"] == [
        ("House Committee On Rules", "primary", "or-lower"),
        ("Nathan Sosa", "requester", "or-lower"),
    ]


def test_a_presession_bill_stores_who_requested_it() -> None:
    got = sponsors()
    assert got["SB 1514"] == [
        ("Senate Interim Committee on Commerce and General Government", "requester", None)
    ]
    assert got["HB 4014"] == [
        ("House Interim Committee on Revenue", "requester", None),
        ("Nancy Nathanson", "requester", "or-lower"),
    ]


def test_member_sponsors_keep_their_kinds() -> None:
    got = sponsors()
    hcr = got["HCR 201"]
    assert hcr[:3] == [
        ("Boice", "primary", "or-lower"),
        ("Scharf", "primary", "or-lower"),
        ("Wright", "primary", "or-lower"),
    ]
    assert {k for _, k, _ in hcr[3:]} == {"cosponsor"} and len(hcr) == 30
    sb = got["SB 1501"]
    assert sum(1 for _, k, _ in sb if k == "primary") == 6
    assert sum(1 for _, k, _ in sb if k == "cosponsor") == 6
    assert not any(k == "requester" for _, k, _ in got["HB 4145"])


def test_every_fixture_bill_now_has_a_sponsor_or_a_requester() -> None:
    assert all(sponsors().values())


def test_a_committee_the_batch_does_not_name_keeps_its_code() -> None:
    measure: dict[str, Any] = next(
        m for m in json.loads(read("measures"))["value"] if m["MeasureNumber"] == 4177
    )
    snap = parse_measure(measure, [])
    assert [(s.name_raw, s.kind) for s in snap.sponsors][0] == ("House Committee HRULES", "primary")
    named = parse_measure(measure, [], {"HRULES": "Rules"})
    assert named.sponsors[0].name_raw == "House Committee On Rules"


def test_requesters_read_the_at_the_request_of_line() -> None:
    assert requesters(None) == []
    assert requesters("") == []
    assert requesters("(at the request of Representative Nathan Sosa)") == [
        ("Nathan Sosa", "or-lower")
    ]
    assert requesters("(at the request of Senator Sara Gelser Blouin)") == [
        ("Sara Gelser Blouin", "or-upper")
    ]
    assert requesters(
        "(at the request of House Interim Committee on Revenue for Representative Nancy Nathanson)"
    ) == [("House Interim Committee on Revenue", None), ("Nancy Nathanson", "or-lower")]
    # A committee's own "and" or "for" does not split it.
    assert requesters(
        "(at the request of Joint Interim Committee on Ways and Means for Oregon Health Authority)"
    ) == [("Joint Interim Committee on Ways and Means for Oregon Health Authority", None)]
    assert requesters("(at the request of Governor Tina Kotek for Office of the Governor)") == [
        ("Governor Tina Kotek for Office of the Governor", None)
    ]
    assert requesters(
        "(at the request of Representative Paul Evans and Senator Sara Gelser Blouin)"
    ) == [("Paul Evans", "or-lower"), ("Sara Gelser Blouin", "or-upper")]


def test_the_expanded_committee_names_the_sponsor_with_no_agenda() -> None:
    """HB 4177 as the runner now asks for it (`MeasureSponsors/Committee`), recorded once on
    2026-12-01 (tests/fixtures/k359): the sponsor row carries its committee, so the name does
    not depend on which other bills share the batch."""
    path = Path(__file__).resolve().parent / "fixtures" / "k359" / "or-measures-HB4177.json.gz"
    agenda = json.dumps({"value": []}).encode()
    snaps, _ = parse_batch(gzip.decompress(path.read_bytes()), agenda)
    assert [(s.name_raw, s.kind, s.chamber_id) for s in snaps[0].sponsors] == [
        ("House Committee On Rules", "primary", "or-lower"),
        ("Nathan Sosa", "requester", "or-lower"),
    ]


def test_the_runner_asks_for_each_sponsors_committee() -> None:
    from kestrel_ingest.adapters.or_olis import endpoints

    url = endpoints.measures("2026R1", [("HB", 4177)])
    assert "$expand=MeasureSponsors/Committee," in url
    recorded = json.loads(
        (Path(__file__).resolve().parent / "fixtures" / "k359" / "manifest.json").read_text()
    )
    assert url in {r["url"] for r in recorded}
