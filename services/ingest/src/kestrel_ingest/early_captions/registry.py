"""All-jurisdiction live chamber broadcast caption registry (K-876, decision 0781).

Covers Congress, all 50 states, DC, and Puerto Rico (53 jurisdictions, 104 chambers). Each chamber
lists its official broadcast portal and bill-prefix conventions; active HLS/WebVTT caption URLs are
supplied at run time via `KESTREL_CAPTION_STREAMS_JSON` or `KESTREL_CAPTION_STREAMS_FILE` so live
session stream URLs can be updated without a code deploy.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from kestrel_ingest.backfill.seed import STATES, US, jurisdiction_id, state_chambers


@dataclass(frozen=True)
class ChamberStream:
    chamber_id: str
    jurisdiction_id: str
    abbr: str
    chamber_name: str
    timezone: str
    portal_url: str
    platform: str  # 'hls_vtt', 'granicus', 'sliq', 'state_tv', 'youtube'
    lower_prefix: str
    upper_prefix: str


# Official chamber broadcast portals for key slow-publishing and high-volume legislatures;
# other states default to their official legislature homepage until a direct stream URL is set.
_PORTALS: dict[str, tuple[str, str]] = {
    "us-lower": ("https://live.house.gov/", "hls_vtt"),
    "us-upper": ("https://www.senate.gov/legislative/floor_activity_pail.htm", "hls_vtt"),
    "ca-lower": ("https://www.assembly.ca.gov/schedules-publications/todays-events", "granicus"),
    "ca-upper": ("https://www.senate.ca.gov/streaming-media", "granicus"),
    "oh-lower": ("https://ohiochannel.org/", "state_tv"),
    "oh-upper": ("https://ohiochannel.org/", "state_tv"),
    "il-lower": ("https://www.ilga.gov/house/audvid.asp", "hls_vtt"),
    "il-upper": ("https://www.ilga.gov/senate/audvid.asp", "hls_vtt"),
    "fl-lower": ("https://thefloridachannel.org/", "state_tv"),
    "fl-upper": ("https://thefloridachannel.org/", "state_tv"),
    "tx-lower": ("https://house.texas.gov/videos", "granicus"),
    "tx-upper": ("https://senate.texas.gov/av-live.php", "granicus"),
    "wa-lower": ("https://tvw.org/", "state_tv"),
    "wa-upper": ("https://tvw.org/", "state_tv"),
    "ny-lower": ("https://nyassembly.gov/av/", "hls_vtt"),
    "ny-upper": ("https://www.nysenate.gov/events", "youtube"),
    "nj-lower": ("https://www.njleg.state.nj.us/live-proceedings", "hls_vtt"),
    "nj-upper": ("https://www.njleg.state.nj.us/live-proceedings", "hls_vtt"),
    "pa-lower": ("https://www.palegis.us/house/video", "hls_vtt"),
    "pa-upper": ("https://www.palegis.us/senate/video", "hls_vtt"),
    "nc-lower": ("https://www.ncleg.gov/Audio", "hls_vtt"),
    "nc-upper": ("https://www.ncleg.gov/Audio", "hls_vtt"),
    "va-lower": ("https://virginiageneralassembly.gov/house/chamber/chamberstream.php", "granicus"),
    "va-upper": ("https://virginia-senate.granicus.com/", "granicus"),
    "ct-lower": ("https://ct-n.com/", "state_tv"),
    "ct-upper": ("https://ct-n.com/", "state_tv"),
    "mi-lower": ("https://house.mi.gov/VideoArchive", "hls_vtt"),
    "mi-upper": ("https://cloud.castus.tv/vod/misenate", "hls_vtt"),
    "wi-lower": ("https://wiseye.org/", "state_tv"),
    "wi-upper": ("https://wiseye.org/", "state_tv"),
    "mn-lower": ("https://www.house.mn.gov/htv/htv.asp", "hls_vtt"),
    "mn-upper": ("https://www.senate.mn/media/", "hls_vtt"),
}

_PREFIXES: dict[str, tuple[str, str]] = {
    "us": ("HR", "S"),
    "ca": ("AB", "SB"),
    "nv": ("AB", "SB"),
    "wi": ("AB", "SB"),
    "ny": ("A", "S"),
    "nj": ("A", "S"),
    "ia": ("HF", "SF"),
    "mn": ("HF", "SF"),
    "me": ("LD", "LD"),
    "ne": ("LB", "LB"),
    "ma": ("H", "S"),
    "vt": ("H", "S"),
    "dc": ("B", "B"),
}


def _build_registry() -> tuple[ChamberStream, ...]:
    items: list[ChamberStream] = [
        ChamberStream(
            "us-lower", US, "us", "House", "America/New_York", *_PORTALS["us-lower"], "HR", "S"
        ),
        ChamberStream(
            "us-upper", US, "us", "Senate", "America/New_York", *_PORTALS["us-upper"], "HR", "S"
        ),
    ]
    for st in STATES:
        jid = jurisdiction_id(st)
        lower_p, upper_p = _PREFIXES.get(st.abbr, ("HB", "SB"))
        for ch in state_chambers(st):
            portal, platform = _PORTALS.get(
                ch.id, (f"https://legislature.{st.abbr}.gov/", "hls_vtt")
            )
            items.append(
                ChamberStream(
                    ch.id, jid, st.abbr, ch.name, st.timezone, portal, platform, lower_p, upper_p
                )
            )
    return tuple(items)


CHAMBER_STREAMS: tuple[ChamberStream, ...] = _build_registry()
BY_CHAMBER: dict[str, ChamberStream] = {c.chamber_id: c for c in CHAMBER_STREAMS}


def configured_urls() -> dict[str, str]:
    """Read active live HLS/WebVTT caption URLs from a local JSON file and/or env JSON."""
    urls: dict[str, str] = {}
    path_str = os.getenv("KESTREL_CAPTION_STREAMS_FILE")
    if path_str:
        path = Path(path_str)
        if path.is_file():
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                for k, v in data.items():
                    if str(k) in BY_CHAMBER and v:
                        urls[str(k)] = str(v)
    raw = os.getenv("KESTREL_CAPTION_STREAMS_JSON")
    if raw:
        data = json.loads(raw)
        if isinstance(data, dict):
            for k, v in data.items():
                if str(k) in BY_CHAMBER and v:
                    urls[str(k)] = str(v)
    return urls
