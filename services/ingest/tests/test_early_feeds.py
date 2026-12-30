"""Tests for state early floor-action hint feeds (K-873, decision 0779)."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from kestrel_ingest.early_feeds.parse import (
    parse_de_passed,
    parse_ky_passed,
    parse_tx_passed,
    parse_wv_floor,
)
from kestrel_ingest.pipeline import early

FIXTURES = Path(__file__).parent / "fixtures" / "early_feeds"


def test_tx_recorded_empty_fixture():
    body = (FIXTURES / "tx_passed_empty.xml").read_bytes()
    assert parse_tx_passed(body, date(2026, 12, 17)) == []


def test_tx_active_passed_rss():
    rss = b"""<?xml version="1.0" encoding="utf-8"?>
    <rss version="2.0"><channel><title>Texas Legislature - Today's Passed Bills</title>
    <item>
      <title>HB 1521 Passed House</title>
      <link>https://capitol.texas.gov/BillLookup/History.aspx?LegSess=90R&amp;Bill=HB1521</link>
      <guid>tx-90r-hb1521-passed</guid>
      <pubDate>Tue, 18 Mar 2027 17:30:00 -0500</pubDate>
      <description>Passed House by non-record vote</description>
    </item>
    <item>
      <title>SB 42 Passed Senate</title>
      <guid>tx-90r-sb42-passed</guid>
      <pubDate>Tue, 18 Mar 2027 18:15:00 -0500</pubDate>
    </item>
    </channel></rss>"""
    hints = parse_tx_passed(rss, date(2027, 3, 18))
    assert len(hints) == 2
    assert (hints[0].bill_type, hints[0].base_number, hints[0].chamber_id, hints[0].acted_on) == (
        "HB",
        1521,
        "tx-lower",
        date(2027, 3, 18),
    )
    assert (hints[1].bill_type, hints[1].base_number, hints[1].chamber_id, hints[1].family) == (
        "SB",
        42,
        "tx-upper",
        "final",
    )


def test_de_recorded_empty_and_active_rss():
    assert (
        parse_de_passed(
            (FIXTURES / "de_house_passed.xml").read_bytes(), "de-lower", date(2026, 12, 17)
        )
        == []
    )
    assert (
        parse_de_passed(
            (FIXTURES / "de_senate_passed.xml").read_bytes(), "de-upper", date(2026, 12, 17)
        )
        == []
    )
    rss = b"""<rss version="2.0"><channel>
    <item>
      <title>HS 1 for HB 88 - Clean Water Act</title>
      <guid>de-154-hb88</guid>
      <pubDate>Wed, 19 Mar 2027 16:05:00 -0400</pubDate>
    </item>
    </channel></rss>"""
    hints = parse_de_passed(rss, "de-lower", date(2027, 3, 19))
    assert len(hints) == 1
    assert hints[0].chamber_id == "de-lower"
    assert hints[0].bill_type == "HB"
    assert hints[0].base_number == 88
    assert hints[0].acted_on == date(2027, 3, 19)
    assert hints[0].source == "de-legis-passed"


def test_ky_recorded_fixture():
    body = (FIXTURES / "ky_passed_both.html").read_bytes()
    hints = parse_ky_passed(body, date(2026, 12, 17))
    assert len(hints) >= 2
    by_bill = {(h.bill_type, h.base_number): h for h in hints}
    assert ("HCR", 67) in by_bill
    assert ("HCR", 137) in by_bill
    assert by_bill[("HCR", 67)].acted_on == date(2026, 11, 16)
    assert by_bill[("HCR", 67)].chamber_id == "ky-upper"
    assert by_bill[("HCR", 67)].source == "ky-lrc-passed"


def test_wv_recorded_fixture():
    body = (FIXTURES / "wv_floor_activity.html").read_bytes()
    hints = parse_wv_floor(body)
    assert len(hints) > 0
    assert {h.family for h in hints} == {"final"}
    sb389 = next(h for h in hints if h.bill_type == "SB" and h.base_number == 389)
    assert sb389.family == "final"
    assert sb389.chamber_id == "wv-upper"  # Received in House -> passed Senate
    assert sb389.acted_on == date(2026, 3, 14)


def test_early_settlement_supports_new_state_chambers():
    for chamber in ("tx-lower", "tx-upper", "de-lower", "de-upper", "ky-lower", "wv-upper"):
        assert early.official_kind(chamber, "Passed House", ("passage",)) == early.FloorKind(
            "final", True
        )
        assert early.official_kind(chamber, "Failed", ("failure",)) == early.FloorKind(
            "final", False
        )
    assert early.official_kind("wv-upper", "Senate concurred in House amendment", ()) == (
        early.FloorKind("concur", True)
    )
    assert early.official_kind("wv-upper", "Senate refused to concur", ("concurrence",)) == (
        early.FloorKind("concur", False)
    )
    for state in ("tx", "de", "ky", "wv"):
        assert (
            f"ocd-jurisdiction/country:us/state:{state}/government" in early.SETTLED_JURISDICTIONS
        )
    row_h = early.HintRow(
        "b1",
        "HB 1",
        "de-legis-passed",
        "de-lower",
        date(2027, 3, 19),
        "final",
        True,
        None,
        None,
        "x",
        "r1",
    )
    row_s = early.HintRow(
        "b1",
        "HB 1",
        "de-legis-passed",
        "de-upper",
        date(2027, 3, 19),
        "final",
        True,
        None,
        None,
        "x",
        "r2",
    )
    assert early.hint_dedupe_key(row_h) != early.hint_dedupe_key(row_s)


def test_delaware_html_in_place_of_the_feed_is_unavailable_not_malformed() -> None:
    import xml.etree.ElementTree as ET

    from kestrel_ingest.early_feeds.parse import FeedUnavailable

    for body in (
        b"",
        b"  \r\n",
        b"<!DOCTYPE html><html></html>",
        b"\xef\xbb\xbf<html><body>x</body></html>",
        (Path(__file__).parent / "fixtures/early_feeds/de_senate_page_not_found.html").read_bytes(),
    ):
        with pytest.raises(FeedUnavailable):
            parse_de_passed(body, "de-lower", date(2027, 3, 19))
    with pytest.raises(ET.ParseError):
        parse_de_passed(b"<rss><channel>", "de-lower", date(2027, 3, 19))
