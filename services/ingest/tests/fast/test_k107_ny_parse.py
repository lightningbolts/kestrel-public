"""K-107 New York parsers and the key handling (decision 0207). No database, no network.

The Assembly pages were recorded once from `nyassembly.gov/leg/` (rule 14). The Open
Legislation payloads in `shape/` are hand-written to the API's documented shapes, because the
legislature-issued key (decision 0045) was not available to record with; see the fixtures'
README.
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import date
from pathlib import Path

import pytest
from kestrel_ingest.adapters.ny_nysenate import endpoints, live
from kestrel_ingest.adapters.ny_nysenate.assembly import PageChanged, parse_votes
from kestrel_ingest.adapters.ny_nysenate.parse import (
    NY,
    ShapeChanged,
    bill_key,
    classify,
    needs_assembly_page,
    parse_bill,
    session_identifier,
    update_page,
)
from kestrel_ingest.http import Response
from kestrel_ingest.pipeline.stage import walk

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ny_nysenate"
SHAPE = FIXTURES / "shape"
TODAY = date(2025, 6, 1)


def page(name: str) -> bytes:
    return (FIXTURES / f"assembly-2025-{name}.html").read_bytes()


def api(name: str) -> bytes:
    return (SHAPE / name).read_bytes()


# --- the Assembly page (recorded) -----------------------------------------------------------------


def test_the_assembly_page_gives_its_committee_and_floor_votes() -> None:
    votes, committees = parse_votes(page("A3005"), "2025/A3005")
    assert [(v.source_key, v.motion_kind, v.result, v.reported_counts) for v in votes] == [
        (
            "ny/2025/A3005/assembly/committee/2025-05-07/ny-assembly/rules",
            "committee",
            "pass",
            {"aye": 21, "nay": 6},
        ),
        (
            "ny/2025/A3005/assembly/committee/2025-05-07/ny-assembly/ways and means",
            "committee",
            "pass",
            {"aye": 25, "nay": 8},
        ),
        ("ny/2025/A3005/assembly/floor/2025-05-07", "passage", "pass", {"aye": 104, "nay": 46}),
    ]
    assert {c.name for c in committees} == {"Rules", "Ways And Means"}
    assert all(v.chamber_id == "ny-lower" and v.voted_on == date(2025, 5, 7) for v in votes)
    floor = votes[2]
    assert floor.committee_source_key is None and len(floor.casts) == 150
    # "Yes" and "No" are stored as aye and nay (rule 9); the videoconference dagger is dropped.
    assert {c.position for c in floor.casts} == {"aye", "nay"}
    assert ("Palmesano", "nay") in {(c.name_raw, c.position) for c in floor.casts}
    assert ("Mr. Speaker", "aye") in {(c.name_raw, c.position) for c in floor.casts}
    rules = votes[0]
    assert Counter(c.position for c in rules.casts) == {"aye": 21, "nay": 6, "excused": 4}


def test_abstained_is_not_voting() -> None:
    """K-295: the Assembly prints "Abstained" as well as "Abstain" (A11300 of 2025, recorded
    2026-11-30). Both are a member present who took neither side: not voting, as before."""
    votes, _ = parse_votes(page("A11300"), "2025/A11300")
    assert votes
    casts = {(c.name_raw, c.position) for v in votes for c in v.casts}
    assert ("Reyes", "not_voting") in casts
    for v in votes:
        tally = Counter(c.position for c in v.casts)
        assert not v.count_failed
        assert (tally["aye"], tally["nay"]) == (v.reported_counts["aye"], v.reported_counts["nay"])


def test_vote_sums_match_the_printed_counts() -> None:
    votes, _ = parse_votes(page("A3005"), "2025/A3005")
    for v in votes:
        tally = Counter(c.position for c in v.casts)
        assert not v.count_failed
        assert (tally["aye"], tally["nay"]) == (v.reported_counts["aye"], v.reported_counts["nay"])


def test_a_page_with_no_votes_gives_none() -> None:
    assert parse_votes(page("A500"), "2025/A500") == ([], [])
    assert parse_votes(page("S3005"), "2025/S3005") == ([], [])


def test_an_unknown_position_or_a_changed_page_stops_the_bill() -> None:
    body = page("A3005").replace(b">Yes      </div>", b">Maybe</div>", 1)
    with pytest.raises(PageChanged, match="unknown Assembly vote"):
        parse_votes(body, "2025/A3005")
    with pytest.raises(PageChanged, match="no bill content"):
        parse_votes(b"<html>maintenance</html>", "2025/A3005")


def test_names_that_do_not_add_up_leave_the_casts_out() -> None:
    body = page("A3005").replace(b"YEA/NAY: 104/46", b"YEA/NAY: 105/46")
    floor = parse_votes(body, "2025/A3005")[0][2]
    assert floor.count_failed and floor.casts == ()


# --- Open Legislation (documented shapes) ---------------------------------------------------------


def test_a_bill_keeps_rule_6_identity() -> None:
    snap = parse_bill(api("bill-2025-S1234-after.json"), today=TODAY)
    assert (snap.jurisdiction_id, snap.session_identifier, snap.bill_type, snap.base_number) == (
        NY,
        "2025-2026",
        "S",
        1234,
    )
    assert (snap.identifier, snap.origin_chamber_id, snap.source_key) == (
        "S 1234",
        "ny-upper",
        "2025/S1234",
    )
    # Session years 2025 and 2026 are one two-year session; 2027 starts the next.
    assert session_identifier(2026) == "2025-2026" and session_identifier(2027) == "2027-2028"
    assert bill_key("A3005", 2025, "ASSEMBLY").base_number == 3005
    with pytest.raises(ShapeChanged):
        bill_key("A3005C", 2025, "ASSEMBLY")  # an amendment letter is a version, never a bill


def test_actions_are_classified_and_name_their_committee() -> None:
    snap = parse_bill(api("bill-2025-S1234-after.json"), today=TODAY)
    assert [
        (a.acted_on, a.chamber_id, a.classification, a.committee_ref) for a in snap.actions
    ] == [
        (date(2025, 1, 10), "ny-upper", ("introduction", "referral-committee"), "HEALTH"),
        (date(2025, 3, 4), "ny-upper", ("committee-passage", "referral-committee"), "FINANCE"),
    ]
    assert [t.to_stage for t in walk(snap.origin_chamber_id, snap.actions)] == [
        "in_committee",
        "passed_committee",
    ]


@pytest.mark.parametrize(
    ("text", "classes"),
    [
        ("PASSED SENATE", ("passage",)),
        ("REPASSED ASSEMBLY", ("passage",)),
        ("DELIVERED TO GOVERNOR", ("executive-receipt",)),
        ("SIGNED CHAP.55", ("executive-signature",)),
        ("VETOED MEMO.12", ("executive-veto",)),
        ("SUBSTITUTED BY A3005", ("substitution",)),
        ("AMEND (T) AND RECOMMIT TO WAYS AND MEANS", ("amendment-passage", "referral-committee")),
        ("ADVANCED TO THIRD READING", ("reading-3",)),
        ("ORDERED TO THIRD READING RULES CAL.120", ("reading-3",)),
        ("1ST REPORT CAL.300", ("committee-passage",)),
        ("RECOMMIT, ENACTING CLAUSE STRICKEN", ("withdrawal",)),
        ("DELIVERED TO SENATE", ()),
    ],
)
def test_action_text_classes(text: str, classes: tuple[str, ...]) -> None:
    assert classify(text) == classes


def test_senate_votes_say_aye_and_nay() -> None:
    snap = parse_bill(api("bill-2025-S1234-after.json"), today=TODAY)
    (vote,) = snap.votes
    assert vote.source_key == "ny/2025/S1234/senate/committee/2025-03-04/ny-senate/health"
    assert vote.committee_source_key == "ny-senate/health" and vote.motion_kind == "committee"
    assert vote.day_seq == 2
    # AYEWR (aye with reservations) is an aye (rule 9).
    assert vote.reported_counts == {"aye": 3, "nay": 1, "excused": 1}
    assert Counter(c.position for c in vote.casts) == {"aye": 3, "nay": 1, "excused": 1}
    assert [c.name for c in snap.committees] == ["Health"]


def test_versions_sponsors_and_the_assembly_votes_join_one_snapshot() -> None:
    votes, committees = parse_votes(page("A3005"), "2025/A3005")
    snap = parse_bill(
        api("bill-2025-A3005.json"),
        today=TODAY,
        assembly_votes=votes,
        assembly_committees=committees,
    )
    assert [v.source_version_key for v in snap.versions] == ["A3005", "A3005A", "A3005B", "A3005C"]
    assert snap.versions[0].url == "https://legislation.nysenate.gov/pdf/bills/2025/A3005"
    assert snap.introduced_on == date(2025, 1, 22)
    assert [(s.name_raw, s.kind) for s in snap.sponsors] == [("Budget Bill", "primary")]
    assert len(snap.votes) == 3 and snap.origin_chamber_id == "ny-lower"
    assert [v.day_seq for v in snap.votes if v.motion_kind == "passage"] == [9]
    assert walk(snap.origin_chamber_id, snap.actions)[-1].to_stage == "passed_origin"
    a500 = parse_bill(api("bill-2025-A500.json"), today=TODAY)
    assert [(s.name_raw, s.kind, s.source_member_id) for s in a500.sponsors] == [
        ("Donna Lupardo", "primary", "2001"),
        ("Phil Steck", "cosponsor", "2002"),
    ]


def test_the_assembly_page_is_read_only_after_an_assembly_vote_action() -> None:
    assert needs_assembly_page(api("bill-2025-A3005.json"))
    assert not needs_assembly_page(api("bill-2025-A500.json"))
    assert not needs_assembly_page(api("bill-2025-S1234-after.json"))


def test_a_bill_dies_only_when_its_two_year_session_is_over() -> None:
    body = api("bill-2025-A500.json")
    assert not parse_bill(body, today=date(2026, 12, 31)).session_ended
    assert parse_bill(body, today=date(2027, 1, 1)).session_ended


def test_a_changed_response_shape_stops_with_an_error() -> None:
    data = json.loads(api("bill-2025-A500.json"))
    del data["result"]["actions"]
    with pytest.raises(ShapeChanged, match="actions"):
        parse_bill(json.dumps(data).encode(), today=TODAY)
    with pytest.raises(ShapeChanged, match="without success"):
        parse_bill(b'{"success": false, "message": "A valid API key is needed"}', today=TODAY)
    feed = json.loads(api("updates-s1234.json"))
    del feed["result"]["items"][0]["processedDateTime"]
    with pytest.raises(ShapeChanged, match="processedDateTime"):
        update_page(json.dumps(feed).encode())


# --- the key --------------------------------------------------------------------------------------


def test_the_urls_never_ask_for_full_bills() -> None:
    from datetime import datetime

    urls = [
        endpoints.updates(datetime(2025, 3, 4, 10), datetime(2025, 3, 4, 10, 5)),
        endpoints.listing(2025),
        endpoints.bill(2025, "S1234"),
    ]
    assert urls[0] == (
        "https://legislation.nysenate.gov/api/3/bills/updates/2025-03-04T10:00:00/"
        "2025-03-04T10:05:00?type=processed&order=asc&limit=1000&offset=1"
    )
    assert not any("full" in u.lower() for u in urls[:2])
    assert "fullBill" not in urls[0] and urls[2].endswith("?view=no_fulltext")
    assert endpoints.assembly_votes(2025, "A500").startswith(
        "https://nyassembly.gov/leg/?default_fld=&leg_video=&bn=A00500&term=2025"
    )


def test_the_key_is_sent_but_never_kept(tmp_path: Path) -> None:
    sent: list[str] = []

    class Plain:
        def get(self, url: str, **kw: object) -> Response:
            sent.append(url)
            return Response(url, 200, "application/json", b"{}")

    client = endpoints.KeyedClient(Plain(), "s3cr+t")
    resp = client.get(endpoints.bill(2025, "S1234"))
    assert sent == [
        "https://legislation.nysenate.gov/api/3/bills/2025/S1234?view=no_fulltext&key=s3cr%2Bt"
    ]
    assert resp.url == endpoints.bill(2025, "S1234")
    client.get(endpoints.assembly_votes(2025, "A500"))
    assert "key=" not in sent[1]  # the Assembly gets no key
    assert endpoints.redact(f"failed: {sent[0]}", "s3cr+t") == (
        "failed: https://legislation.nysenate.gov/api/3/bills/2025/S1234?view=no_fulltext&key=<key>"
    )


def test_a_rejected_key_fails_without_printing_it() -> None:
    class Refuses:
        def get(self, url: str, **kw: object) -> Response:
            return Response(url, 401, "application/json", b'{"errorCode": 701}')

    with pytest.raises(endpoints.KeyRejected) as err:
        endpoints.KeyedClient(Refuses(), "s3cret").get(endpoints.bill(2025, "S1"))
    assert "s3cret" not in str(err.value)


def test_the_key_comes_from_the_environment_or_the_open_states_key_file(tmp_path: Path) -> None:
    keys = tmp_path / "openstates-keys.env"
    keys.write_text("VA_API_KEY=other\nNEW_YORK_API_KEY=from-file\n")
    file_only = {"OPENSTATES_KEYS_FILE": str(keys)}
    assert endpoints.api_key(file_only) == "from-file"
    assert endpoints.api_key({**file_only, "NEW_YORK_API_KEY": "from-env"}) == "from-env"
    assert endpoints.api_key({"OPENSTATES_KEYS_FILE": str(tmp_path / "none")}) is None


def test_a_missing_key_skips_new_york(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    monkeypatch.delenv("NEW_YORK_API_KEY", raising=False)
    monkeypatch.setenv("OPENSTATES_KEYS_FILE", str(tmp_path / "none"))
    assert live.main([]) == 0  # decision 0045: skipped, not failed, and no database is opened
    assert capsys.readouterr().out == "ny-nysenate: skipped: no key (NEW_YORK_API_KEY)\n"


def test_prefiled_bills_of_the_next_session_are_followed_from_december() -> None:
    assert live.sessions_followed(date(2026, 11, 30)) == {2025}
    assert live.sessions_followed(date(2026, 12, 1)) == {2025, 2027}
    assert live.sessions_followed(date(2027, 1, 7)) == {2027}
