"""Agency rules (K-938, K-942, decisions 0839 and 0843).

    python -m kestrel_ingest.rules wac [--backfill] [--titles 16,173] [--chapters 16-104]
                                       [--force] [--dry-run]
    python -m kestrel_ingest.rules wsr [--backfill] [--since YEAR] [--issues 26-24]
                                       [--force] [--dry-run]
    python -m kestrel_ingest.rules fr [--backfill] [--since YEAR|DATE] [--force] [--dry-run]
    python -m kestrel_ingest.rules cfr [--backfill] [--since YEAR|DATE] [--titles 3]
                                        [--force] [--dry-run]

`wac` walks the Washington Administrative Code's listings and reads every file whose listing
stamp changed. `wsr` reads the agency table, then each issue of the State Register for this year
(and last year in January), or every year from --since (or every year listed, with --backfill),
and reads every filing whose stamp changed. `fr` queries the Federal Register by date window
and reads the full text of new or changed rule documents; without --backfill it reads the last
7 days, and --backfill starts at the 118th Congress (2023-01-03). `cfr` reads the eCFR bulk
root and fetches only changed titles from govinfo. No run writes rule events for history
(rule 5): a `wac` run is a backfill until one whole walk has finished without an error, a `wsr`
run with --backfill or --since is one, and a register year writes events only after it was read
in full once; a first `fr` or `cfr` run is silent until one complete run finishes. --dry-run
reads the listings only and counts the files a run would fetch.

    python -m kestrel_ingest.rules va-vac|va-register|ia-iac|ia-bulletin|il-admin|la-lac|
        la-register [--backfill] [--since DATE] [--titles 1] [--chapters 10] [--issues N]
        [--force] [--dry-run]

The state rules (K-973, decision 0870; `states.py`). None is scheduled.

    python -m kestrel_ingest.rules counts

Counts the filings that change each part of every code into core.rule_activity (K-1233). Every
other run does this for its own code when it ends, so this is for the first fill and for repair.
"""

from __future__ import annotations

import argparse
import sys
from typing import Any

from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.identity import WA
from kestrel_ingest.rules import load, states, store, us_cfr, us_fr, wa_wac, wa_wsr

COUNTS = "rule-counts"


def _split(value: str | None) -> set[str] | None:
    return {v.strip() for v in value.split(",") if v.strip()} if value else None


def _count(conn: Any, run: Run, codes: list[str]) -> None:
    """The filing counts the Rules pages are shaded by, one commit per code. A count that fails is
    logged and leaves the last one in place; the rules just loaded are already committed."""
    for code in codes:
        with run.item(f"counts:{code}"):
            for key, n in store.refresh_activity(conn, code).items():
                run.counts[key] += n
        conn.commit()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m kestrel_ingest.rules")
    parser.add_argument("source", choices=("wac", "wsr", "fr", "cfr", "counts", *states.SOURCES))
    parser.add_argument("--backfill", action="store_true", help="write no events")
    parser.add_argument("--since", type=str, help="first year or date to read")
    parser.add_argument("--dry-run", action="store_true", help="read listings only")
    parser.add_argument("--force", action="store_true", help="read every file again")
    parser.add_argument("--titles", help="wac/cfr: titles to read, comma separated")
    parser.add_argument("--chapters", help="wac: chapters to read, comma separated")
    parser.add_argument("--issues", help="wsr: issues to read, comma separated")
    args = parser.parse_args(argv)

    from kestrel_ingest.backfill.db import connect
    from kestrel_ingest.backfill.rawstore import default_store
    from kestrel_ingest.http import PoliteClient, live_user_agent

    client = PoliteClient(live_user_agent(), timeout=120.0)
    conn = connect()
    if args.source == "counts":
        adapter = COUNTS
        jurisdiction = None
        kind = "backfill"
        codes = store.rule_codes(conn)
    elif args.source in states.SOURCES:
        adapter = args.source
        codes = [states.SOURCES[adapter].code.code]
        jurisdiction = states.SOURCES[adapter].code.jurisdiction_id
        since = us_fr.parse_since(args.since) if args.since is not None else None
        kind = states.kind(conn, adapter, args.backfill, since)
    elif args.source == "wac":
        adapter = wa_wac.ADAPTER
        codes = [wa_wac.CODE]
        jurisdiction = WA
        # A backfill until a whole walk has finished once without an error (rule 5).
        kind = load.wac_kind(conn, backfill=args.backfill)
    elif args.source == "wsr":
        adapter = wa_wsr.ADAPTER
        codes = [wa_wac.CODE]
        jurisdiction = WA
        # Past years are history. A year never fully read stays silent inside the load too.
        kind = "backfill" if args.backfill or args.since is not None else "live"
    elif args.source == "fr":
        adapter = us_fr.ADAPTER
        codes = [us_cfr.CODE]
        jurisdiction = load.US
        since = us_fr.parse_since(args.since) if args.since is not None else None
        kind = load.fr_kind(conn, backfill=args.backfill, since=since)
    else:
        adapter = us_cfr.ADAPTER
        codes = [us_cfr.CODE]
        jurisdiction = load.US
        since = us_fr.parse_since(args.since) if args.since is not None else None
        kind = load.cfr_kind(conn, backfill=args.backfill, since=since)
    run = Run(conn, adapter, kind, jurisdiction)
    conn.commit()
    get = load.LiveGetter(conn, default_store(), run, adapter, client)
    status = None
    try:
        if args.source == "counts":
            pass
        elif args.source in states.SOURCES:
            states.run_source(
                conn,
                run,
                get,
                states.last_modified(run, client),
                adapter,
                since=since,
                titles=_split(args.titles),
                chapters=_split(args.chapters),
                issues=_split(args.issues),
                force=args.force,
                dry_run=args.dry_run,
            )
        elif args.source == "wac":
            load.load_wac(
                conn,
                run,
                get,
                titles=_split(args.titles),
                chapters=_split(args.chapters),
                force=args.force,
                dry_run=args.dry_run,
            )
        elif args.source == "wsr":
            load.load_wsr(
                conn,
                run,
                get,
                since=int(args.since) if args.since is not None else None,
                issues=_split(args.issues),
                all_years=args.backfill,
                force=args.force,
                dry_run=args.dry_run,
            )
        elif args.source == "fr":
            load.load_fr(
                conn,
                run,
                get,
                since=us_fr.parse_since(args.since) if args.since is not None else None,
                force=args.force,
                dry_run=args.dry_run,
            )
        else:
            load.load_cfr(
                conn,
                run,
                get,
                since=us_fr.parse_since(args.since) if args.since is not None else None,
                titles=_split(args.titles),
                force=args.force,
                dry_run=args.dry_run,
            )
        if args.dry_run:
            conn.rollback()
        else:
            conn.commit()
            _count(conn, run, codes)
    except BaseException as err:
        conn.rollback()
        run.error("run", f"{type(err).__name__}: {err}")
        status = "failed"
        if not isinstance(err, Exception):
            raise
    finally:
        run.finish(status)
        conn.commit()
        print(f"run {run.id} {adapter} ({run.kind}): {dict(run.counts)} errors={len(run.errors)}")
        for e in run.errors[:20]:
            print(f"  {e['where']}: {e['message']}", file=sys.stderr)
        conn.close()
    return 1 if run.errors else 0


if __name__ == "__main__":
    sys.exit(main())
