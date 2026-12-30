"""Run one ingestion health check (K-13, decision 0019).

    python -m kestrel_ingest.health

Cron runs it every 5 minutes on the worker server through infra/worker/run.sh.

* Connects as kestrel_ingest (KESTREL_INGEST_DATABASE_URL; locally the kestrel_ingest role on
  KESTREL_DB_NAME).
* Requires at least one channel (decision 0804). Invalid settings still allow snapshots.
* HEALTH_PAGE_URL, else APP_URL + /health, is the link in each notice.
* HEALTH_DAILY_DOWNLOAD_LIMIT_GB is the daily download limit, 5 when unset (decision 0921).

Exits 1 when a notice could not be sent, so the cron log shows it; the next check retries it.
Exits 1 too while any source is behind its freshness target or failing (decision 0303), and
names each one on stderr, so a stale source fails the job loudly at every check until it
recovers, with or without an alert channel.
"""

from __future__ import annotations

import os
import sys
from datetime import UTC, datetime

from kestrel_ingest.db import connect
from kestrel_ingest.health.check import run_check
from kestrel_ingest.health.downloads import download_limit
from kestrel_ingest.health.notify import alert_settings


def _url() -> str:
    url = os.environ.get("KESTREL_INGEST_DATABASE_URL")
    if url:
        return url
    db = os.environ.get("KESTREL_DB_NAME", "kestrel")
    return f"postgres://kestrel_ingest:kestrel_ingest@localhost:5432/{db}"


def health_url() -> str:
    explicit = os.environ.get("HEALTH_PAGE_URL", "").strip()
    if explicit:
        return explicit
    app = os.environ.get("APP_URL", "").strip().rstrip("/")
    return f"{app}/health" if app else ""


def main() -> int:
    try:
        channels, delivery = alert_settings()
    except ValueError as error:
        print(f"health: {error}", file=sys.stderr)
        channels, delivery = [], "first"
    conn = connect(_url())
    alerting: list[str] = []
    try:
        counts = run_check(
            conn,
            channels,
            datetime.now(UTC),
            health_url(),
            alerting,
            delivery,
            download_limit(),
        )
    finally:
        conn.close()
    print(f"health check: {counts}")
    if alerting:
        print(f"health: {len(alerting)} behind target or failing:", file=sys.stderr)
        for line in alerting:
            print(f"  {line}", file=sys.stderr)
    return 1 if not channels or counts.get("send_failed") or alerting else 0


if __name__ == "__main__":
    sys.exit(main())
