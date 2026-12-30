"""Unit and PostgreSQL tests for automatic live caption stream discovery (K-877)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from kestrel_ingest.backfill.seed import BY_ABBR, ensure_state, jurisdiction_id
from kestrel_ingest.early_captions.discover import (
    active_streams,
    discover_chamber_url,
    extract_caption_urls,
    extract_subtitle_playlist,
    invalidate_cached,
)
from kestrel_ingest.early_captions.registry import BY_CHAMBER
from wa_wslws.conftest import conn, scratch_db  # noqa: F401


class _FakeClient:
    def __init__(self, responses: dict[str, tuple[int, bytes]]) -> None:
        self._responses = responses
        self.calls: list[str] = []

    def get(self, url: str) -> Any:
        self.calls.append(url)
        status, body = self._responses.get(url, (404, b""))
        return SimpleNamespace(status=status, body=body)


def test_extract_caption_urls_prefers_vtt_and_unescapes_m3u8() -> None:
    html = (
        b'<html><script>var cfg = {"hlsUrl": "https:\\/\\/cdn.example.gov\\/live\\/master.m3u8"};'
        b'</script><video><track kind="captions" src="/captions/live.vtt?t=1"></video></html>'
    )
    urls = extract_caption_urls(html, "https://stream.example.gov/watch")
    assert urls == [
        "https://stream.example.gov/captions/live.vtt?t=1",
        "https://cdn.example.gov/live/master.m3u8",
    ]


def test_discover_resolves_hls_master_subtitle_playlist() -> None:
    stream = BY_CHAMBER["ca-lower"]
    portal_html = b'<script>player.src("https://cdn.ca.gov/hls/master.m3u8");</script>'
    master_m3u8 = (
        b"#EXTM3U\n"
        b'#EXT-X-MEDIA:TYPE=SUBTITLES,GROUP-ID="subs",NAME="English",URI="subs/en_vtt.m3u8"\n'
        b"#EXT-X-STREAM-INF:BANDWIDTH=1200000\n"
        b"video.m3u8\n"
    )
    client = _FakeClient(
        {
            stream.portal_url: (200, portal_html),
            "https://cdn.ca.gov/hls/master.m3u8": (200, master_m3u8),
        }
    )
    assert extract_subtitle_playlist(master_m3u8, "https://cdn.ca.gov/hls/master.m3u8") == (
        "https://cdn.ca.gov/hls/subs/en_vtt.m3u8"
    )
    found = discover_chamber_url(stream, client)  # type: ignore[arg-type]
    assert found == "https://cdn.ca.gov/hls/subs/en_vtt.m3u8"


def test_active_streams_discovers_only_in_session_and_caches(
    conn: Any,  # noqa: F811
    scratch_db: Any,  # noqa: F811
    tmp_path: Path,
) -> None:
    ensure_state(conn, "ca")
    ensure_state(conn, "oh")
    ca_jid = jurisdiction_id(BY_ABBR["ca"])
    oh_jid = jurisdiction_id(BY_ABBR["oh"])
    cur = conn.cursor()
    # CA is in session on 2027-04-15; OH is out of session (ended 2026-12-31).
    cur.execute(
        "insert into core.sessions"
        " (jurisdiction_id, identifier, name, kind, bill_numbering, start_date, end_date)"
        " values (%s, '20272028', '2027-2028', 'regular', true, '2027-01-04', null),"
        " (%s, '136', '136th', 'regular', true, '2025-01-06', '2026-12-31')",
        (ca_jid, oh_jid),
    )
    conn.commit()

    ca_lower = BY_CHAMBER["ca-lower"]
    ca_upper = BY_CHAMBER["ca-upper"]
    client = _FakeClient(
        {
            ca_lower.portal_url: (200, b'<track kind="captions" src="https://ca.gov/a.vtt">'),
            ca_upper.portal_url: (200, b"<html>No live stream today</html>"),
        }
    )
    cache_file = tmp_path / "discovered.json"
    now = datetime(2027, 4, 15, 18, 0, tzinfo=UTC)

    # 1. Discovers CA (in session) and skips OH (out of session).
    found = active_streams(conn, {}, client=client, now=now, path=cache_file)  # type: ignore[arg-type]
    assert found == {"ca-lower": "https://ca.gov/a.vtt"}
    assert set(client.calls) == {ca_lower.portal_url, ca_upper.portal_url}

    # 2. Within 15-min TTL, second call makes zero HTTP requests.
    client.calls.clear()
    found2 = active_streams(
        conn,
        {},
        client=client,  # type: ignore[arg-type]
        now=now + timedelta(minutes=5),
        path=cache_file,
    )
    assert found2 == {"ca-lower": "https://ca.gov/a.vtt"}
    assert client.calls == []

    # 3. Invalidating ca-lower forces immediate re-discovery on the next run.
    invalidate_cached("ca-lower", path=cache_file)
    found3 = active_streams(
        conn,
        {"ca-upper": "https://override.ca.gov/s.vtt"},
        client=client,  # type: ignore[arg-type]
        now=now + timedelta(minutes=6),
        path=cache_file,
    )
    assert found3 == {
        "ca-lower": "https://ca.gov/a.vtt",
        "ca-upper": "https://override.ca.gov/s.vtt",
    }
    assert client.calls == [ca_lower.portal_url]
