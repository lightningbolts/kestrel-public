"""Database backups. Settings come from the environment (job.config_from_env, .env.example).

    python -m kestrel_ingest.backup              # the nightly run: dump, upload, prune
    python -m kestrel_ingest.backup list         # the stored dumps, oldest first
    python -m kestrel_ingest.backup fetch OUT [--key KEY]
                                                 # download the newest dump (or KEY) to OUT
                                                 # and check its SHA-256

Restoring is a manual step; see docs/decisions/0011-k14-backups.md.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from kestrel_ingest.backup.job import BackupError, config_from_env, fetch, latest_key, run_backup
from kestrel_ingest.backup.s3 import S3Error


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m kestrel_ingest.backup")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("run", help="dump, upload, and prune (the default)")
    sub.add_parser("list", help="list the stored dumps")
    p_fetch = sub.add_parser("fetch", help="download a dump")
    p_fetch.add_argument("out", type=Path)
    p_fetch.add_argument("--key", help="the object key (default: the newest dump)")
    args = parser.parse_args(argv)
    try:
        cfg = config_from_env()
        if args.command == "list":
            for stored in cfg.bucket.list(cfg.prefix):
                print(stored)
        elif args.command == "fetch":
            wanted: str | None = args.key or latest_key(cfg)
            if not wanted:
                print(f"no {cfg.scope} dumps under {cfg.prefix}", file=sys.stderr)
                return 1
            fetch(cfg, wanted, args.out)
            print(f"fetched {wanted} to {args.out}")
        else:
            result = run_backup(cfg)
            print(f"stored {result.key} ({result.size} bytes, sha256 {result.sha256})")
            for key in result.deleted:
                print(f"deleted {key} (older than {cfg.retention_days} days)")
    except (BackupError, S3Error) as err:
        print(f"backup failed: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
