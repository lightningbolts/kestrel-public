"""Queue and run the map tile jobs: `python -m kestrel_ingest.maptiles` (infra/cron/crontab).

Needs KESTREL_NORMALIZER_DATABASE_URL (it reads core.districts and writes ingest.jobs), and either
the R2_* credentials or TILES_LOCAL_DIR. The bucket is R2_TILES_BUCKET, else kestrel-tiles. The
basemap job also needs KESTREL_BOT_DOMAIN and SCRAPER_CONTACT_EMAIL for its requests, and the
tippecanoe and pmtiles programs that infra/worker/bootstrap.sh installs.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from kestrel_ingest.db import connect
from kestrel_ingest.http import PoliteClient, live_user_agent
from kestrel_ingest.jobs import run_pending
from kestrel_ingest.maptiles.build import (
    LEASE,
    Context,
    LocalTileStore,
    R2TileStore,
    TileStore,
    handlers,
    now_utc,
    run_command,
    schedule,
)

# The production tiles bucket. Its name is not a secret, so the job needs no env change to find it.
DEFAULT_BUCKET = "kestrel-tiles"


def store_from_env(env: dict[str, str] | None = None) -> TileStore:
    env = dict(os.environ if env is None else env)
    local = env.get("TILES_LOCAL_DIR", "").strip()
    if local:
        return LocalTileStore(Path(local))
    from kestrel_ingest.backup.s3 import S3Bucket

    bucket = env.get("R2_TILES_BUCKET", "").strip() or DEFAULT_BUCKET
    endpoint = env.get("R2_ENDPOINT", "").strip() or (
        f"https://{env['R2_ACCOUNT_ID']}.r2.cloudflarestorage.com"
    )
    return R2TileStore(
        S3Bucket(
            endpoint,
            bucket,
            env["R2_ACCESS_KEY_ID"],
            env["R2_SECRET_ACCESS_KEY"],
            region=env.get("R2_REGION", "").strip() or "auto",
        )
    )


def _normalizer_url() -> str:
    url = os.environ.get("KESTREL_NORMALIZER_DATABASE_URL")
    if url:
        return url
    db = os.environ.get("KESTREL_DB_NAME", "kestrel")
    return f"postgres://kestrel_normalizer:kestrel_normalizer@localhost:5432/{db}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Queue and run the map tile jobs.")
    parser.add_argument("--no-schedule", action="store_true", help="only run queued jobs")
    args = parser.parse_args(argv)
    store = store_from_env()
    conn = connect(_normalizer_url())
    try:
        queued = [] if args.no_schedule else schedule(conn, store, now_utc())
        ctx = Context(conn, store, run_command, PoliteClient(live_user_agent()), now_utc)
        counts = run_pending(conn, handlers(ctx), lease=LEASE)
    finally:
        conn.close()
    print(f"map tiles: queued {queued}, ran {counts}")
    return 1 if counts.get("dead") else 0


if __name__ == "__main__":
    sys.exit(main())
