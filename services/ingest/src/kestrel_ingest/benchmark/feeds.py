"""Feed item identities and clocks. An offset is mandatory except for known local formats."""

import hashlib
import json
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.us_house_floor.parse import parse_floor
from kestrel_ingest.congress.votes import parse_senate_menu
from kestrel_ingest.identity import parse_wa_bill_id, wa_bill_key

EASTERN = ZoneInfo("America/New_York")


@dataclass(frozen=True)
class Clocks:
    reported: datetime | None = None
    actual: datetime | None = None
    posted: datetime | None = None


def timestamp(value: object) -> datetime | None:
    if not isinstance(value, str) or ":" not in value:
        return None
    try:
        dt = datetime.fromisoformat(value)
    except ValueError:
        try:
            dt = parsedate_to_datetime(value)
        except (ValueError, TypeError, OverflowError):
            return None
    return dt.astimezone(UTC) if dt.tzinfo else None


def instant(value: str) -> datetime:
    result = timestamp(value)
    if result is None:
        raise ValueError("Supply a timestamp with time and UTC offset")
    return result


def fields(item: dict[str, Any]) -> Clocks:
    data = {str(k).lower(): v for k, v in item.items()}

    def first(*names: str) -> datetime | None:
        return next((t for name in names if (t := timestamp(data.get(name)))), None)

    actual = first("occurred_at", "occurredat", "actiontime")
    reported = first(
        "updated",
        "updatedat",
        "updated_at",
        "pubdate",
        "timestamp",
        "published",
        "last-modified",
        "source_reported_at",
    )
    posted = first("source_posted_at", "published", "publishedat", "pubdate")
    for name in ("headers", "metadata"):
        if isinstance(data.get(name), dict):
            nested = fields(data[name])
            reported = reported or nested.reported
            posted = posted or nested.posted
            actual = actual or nested.actual
    return Clocks(reported or actual, actual, posted)


def wa_key(session: str, kind: str, number: int, day: str, line: str) -> str:
    return f"wa:{session}:{kind}:{number}:{day}:" + " ".join(line.lower().split())


def _xml(root: ET.Element) -> list[dict[str, Any]]:
    for node in root.iter():
        node.tag = node.tag.split("}")[-1]
    entries = [
        n
        for n in root.iter()
        if n.tag.lower()
        in ("item", "entry", "event", "vote", "action", "legislativestatus", "roll_call_vote")
    ]
    return [
        {**n.attrib, **{child.tag: (child.text or "").strip() for child in n}}
        for n in entries or [root]
    ]


def _items(body: bytes) -> list[dict[str, Any]]:
    if body[:20].lower().startswith((b"<!doctype html", b"<html")):
        return []
    if body.startswith(b"<"):
        return _xml(ET.fromstring(body))
    if body.startswith((b"{", b"[")):
        data = json.loads(body)
        if isinstance(data, dict):
            data = next(
                (
                    data[k]
                    for k in (
                        "items",
                        "events",
                        "actions",
                        "votes",
                        "bills",
                        "posts",
                        "value",
                        "results",
                    )
                    if isinstance(data.get(k), list)
                ),
                [data],
            )
        return [item for item in data if isinstance(item, dict)]
    return []


def observations(source: str, body: bytes, modified: str | None = None) -> dict[str, Clocks]:
    body = body.removeprefix(b"\xef\xbb\xbf").strip()
    header = timestamp(modified)
    if source == "us-votes" and b"<vote_summary>" in body:
        congress, session, numbers = parse_senate_menu(body)
        return {f"ref:us-senate-{congress}-{session}-{n}": Clocks(header) for n in numbers}
    if source == "wa-wslws" and b"<ArrayOfLegislation " in body:
        bills = {}
        for node in ET.fromstring(body).findall("{*}Legislation"):
            identifier = node.findtext("{*}BillId", "")
            try:
                parsed = parse_wa_bill_id(identifier)
            except ValueError:
                continue
            biennium = node.findtext("{*}Biennium")
            bills[f"ref:{biennium}/{parsed.identifier}"] = Clocks(header)
        return bills
    if source == "us-house-floor" and b"<legislative_activity" in body:
        updates = {
            n.get("unique-id"): n.get("update-date-time")
            for n in ET.fromstring(body).iter("floor_action")
        }
        result = {}
        for action in parse_floor(body).actions:
            update = updates[action.unique_id]
            reported = datetime.fromisoformat(update).replace(tzinfo=EASTERN) if update else header
            result["ref:" + action.unique_id] = Clocks(
                reported, action.acted_at.replace(tzinfo=EASTERN)
            )
        return result
    items = _items(body)
    result = {}
    for item in items:
        if source == "us-senate-press":
            for field, name in (("date_gmt", "published"), ("modified_gmt", "updated")):
                if item.get(field):
                    item[name] = item[field] + "Z"
        clocks = fields(item)
        if source == "wa-wslws" and item.get("HistoryLine") and item.get("ActionDate"):
            day = item["ActionDate"][:10]
            bill = wa_bill_key(item["BillId"], int(day[:4]))
            key = wa_key(
                bill.session_identifier, bill.bill_type, bill.base_number, day, item["HistoryLine"]
            )
        else:
            ref = next(
                (
                    item[k]
                    for k in (
                        "dedupe_key",
                        "source_ref",
                        "source_key",
                        "guid",
                        "id",
                        "vote_id",
                        "vote_number",
                        "link",
                    )
                    if item.get(k)
                ),
                None,
            )
            key = (
                "ref:" + str(ref)
                if ref
                else "sha:"
                + hashlib.sha256(
                    json.dumps(item, sort_keys=True).encode() if len(items) > 1 else body
                ).hexdigest()
            )
        result[key] = Clocks(clocks.reported or header, clocks.actual, clocks.posted)
    if not result and body not in (b"[]", b"{}"):
        result["sha:" + hashlib.sha256(body or (modified or "").encode()).hexdigest()] = Clocks(
            header
        )
    return result
