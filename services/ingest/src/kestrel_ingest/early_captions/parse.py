"""Pure WebVTT / HLS live floor closed-caption parser (K-876, decision 0781).

Extracts high-confidence floor vote closures and gubernatorial transmissions from live legislative
broadcast captions, supporting bill-numbering conventions across all 53 US jurisdictions.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from urllib.parse import urljoin
from zoneinfo import ZoneInfo

from .registry import ChamberStream

_CUE_TIME_RE = re.compile(
    r"^(?:(\d{2}):)?(\d{2}):(\d{2})[.,](\d{3})\s*-->\s*(?:(\d{2}):)?(\d{2}):(\d{2})[.,](\d{3})"
)
_TAG_RE = re.compile(r"<[^>]+>")

# Spoken & abbreviated bill mentions across all US state and federal conventions.
_SPOKEN_BILL_RE = re.compile(
    r"\b(?:"
    r"(?:house\s+bill|h\.?\s*b\.?)\s+(?:no\.?\s*|number\s+)?(\d{1,5})"
    r"|(?:senate\s+bill|s\.?\s*b\.?)\s+(?:no\.?\s*|number\s+)?(\d{1,5})"
    r"|(?:assembly\s+bill|a\.?\s*b\.?)\s+(?:no\.?\s*|number\s+)?(\d{1,5})"
    r"|(?:house\s+file|h\.?\s*f\.?)\s+(?:no\.?\s*|number\s+)?(\d{1,5})"
    r"|(?:senate\s+file|s\.?\s*f\.?)\s+(?:no\.?\s*|number\s+)?(\d{1,5})"
    r"|(?:legislative\s+bill|l\.?\s*b\.?)\s+(?:no\.?\s*|number\s+)?(\d{1,5})"
    r"|(?:legislative\s+document|l\.?\s*d\.?)\s+(?:no\.?\s*|number\s+)?(\d{1,5})"
    r"|(?:h\.?\s*r\.?)\s+(?:no\.?\s*|number\s+)?(\d{1,5})"
    r")\b",
    re.IGNORECASE,
)
_SPOKEN_TYPES = ("HB", "SB", "AB", "HF", "SF", "LB", "LD", "HR")

# Tally patterns announced by the presiding officer or clerk.
_TALLY_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(\d{1,3})\s+(?:ayes?|yeas?|yes)\b[^.]{0,30}?\b(\d{1,3})\s+(?:noes?|nays?|no)\b", re.I
    ),
    re.compile(
        r"\b(?:ayes?|yeas?)\s+(?:are\s+)?(\d{1,3})\b[^.]{0,30}?\b(?:noes?|nays?)\s+(?:are\s+)?(\d{1,3})\b",
        re.I,
    ),
    re.compile(r"\bvote\s+of\s+(\d{1,3})\s*(?:to|-)\s*(\d{1,3})\b", re.I),
)

# Explicit presiding-officer closure phrases (never match casual floor debate).
_PASS_RE = re.compile(
    r"\b(?:"
    r"(?:the\s+)?(?:bill|measure|act|resolution)\s+(?:is\s+)?(?:passed|passes|adopted|agreed\s+to)"
    r"|having\s+received\s+a\s+constitutional\s+majority[^.]{0,40}?(?:is\s+)?(?:declared\s+)?passed"
    r"|is\s+hereby\s+passed"
    r"|passes\s+(?:the\s+)?(?:house|senate|assembly|legislature)"
    r"|transmitted\s+to\s+the\s+governor"
    r"|enrolled\s+and\s+sent\s+to\s+the\s+governor"
    r")\b",
    re.IGNORECASE,
)
_FAIL_RE = re.compile(
    r"\b(?:"
    r"(?:the\s+)?(?:bill|measure|act|resolution)\s+(?:fails?\s+to\s+pass|is\s+defeated|is\s+not\s+passed|fails?\s+of\s+passage)"
    r"|fails?\s+to\s+receive\s+a\s+constitutional\s+majority"
    r")\b",
    re.IGNORECASE,
)
_CONCUR_PASS_RE = re.compile(
    r"\b(?:house|senate|assembly)\s+(?:concurs?|has\s+concurred)\s+in\b|\bmotion\s+to\s+concur\s+(?:prevails?|is\s+adopted|carries)\b",
    re.IGNORECASE,
)
_CONCUR_FAIL_RE = re.compile(
    r"\b(?:refuses?\s+to\s+concur|does\s+not\s+concur|motion\s+to\s+concur\s+(?:fails?|is\s+defeated))\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class CaptionCue:
    start_s: float
    end_s: float
    text: str


@dataclass(frozen=True)
class CaptionHint:
    chamber_id: str
    jurisdiction_id: str
    bill_type: str
    base_number: int
    acted_on: date
    occurred_at: datetime
    family: str  # 'final' or 'concur'
    prevailed: bool
    yeas: int | None
    nays: int | None
    description: str
    source_ref: str


def _to_seconds(h: str | None, m: str, s: str, ms: str) -> float:
    return int(h or 0) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000.0


def parse_webvtt(body: bytes) -> list[CaptionCue]:
    """Parse a WebVTT caption file into normalized cues, deduplicating rolling lines."""
    lines = body.decode("utf-8", "replace").replace("\r\n", "\n").split("\n")
    cues: list[CaptionCue] = []
    i = 0
    while i < len(lines):
        m = _CUE_TIME_RE.match(lines[i].strip())
        if not m:
            i += 1
            continue
        start_s = _to_seconds(m.group(1), m.group(2), m.group(3), m.group(4))
        end_s = _to_seconds(m.group(5), m.group(6), m.group(7), m.group(8))
        i += 1
        buf: list[str] = []
        while i < len(lines) and lines[i].strip():
            cleaned = " ".join(html.unescape(_TAG_RE.sub(" ", lines[i])).split())
            if cleaned:
                buf.append(cleaned)
            i += 1
        text = " ".join(buf).strip()
        if text and (not cues or cues[-1].text != text):
            cues.append(CaptionCue(start_s, end_s, text))
    return cues


def parse_hls_vtt_urls(playlist: bytes, base_url: str) -> tuple[datetime | None, list[str]]:
    """Extract EXT-X-PROGRAM-DATE-TIME (if present) and recent VTT segment URLs from an HLS m3u8."""
    program_time: datetime | None = None
    urls: list[str] = []
    for raw in playlist.decode("utf-8", "replace").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#EXT-X-PROGRAM-DATE-TIME:") and program_time is None:
            stamp = line.split(":", 1)[1].strip().replace("Z", "+00:00")
            try:
                program_time = datetime.fromisoformat(stamp).astimezone(UTC)
            except ValueError:
                pass
        elif not line.startswith("#"):
            urls.append(urljoin(base_url, line))
    return program_time, urls


def _extract_bill(text: str, stream: ChamberStream) -> tuple[str, int] | None:
    match = None
    for m in _SPOKEN_BILL_RE.finditer(text):
        match = m
    if not match:
        return None
    for idx, btype in enumerate(_SPOKEN_TYPES, start=1):
        val = match.group(idx)
        if val is not None:
            # Map generic HB/AB/SB onto state-specific prefixes (e.g., NJ/NY A/S, MA/VT H/S).
            if btype in ("HB", "AB") and stream.lower_prefix in ("A", "H", "B"):
                btype = stream.lower_prefix
            elif btype == "SB" and stream.upper_prefix in ("S", "B"):
                btype = stream.upper_prefix
            return btype, int(val)
    return None


def _extract_tally(text: str) -> tuple[int | None, int | None]:
    for pat in _TALLY_PATTERNS:
        m = pat.search(text)
        if m:
            return int(m.group(1)), int(m.group(2))
    return None, None


def extract_floor_hints(
    cues: list[CaptionCue],
    stream: ChamberStream,
    stream_start: datetime,
    *,
    bill_window_s: float = 180.0,
) -> list[CaptionHint]:
    """Scan ordered WebVTT cues for presiding-officer floor vote closures."""
    active_bill: tuple[str, int, float] | None = None
    hints: list[CaptionHint] = []
    seen_keys: set[tuple[str, int, str, bool]] = set()
    recent_texts: list[CaptionCue] = []

    for cue in cues:
        bill = _extract_bill(cue.text, stream)
        if bill is not None:
            if active_bill is not None and (bill[0], bill[1]) != (active_bill[0], active_bill[1]):
                recent_texts = []
            active_bill = (bill[0], bill[1], cue.end_s)

        recent_texts = [c for c in recent_texts if cue.end_s - c.end_s <= 25.0]
        recent_texts.append(cue)
        window_text = " ".join(c.text for c in recent_texts)

        family: str | None = None
        prevailed: bool | None = None
        if _CONCUR_FAIL_RE.search(window_text):
            family, prevailed = "concur", False
        elif _CONCUR_PASS_RE.search(window_text):
            family, prevailed = "concur", True
        elif _FAIL_RE.search(window_text):
            family, prevailed = "final", False
        elif _PASS_RE.search(window_text):
            family, prevailed = "final", True

        if family is None or prevailed is None:
            continue
        if active_bill is None or (cue.end_s - active_bill[2]) > bill_window_s:
            continue

        bill_type, base_number, _ = active_bill
        key = (bill_type, base_number, family, prevailed)
        if key in seen_keys:
            continue
        seen_keys.add(key)

        yeas, nays = _extract_tally(window_text)
        recent_texts = []
        occurred_at = (stream_start + timedelta(seconds=cue.end_s)).astimezone(UTC)
        acted_on = occurred_at.astimezone(ZoneInfo(stream.timezone)).date()
        tally_str = f" ({yeas}-{nays})" if yeas is not None and nays is not None else ""
        verb = (
            ("concurred" if prevailed else "refused to concur")
            if family == "concur"
            else ("passed" if prevailed else "failed")
        )
        desc = f"{stream.chamber_name} floor caption: {bill_type} {base_number} {verb}{tally_str}"
        hints.append(
            CaptionHint(
                chamber_id=stream.chamber_id,
                jurisdiction_id=stream.jurisdiction_id,
                bill_type=bill_type,
                base_number=base_number,
                acted_on=acted_on,
                occurred_at=occurred_at,
                family=family,
                prevailed=prevailed,
                yeas=yeas,
                nays=nays,
                description=desc,
                source_ref=f"cap:{stream.chamber_id}:{acted_on.isoformat()}:{bill_type}{base_number}:{family}",
            )
        )
    return hints
