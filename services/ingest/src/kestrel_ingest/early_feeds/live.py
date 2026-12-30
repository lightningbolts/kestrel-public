"""Runner for state early floor-action hint feeds (K-873, K-874, decision 0779)."""

from __future__ import annotations

import hashlib
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.backfill.seed import BY_ABBR, jurisdiction_id
from kestrel_ingest.fast.live import raw_store
from kestrel_ingest.http import PoliteClient, RobotsDisallowed, live_user_agent
from kestrel_ingest.pipeline import early
from kestrel_ingest.pipeline.adapter import Cursor, RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import Event, record_events
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runs import (
    RunKind,
    finish_run,
    load_cursor,
    save_cursor,
    start_run,
    store_raw,
)

from .parse import (
    FeedUnavailable,
    FloorHint,
    parse_de_passed,
    parse_ky_passed,
    parse_tx_passed,
    parse_wv_floor,
)

RECENT = timedelta(days=7)
# How long one feed may answer without its content before the run counts as failed (K-899).
UNAVAILABLE_GRACE = timedelta(hours=1)


@dataclass(frozen=True)
class FeedSpec:
    state: str
    source: str
    timezone: str
    cumulative: bool
    feeds: Callable[[date], tuple[tuple[str, str, Callable[[bytes, date], list[FloorHint]]], ...]]


def _tx_feeds(
    _today: date,
) -> tuple[tuple[str, str, Callable[[bytes, date], list[FloorHint]]], ...]:
    return (
        (
            "passed",
            "https://capitol.texas.gov/MyTLO/RSS/RSS.aspx?Type=todaysbillspassed",
            parse_tx_passed,
        ),
    )


def _de_feeds(
    _today: date,
) -> tuple[tuple[str, str, Callable[[bytes, date], list[FloorHint]]], ...]:
    return (
        (
            "house",
            "https://legis.delaware.gov/RSSFeeds/HousePassedLegislation",
            lambda body, day: parse_de_passed(body, "de-lower", day),
        ),
        (
            "senate",
            "https://legis.delaware.gov/RSSFeeds/SenatePassedLegislation",
            lambda body, day: parse_de_passed(body, "de-upper", day),
        ),
    )


def _ky_feeds(today: date) -> tuple[tuple[str, str, Callable[[bytes, date], list[FloorHint]]], ...]:
    yy = f"{today.year % 100:02d}"
    return (
        (
            "passed",
            f"https://apps.legislature.ky.gov/record/{yy}rs/passed_both_houses.html",
            parse_ky_passed,
        ),
    )


def _wv_feeds(today: date) -> tuple[tuple[str, str, Callable[[bytes, date], list[FloorHint]]], ...]:
    return (
        (
            "floor",
            f"https://www.wvlegislature.gov/Bill_Status/floor_activity.cfm"
            f"?year={today.year}&sessiontype=RS&btype=bill&orig=&step=",
            lambda body, _day: parse_wv_floor(body),
        ),
    )


FEEDS: tuple[FeedSpec, ...] = (
    FeedSpec("tx", "tx-tlo-passed", "America/Chicago", False, _tx_feeds),
    FeedSpec("de", "de-legis-passed", "America/New_York", False, _de_feeds),
    FeedSpec("ky", "ky-lrc-passed", "America/New_York", True, _ky_feeds),
    FeedSpec("wv", "wv-wvlegis-floor", "America/New_York", False, _wv_feeds),
)


def _lookup_bill(
    cur: Any, jid: str, bill_type: str, base_number: int, acted_on: date
) -> tuple[Any, str] | None:
    """Resolve bill in the session covering `acted_on` (never match removed or stale bills)."""
    cur.execute(
        "select b.id, b.identifier from core.bills b join core.sessions s on s.id = b.session_id"
        " where s.jurisdiction_id = %s and b.bill_type = %s and b.base_number = %s"
        " and b.removed_at is null"
        " and (s.start_date is null or s.start_date <= %s)"
        " and (s.end_date is null or s.end_date >= %s)"
        " order by s.start_date desc nulls last, b.first_seen_at desc limit 1 for update of b",
        (jid, bill_type, base_number, acted_on, acted_on - timedelta(days=60)),
    )
    found = cur.fetchone()
    return None if found is None else (found[0], found[1])


def apply_hints(
    conn: Any,
    jid: str,
    hints: list[FloorHint],
    raw_object_id: int | None,
    run_id: int,
    kind: RunKind,
    today: date,
) -> dict[str, int]:
    """Record each hint into core.early_actions and emit events for live recent news."""
    counts = {"changed": 0, "events": 0, "unknown_bill": 0}
    cur = conn.cursor()
    for item in hints:
        bill = _lookup_bill(cur, jid, item.bill_type, item.base_number, item.acted_on)
        if bill is None:
            counts["unknown_bill"] += 1
            continue
        bill_id, identifier = bill
        row = early.HintRow(
            bill_id=bill_id,
            identifier=identifier,
            source=item.source,
            chamber_id=item.chamber_id,
            acted_on=item.acted_on,
            family=item.family,
            prevailed=item.prevailed,
            yeas=None,
            nays=None,
            description=item.description,
            source_ref=item.source_ref,
        )
        live = kind == "live" and (today - item.acted_on) <= RECENT
        news = early.record_hint(cur, row, raw_object_id, run_id, live=live)
        counts["changed"] += 1
        if news is not None:
            dedupe_key, payload = news
            event = Event("action.added", dedupe_key, item.acted_on, payload)
            counts["events"] += record_events(cur, bill_id, [event], run_id)
    return counts


def run_feed(
    conn: Any,
    spec: FeedSpec,
    client: PoliteClient | None = None,
    store: RawStore | None = None,
    now: datetime | None = None,
) -> dict[str, int]:
    """Run one early-floor feed spec politely, archiving raw payloads before parsing."""
    jid = jurisdiction_id(BY_ABBR[spec.state])
    now = now or datetime.now(UTC)
    today = now.astimezone(ZoneInfo(spec.timezone)).date()
    cursor = load_cursor(conn, spec.source, jid).value
    hashes: dict[str, str] = dict(cursor.get("hashes") or {})
    ready: set[str] = set(cursor.get("ready") or hashes.keys())
    seen_bills: dict[str, list[str]] = {
        k: list(v) for k, v in (cursor.get("seen_bills") or {}).items()
    }
    # When each feed first answered without its content (K-899). Written only when a feed goes
    # down or comes back, so a quiet poll still writes nothing but its run row (rule 4).
    down_since: dict[str, str] = dict(cursor.get("down_since") or {})
    initial_state = (
        dict(hashes),
        set(ready),
        {k: list(v) for k, v in seen_bills.items()},
        dict(down_since),
    )

    feed_list = spec.feeds(today)
    all_ready = all(key in ready for key, _, _ in feed_list)
    run_kind: RunKind = "live" if all_ready else "backfill"
    run_id = start_run(conn, spec.source, jid, run_kind)
    client = client or PoliteClient(live_user_agent())
    store = store or raw_store()
    totals = {"changed": 0, "events": 0, "unknown_bill": 0, "unchanged": 0}
    errors: list[dict[str, str]] = []
    unavailable = 0
    try:
        for key, url, parser in feed_list:
            try:
                response = client.get(url)
                if response.status != 200:
                    raise OSError(f"HTTP {response.status}")
                digest = hashlib.sha256(response.body).hexdigest()
                if key in ready and hashes.get(key) == digest:
                    totals["unchanged"] += 1
                    down_since.pop(key, None)
                    continue
                at = datetime.now(UTC)
                part = RawPart("feed", url, at, response.status, response.media_type, response.body)
                raw = RawObject(RawRef(spec.source, url), (part,))
                raw_id = store_raw(conn, store, run_id, raw)["feed"]
                hints = parser(response.body, today)
                feed_kind: RunKind = "live" if key in ready else "backfill"
                if spec.cumulative:
                    prior = set(seen_bills.get(key) or [])
                    new_hints = [h for h in hints if f"{h.bill_type}:{h.base_number}" not in prior]
                    counts = apply_hints(conn, jid, new_hints, raw_id, run_id, feed_kind, today)
                    if counts["unknown_bill"] == 0:
                        seen_bills[key] = sorted(
                            prior | {f"{h.bill_type}:{h.base_number}" for h in hints}
                        )
                else:
                    counts = apply_hints(conn, jid, hints, raw_id, run_id, feed_kind, today)
                for k, v in counts.items():
                    totals[k] += v
                ready.add(key)
                down_since.pop(key, None)
                if counts["unknown_bill"] == 0:
                    hashes[key] = digest
                else:
                    hashes.pop(key, None)
                conn.commit()
            except (OSError, RobotsDisallowed, ValueError, ET.ParseError) as exc:
                conn.rollback()
                if isinstance(exc, FeedUnavailable):
                    since = down_since.setdefault(key, now.isoformat())
                    if now - datetime.fromisoformat(since) < UNAVAILABLE_GRACE:
                        unavailable += 1
                errors.append({"feed": key, "error": type(exc).__name__})
        new_state = (hashes, ready, seen_bills, down_since)
        if new_state != initial_state:
            payload: dict[str, Any] = {"hashes": hashes, "ready": sorted(ready)}
            if seen_bills:
                payload["seen_bills"] = seen_bills
            if down_since:
                payload["down_since"] = down_since
            save_cursor(conn, spec.source, jid, Cursor(payload))
            conn.commit()
        status = "succeeded" if not errors else ("partial" if totals["changed"] else "failed")
        if errors and unavailable == len(errors) < len(feed_list):
            # A feed the source served without (an HTML page) for under an hour, while another was
            # read (K-899). A longer outage, or both feeds down, still fails the run.
            status = "partial"
        finish_run(conn, run_id, status, totals, errors)
    except Exception:
        conn.rollback()
        finish_run(conn, run_id, "failed", totals, [{"error": "unexpected"}])
        raise
    return totals
