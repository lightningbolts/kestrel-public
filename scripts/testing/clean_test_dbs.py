"""Drop the scratch databases that test runs left in the local Postgres (`make clean-test-dbs`).

1. The databases in the ledgers of test runs that exited without dropping them (scratch_db.py).
   Neither step forces a drop, and both honor --prefix.
2. Every other database named like a scratch copy (scratch_db.SCRATCH_NAME) that nobody is
   connected to. These come from a run killed while a test still held its database, or from
   before the ledger existed. The drops do not force, so a database a running test connects to
   in the meantime survives.

It never drops a template, a database without a scratch suffix (kestrel, kestrel_k175,
kestrel_k49_bench), or one with a connection. Decision 0271.
"""

from __future__ import annotations

import argparse
import sys

from scripts.testing import scratch_db


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--dry-run", action="store_true", help="list the leftovers, drop nothing")
    p.add_argument("--prefix", default="", help="only databases whose name starts with this")
    args = p.parse_args(argv)

    if args.dry_run:
        names = scratch_db.leftovers(args.prefix)
        for name in names:
            print(name)
        print(f"{len(names)} scratch databases would be dropped", file=sys.stderr)
        return 0

    orphans = scratch_db.drop_orphans(args.prefix)
    dropped, skipped = scratch_db.drop_leftovers(args.prefix)
    for name in skipped:
        print(f"skipped (in use): {name}", file=sys.stderr)
    print(f"dropped {len(orphans) + len(dropped)} scratch databases", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
