"""Turn a `lag_probe` JSONL into the per-jurisdiction lag report (K-760, decision 0725).

    python -m kestrel_ingest.fast.lag_report --log PATH [--log PATH ...] \
        --out docs/reports/source-lag-<yyyy-mm>.md

For each source it reads, by read-only SQL, the first `ingest.raw_objects.fetched_at` after each
change the probe saw (through `ingest.runs.adapter`) and the first `core.bill_events.detected_at`
from that run or a later one of the same source. It prints one Markdown table per jurisdiction:
the check kind, requests and bytes per unchanged check, the changes seen, the median and p90 of
source time to probe, probe to our fetch, and our fetch to event, changes per active day, and
whether changes came in bursts. The tier says what the probe measured:

1. the source posts within 60 s of its own timestamp, and our polling is most of the delay;
2. our polling is most of the delay, and a cheap check exists;
3. no cheap check, or the source's own delay is larger than our poll interval.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from kestrel_ingest.fast import live as fast
from kestrel_ingest.fast.lag_checks import NONE, check_for
from kestrel_ingest.fast.lag_probe import read_only
from kestrel_ingest.fast.registry import idle_every

# Poll intervals the probe does not take from the registry (decision 0015, section 2).
POLL_OVERRIDES = {
    "govinfo-billstatus": timedelta(minutes=10),
    "us-votes": timedelta(minutes=15),
}
BURST = timedelta(minutes=5)  # two changes this close are one burst


@dataclass
class Change:
    at: datetime
    source: str
    url: str
    source_time: datetime | None
    fetched: datetime | None = None
    event: datetime | None = None


def poll_interval(source: str) -> timedelta:
    return POLL_OVERRIDES.get(source, idle_every(source))


def _when(raw: str | None) -> datetime | None:
    if not raw:
        return None
    try:
        found = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    return found if found.tzinfo is not None else found.replace(tzinfo=UTC)


def read_log(paths: Iterable[str | Path]) -> list[dict[str, Any]]:
    lines = []
    for path in paths:
        with Path(path).open(encoding="utf-8") as f:
            for raw in f:
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    line = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(line, dict) and line.get("t") and line.get("source"):
                    lines.append(line)
    lines.sort(key=lambda line: line["t"])
    return lines


def percentiles(values: list[float], *points: int) -> list[float | None]:
    """Nearest-rank percentiles (p90 of ten values is the ninth)."""
    if not values:
        return [None for _ in points]
    ordered = sorted(values)
    out: list[float | None] = []
    for point in points:
        if point == 50 and len(ordered) % 2 == 0:
            middle = len(ordered) // 2
            out.append((ordered[middle - 1] + ordered[middle]) / 2)
            continue
        rank = max(1, math.ceil(point / 100 * len(ordered)))
        out.append(ordered[min(rank, len(ordered)) - 1])
    return out


def first_fetch(conn: Any, source: str, after: datetime) -> tuple[datetime, datetime] | None:
    """The first fetch after `after` and its run's start, so the event lookup can stay with
    that run or a later one of the same source."""
    cur = conn.cursor()
    cur.execute(
        "select ro.fetched_at, r.started_at from ingest.raw_objects ro"
        " join ingest.runs r on r.id = ro.run_id"
        " where r.adapter = %s and ro.fetched_at >= %s"
        " order by ro.fetched_at asc limit 1",
        (source, after),
    )
    row = cur.fetchone()
    return None if row is None or row[0] is None else (row[0], row[1])


def first_event(conn: Any, source: str, run_started: datetime, after: datetime) -> datetime | None:
    """The first event from the run that fetched or a later one of the same source."""
    cur = conn.cursor()
    cur.execute(
        "select min(be.detected_at) from core.bill_events be"
        " join ingest.runs r on r.id = be.run_id"
        " where r.adapter = %s and r.started_at >= %s and be.detected_at >= %s",
        (source, run_started, after),
    )
    row = cur.fetchone()
    return None if row is None or row[0] is None else row[0]


def changes_of(lines: list[dict[str, Any]], conn: Any | None) -> list[Change]:
    changes = []
    for line in lines:
        if not line.get("changed"):
            continue
        at = _when(line["t"])
        if at is None:
            continue
        change = Change(
            at, str(line["source"]), str(line.get("url") or ""), _when(line.get("source_time"))
        )
        if conn is not None:
            found = first_fetch(conn, change.source, at)
            if found is not None:
                change.fetched, run_started = found
                change.event = first_event(conn, change.source, run_started, change.fetched)
        changes.append(change)
    return changes


def _seconds(a: datetime | None, b: datetime | None) -> float | None:
    if a is None or b is None:
        return None
    return (b - a).total_seconds()


def _mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def tier(source: str, changes: list[Change]) -> int:
    check = check_for(source)
    if check is None or check.kind == NONE:
        return 3
    source_delay = percentiles(
        [s for c in changes if (s := _seconds(c.source_time, c.at)) is not None], 50
    )[0]
    poll_delay = percentiles(
        [s for c in changes if (s := _seconds(c.at, c.fetched)) is not None], 50
    )[0]
    interval = poll_interval(source).total_seconds()
    if source_delay is not None and source_delay > interval:
        return 3
    if (
        source_delay is not None
        and source_delay <= 60
        and poll_delay is not None
        and poll_delay >= source_delay
    ):
        found = 1
    elif poll_delay is not None and (source_delay is None or poll_delay >= source_delay):
        found = 2
    else:
        found = 3
    # A file too large to poll every probe interval cannot be tier 1 whatever the delay.
    if check.min_every is not None and check.min_every >= 300 and found < 2:
        return 2
    return found


def summary(source: str, lines: list[dict[str, Any]], conn: Any | None) -> dict[str, Any]:
    check = check_for(source)
    own = [line for line in lines if line.get("source") == source]
    # A 304 is an unchanged check too, and its zero bytes belong in the mean.
    unchanged = [
        line for line in own if not line.get("changed") and line.get("status") in (200, 304)
    ]
    changes = changes_of(own, conn)
    source_spans = [s for c in changes if (s := _seconds(c.source_time, c.at)) is not None]
    poll_spans = [s for c in changes if (s := _seconds(c.at, c.fetched)) is not None]
    event_spans = [s for c in changes if (s := _seconds(c.fetched, c.event)) is not None]
    days = len({c.at.date() for c in changes})
    bursts = any((b.at - a.at) <= BURST for a, b in zip(changes, changes[1:], strict=False))
    requests = 0
    if check is not None:
        requests = len(check.urls) or (1 if check.build else 0)
    return {
        "source": source,
        "jurisdiction_id": check.jurisdiction_id if check else "",
        "kind": check.kind if check else NONE,
        "requests": requests,
        "min_every": check.min_every if check else None,
        "note": check.note if check else "",
        "bytes": _mean([float(line.get("bytes") or 0) for line in unchanged]),
        "changes": len(changes),
        "source_med": percentiles(source_spans, 50)[0],
        "source_p90": percentiles(source_spans, 90)[0],
        "poll_med": percentiles(poll_spans, 50)[0],
        "poll_p90": percentiles(poll_spans, 90)[0],
        "event_med": percentiles(event_spans, 50)[0],
        "event_p90": percentiles(event_spans, 90)[0],
        "per_day": len(changes) / days if days else None,
        "bursts": bursts,
        "tier": tier(source, changes),
    }


def _fmt(value: float | None, digits: int = 0) -> str:
    if value is None:
        return "-"
    return f"{value:.{digits}f}"


def _duration(value: float | None) -> str:
    if value is None:
        return "-"
    if value < 120:
        return f"{value:.0f} s"
    if value < 7200:
        return f"{value / 60:.1f} min"
    return f"{value / 3600:.1f} h"


def render(rows: list[dict[str, Any]], month: str) -> str:
    out = [
        f"# Source lag probe, {month}",
        "",
        "Measured by `python -m kestrel_ingest.fast.lag_probe` (K-760, decision 0725). Each row is",
        "one source's cheap change check. *Source to probe* is the source's own timestamp to the",
        "probe seeing the change; *probe to fetch* is when our next real fetch of that source",
        "stored a raw object; *fetch to event* is when the first `core.bill_events` row appeared.",
        "A dash means the log did not supply that measurement. *Min every* is the check's own",
        "floor; a dash means the probe's `--every`. A large file with no stable validator is",
        "capped at tier 2. The tier follows decision 0725.",
        "",
    ]
    by_jurisdiction: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        by_jurisdiction.setdefault(row["jurisdiction_id"], []).append(row)
    for jurisdiction in sorted(by_jurisdiction):
        out += [
            f"## {jurisdiction or 'unknown jurisdiction'}",
            "",
            "| Source | Check | Requests/check | Bytes/check | Min every | Changes | "
            "Source→probe | Probe→fetch | Fetch→event | Changes/active day | Bursts | Tier | "
            "Note |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
        for row in sorted(by_jurisdiction[jurisdiction], key=lambda r: r["source"]):
            floor = f"{row['min_every']} s" if row["min_every"] else "-"
            out.append(
                f"| {row['source']} | {row['kind']} | {row['requests']} | "
                f"{_fmt(row['bytes'])} | {floor} | {row['changes']} | "
                f"{_duration(row['source_med'])} / {_duration(row['source_p90'])} | "
                f"{_duration(row['poll_med'])} / {_duration(row['poll_p90'])} | "
                f"{_duration(row['event_med'])} / {_duration(row['event_p90'])} | "
                f"{_fmt(row['per_day'], 1)} | {'yes' if row['bursts'] else 'no'} | "
                f"{row['tier']} | {row['note']} |"
            )
        out.append("")
    out += [
        "Medians and p90 are from the changes the probe saw; a source with no change has none.",
        "",
    ]
    return "\n".join(out)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="python -m kestrel_ingest.fast.lag_report")
    parser.add_argument("--log", action="append", required=True, help="a probe JSONL")
    parser.add_argument("--out", required=True, help="the Markdown report")
    args = parser.parse_args(argv)
    lines = read_log(args.log)
    if not lines:
        print("no probe lines", file=sys.stderr)
        return 1
    first = _when(lines[0]["t"]) or datetime.now(UTC)
    month = f"{first:%Y-%m}"
    conn = read_only(fast.normalizer_url())
    try:
        rows = [
            summary(source, lines, conn) for source in sorted({line["source"] for line in lines})
        ]
    finally:
        conn.close()
    path = Path(args.out)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render(rows, month), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
