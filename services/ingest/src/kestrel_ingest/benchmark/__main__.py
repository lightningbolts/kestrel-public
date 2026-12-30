"""Run with python -m kestrel_ingest.benchmark."""

import argparse
import json
import os
from contextlib import closing, nullcontext
from datetime import UTC, datetime, timedelta
from pathlib import Path

from kestrel_ingest import db
from kestrel_ingest.fast.live import raw_store

from .collect import collect, record
from .feeds import instant
from .probe import checks, jurisdiction, poll, replay
from .report import markdown, report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    c = commands.add_parser("collect")
    c.add_argument("--since", type=instant)
    c.add_argument("--days", type=int, help="Rolling window in days before now")
    c.add_argument("--read-raw", action="store_true", help="Read archived R2/local payloads")
    r = commands.add_parser("report")
    r.add_argument("--since", type=instant)
    r.add_argument("--until", type=instant)
    r.add_argument("--days", type=int, help="Rolling window in days before until")
    r.add_argument("--event-type")
    r.add_argument("--save", action="store_true")
    r.add_argument("--format", choices=["markdown", "json"], default="markdown")
    rf = commands.add_parser("refresh")
    rf.add_argument("--collect-days", type=int, default=14)
    rf.add_argument("--report-days", type=int, default=30)
    rf.add_argument("--read-raw", action="store_true", help="Read archived R2/local payloads")
    t = commands.add_parser("record-ground-truth")
    group = t.add_mutually_exclusive_group(required=True)
    group.add_argument("--file", type=Path)
    group.add_argument("--event-id", type=int)
    group.add_argument("--sample-key")
    t.add_argument("--occurred-at", type=instant)
    p = commands.add_parser("probe")
    p.add_argument("--jurisdiction", type=jurisdiction)
    p.add_argument("--source")
    p.add_argument("--url")
    p.add_argument("--every", type=int, help="Repeat every N seconds (minimum 10)")
    p.add_argument("--hours", type=float, help="Stop after N hours (for 1-hour cron loops)")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--fixture", type=Path, action="append")
    p.add_argument("--at", type=instant)
    args = parser.parse_args()
    dry = args.command == "probe" and args.dry_run
    if args.command == "probe" and (args.fixture or args.url) and not args.jurisdiction:
        parser.error("--fixture and --url require --jurisdiction")
    if args.command == "record-ground-truth" and not args.file and not args.occurred_at:
        parser.error("--occurred-at is required for a single observation")
    with (
        nullcontext()
        if dry
        else closing(
            db.connect(os.getenv("KESTREL_INGEST_DATABASE_URL") or os.environ["DATABASE_URL"])
        ) as conn
    ):
        match args.command:
            case "collect":
                since = args.since
                if since is None and args.days is not None:
                    since = datetime.now(UTC) - timedelta(days=args.days)
                print(collect(conn, since, raw_store() if args.read_raw else None))
            case "record-ground-truth":
                if args.file:
                    with args.file.open() as lines:
                        for line in lines:
                            row = json.loads(line)
                            key = row.get("sample_key") or f"event:{row['event_id']}"
                            record(conn, key, instant(row["occurred_at"]))
                else:
                    record(conn, args.sample_key or f"event:{args.event_id}", args.occurred_at)
                assert conn is not None
                conn.commit()
            case "probe":
                selected = checks(args.jurisdiction, args.source, args.url)
                if args.fixture:
                    source = args.source or (selected[0].source if selected else "openstates")
                    replay(
                        conn,
                        args.jurisdiction,
                        source,
                        args.url or "fixture:",
                        args.fixture,
                        args.at,
                    )
                else:
                    poll(conn, selected, args.every, args.hours)
            case "refresh":
                now = datetime.now(UTC)
                collected = collect(
                    conn,
                    now - timedelta(days=args.collect_days),
                    raw_store() if args.read_raw else None,
                )
                result = report(conn, now - timedelta(days=args.report_days), now, None, save=True)
                print(json.dumps({"collected": collected, "samples": result["overall"]["samples"]}))
            case "report":
                until = args.until or datetime.now(UTC)
                since = args.since
                if since is None and args.days is not None:
                    since = until - timedelta(days=args.days)
                result = report(conn, since, until, args.event_type, args.save)
                print(
                    markdown(result) if args.format == "markdown" else json.dumps(result, indent=2)
                )


if __name__ == "__main__":
    main()
