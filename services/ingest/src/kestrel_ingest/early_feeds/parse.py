"""Pure parsers for state early floor-action hint feeds (K-873, decision 0779)."""

from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

_BILL_RE = re.compile(r"\b(HB|SB|HCR|SCR|HJR|SJR|HR|SR)\s*0*(\d+)\b", re.IGNORECASE)
_DE_SUB_RE = re.compile(
    r"\b(?:HS|SS)\s*\d+\s+for\s+(HB|SB|HCR|SCR|HJR|SJR|HR|SR)\s*0*(\d+)\b", re.IGNORECASE
)
_KY_LINK_RE = re.compile(
    r'<a\s+href="(hb|sb|hcr|scr|hjr|sjr|hr|sr)(\d+)\.html"[^>]*>', re.IGNORECASE
)
_KY_UPDATED_RE = re.compile(r"Last updated:\s*(\d{1,2})/(\d{1,2})/(\d{4})", re.IGNORECASE)
_WV_ROW_RE = re.compile(
    r"<tr>\s*<td[^>]*>\s*<a[^>]*Bills_history\.cfm[^>]*>\s*([A-Z]{2,3}\s*\d+)\s*</a>\s*</td>"
    r"\s*<td[^>]*>(.*?)</td>\s*<td[^>]*>(.*?)</td>\s*<td[^>]*>(.*?)</td>\s*<td[^>]*>(.*?)</td>\s*</tr>",
    re.IGNORECASE | re.DOTALL,
)
_TAG_RE = re.compile(r"<[^>]+>")


@dataclass(frozen=True)
class FloorHint:
    source: str
    state: str
    bill_type: str
    base_number: int
    chamber_id: str
    acted_on: date
    family: str
    prevailed: bool
    description: str
    source_ref: str


def _clean(raw: str) -> str:
    return " ".join(html.unescape(_TAG_RE.sub(" ", raw)).split())


def _rss_date(text: str | None, tz: str, fallback: date) -> date:
    if not text:
        return fallback
    try:
        dt = parsedate_to_datetime(text.strip())
    except (TypeError, ValueError):
        return fallback
    if dt.tzinfo is None:
        return dt.date()
    return dt.astimezone(ZoneInfo(tz)).date()


def _origin_chamber(state: str, bill_type: str) -> str:
    return f"{state}-upper" if bill_type.upper().startswith("S") else f"{state}-lower"


def _other_chamber(state: str, chamber_id: str) -> str:
    return f"{state}-lower" if chamber_id.endswith("-upper") else f"{state}-upper"


def parse_tx_passed(body: bytes, today: date) -> list[FloorHint]:
    """Parse Texas MyTLO `todaysbillspassed` RSS 2.0 feed."""
    root = ET.fromstring(body.lstrip(b"\xef\xbb\xbf"))
    out: list[FloorHint] = []
    for item in root.findall("./channel/item"):
        title = (item.findtext("title") or "").strip()
        if not title or "no bills have been passed" in title.lower():
            continue
        match = _DE_SUB_RE.search(title) or _BILL_RE.search(title)
        if not match:
            continue
        bill_type, number = match.group(1).upper(), int(match.group(2))
        desc = (item.findtext("description") or "").strip()
        lower = f"{title} {desc}".lower()
        if "senate" in lower and "house" not in lower:
            chamber_id = "tx-upper"
        elif "house" in lower and "senate" not in lower:
            chamber_id = "tx-lower"
        else:
            chamber_id = _origin_chamber("tx", bill_type)
        acted_on = _rss_date(item.findtext("pubDate"), "America/Chicago", today)
        ref = (item.findtext("guid") or item.findtext("link") or f"tx:{bill_type}{number}").strip()
        out.append(
            FloorHint(
                source="tx-tlo-passed",
                state="tx",
                bill_type=bill_type,
                base_number=number,
                chamber_id=chamber_id,
                acted_on=acted_on,
                family="final",
                prevailed=True,
                description=title,
                source_ref=ref,
            )
        )
    return out


class FeedUnavailable(OSError):
    """The source answered 200 with no feed: an empty body or an HTML page (K-899, decision 0802).
    Delaware's server does this for a minute at a time; the next poll reads the feed."""


def parse_de_passed(body: bytes, chamber_id: str, today: date) -> list[FloorHint]:
    """Parse Delaware `HousePassedLegislation` or `SenatePassedLegislation` RSS 2.0 feed."""
    body = body.removeprefix(b"\xef\xbb\xbf").strip()
    if not body or re.match(rb"<(?:!doctype\s+html|html|head|body)\b", body, re.I):
        raise FeedUnavailable("an HTML page or an empty body, not the feed")
    root = ET.fromstring(body)
    chamber_label = "Senate" if chamber_id == "de-upper" else "House"
    out: list[FloorHint] = []
    for item in root.findall("./channel/item"):
        title = (item.findtext("title") or "").strip()
        if not title:
            continue
        match = _DE_SUB_RE.search(title) or _BILL_RE.search(title)
        if not match:
            continue
        bill_type, number = match.group(1).upper(), int(match.group(2))
        acted_on = _rss_date(item.findtext("pubDate"), "America/New_York", today)
        ref = (
            item.findtext("guid") or item.findtext("link") or f"de:{chamber_id}:{bill_type}{number}"
        ).strip()
        out.append(
            FloorHint(
                source="de-legis-passed",
                state="de",
                bill_type=bill_type,
                base_number=number,
                chamber_id=chamber_id,
                acted_on=acted_on,
                family="final",
                prevailed=True,
                description=f"Passed {chamber_label}: {title}",
                source_ref=ref,
            )
        )
    return out


def parse_ky_passed(body: bytes, today: date) -> list[FloorHint]:
    """Parse Kentucky LRC `passed_both_houses.html` page."""
    text = body.decode("utf-8", "replace")
    updated = _KY_UPDATED_RE.search(text)
    acted_on = (
        date(int(updated.group(3)), int(updated.group(1)), int(updated.group(2)))
        if updated
        else today
    )
    out: list[FloorHint] = []
    seen: set[tuple[str, int]] = set()
    for match in _KY_LINK_RE.finditer(text):
        bill_type, number = match.group(1).upper(), int(match.group(2))
        if (bill_type, number) in seen:
            continue
        seen.add((bill_type, number))
        # A bill that passed both houses cleared the second chamber most recently.
        chamber_id = _other_chamber("ky", _origin_chamber("ky", bill_type))
        out.append(
            FloorHint(
                source="ky-lrc-passed",
                state="ky",
                bill_type=bill_type,
                base_number=number,
                chamber_id=chamber_id,
                acted_on=acted_on,
                family="final",
                prevailed=True,
                description=f"Passed both houses ({bill_type} {number})",
                source_ref=f"ky:{acted_on.year}:{bill_type}{number}",
            )
        )
    return out


def parse_wv_floor(body: bytes) -> list[FloorHint]:
    """Parse West Virginia `floor_activity.cfm` table for Received (passed origin) rows."""
    text = body.decode("utf-8", "replace")
    out: list[FloorHint] = []
    for match in _WV_ROW_RE.finditer(text):
        bill_match = _BILL_RE.search(match.group(1))
        if not bill_match:
            continue
        bill_type, number = bill_match.group(1).upper(), int(bill_match.group(2))
        step = _clean(match.group(3)).lower()
        chamber_text = _clean(match.group(4)).lower()
        date_text = _clean(match.group(5))
        dm = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{2,4})$", date_text)
        if not dm:
            continue
        year = int(dm.group(3))
        if year < 100:
            year += 2000
        acted_on = date(year, int(dm.group(1)), int(dm.group(2)))
        listed_chamber = "wv-upper" if "senate" in chamber_text else "wv-lower"
        if step != "received":
            continue
        # Received in the opposite chamber means the originating chamber passed it.
        chamber_id = _other_chamber("wv", listed_chamber)
        chamber_label = "Senate" if chamber_id == "wv-upper" else "House"
        desc = f"Passed {chamber_label} (received in {chamber_text.title()})"
        out.append(
            FloorHint(
                source="wv-wvlegis-floor",
                state="wv",
                bill_type=bill_type,
                base_number=number,
                chamber_id=chamber_id,
                acted_on=acted_on,
                family="final",
                prevailed=True,
                description=desc,
                source_ref=f"wv:{acted_on.isoformat()}:{bill_type}{number}:received",
            )
        )
    return out
