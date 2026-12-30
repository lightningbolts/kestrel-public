"""Run a K-04 backfill.

    python -m kestrel_ingest.backfill legislators
    python -m kestrel_ingest.backfill people --state wa
    python -m kestrel_ingest.backfill people-all
    python -m kestrel_ingest.backfill committees [--state ak ...]
    python -m kestrel_ingest.backfill congress-committees
    python -m kestrel_ingest.backfill retired-people [--state wv ...]
    python -m kestrel_ingest.backfill tiger-cd --year 2025 --congress 119
    python -m kestrel_ingest.backfill tiger-sld --year 2026 [--state wa ...]
    python -m kestrel_ingest.backfill nh-floterial
    python -m kestrel_ingest.backfill billstatus --congress 117 118 119
    python -m kestrel_ingest.backfill census-population [--state wa ...]
    python -m kestrel_ingest.backfill census-population-check --congress 119 [--state wa ...]
    python -m kestrel_ingest.backfill verify

Each command is one ingest.runs row with kind 'backfill'. It fetches (or, with --offline,
reuses the newest stored payload), stores every payload before parsing (rule 3), and writes
no events (rule 5). --fetch-only stores payloads and stops.

people-all runs `people` for every state, DC, and Puerto Rico in postal-code order, one run
each, and goes on past a state that fails; it exits 1 if any did. The worker runs it daily
(spec section 2, "Daily").

committees reads every state's committees and seats from one archive of openstates/people, and
congress-committees reads the congress-legislators committee files (K-171, decision 0264). Both
run after the people they seat: the worker runs each right after people-all and legislators.

retired-people reads every state's former members from the same archive's retired/ files, stores
their ended roles, and links each state's casts with no person by name (K-220, decision 0300).
The worker runs it on Sundays after committees.

Order matters once: districts before people (roles link to districts), and people before
BILLSTATUS (sponsors link to people by bioguide id). census-population sums 2020 census blocks
and their Census Bureau Vintage 2025 estimates into the districts already loaded, so it runs
after tiger-cd and tiger-sld, and again (--offline) after a new TIGER plan is loaded.
census-population-check compares the stored counts with the Census Bureau's own district tables
and writes nothing but its run log (decision 0084).
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Callable, Iterable, Iterator
from typing import Any

from kestrel_ingest.backfill import sources
from kestrel_ingest.backfill.db import connect
from kestrel_ingest.backfill.fetch import Fetcher
from kestrel_ingest.backfill.loader import Loader
from kestrel_ingest.backfill.rawstore import RawObject, default_store
from kestrel_ingest.backfill.runs import Run

Importer = Callable[[Any, Run, list[RawObject]], None]


def _run(
    args: argparse.Namespace,
    adapter: str,
    jurisdiction: str | None,
    urls: Callable[[Loader], Iterable[str]],
    importer: Importer,
    each: bool = False,
) -> int:
    """With `each`, every payload is imported as soon as it is fetched and then let go, so a
    run over large files never holds more than one in memory."""
    conn = connect(session=bool(getattr(importer, "needs_session", False)))
    store = default_store()
    run = Run(conn, adapter, "backfill", jurisdiction)
    conn.commit()
    status = None
    try:
        fetcher = None if args.offline else Fetcher()
        loader = Loader(conn, store, run, adapter, fetcher)
        if each:
            for u in urls(loader):
                raw = loader.get(u)
                if raw is not None and not args.fetch_only:
                    importer(conn, run, [raw])
        else:
            raws = [r for r in (loader.get(u) for u in urls(loader)) if r is not None]
            if not args.fetch_only:
                importer(conn, run, raws)
    except BaseException as err:
        conn.rollback()
        run.error("run", f"{type(err).__name__}: {err}")
        status = "failed"
        raise
    finally:
        run.finish(status)
        conn.commit()
        print(f"run {run.id} {adapter}: {dict(run.counts)} errors={len(run.errors)}")
        for e in run.errors[:20]:
            print(f"  {e['where']}: {e['message']}", file=sys.stderr)
        conn.close()
    return 0 if not run.errors else 1


def _listed(index_url: str, lister: Callable[[bytes], list[str]]) -> Callable[[Loader], list[str]]:
    def urls(loader: Loader) -> list[str]:
        index = loader.get(index_url)
        return lister(index.payload) if index else []

    return urls


def _people(args: argparse.Namespace, state: str) -> int:
    from kestrel_ingest.backfill.seed import BY_ABBR, jurisdiction_id
    from kestrel_ingest.people.openstates import importer_for

    listed: list[str] = []
    list_files = _listed(sources.people_listing_url(state), sources.people_file_urls)

    def people_urls(loader: Loader) -> list[str]:
        listed.extend(list_files(loader))
        return listed

    return _run(
        args,
        "openstates-people",
        jurisdiction_id(BY_ABBR[state]),
        people_urls,
        # The listing is the whole current legislature, so anyone missing from it left.
        importer_for(state, listing=listed),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m kestrel_ingest.backfill")
    parser.add_argument("--offline", action="store_true", help="reuse stored payloads")
    parser.add_argument("--fetch-only", action="store_true", help="store payloads, no import")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("legislators")
    p = sub.add_parser("people")
    p.add_argument("--state", default="wa")
    sub.add_parser("people-all")
    p = sub.add_parser("committees")
    p.add_argument("--state", action="append", help="postal code; default every state")
    sub.add_parser("congress-committees")
    p = sub.add_parser("retired-people")
    p.add_argument("--state", action="append", help="postal code; default every state")
    p = sub.add_parser("tiger-cd")
    p.add_argument("--year", type=int, required=True)
    p.add_argument("--congress", type=int, required=True)
    p = sub.add_parser("tiger-sld")
    p.add_argument("--year", type=int, required=True)
    p.add_argument("--state", action="append", help="postal code; default every state")
    sub.add_parser("nh-floterial")
    p = sub.add_parser("billstatus")
    p.add_argument("--congress", type=int, nargs="+", required=True)
    p = sub.add_parser("census-population")
    p.add_argument("--state", action="append", help="postal code; default every state")
    p = sub.add_parser("census-population-check")
    p.add_argument("--congress", type=int, default=119)
    p.add_argument("--state", action="append", help="postal code; default every state")
    sub.add_parser("verify")
    args = parser.parse_args(argv)

    if args.cmd == "verify":
        from kestrel_ingest.backfill.verify import main as verify

        return verify()

    if args.cmd == "legislators":
        from kestrel_ingest.congress.legislators import import_legislators

        return _run(
            args,
            "congress-legislators",
            None,
            lambda _: sources.legislators_urls(),
            import_legislators,
        )
    if args.cmd == "people":
        return _people(args, args.state.lower())
    if args.cmd == "committees":
        from kestrel_ingest.people.committees import ARCHIVE, importer

        wanted = {s.lower() for s in args.state} if args.state else None
        return _run(
            args, "openstates-people-committees", None, lambda _: [ARCHIVE], importer(states=wanted)
        )
    if args.cmd == "retired-people":
        from kestrel_ingest.people.retired import ARCHIVE
        from kestrel_ingest.people.retired import importer as retired_importer

        wanted = {s.lower() for s in args.state} if args.state else None
        return _run(
            args,
            "openstates-people-retired",
            None,
            lambda _: [ARCHIVE],
            retired_importer(states=wanted),
        )
    if args.cmd == "congress-committees":
        from kestrel_ingest.congress.committees import import_committees

        return _run(
            args,
            "congress-legislators-committees",
            None,
            lambda _: sources.legislators_committee_urls(),
            import_committees,
        )
    if args.cmd == "people-all":
        from kestrel_ingest.people.openstates import ARCHIVE, archive_importer

        return _run(
            args,
            "openstates-people",
            None,
            lambda _: [ARCHIVE],
            archive_importer(),
        )
    if args.cmd == "tiger-cd":
        from kestrel_ingest.districts.tiger import cd_importer

        return _run(
            args,
            "census-tiger",
            None,
            lambda _: sources.tiger_cd_urls(args.year, args.congress),
            cd_importer(args.congress),
        )
    if args.cmd == "tiger-sld":
        from kestrel_ingest.districts.tiger import import_sld

        states = {s.lower() for s in args.state} if args.state else None

        def sld_urls(loader: Loader) -> list[str]:
            out: list[str] = []
            for layer in ("sldu", "sldl"):
                index = loader.get(sources.tiger_sld_index(args.year, layer))
                if index:
                    out += sources.tiger_sld_urls(args.year, layer, index.payload, states)
            return out

        return _run(args, "census-tiger", None, sld_urls, import_sld)
    if args.cmd == "nh-floterial":
        from kestrel_ingest.districts.new_hampshire import import_floterial

        return _run(
            args,
            "nh-house-floterial",
            "nh",
            lambda _: sources.nh_floterial_urls(),
            import_floterial,
        )
    if args.cmd == "census-population":
        from kestrel_ingest.districts.blocks import BlockImporter
        from kestrel_ingest.districts.estimates import URLS as ESTIMATE_URLS

        wanted = {s.lower() for s in args.state} if args.state else None
        blocks = BlockImporter()

        def block_urls(loader: Loader) -> Iterator[str]:
            # Built from the fixed Census path, not scraped from the index (decision 0109).
            urls = [*ESTIMATE_URLS, *sources.census_pl_zip_urls(wanted)]
            yield from urls  # the Vintage 2025 estimates, before the state zips
            if not args.fetch_only:
                blocks.finish(loader.run, urls)  # every zip has been imported by now

        return _run(args, "census-population", None, block_urls, blocks, each=True)
    if args.cmd == "census-population-check":
        from kestrel_ingest.districts.population import check_population

        wanted = {s.lower() for s in args.state} if args.state else None
        return _run(
            args,
            "census-population-check",
            None,
            lambda _: sources.census_cd_zip_urls(args.congress, wanted),
            check_population,
            each=True,
        )
    if args.cmd == "billstatus":
        from kestrel_ingest.congress.store import import_billstatus

        return _run(
            args,
            "govinfo-billstatus",
            None,
            lambda _: [u for c in args.congress for u in sources.billstatus_urls(c)],
            import_billstatus,
        )
    return 2


if __name__ == "__main__":
    sys.exit(main())
