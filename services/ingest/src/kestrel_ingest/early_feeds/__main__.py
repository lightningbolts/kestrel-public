"""Run with python -m kestrel_ingest.early_feeds [--state tx|de|ky|wv]."""

from __future__ import annotations

import argparse
import json
import os
import sys
from contextlib import closing
from typing import Any

from kestrel_ingest import db

from .live import FEEDS, run_feed


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", choices=[f.state for f in FEEDS])
    args = parser.parse_args()
    selected = [f for f in FEEDS if args.state is None or f.state == args.state]
    url = os.getenv("KESTREL_NORMALIZER_DATABASE_URL") or os.environ["DATABASE_URL"]
    summary: dict[str, Any] = {}
    failed = False
    with closing(db.connect(url)) as conn:
        for spec in selected:
            try:
                summary[spec.source] = run_feed(conn, spec)
            except Exception as exc:
                failed = True
                summary[spec.source] = {"error": type(exc).__name__}
    print(json.dumps(summary))
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
