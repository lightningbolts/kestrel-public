"""CLI: python -m kestrel_ingest.early_captions [--state CA] [--fixture f.vtt --chamber id]."""

from __future__ import annotations

import argparse
import json
import os
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from kestrel_ingest import db

from .live import run_all
from .parse import extract_floor_hints, parse_webvtt
from .registry import BY_CHAMBER, CHAMBER_STREAMS


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", help="Two-letter jurisdiction abbreviation (e.g. CA, OH, US)")
    parser.add_argument("--list", action="store_true", help="List all 53 jurisdictions / chambers")
    parser.add_argument("--fixture", type=Path, help="Parse a local WebVTT file offline")
    parser.add_argument("--chamber", help="Chamber id for --fixture (e.g. ca-lower, oh-upper)")
    args = parser.parse_args()
    if args.list:
        print(
            json.dumps(
                [
                    {
                        "chamber_id": c.chamber_id,
                        "jurisdiction_id": c.jurisdiction_id,
                        "platform": c.platform,
                        "portal_url": c.portal_url,
                    }
                    for c in CHAMBER_STREAMS
                ],
                indent=2,
            )
        )
        return
    if args.fixture:
        if not args.chamber or args.chamber not in BY_CHAMBER:
            parser.error("--fixture requires a valid --chamber (e.g. ca-lower)")
        cues = parse_webvtt(args.fixture.read_bytes())
        hints = extract_floor_hints(cues, BY_CHAMBER[args.chamber], datetime.now(UTC))
        print(
            json.dumps(
                [
                    {
                        "chamber_id": h.chamber_id,
                        "bill": f"{h.bill_type} {h.base_number}",
                        "family": h.family,
                        "prevailed": h.prevailed,
                        "yeas": h.yeas,
                        "nays": h.nays,
                        "occurred_at": h.occurred_at.isoformat(),
                        "description": h.description,
                    }
                    for h in hints
                ],
                indent=2,
            )
        )
        return
    url = os.getenv("KESTREL_NORMALIZER_DATABASE_URL") or os.environ["DATABASE_URL"]
    with closing(db.connect(url)) as conn:
        print(json.dumps(run_all(conn, args.state)))


if __name__ == "__main__":
    main()
