"""Read Washington PDC lobbying open data from data.wa.gov (K-245, decision 0329).

    python -m kestrel_ingest.lobbying.live [--dataset xhn7-64im] [--max-pages N]

One run reads three datasets in turn (employment registrations, employer totals, then the L-2
reports), page by page, oldest change first. Each page is stored with its ingest.raw_objects
row before it is parsed (rule 3). A row is written only when its content hash changed (rule 4).

The first run, with no cursor, reads every row and is a backfill run. Later runs read only rows
whose Socrata :updated_at is at or after the newest one seen, less an hour, so a daily run reads
a few pages.

Every current report's bill numbers are resolved against core.bills in the biennium of the
report's month, and core.lobby_bill_links is rewritten to match: after a backfill and once a day for
every report, and on a live read page by page, for what the page changed. A live page's rows, its
links and its `lobbying.reported` events commit together (K-1041, decision 0911), so a run that
stops half way leaves nothing owed: a page that committed is done, and the next run reads any
other again as new. A backfill records no event, so no run alerts on history (rule 5).
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Iterable
from datetime import datetime, timedelta
from functools import partial
from typing import Any, Protocol

from kestrel_ingest.backfill.rawstore import RawStore, record_raw
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.http import Response
from kestrel_ingest.identity import WA
from kestrel_ingest.lobbying import events, pdc, rollups, source_lock, store
from kestrel_ingest.lobbying.orgs import OrgMatcher
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.runs import load_cursor, save_cursor

OVERLAP = timedelta(hours=1)


class Client(Protocol):
    def get(self, url: str, *, accept_gzip: bool = False) -> Response: ...


def _since(stamp: str | None) -> str | None:
    if not stamp:
        return None
    at = datetime.fromisoformat(stamp.replace("Z", "+00:00")) - OVERLAP
    return at.strftime("%Y-%m-%dT%H:%M:%S")


class Touched:
    """What a live page changed (K-1041): the (org, month) pairs whose bill links must be rebuilt,
    the registrations whose reports may need their employer, the bills its new reports name (each
    with the report's key; an amendment's are not new), and the reports it replaced."""

    def __init__(self) -> None:
        self.pairs: store.Pairs = set()
        self.registrations: set[int] = set()
        self.named: set[tuple[str, int]] = set()
        self.replaced: set[str] = set()


def _row(
    cur: Any, run: Run, matcher: OrgMatcher, dataset: str, row: dict[str, Any], raw_id: int,
    touched: Touched | None = None,
) -> None:  # fmt: skip
    """Registrations resolve each employer to an org; a report row takes its employer and org
    from the registration it names (decision 0329)."""
    if dataset == pdc.EMPLOYMENTS:
        e = pdc.parse_employment(row)
        org = matcher.resolve(e.employer_pdc_id, e.employer_name_raw)
        outcome = store.upsert_employment(cur, e, org, raw_id, run.id)
        run.counts[f"employments_{outcome}"] += 1
        if touched is not None and outcome != "unchanged":
            touched.registrations.add(e.registration_id)
    elif dataset == pdc.EMPLOYERS:
        y = pdc.parse_employer(row)
        org = matcher.resolve(y.employer_pdc_id, y.employer_name_raw)
        run.counts[f"employers_{store.upsert_employer(cur, y, org, raw_id, run.id)}"] += 1
    else:
        parsed = pdc.parse_report(row)
        if parsed is None:
            run.counts["reports_superseded"] += 1
            return
        keep: list[str] = []
        # A stored report whose funding source is now keyed another way is not a new report.
        known = touched is not None and store.report_stored(
            cur, parsed.filer_pdc_id, parsed.period_start, parsed.report_id
        )
        for rep in parsed.sources:
            org = None
            owner = store.registration(cur, rep.registration_id)
            if owner:
                rep.employer_pdc_id, org = owner
            elif not rep.own_funds:
                run.counts["report_rows_no_registration"] += 1
            outcome = store.upsert_report(
                cur, rep, org, raw_id, run.id, backfill=run.is_backfill,
                pairs=touched.pairs if touched else None,
            )  # fmt: skip
            run.counts[f"report_rows_{outcome}"] += 1
            if touched is not None and outcome == "added" and not (parsed.amends or known):
                touched.named.update((rep.source_key, n) for n in rep.bill_numbers)
            elif touched is not None and outcome in ("added", "changed"):
                touched.replaced.add(rep.source_key)
            if outcome != "older":
                keep.append(rep.source_key)
        if keep:
            run.counts["report_rows_removed"] += store.remove_dropped(
                cur, parsed.filer_pdc_id, parsed.period_start, keep, parsed.report_id, run.id,
                touched.pairs if touched else None,
            )  # fmt: skip
        run.counts["reports"] += 1


def _finish_page(cur: Any, run: Run, touched: Touched) -> None:
    """The rest of a live page's transaction: the employers of the reports its registrations name,
    the links of the pairs it touched, and the events of its new reports (K-1041)."""
    if touched.registrations:
        run.counts.update(store.attach_registrations(cur, touched.pairs, touched.registrations))
    if touched.pairs:
        run.counts.update(store.link_bills(cur, run.id, touched.pairs))
    if touched.named:
        found = [
            events.Named(bill_id=b, org_id=o, org_name=name, kind="report", url=url)
            for b, o, name, url in store.first_named(cur, touched.named, touched.replaced)
        ]
        run.counts.update(events.record_lobbying(cur, found, "pdc", run.id))


def load_dataset(
    conn: Any,
    run: Run,
    client: Client,
    raw_store: RawStore,
    matcher: OrgMatcher,
    dataset: str,
    since: str | None,
    limit: int,
    max_pages: int | None = None,
) -> tuple[bool, str | None]:
    """Read one dataset's rows changed at or after `since` (all rows when None). Returns
    whether every page was read, and the newest :updated_at seen. A live page commits once, with
    its links and events; a failure in any of them undoes the page and ends the run."""
    newest: str | None = None
    offset, pages = 0, 0
    cur = conn.cursor()
    while True:
        url = pdc.page_url(dataset, since, offset, limit)
        try:
            resp = client.get(url, accept_gzip=True)
        except Exception as err:  # the cursor stays put; the next run reads this page again
            run.error(url, f"{type(err).__name__}: {err}")
            return False, newest
        raw = record_raw(
            conn, raw_store, run.id, pdc.SOURCE, url, resp.body, resp.status, resp.media_type
        )
        conn.commit()  # stored before it is parsed (rule 3)
        run.counts["pages"] += 1
        if resp.status != 200:
            run.error(url, f"HTTP {resp.status}")
            return False, newest
        try:
            rows = pdc.decode(resp.body)
        except ValueError as err:
            run.error(url, str(err))
            return False, newest
        touched = None if run.is_backfill else Touched()

        def write(row: dict[str, Any], tried: list[int]) -> None:
            if tried:
                matcher.cache.clear()  # the rollback may have undone an org it cached
            tried.append(1)
            _row(cur, run, matcher, dataset, row, raw.id, touched)  # noqa: B023

        for row in rows:
            stamp = row.get(":updated_at")
            if stamp and (newest is None or stamp > newest):
                newest = stamp
            # Tried again after a deadlock: a report skipped for one would lose its alert.
            if not run.attempt(f"{dataset} {row.get('id')}", partial(write, row, [])):
                matcher.cache.clear()
        if touched is not None:
            _finish_page(cur, run, touched)
        conn.commit()
        pages += 1
        if len(rows) < limit:
            return True, newest
        if max_pages is not None and pages >= max_pages:
            return False, newest
        offset += limit


FULL_EVERY = timedelta(hours=20)  # the full relink, a repair, runs once a day
FULL_CURSOR = "wa-pdc-links"  # ingest.cursors: full_at, the last full relink


def _full_due(cur: Any) -> bool:
    cur.execute(
        "select cursor->>'full_at' from ingest.cursors where adapter = %s and jurisdiction_id = %s",
        (FULL_CURSOR, WA),
    )
    row = cur.fetchone()
    if not row or not row[0]:
        return True
    cur.execute("select %s::timestamptz < now() - %s::interval", (row[0], FULL_EVERY))
    return bool(cur.fetchone()[0])


def _full_done(cur: Any) -> None:
    cur.execute(
        "insert into ingest.cursors (adapter, jurisdiction_id, cursor)"
        " values (%s, %s, jsonb_build_object('full_at', now()))"
        " on conflict (adapter, jurisdiction_id) do update"
        " set cursor = ingest.cursors.cursor || excluded.cursor, updated_at = now()",
        (FULL_CURSOR, WA),
    )


def run_once(
    conn: Any,
    client: Client,
    raw_store: RawStore,
    *,
    datasets: Iterable[str] = pdc.DATASETS,
    max_pages: int | None = None,
    floor: str | None = None,
    page_size: int | None = None,
    full: bool | None = None,
) -> Run:
    """One read of the datasets. A dataset with no cursor yet is read in full, or from `floor`
    (a Socrata :updated_at, for a partial first load); the run is then a backfill.

    A live page rebuilds the bill links of the (org, month) pairs it touched (K-1041). A backfill,
    `full=True`, or a run more than FULL_EVERY after the last full pass then rebuilds every link and
    looks at every report's registration: the daily repair, which also links reports whose bills
    were stored after them. Only a new report, never a relink, records lobbying.reported."""
    cursor = load_cursor(conn, pdc.SOURCE, WA)
    seen: dict[str, Any] = dict(cursor.value.get("datasets", {}))
    datasets = list(datasets)
    kind = "live" if all(d in seen for d in datasets) else "backfill"
    # A live page commits whole; a backfill, which owes no event, every 200 rows.
    run = Run(conn, pdc.SOURCE, kind, WA, commit_every=200 if kind == "backfill" else None)
    conn.commit()
    status = None
    try:
        matcher = OrgMatcher(conn.cursor())
        for dataset in datasets:
            since = _since(seen.get(dataset)) if dataset in seen else floor
            limit = page_size or pdc.PAGE_SIZE[dataset]
            done, newest = load_dataset(
                conn, run, client, raw_store, matcher, dataset, since, limit, max_pages
            )
            if done and newest:
                seen[dataset] = newest
                save_cursor(conn, pdc.SOURCE, WA, Cursor({**cursor.value, "datasets": seen}))
            elif not done:
                status = "partial"
        run.counts.update(matcher.counts)
        cur = conn.cursor()
        whole = run.is_backfill or bool(full) or (full is None and _full_due(cur))
        if whole:
            run.counts.update(store.attach_registrations(cur))
            run.counts.update(store.link_bills(cur, None if run.is_backfill else run.id))
            _full_done(cur)
            run.counts["full_relink"] = 1
        conn.commit()
        if whole:
            for name, value in store.link_rates(cur).items():  # totals, not increments
                run.counts[name] = value
            conn.commit()
    except BaseException as err:
        conn.rollback()
        run.error("run", f"{type(err).__name__}: {err}")
        status = "failed"
        if not isinstance(err, Exception):
            raise
    finally:
        run.finish(status)
        conn.commit()
    return run


def wrote(run: Run) -> bool:
    """Whether a run changed anything the lobbying pages show."""
    return any(
        v and (k.endswith(("_added", "_changed", "_relinked", "_attached", "_removed"))
               or k in ("bill_links_written", "bill_links_dropped"))
        for k, v in run.counts.items()
    )  # fmt: skip


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m kestrel_ingest.lobbying.live")
    parser.add_argument("--dataset", action="append", choices=pdc.DATASETS)
    parser.add_argument("--max-pages", type=int, help="stop each dataset after N pages")
    parser.add_argument("--since", help="a first load reads rows changed from this time only")
    args = parser.parse_args(list(argv) if argv is not None else None)

    with source_lock.daily(pdc.SOURCE):
        worst = _read(args)
    # The public pages read rollups, not these rows (K-939, decision 0840). The source is free
    # meanwhile: a rollup reads the database, not data.wa.gov.
    rollups.refresh_quietly(source=(WA, pdc.SOURCE))
    return worst


def _read(args: argparse.Namespace) -> int:
    from kestrel_ingest.backfill.db import connect
    from kestrel_ingest.backfill.rawstore import default_store
    from kestrel_ingest.http import PoliteClient, live_user_agent

    conn = connect()
    try:
        run = run_once(
            conn,
            PoliteClient(live_user_agent()),
            default_store(),
            datasets=args.dataset or pdc.DATASETS,
            max_pages=args.max_pages,
            floor=args.since,
            full=True,  # the daily run: every dataset, and the full relink as a repair
        )
        print(
            f"run {run.id} {pdc.SOURCE} ({run.kind}): {dict(run.counts)} errors={len(run.errors)}"
        )
        for e in run.errors[:20]:
            print(f"  {e['where']}: {e['message']}", file=sys.stderr)
        return 1 if run.errors else 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
