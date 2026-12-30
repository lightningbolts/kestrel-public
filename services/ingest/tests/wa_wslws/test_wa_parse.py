"""Parser fixture tests (AGENTS.md section 6): every recorded bill parses into its stored
snapshot. Set KESTREL_UPDATE_SNAPSHOTS=1 to rewrite the snapshots after a deliberate parser
change, and review the diff."""

from __future__ import annotations

import json
import os
from datetime import date

import pytest
from kestrel_ingest.adapters.wa_wslws.adapter import WashingtonAdapter, bill_number
from kestrel_ingest.adapters.wa_wslws.history import Line, annotate, classify, merge
from kestrel_ingest.adapters.wa_wslws.parse import local_date, parse_bill
from kestrel_ingest.adapters.wa_wslws.replay import FixtureClient
from kestrel_ingest.adapters.wa_wslws.votes import motion_rule, result
from kestrel_ingest.http import Response
from kestrel_ingest.pipeline.adapter import Cursor, RawObject
from kestrel_ingest.pipeline.stage import final_stage

from .conftest import FIXTURES

BILLS = FIXTURES / "2025-26"
EXPECTED = FIXTURES / "expected"
NUMBERS = sorted(int(p.name) for p in BILLS.iterdir() if p.is_dir())


def parts(number: int) -> dict[str, bytes]:
    return {f.stem: f.read_bytes() for f in (BILLS / str(number)).glob("*.xml")}


@pytest.mark.parametrize("number", NUMBERS)
def test_fixture_parses_to_snapshot(number: int) -> None:
    snap = parse_bill(parts(number), "2025-26")
    got = json.loads(snap.model_dump_json())
    path = EXPECTED / f"{number}.json"
    if os.environ.get("KESTREL_UPDATE_SNAPSHOTS") == "1":
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(got, indent=1, sort_keys=True, ensure_ascii=False) + "\n")
    assert got == json.loads(path.read_text())


@pytest.mark.parametrize("number", NUMBERS)
def test_vote_casts_sum_to_reported_counts(number: int) -> None:
    for vote in parse_bill(parts(number), "2025-26").votes:
        for position, count in vote.reported_counts.items():
            assert sum(1 for c in vote.casts if c.position == position) == count, vote.source_key


def test_version_labels_are_one_bill() -> None:
    # Rule 6: E3SHB 1710 and HB 1710 are one bill; the key carries no version prefix.
    snap = parse_bill(parts(1710), "2025-26")
    assert (snap.bill_type, snap.base_number, snap.identifier) == ("HB", 1710, "HB 1710")
    assert snap.source_key == "2025-26/HB 1710"
    assert snap.session_identifier == "2025-2026"
    assert {v.source_version_key for v in snap.versions} >= {"1710", "1710-S3.E", "1710-S3.SL"}


def test_enacted_bill() -> None:
    snap = parse_bill(parts(1710), "2025-26")
    assert final_stage(snap.origin_chamber_id, snap.actions) == "enacted"
    assert snap.session_law_cite is not None and snap.session_law_cite.endswith("Laws of 2026")
    assert snap.effective_on is not None


def test_every_chamber_action_has_a_chamber() -> None:
    for number in NUMBERS:
        for a in parse_bill(parts(number), "2025-26").actions:
            assert a.chamber_id is not None or a.actor in {"executive", "other"}, (number, a)


def test_appointment_has_no_documents() -> None:
    snap = parse_bill(parts(9018), "2025-26")
    assert snap.votes[0].day_seq == 2
    assert snap.bill_type == "SGA" and snap.versions == ()
    assert [(v.motion_kind, v.threshold, v.result) for v in snap.votes] == [
        ("other", "other", None)
    ]


def test_pacific_date_boundary() -> None:
    # Rule 7: 11:30 PM Pacific is still that day, not the next day in UTC.
    assert local_date("2026-02-12T23:30:00") == date(2026, 2, 12)


def test_motion_rules() -> None:
    assert motion_rule("3rd Reading & Final Passage", "HB") == ("passage", 1, "majority_elected")
    assert motion_rule("Final Passage on Reconsideration", "SB")[0] == "passage"
    assert motion_rule("3rd Reading & Final Passage", "HJR") == (
        "passage",
        1,
        "two_thirds_elected",
    )
    assert motion_rule("2105  Penner  Pg 7 Ln 26", "HB") == ("amendment", None, "majority_voting")
    assert motion_rule("Veto Override", "HB") == ("override", 1, "two_thirds_present")
    assert motion_rule("Confirmation", "SGA") == ("other", None, "other")


def test_vote_results() -> None:
    assert result("majority_elected", "wa-lower", 50, 48) == "pass"
    assert result("majority_elected", "wa-lower", 49, 40) == "fail"  # 49 of 98 is not a majority
    assert result("majority_elected", "wa-upper", 25, 24) == "pass"
    assert result("two_thirds_elected", "wa-lower", 66, 32) == "pass"
    assert result("two_thirds_elected", "wa-lower", 65, 33) == "fail"
    assert result("majority_voting", "wa-upper", 20, 20) == "fail"
    assert result("other", "wa-upper", 49, 0) is None


def test_merge_rebuilds_one_history() -> None:
    d1, d2 = date(2026, 1, 12), date(2026, 1, 20)
    hb = [
        Line(d1, "First reading, referred to Finance."),
        Line(d2, "FIN - Majority; 1st substitute bill be substituted, do pass."),
    ]
    shb = [
        Line(d2, "FIN - Majority; 1st substitute bill be substituted, do pass."),
        Line(d2, "Referred to Rules 2 Review."),
    ]
    assert [x.text for x in merge([hb, shb])] == [
        "First reading, referred to Finance.",
        "FIN - Majority; 1st substitute bill be substituted, do pass.",
        "Referred to Rules 2 Review.",
    ]
    assert merge([hb, hb]) == hb


def test_chamber_follows_the_bill() -> None:
    d = date(2026, 2, 1)
    lines = [
        Line(d, "First reading, referred to Finance."),
        Line(d, "Third reading, passed; yeas, 60; nays, 38; absent, 0; excused, 0."),
        Line(d, "First reading, referred to Ways & Means."),
        Line(d, "Third reading, passed; yeas, 30; nays, 19; absent, 0; excused, 0."),
        Line(d, "House concurred in Senate amendments."),
        Line(d, "Speaker signed."),
        Line(d, "President signed."),
        Line(d, "Delivered to Governor."),
        Line(d, "Governor signed."),
    ]
    got = [(a.chamber_id, a.actor) for a in annotate(lines, "wa-lower")]
    assert got == [
        ("wa-lower", "chamber"),
        ("wa-lower", "chamber"),
        ("wa-upper", "chamber"),
        ("wa-upper", "chamber"),
        ("wa-lower", "chamber"),
        ("wa-lower", "chamber"),
        ("wa-upper", "chamber"),
        (None, "executive"),
        (None, "executive"),
    ]


def test_classify() -> None:
    assert classify("First reading, referred to Finance.", True) == (
        "introduction",
        "reading-1",
        "referral-committee",
    )
    assert classify("Governor partially vetoed.", False) == (
        "executive-signature",
        "executive-veto-line-item",
    )
    assert "committee-failure" in classify("APP - Majority; do not pass.", False)


def test_initiatives_are_skipped() -> None:
    assert bill_number("HI IL26-001") is None
    assert bill_number("SI IL26-001") is None
    assert bill_number("E2SSB 5001") == 5001


class _Feeds:
    """Answers the two feed URLs with the recorded feed payloads."""

    def __init__(self) -> None:
        self.urls: list[str] = []

    def get(self, url: str) -> Response:
        self.urls.append(url)
        name = "status-changes-2026-03-25" if "DateRange" in url else "introduced-since-2026-03-20"
        return Response(url, 200, "text/xml", (FIXTURES / "feeds" / f"{name}.xml").read_bytes())


def test_changed_since_stores_feeds_before_reading_them() -> None:
    stored: list[RawObject] = []
    client = _Feeds()

    def sink(raw: RawObject) -> None:
        assert client.urls and len(client.urls) == 2
        stored.append(raw)

    adapter = WashingtonAdapter(client, today=lambda: date(2026, 3, 25), raw_sink=sink)
    refs = list(adapter.changed_since(Cursor({"through": "2026-03-25"})))
    assert [p.name for p in stored[0].parts] == ["status_changes", "introduced"]
    assert refs and all(r.key.startswith("2025-26/") for r in refs)
    assert len({r.key for r in refs}) == len(refs)
    assert adapter.next_cursor() == Cursor({"through": "2026-03-25"})


def test_fetch_from_recorded_payloads() -> None:
    adapter = WashingtonAdapter(FixtureClient(FIXTURES), "2025-26")
    raw = adapter.fetch(adapter.ref(1710))
    assert [p.name for p in raw.parts] == [
        "legislation",
        "sponsors",
        "rollcalls",
        "hearings",
        "documents",
        "history",
    ]
    assert adapter.parse(raw)[0].identifier == "HB 1710"


def test_fixtures_are_small() -> None:
    for path in FIXTURES.rglob("*"):
        if path.is_file():
            assert path.stat().st_size < 1_000_000, path  # rule 21


def test_manifest_matches_files() -> None:
    import gzip
    import hashlib

    manifest = json.loads((FIXTURES / "manifest.json").read_text())
    for rel, meta in manifest.items():
        data = (FIXTURES / rel).read_bytes()
        body = gzip.decompress(data) if rel.endswith(".gz") else data
        assert hashlib.sha256(body).hexdigest() == meta["sha256"], rel
