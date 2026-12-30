"""Unit tests for nationwide live chamber closed-caption early hints (K-876)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from kestrel_ingest.early_captions.parse import (
    extract_floor_hints,
    parse_hls_vtt_urls,
    parse_webvtt,
)
from kestrel_ingest.early_captions.registry import (
    BY_CHAMBER,
    CHAMBER_STREAMS,
    configured_urls,
)

FIXTURES = Path(__file__).parent / "fixtures" / "early_captions"


def test_registry_covers_all_53_jurisdictions_and_104_chambers() -> None:
    jurisdictions = {s.abbr for s in CHAMBER_STREAMS}
    assert len(jurisdictions) == 53
    assert len(CHAMBER_STREAMS) == 104
    assert len(BY_CHAMBER) == 104
    # Spot-check federal, unicameral, DC, PR, and prefix conventions.
    assert "us-lower" in BY_CHAMBER and BY_CHAMBER["us-lower"].lower_prefix == "HR"
    assert "ne-legislature" in BY_CHAMBER and BY_CHAMBER["ne-legislature"].upper_prefix == "LB"
    assert "dc-council" in BY_CHAMBER and BY_CHAMBER["dc-council"].upper_prefix == "B"
    assert "pr-lower" in BY_CHAMBER and "pr-upper" in BY_CHAMBER
    assert "ca-lower" in BY_CHAMBER and BY_CHAMBER["ca-lower"].lower_prefix == "AB"
    assert "nj-lower" in BY_CHAMBER and BY_CHAMBER["nj-lower"].lower_prefix == "A"
    assert "me-lower" in BY_CHAMBER and BY_CHAMBER["me-lower"].lower_prefix == "LD"


def test_parse_ca_assembly_fixture_and_ignore_debate() -> None:
    raw = (FIXTURES / "ca_assembly_floor.vtt").read_bytes()
    cues = parse_webvtt(raw)
    start = datetime(2027, 4, 15, 17, 0, 0, tzinfo=UTC)
    hints = extract_floor_hints(cues, BY_CHAMBER["ca-lower"], start)
    assert len(hints) == 2

    h1, h2 = hints
    assert (h1.bill_type, h1.base_number, h1.family, h1.prevailed) == ("AB", 55, "final", True)
    assert (h1.yeas, h1.nays) == (62, 14)
    assert h1.occurred_at == datetime(2027, 4, 15, 17, 0, 31, tzinfo=UTC)
    assert h1.acted_on.isoformat() == "2027-04-15"

    # AB 99 casual debate must not trigger a hint; AB 104 defeat must.
    assert (h2.bill_type, h2.base_number, h2.family, h2.prevailed) == ("AB", 104, "final", False)
    assert (h2.yeas, h2.nays) == (28, 44)


def test_parse_oh_senate_passage_and_concurrence() -> None:
    raw = (FIXTURES / "oh_senate_floor.vtt").read_bytes()
    cues = parse_webvtt(raw)
    start = datetime(2027, 5, 10, 18, 0, 0, tzinfo=UTC)
    hints = extract_floor_hints(cues, BY_CHAMBER["oh-upper"], start)
    assert len(hints) == 2
    assert (hints[0].bill_type, hints[0].base_number, hints[0].family, hints[0].prevailed) == (
        "SB",
        200,
        "final",
        True,
    )
    assert (hints[0].yeas, hints[0].nays) == (24, 8)
    assert (hints[1].bill_type, hints[1].base_number, hints[1].family, hints[1].prevailed) == (
        "HB",
        310,
        "concur",
        False,
    )


def test_parse_ne_unicameral_fixture() -> None:
    raw = (FIXTURES / "ne_unicameral_floor.vtt").read_bytes()
    cues = parse_webvtt(raw)
    start = datetime(2027, 3, 2, 16, 0, 0, tzinfo=UTC)
    hints = extract_floor_hints(cues, BY_CHAMBER["ne-legislature"], start)
    assert len(hints) == 1
    assert (hints[0].bill_type, hints[0].base_number, hints[0].prevailed) == ("LB", 12, True)
    assert (hints[0].yeas, hints[0].nays) == (41, 4)


def test_state_prefix_normalization_nj_and_ma() -> None:
    vtt = (
        b"WEBVTT\n\n"
        b"00:00:01.000 --> 00:00:04.000\nAssembly Bill 400 is before the Assembly.\n\n"
        b"00:00:05.000 --> 00:00:09.000\n55 ayes, 20 nays. The bill passes.\n"
    )
    start = datetime(2027, 6, 1, 15, 0, 0, tzinfo=UTC)
    nj_hints = extract_floor_hints(parse_webvtt(vtt), BY_CHAMBER["nj-lower"], start)
    assert len(nj_hints) == 1
    assert (nj_hints[0].bill_type, nj_hints[0].base_number) == ("A", 400)


def test_no_cross_bill_bleed_within_window() -> None:
    vtt = (
        b"WEBVTT\n\n"
        b"00:00:01.000 --> 00:00:04.000\nHouse Bill 10 is before the House.\n\n"
        b"00:00:05.000 --> 00:00:08.000\n60 ayes, 10 nays. The bill passes.\n\n"
        b"00:00:10.000 --> 00:00:13.000\nNext on the calendar is House Bill 11.\n"
    )
    start = datetime(2027, 6, 1, 15, 0, 0, tzinfo=UTC)
    hints = extract_floor_hints(parse_webvtt(vtt), BY_CHAMBER["oh-lower"], start)
    assert len(hints) == 1
    assert hints[0].base_number == 10


def test_parse_hls_playlist_program_date_time_and_segments() -> None:
    m3u8 = (
        b"#EXTM3U\n"
        b"#EXT-X-VERSION:3\n"
        b"#EXT-X-PROGRAM-DATE-TIME:2027-04-15T17:00:00Z\n"
        b"#EXTINF:6.0,\n"
        b"seg_001.vtt\n"
        b"#EXTINF:6.0,\n"
        b"seg_002.vtt\n"
    )
    prog, urls = parse_hls_vtt_urls(m3u8, "https://stream.example.gov/live/captions.m3u8")
    assert prog == datetime(2027, 4, 15, 17, 0, 0, tzinfo=UTC)
    assert urls == [
        "https://stream.example.gov/live/seg_001.vtt",
        "https://stream.example.gov/live/seg_002.vtt",
    ]


def test_configured_urls_from_env_and_file(monkeypatch: object, tmp_path: Path) -> None:
    cfg = tmp_path / "streams.json"
    cfg.write_text(json.dumps({"ca-lower": "https://example.gov/ca.m3u8"}), encoding="utf-8")
    monkeypatch.setenv("KESTREL_CAPTION_STREAMS_FILE", str(cfg))  # type: ignore[attr-defined]
    monkeypatch.setenv(  # type: ignore[attr-defined]
        "KESTREL_CAPTION_STREAMS_JSON",
        json.dumps({"oh-upper": "https://example.gov/oh.vtt", "invalid-id": "https://x"}),
    )
    urls = configured_urls()
    assert urls == {
        "ca-lower": "https://example.gov/ca.m3u8",
        "oh-upper": "https://example.gov/oh.vtt",
    }
