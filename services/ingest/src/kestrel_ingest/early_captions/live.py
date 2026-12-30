"""Runner for nationwide live chamber closed-caption early hints (K-876, decision 0781)."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime, timedelta
from typing import Any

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

from .discover import active_streams, invalidate_cached
from .parse import CaptionHint, extract_floor_hints, parse_hls_vtt_urls, parse_webvtt
from .registry import BY_CHAMBER, ChamberStream, configured_urls

SOURCE = "live-floor-captions"
RECENT = timedelta(days=2)


def _lookup_bill(
    cur: Any, jid: str, bill_type: str, base_number: int, acted_on: Any
) -> tuple[Any, str] | None:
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


def apply_caption_hints(
    conn: Any,
    hints: list[CaptionHint],
    raw_object_id: int | None,
    run_id: int,
    kind: RunKind,
    now: datetime,
) -> dict[str, int]:
    """Record live caption floor hints into core.early_actions and emit unofficial alerts."""
    counts = {"changed": 0, "events": 0, "unknown_bill": 0}
    cur = conn.cursor()
    for item in hints:
        bill = _lookup_bill(
            cur, item.jurisdiction_id, item.bill_type, item.base_number, item.acted_on
        )
        if bill is None:
            counts["unknown_bill"] += 1
            continue
        bill_id, identifier = bill
        row = early.HintRow(
            bill_id=bill_id,
            identifier=identifier,
            source=SOURCE,
            chamber_id=item.chamber_id,
            acted_on=item.acted_on,
            family=item.family,
            prevailed=item.prevailed,
            yeas=item.yeas,
            nays=item.nays,
            description=item.description,
            source_ref=item.source_ref,
        )
        live = kind == "live" and (now.date() - item.acted_on) <= RECENT
        news = early.record_hint(cur, row, raw_object_id, run_id, live=live)
        counts["changed"] += 1
        if news is not None:
            dedupe_key, payload = news
            payload["occurred_at"] = item.occurred_at.isoformat()
            event = Event("action.added", dedupe_key, item.acted_on, payload)
            counts["events"] += record_events(cur, bill_id, [event], run_id)
    return counts


def run_chamber(
    conn: Any,
    stream: ChamberStream,
    stream_url: str,
    client: PoliteClient | None = None,
    store: RawStore | None = None,
    now: datetime | None = None,
) -> dict[str, int]:
    """Fetch latest HLS/WebVTT captions for one chamber, archive raw, and emit floor hints."""
    now = now or datetime.now(UTC)
    cursor = load_cursor(conn, SOURCE, stream.jurisdiction_id).value
    ready: set[str] = set(cursor.get("ready") or [])
    hashes: dict[str, str] = dict(cursor.get("hashes") or {})
    initial_state = (set(ready), dict(hashes))
    kind: RunKind = "live" if stream.chamber_id in ready else "backfill"
    run_id = start_run(conn, SOURCE, stream.jurisdiction_id, kind)
    client = client or PoliteClient(live_user_agent())
    store = store or raw_store()
    totals = {"changed": 0, "events": 0, "unknown_bill": 0, "unchanged": 0}
    errors: list[dict[str, str]] = []
    try:
        response = client.get(stream_url)
        if response.status != 200:
            raise OSError(f"HTTP {response.status}")
        body = response.body
        stream_start = now
        if stream_url.endswith(".m3u8") or b"#EXTM3U" in body[:128]:
            prog_time, seg_urls = parse_hls_vtt_urls(body, stream_url)
            if prog_time is not None:
                stream_start = prog_time
            chunks: list[bytes] = []
            for seg_url in seg_urls[-6:]:
                seg = client.get(seg_url)
                if seg.status == 200:
                    chunks.append(seg.body)
            body = b"\n\n".join(chunks)
        digest = hashlib.sha256(body).hexdigest()
        if stream.chamber_id in ready and hashes.get(stream.chamber_id) == digest:
            totals["unchanged"] += 1
        else:
            at = datetime.now(UTC)
            part = RawPart("captions", stream_url, at, 200, "text/vtt", body)
            raw = RawObject(RawRef(SOURCE, stream_url), (part,))
            raw_id = store_raw(conn, store, run_id, raw)["captions"]
            cues = parse_webvtt(body)
            hints = extract_floor_hints(cues, stream, stream_start)
            counts = apply_caption_hints(conn, hints, raw_id, run_id, kind, now)
            for k, v in counts.items():
                totals[k] += v
            ready.add(stream.chamber_id)
            if counts["unknown_bill"] == 0:
                hashes[stream.chamber_id] = digest
            else:
                hashes.pop(stream.chamber_id, None)
            conn.commit()
    except (OSError, RobotsDisallowed, ValueError) as exc:
        conn.rollback()
        errors.append({"chamber": stream.chamber_id, "error": type(exc).__name__})
        invalidate_cached(stream.chamber_id)
    if (ready, hashes) != initial_state:
        save_cursor(
            conn, SOURCE, stream.jurisdiction_id, Cursor({"ready": sorted(ready), "hashes": hashes})
        )
        conn.commit()
    finish_run(conn, run_id, "succeeded" if not errors else "failed", totals, errors)
    return totals


def run_all(conn: Any, abbr: str | None = None) -> dict[str, Any]:
    """Run all active chamber caption streams (auto-discovered in-session + overrides)."""
    urls = active_streams(conn, configured_urls(), abbr=abbr)
    summary: dict[str, Any] = {}
    for cid, url in sorted(urls.items()):
        stream = BY_CHAMBER.get(cid)
        if stream is None:
            continue
        if abbr is not None and stream.abbr != abbr.lower():
            continue
        try:
            summary[cid] = run_chamber(conn, stream, url)
        except Exception as exc:
            summary[cid] = {"error": type(exc).__name__}
    return summary
