"""Automatic live HLS/WebVTT caption stream discovery for in-session chambers (K-877, 0782).

Inspects official legislative broadcast portals for jurisdictions currently in session, resolves
HLS master playlists (#EXT-X-MEDIA:TYPE=SUBTITLES) or direct WebVTT tracks, and caches results
under KESTREL_RATE_DIR for 15 minutes so portals are never polled every minute.
"""

from __future__ import annotations

import json
import os
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

from kestrel_ingest.fast.live import in_session, local_today
from kestrel_ingest.http import PoliteClient, RobotsDisallowed, live_user_agent

from .registry import CHAMBER_STREAMS, ChamberStream

DISCOVERY_TTL = timedelta(minutes=15)
CACHE_FILENAME = "caption-streams-discovered.json"

# Match <track ... src="...vtt">, direct .vtt URLs, and HLS .m3u8 URLs in HTML/JS/JSON.
_TRACK_VTT_RE = re.compile(
    r"""<track\b[^>]*\bsrc\s*=\s*["']([^"']+\.vtt(?:\?[^"']*)?)["']""",
    re.IGNORECASE,
)
_URL_VTT_RE = re.compile(
    r"""["'](https?://[^"'\s<>\\]+\.vtt(?:\?[^"'\s<>\\]*)?)["']""",
    re.IGNORECASE,
)
_URL_M3U8_RE = re.compile(
    r"""["'](https?://[^"'\s<>\\]+\.m3u8(?:\?[^"'\s<>\\]*)?)["']""",
    re.IGNORECASE,
)
_REL_M3U8_RE = re.compile(
    r"""(?:src|file|streamUrl|hlsUrl|manifest)\s*[:=]\s*["']([^"'\s<>\\]+\.m3u8(?:\?[^"'\s<>\\]*)?)["']""",
    re.IGNORECASE,
)
_HLS_SUBTITLE_RE = re.compile(
    r'^#EXT-X-MEDIA:[^\n]*TYPE=SUBTITLES[^\n]*URI="([^"]+)"',
    re.IGNORECASE | re.MULTILINE,
)


def cache_path() -> Path:
    base = os.getenv("KESTREL_RATE_DIR") or "/tmp"
    return Path(base) / CACHE_FILENAME


def load_cache(path: Path | None = None) -> dict[str, dict[str, Any]]:
    p = path or cache_path()
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_cache(data: dict[str, dict[str, Any]], path: Path | None = None) -> None:
    p = path or cache_path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, sort_keys=True), encoding="utf-8")
        tmp.replace(p)
    except OSError:
        pass


def invalidate_cached(chamber_id: str, path: Path | None = None) -> None:
    """Drop a chamber's cached URL (e.g. after 404/410) so the next run re-discovers it."""
    data = load_cache(path)
    if chamber_id in data:
        data.pop(chamber_id, None)
        save_cache(data, path)


def _clean_url(raw: str, base_url: str) -> str | None:
    cleaned = raw.replace("\\/", "/").strip()
    resolved = urljoin(base_url, cleaned)
    parsed = urlparse(resolved)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return None
    return resolved


def extract_subtitle_playlist(master_m3u8: bytes, base_url: str) -> str | None:
    """Return the first SUBTITLES media playlist URI from an HLS master playlist, if any."""
    text = master_m3u8.decode("utf-8", "replace")
    m = _HLS_SUBTITLE_RE.search(text)
    if not m:
        return None
    return _clean_url(m.group(1), base_url)


def extract_caption_urls(body: bytes, base_url: str) -> list[str]:
    """Extract candidate WebVTT and HLS .m3u8 URLs from a broadcast portal page."""
    text = body.decode("utf-8", "replace").replace("\\/", "/")
    seen: set[str] = set()
    found: list[str] = []
    # Prefer direct WebVTT tracks first, then HLS playlists.
    for pat in (_TRACK_VTT_RE, _URL_VTT_RE, _URL_M3U8_RE, _REL_M3U8_RE):
        for m in pat.finditer(text):
            url = _clean_url(m.group(1), base_url)
            if url and url not in seen:
                seen.add(url)
                found.append(url)
    return found


def discover_chamber_url(stream: ChamberStream, client: PoliteClient) -> str | None:
    """Politely inspect a chamber's official portal for an active WebVTT or HLS caption stream."""
    try:
        resp = client.get(stream.portal_url)
    except (OSError, RobotsDisallowed):
        return None
    if resp.status != 200 or not resp.body:
        return None
    candidates = extract_caption_urls(resp.body, stream.portal_url)
    for url in candidates:
        if ".vtt" in urlparse(url).path.lower():
            return url
        if ".m3u8" in urlparse(url).path.lower():
            try:
                m3u8_resp = client.get(url)
            except (OSError, RobotsDisallowed):
                continue
            if m3u8_resp.status != 200:
                continue
            sub_url = extract_subtitle_playlist(m3u8_resp.body, url)
            if sub_url:
                return sub_url
            if b".vtt" in m3u8_resp.body.lower():
                return url
    return None


def active_streams(
    conn: Any,
    overrides: dict[str, str],
    *,
    abbr: str | None = None,
    client: PoliteClient | None = None,
    now: datetime | None = None,
    path: Path | None = None,
) -> dict[str, str]:
    """Return active chamber_id -> caption stream URL for all in-session chambers + overrides."""
    now = now or datetime.now(UTC)
    resolved: dict[str, str] = {}
    for cid, url in overrides.items():
        resolved[cid] = url

    # Check which jurisdictions are currently in session (once per jurisdiction, not per chamber).
    session_cache: dict[str, bool] = {}
    cache = load_cache(path)
    dirty = False
    http_client: PoliteClient | None = client

    for stream in CHAMBER_STREAMS:
        if abbr is not None and stream.abbr != abbr.lower():
            continue
        if stream.chamber_id in resolved:
            continue
        if stream.jurisdiction_id not in session_cache:
            session_cache[stream.jurisdiction_id] = in_session(
                conn, stream.jurisdiction_id, local_today(now, stream.timezone)
            )
        if not session_cache[stream.jurisdiction_id]:
            continue

        entry = cache.get(stream.chamber_id)
        fresh = False
        if isinstance(entry, dict) and entry.get("checked_at"):
            try:
                checked = datetime.fromisoformat(str(entry["checked_at"]))
                fresh = (now - checked) < DISCOVERY_TTL
            except ValueError:
                fresh = False

        if fresh and isinstance(entry, dict):
            cached_url = entry.get("url")
            if isinstance(cached_url, str) and cached_url:
                resolved[stream.chamber_id] = cached_url
            continue

        if http_client is None:
            http_client = PoliteClient(live_user_agent())
        discovered = discover_chamber_url(stream, http_client)
        cache[stream.chamber_id] = {"url": discovered, "checked_at": now.isoformat()}
        dirty = True
        if discovered:
            resolved[stream.chamber_id] = discovered

    if dirty:
        save_cache(cache, path)
    return resolved
