"""Read the executive order lists and new orders' text (K-60, decision 0071).

    python -m kestrel_ingest.orders federal [--text-limit N] [--offline]
    python -m kestrel_ingest.orders wa
    python -m kestrel_ingest.orders <state>
    (state: ne, nj, mt, sd, mo, ny, nc, va, wi, pr, al, ak, ar, ca, ct, hi, az, de, fl, ga,
    mi, ia, la, md, nv, nm, sc, ut, vt, wv)
    python -m kestrel_ingest.orders all

Each source is one ingest.runs row (kind 'live'). A run reads the whole list (the Federal
Register in pages of 1,000, Washington in pages of 25, the other states to the end of their
pager, year menu, or page-per-year list, or on one page each), stores every payload with its
ingest.raw_objects row before parsing (rule 3), and writes an order only when its content hash
changed (rule 4). Then it reads the full text of up to --text-limit orders whose text is due,
newest first (default 200), at 1 request per second per host. The worker runs `all` daily; the
first run after deploy is `all --text-limit 5000`, which reads every order's text once.
--offline re-parses the newest stored payloads with no fetch.
"""

from __future__ import annotations

import argparse
import sys
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from kestrel_ingest.backfill.rawstore import RawObject
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.backfill.seed import US, ensure_state, ensure_us
from kestrel_ingest.orders import (
    ak,
    al,
    ar,
    az,
    ca,
    ct,
    de,
    federal,
    fl,
    ga,
    hi,
    ia,
    la,
    md,
    mi,
    mo,
    mt,
    nc,
    ne,
    nj,
    nm,
    nv,
    ny,
    pr,
    sc,
    sd,
    sources,
    store,
    ut,
    va,
    vt,
    wa,
    wi,
    wv,
)
from kestrel_ingest.orders.pdf import parse_pdf
from kestrel_ingest.orders.snapshot import ListPage, OrderSnap

WA = "ocd-jurisdiction/country:us/state:wa/government"
NE = "ocd-jurisdiction/country:us/state:ne/government"
NJ = "ocd-jurisdiction/country:us/state:nj/government"
MT = "ocd-jurisdiction/country:us/state:mt/government"
SD = "ocd-jurisdiction/country:us/state:sd/government"
IA = "ocd-jurisdiction/country:us/state:ia/government"
LA = "ocd-jurisdiction/country:us/state:la/government"
MD = "ocd-jurisdiction/country:us/state:md/government"
NV = "ocd-jurisdiction/country:us/state:nv/government"
NM = "ocd-jurisdiction/country:us/state:nm/government"
CT = "ocd-jurisdiction/country:us/state:ct/government"
HI = "ocd-jurisdiction/country:us/state:hi/government"
AZ = "ocd-jurisdiction/country:us/state:az/government"
DE = "ocd-jurisdiction/country:us/state:de/government"
FL = "ocd-jurisdiction/country:us/state:fl/government"
GA = "ocd-jurisdiction/country:us/state:ga/government"
MI = "ocd-jurisdiction/country:us/state:mi/government"
PR = "ocd-jurisdiction/country:us/territory:pr/government"
AL = "ocd-jurisdiction/country:us/state:al/government"
AK = "ocd-jurisdiction/country:us/state:ak/government"
AR = "ocd-jurisdiction/country:us/state:ar/government"
CA = "ocd-jurisdiction/country:us/state:ca/government"
MO = "ocd-jurisdiction/country:us/state:mo/government"
NY = "ocd-jurisdiction/country:us/state:ny/government"
NC = "ocd-jurisdiction/country:us/state:nc/government"
VA = "ocd-jurisdiction/country:us/state:va/government"
WI = "ocd-jurisdiction/country:us/state:wi/government"
SC = "ocd-jurisdiction/country:us/state:sc/government"
UT = "ocd-jurisdiction/country:us/state:ut/government"
VT = "ocd-jurisdiction/country:us/state:vt/government"
WV = "ocd-jurisdiction/country:us/state:wv/government"
DEFAULT_TEXT_LIMIT = 200
# A guard against a pager that never ends: about 2,000 federal orders, 1,500 Washington orders,
# Maryland's three pages, Nevada's four years, and New Mexico's two lists.
# A guard against a pager that never ends: about 2,000 federal orders, 1,500 Washington orders,
# 230 Connecticut orders (23 pages), and 22 Hawaii orders (3 pages).
# A guard against a pager that never ends: about 2,000 federal orders, 1,500 Washington orders,
# and, for the paged state lists, Florida's 86 pages of every year (decision 0604).
MAX_FEDERAL_PAGES = 5
MAX_WA_PAGES = 60
MAX_CT_PAGES = 40
MAX_HI_PAGES = 20
MAX_STATE_PAGES = 120


Get = Callable[[str], RawObject | None]


def _load_page(
    conn: Any,
    run: Run,
    jurisdiction_id: str,
    raw: RawObject,
    page: ListPage,
    seen: set[str] | None = None,
) -> None:
    for where, message in page.errors:
        run.error(where, message)
    for reason, rows in page.skipped.items():
        run.counts["skipped_" + reason] += rows
    batch = []
    for order in page.orders:
        # A source can list one number twice (Alaska's AO 345 has two posts). The table keys by
        # number, so keep the first row and count the repeat, rather than rewriting it each run.
        if seen is not None and order.number in seen:
            run.counts["skipped_duplicate"] += 1
            continue
        if seen is not None:
            seen.add(order.number)
        batch.append(order)
    existing = store.preload_existing(conn, jurisdiction_id, [o.number for o in batch])
    for order in batch:
        ex = existing.get(order.number)
        if ex is not None:
            fields: dict[str, Any] = asdict(order)
            fields["full_text"] = ex[2] if ex[1] == order.text_url else None
            if store.content_hash(fields) == ex[0]:
                run.counts["unchanged"] += 1
                continue
        with run.item(order.number):
            run.counts[store.upsert(conn, jurisdiction_id, order, raw.id, run.id)] += 1
    run.counts["listed"] += len(batch)


def _texts(
    conn: Any,
    run: Run,
    get: Get,
    jurisdiction_id: str,
    parse: Callable[[bytes], str | None],
    limit: int,
) -> None:
    for order_id, url in store.due_texts(conn, jurisdiction_id, limit):
        raw = get(url)
        if raw is None:
            continue  # the getter logged why; the text stays due
        with run.item(url):
            text = parse(raw.payload)
            run.counts["text_" + store.set_text(conn, order_id, text, run.id)] += 1
            if text is None:
                run.counts["text_none"] += 1


def load_federal(
    conn: Any,
    run: Run,
    get: Get,
    *,
    text_limit: int = DEFAULT_TEXT_LIMIT,
    first_url: str | None = None,
    max_pages: int = MAX_FEDERAL_PAGES,
) -> None:
    """`first_url` and `max_pages` let a test read a recorded list of a few small pages."""
    ensure_us(conn)
    url: str | None = first_url or sources.federal_list_url()
    for _ in range(max_pages):
        if url is None:
            break
        raw = get(url)
        if raw is None:
            raise RuntimeError(f"no payload for {url}")
        page = federal.parse_list(raw.payload)
        _load_page(conn, run, US, raw, page)
        url = page.next_url
    _texts(conn, run, get, US, federal.parse_text, text_limit)


def load_wa(
    conn: Any,
    run: Run,
    get: Get,
    *,
    text_limit: int = DEFAULT_TEXT_LIMIT,
    pages: Iterable[int] | None = None,
) -> None:
    """Page 0 tells how many pages there are; `pages` overrides the rest (tests)."""
    ensure_state(conn, "wa")
    first_url = sources.wa_list_url(0)
    raw = get(first_url)
    if raw is None:
        raise RuntimeError(f"no payload for {first_url}")
    first = wa.parse_list(raw.payload, first_url)
    _load_page(conn, run, WA, raw, first)
    rest = range(1, min(first.last_page, MAX_WA_PAGES) + 1) if pages is None else pages
    for n in rest:
        url = sources.wa_list_url(n)
        raw = get(url)
        if raw is None:
            continue
        _load_page(conn, run, WA, raw, wa.parse_list(raw.payload, url))
    _texts(conn, run, get, WA, wa.parse_pdf, text_limit)


def _load_state(
    conn: Any,
    run: Run,
    get: Get,
    abbr: str,
    jurisdiction_id: str,
    url: str,
    parse: Callable[[bytes, str], ListPage],
    *,
    text_limit: int = DEFAULT_TEXT_LIMIT,
    text: Callable[[bytes], str | None] = parse_pdf,
    max_pages: int = MAX_STATE_PAGES,
    delay: float = 0.0,
) -> None:
    """A state list, following its pager to the end, then the text of its orders that is due.

    Batch 1's lists end after one page (`next_url` stays None). Batch 4's lists page; a missing
    later page ends the walk without failing the run, and `delay` honors a site's crawl delay
    (K-568, decision 0606).
    """
    ensure_state(conn, abbr)
    first = True
    seen: set[str] = set()
    for _ in range(max_pages):
        raw = get(url) if url else None
        if raw is None:
            if first:
                raise RuntimeError(f"no payload for {url}")
            break  # a later page the getter could not read; the pages already read stand
        first = False
        page = parse(raw.payload, url)
        _load_page(conn, run, jurisdiction_id, raw, page, seen)
        if page.next_url is None:
            break
        if delay:
            time.sleep(delay)
        url = page.next_url
    _texts(conn, run, get, jurisdiction_id, text, text_limit)


def _load_linked_pages(
    conn: Any,
    run: Run,
    get: Get,
    abbr: str,
    jurisdiction_id: str,
    first_url: str,
    parse: Callable[[bytes, str], ListPage],
    text: Callable[[bytes], str | None],
    *,
    text_limit: int = DEFAULT_TEXT_LIMIT,
    max_pages: int = MAX_STATE_PAGES,
    dedupe: bool = False,
) -> None:
    """A state list that carries its own next page link, read to the end (K-570).

    `dedupe` keeps the first card of a number the list repeats (Maryland sometimes lists the same
    order twice); the later copy would otherwise alternate the stored row on every run.
    """
    ensure_state(conn, abbr)
    url: str | None = first_url
    seen: set[str] = set()
    numbers: set[str] = set()
    while url and url not in seen and len(seen) < max_pages:
        seen.add(url)
        raw = get(url)
        if raw is None:
            if len(seen) == 1:
                raise RuntimeError(f"no payload for {url}")
            break
        page = parse(raw.payload, url)
        if dedupe:
            kept = []
            for order in page.orders:
                if order.number in numbers:
                    run.counts["skipped_duplicate"] += 1
                    continue
                numbers.add(order.number)
                kept.append(order)
            page.orders = kept
        _load_page(conn, run, jurisdiction_id, raw, page)
        url = page.next_url
    _texts(conn, run, get, jurisdiction_id, text, text_limit)


def _load_detail_state(
    conn: Any,
    run: Run,
    get: Get,
    abbr: str,
    jurisdiction_id: str,
    first_url: str,
    parse: Callable[[bytes, str], Any],
    text: Callable[[bytes], str | None],
    parse_date: Callable[[str | None], Any],
    make_snap: Callable[[Any, Any], OrderSnap],
    *,
    text_limit: int = DEFAULT_TEXT_LIMIT,
    max_pages: int = MAX_STATE_PAGES,
    first_number: str | None = None,
    limit: int | None = None,
) -> None:
    """A state list with no date, whose document is read once per new order for its date.

    Louisiana, Nevada, and New Mexico print no signed date on the list (K-570, decision 0608).
    A stored order reuses its date, so later runs read only new documents. A document with no
    text or no date is skipped as `no_date`, never a failed run.
    """
    ensure_state(conn, abbr)
    url: str | None = first_url
    seen: set[str] = set()
    remaining = limit
    started = first_number is None
    while url and url not in seen and len(seen) < max_pages:
        seen.add(url)
        raw = get(url)
        if raw is None:
            if len(seen) == 1:
                raise RuntimeError(f"no payload for {url}")
            break
        page = parse(raw.payload, url)
        rows = page.rows if hasattr(page, "rows") else page.orders
        for where, message in page.errors:
            run.error(where, message)
        for reason, count in page.skipped.items():
            run.counts["skipped_" + reason] += count
        for row in rows:
            if not started:
                if row.number == first_number:
                    started = True
                else:
                    continue
            if remaining is not None:
                if remaining <= 0:
                    break
                remaining -= 1
            # The document is fetched before the item opens: get() commits its raw payload
            # first (AGENTS.md rule 3), which would end the item's savepoint (K-590).
            signed, document = _prefetch(conn, get, jurisdiction_id, row)
            if signed is not None or document is not None:
                with run.item(row.number):
                    _load_detail_row(
                        conn,
                        run,
                        jurisdiction_id,
                        row,
                        raw.id,
                        signed,
                        document,
                        text,
                        parse_date,
                        make_snap,
                    )
            run.counts["listed"] += 1
        if remaining == 0:
            break
        url = page.next_url
    _texts(conn, run, get, jurisdiction_id, text, text_limit)


def _prefetch(conn: Any, get: Get, jurisdiction_id: str, row: Any) -> tuple[Any, Any]:
    """A row's stored signed date, or else its fetched document (None, None when the fetch
    failed: the getter logged why and the row is not stored).

    Call it before the row's `run.item`: the live getter commits the raw payload before any
    parsing (AGENTS.md rule 3), and a commit inside an item ends its savepoint, so the item's
    release failed and the whole run with it (K-590, decision 0619).
    """
    signed = store.stored_signed_on(conn, jurisdiction_id, row.number)
    if signed is not None:
        return signed, None
    return None, get(row.text_url)


def _load_detail_row(
    conn: Any,
    run: Run,
    jurisdiction_id: str,
    row: Any,
    raw_id: int,
    signed: Any,
    document: Any,
    text: Callable[[bytes], str | None],
    parse_date: Callable[[str | None], Any],
    make_snap: Callable[[Any, Any], OrderSnap],
) -> None:
    """One row whose date comes from its own document: the stored date, else the fetched
    document's (`_prefetch`)."""
    body: str | None = None
    if signed is None:
        body = text(document.payload)
        signed = parse_date(body)
        if signed is None:
            run.counts["skipped_no_date"] += 1
            return
    run.counts[store.upsert(conn, jurisdiction_id, make_snap(row, signed), raw_id, run.id)] += 1
    if body is not None:
        order_id = store.order_id(conn, jurisdiction_id, row.number)
        if order_id is not None:
            run.counts["text_" + store.set_text(conn, order_id, body, run.id)] += 1


def _load_counted_pages(
    conn: Any,
    run: Run,
    get: Get,
    abbr: str,
    jurisdiction_id: str,
    first_url: str,
    url_for_page: Callable[[int], str],
    parse: Callable[[bytes, str], ListPage],
    max_pages: int,
    *,
    pages: Iterable[int] | None = None,
    text_limit: int = DEFAULT_TEXT_LIMIT,
) -> None:
    """A paged state list: the first page says how many there are (K-569). `pages` overrides
    the rest, so a test can replay a handful of recorded pages."""
    ensure_state(conn, abbr)
    raw = get(first_url)
    if raw is None:
        raise RuntimeError(f"no payload for {first_url}")
    first = parse(raw.payload, first_url)
    _load_page(conn, run, jurisdiction_id, raw, first)
    rest = range(2, min(first.last_page, max_pages) + 1) if pages is None else pages
    for n in rest:
        url = url_for_page(n)
        raw = get(url)
        if raw is None:
            continue
        _load_page(conn, run, jurisdiction_id, raw, parse(raw.payload, url))
    _texts(conn, run, get, jurisdiction_id, parse_pdf, text_limit)


def load_ne(conn: Any, run: Run, get: Get, *, text_limit: int = DEFAULT_TEXT_LIMIT) -> None:
    _load_state(conn, run, get, "ne", NE, sources.NE_LIST, ne.parse_list, text_limit=text_limit)


def load_nj(conn: Any, run: Run, get: Get, *, text_limit: int = DEFAULT_TEXT_LIMIT) -> None:
    _load_state(conn, run, get, "nj", NJ, sources.NJ_LIST, nj.parse_list, text_limit=text_limit)


def load_mt(conn: Any, run: Run, get: Get, *, text_limit: int = DEFAULT_TEXT_LIMIT) -> None:
    _load_state(conn, run, get, "mt", MT, sources.MT_LIST, mt.parse_list, text_limit=text_limit)


def load_sd(conn: Any, run: Run, get: Get, *, text_limit: int = DEFAULT_TEXT_LIMIT) -> None:
    _load_state(conn, run, get, "sd", SD, sources.SD_LIST, sd.parse_list, text_limit=text_limit)


def load_ia(conn: Any, run: Run, get: Get, *, text_limit: int = DEFAULT_TEXT_LIMIT) -> None:
    _load_state(
        conn,
        run,
        get,
        "ia",
        IA,
        sources.IA_LIST,
        ia.parse_list,
        text_limit=text_limit,
        text=ia.parse_text,
    )


def load_la(
    conn: Any,
    run: Run,
    get: Get,
    *,
    text_limit: int = DEFAULT_TEXT_LIMIT,
    first_number: str | None = None,
    limit: int | None = None,
) -> None:
    """Louisiana's current-year list; a new order's document gives the date and the text."""
    _load_detail_state(
        conn,
        run,
        get,
        "la",
        LA,
        sources.LA_LIST,
        la.parse_list,
        la.parse_text,
        la.parse_date,
        la.snap,
        text_limit=text_limit,
        first_number=first_number,
        limit=limit,
    )


def load_md(
    conn: Any,
    run: Run,
    get: Get,
    *,
    text_limit: int = DEFAULT_TEXT_LIMIT,
    max_pages: int = MAX_STATE_PAGES,
) -> None:
    _load_linked_pages(
        conn,
        run,
        get,
        "md",
        MD,
        sources.MD_LIST,
        md.parse_list,
        parse_pdf,
        text_limit=text_limit,
        max_pages=max_pages,
        dedupe=True,
    )


def load_nv(
    conn: Any,
    run: Run,
    get: Get,
    *,
    text_limit: int = DEFAULT_TEXT_LIMIT,
    max_pages: int = MAX_STATE_PAGES,
    first_number: str | None = None,
    limit: int | None = None,
    today: date | None = None,
) -> None:
    def one(url: str) -> None:
        _load_detail_state(
            conn,
            run,
            get,
            "nv",
            NV,
            url,
            nv.parse_list,
            nv.parse_text,
            nv.parse_date,
            nv.snap,
            text_limit=text_limit,
            max_pages=max_pages,
            first_number=first_number,
            limit=limit,
        )

    _each_year(run, sources.nv_list, one, today or _local_today("America/Los_Angeles"))


def load_nm(
    conn: Any,
    run: Run,
    get: Get,
    *,
    text_limit: int = DEFAULT_TEXT_LIMIT,
    max_pages: int = MAX_STATE_PAGES,
    first_number: str | None = None,
    limit: int | None = None,
) -> None:
    _load_detail_state(
        conn,
        run,
        get,
        "nm",
        NM,
        sources.NM_LIST,
        nm.parse_list,
        nm.parse_pdf,
        nm.parse_date,
        nm.snap,
        text_limit=text_limit,
        max_pages=max_pages,
        first_number=first_number,
        limit=limit,
    )


def load_ct(
    conn: Any,
    run: Run,
    get: Get,
    *,
    text_limit: int = DEFAULT_TEXT_LIMIT,
    pages: Iterable[int] | None = None,
) -> None:
    _load_counted_pages(
        conn,
        run,
        get,
        "ct",
        CT,
        sources.ct_list_url(1),
        sources.ct_list_url,
        ct.parse_list,
        MAX_CT_PAGES,
        pages=pages,
        text_limit=text_limit,
    )


def load_hi(
    conn: Any,
    run: Run,
    get: Get,
    *,
    text_limit: int = DEFAULT_TEXT_LIMIT,
    pages: Iterable[int] | None = None,
) -> None:
    _load_counted_pages(
        conn,
        run,
        get,
        "hi",
        HI,
        sources.hi_list_url(1),
        sources.hi_list_url,
        hi.parse_list,
        MAX_HI_PAGES,
        pages=pages,
        text_limit=text_limit,
    )


def _load_paged(
    conn: Any,
    run: Run,
    get: Get,
    abbr: str,
    jurisdiction_id: str,
    first_url: str,
    parse: Callable[[bytes, str], ListPage],
    text: Callable[[bytes], str | None],
    *,
    text_limit: int = DEFAULT_TEXT_LIMIT,
    max_pages: int = MAX_STATE_PAGES,
) -> None:
    """A state list that pages, read from the first page to the last (K-566)."""
    ensure_state(conn, abbr)
    url: str | None = first_url
    seen: set[str] = set()
    for _ in range(max_pages):
        if not url or url in seen:
            break
        raw = get(url)
        if raw is None:
            raise RuntimeError(f"no payload for {url}")
        page = parse(raw.payload, url)
        _load_page(conn, run, jurisdiction_id, raw, page)
        seen.add(url)
        url = page.next_url
    _texts(conn, run, get, jurisdiction_id, text, text_limit)


def load_az(
    conn: Any,
    run: Run,
    get: Get,
    *,
    text_limit: int = DEFAULT_TEXT_LIMIT,
    max_pages: int = MAX_STATE_PAGES,
    first_url: str | None = None,
) -> None:
    _load_paged(
        conn,
        run,
        get,
        "az",
        AZ,
        first_url or sources.AZ_LIST,
        az.parse_list,
        az.parse_text,
        text_limit=text_limit,
        max_pages=max_pages,
    )


def load_de(
    conn: Any,
    run: Run,
    get: Get,
    *,
    text_limit: int = DEFAULT_TEXT_LIMIT,
    max_pages: int = MAX_STATE_PAGES,
    first_url: str | None = None,
) -> None:
    _load_paged(
        conn,
        run,
        get,
        "de",
        DE,
        first_url or sources.DE_LIST,
        de.parse_list,
        parse_pdf,
        text_limit=text_limit,
        max_pages=max_pages,
    )


def load_fl(
    conn: Any,
    run: Run,
    get: Get,
    *,
    text_limit: int = DEFAULT_TEXT_LIMIT,
    max_pages: int = MAX_STATE_PAGES,
    first_url: str | None = None,
) -> None:
    _load_paged(
        conn,
        run,
        get,
        "fl",
        FL,
        first_url or sources.FL_LIST,
        fl.parse_list,
        parse_pdf,
        text_limit=text_limit,
        max_pages=max_pages,
    )


def load_ga(
    conn: Any,
    run: Run,
    get: Get,
    *,
    text_limit: int = DEFAULT_TEXT_LIMIT,
    max_pages: int = MAX_STATE_PAGES,
    first_url: str | None = None,
    today: date | None = None,
) -> None:
    def one(url: str) -> None:
        _load_paged(
            conn,
            run,
            get,
            "ga",
            GA,
            url,
            ga.parse_list,
            parse_pdf,
            text_limit=text_limit,
            max_pages=max_pages,
        )

    if first_url:
        one(first_url)
        return
    _each_year(run, sources.ga_list, one, today or _local_today("America/New_York"))


def _local_today(zone: str) -> date:
    return datetime.now(ZoneInfo(zone)).date()


def _each_year(
    run: Run, url_for: Callable[[int], str], load: Callable[[str], None], today: date
) -> None:
    """Load each year page `sources.list_years` names. In January this year's page may not be
    published yet; its absence is counted, not an error (K-685)."""
    years = sources.list_years(today)
    for year in years:
        try:
            load(url_for(year))
        except RuntimeError as err:
            if year == today.year and len(years) > 1 and "no payload" in str(err):
                run.counts["year_page_missing"] += 1
                continue
            raise


def _load_mi_row(conn: Any, run: Run, row: mi.MiRow, raw_id: int, signed: Any, pdf: Any) -> None:
    """One Michigan row: the stored date, else the fetched PDF's date and text (`_prefetch`)."""
    text: str | None = None
    if signed is None:
        text = mi.parse_pdf(pdf.payload)
        signed = mi.parse_date(text)
        if signed is None:
            run.counts["skipped_no_date"] += 1
            return
    run.counts[store.upsert(conn, MI, mi.snap(row, signed), raw_id, run.id)] += 1
    if text is not None:
        order_id = store.order_id(conn, MI, row.number)
        if order_id is not None:
            run.counts["text_" + store.set_text(conn, order_id, text, run.id)] += 1


def load_mi(
    conn: Any,
    run: Run,
    get: Get,
    *,
    text_limit: int = DEFAULT_TEXT_LIMIT,
    max_pages: int = MAX_STATE_PAGES,
    first_url: str | None = None,
    limit: int | None = None,
) -> None:
    """Michigan's year pages, then the text of its orders that is due (K-566).

    The list has no date column, so a new order's PDF is read once to learn its date; a stored
    order reuses the date it already has. `limit` caps the rows loaded, for a test.
    """
    ensure_state(conn, "mi")
    url: str | None = first_url or sources.MI_LIST
    seen: set[str] = set()
    remaining = limit
    for _ in range(max_pages):
        if not url or url in seen or remaining == 0:
            break
        raw = get(url)
        if raw is None:
            raise RuntimeError(f"no payload for {url}")
        page = mi.parse_list(raw.payload, url)
        for where, message in page.errors:
            run.error(where, message)
        for reason, rows in page.skipped.items():
            run.counts["skipped_" + reason] += rows
        loaded = 0
        for row in page.rows:
            if remaining is not None and remaining <= 0:
                break
            loaded += 1
            if remaining is not None:
                remaining -= 1
            signed, pdf = _prefetch(conn, get, MI, row)  # before the item: get() commits
            if signed is None and pdf is None:
                continue
            with run.item(row.number):
                _load_mi_row(conn, run, row, raw.id, signed, pdf)
        run.counts["listed"] += loaded
        seen.add(url)
        url = page.next_url
    _texts(conn, run, get, MI, mi.parse_pdf, text_limit)


def load_pr(conn: Any, run: Run, get: Get, *, text_limit: int = DEFAULT_TEXT_LIMIT) -> None:
    _load_state(conn, run, get, "pr", PR, sources.PR_LIST, pr.parse_list, text_limit=text_limit)


def load_al(conn: Any, run: Run, get: Get, *, text_limit: int = DEFAULT_TEXT_LIMIT) -> None:
    _load_state(conn, run, get, "al", AL, sources.AL_LIST, al.parse_list, text_limit=text_limit)


def load_ak(conn: Any, run: Run, get: Get, *, text_limit: int = DEFAULT_TEXT_LIMIT) -> None:
    _load_state(conn, run, get, "ak", AK, sources.AK_LIST, ak.parse_list, text_limit=text_limit)


def load_ar(
    conn: Any,
    run: Run,
    get: Get,
    *,
    text_limit: int = DEFAULT_TEXT_LIMIT,
    delay: float = sources.AR_DELAY,
) -> None:
    _load_state(
        conn,
        run,
        get,
        "ar",
        AR,
        sources.AR_LIST,
        ar.parse_list,
        text_limit=text_limit,
        delay=delay,
    )


def load_ca(
    conn: Any,
    run: Run,
    get: Get,
    *,
    text_limit: int = DEFAULT_TEXT_LIMIT,
    per_page: int = sources.CA_PER_PAGE,
) -> None:
    """`per_page` lets a test read the recorded list of a few small JSON pages."""
    _load_state(
        conn,
        run,
        get,
        "ca",
        CA,
        sources.ca_list_url(1, per_page),
        ca.parse_list,
        text_limit=text_limit,
    )


def _load_paged_state(
    conn: Any,
    run: Run,
    get: Get,
    abbr: str,
    jurisdiction_id: str,
    url: str,
    parse: Callable[[bytes, str], ListPage],
    *,
    text_limit: int = DEFAULT_TEXT_LIMIT,
) -> None:
    """A state list that pages with ?page=N, followed to its last page once (K-567).

    A later page the getter cannot fetch stops the list; the getter has logged why. The first
    page is required, as it is for the one-page lists.
    """
    ensure_state(conn, abbr)
    seen: set[str] = set()
    while url and url not in seen and len(seen) < MAX_STATE_PAGES:
        seen.add(url)
        raw = get(url)
        if raw is None:
            if len(seen) == 1:
                raise RuntimeError(f"no payload for {url}")
            break
        page = parse(raw.payload, url)
        _load_page(conn, run, jurisdiction_id, raw, page)
        url = page.next_url or ""
    _texts(conn, run, get, jurisdiction_id, parse_pdf, text_limit)


def load_mo(conn: Any, run: Run, get: Get, *, text_limit: int = DEFAULT_TEXT_LIMIT) -> None:
    _load_paged_state(
        conn,
        run,
        get,
        "mo",
        MO,
        sources.MO_LIST,
        mo.parse_list,
        text_limit=text_limit,
    )


def load_ny(conn: Any, run: Run, get: Get, *, text_limit: int = DEFAULT_TEXT_LIMIT) -> None:
    _load_paged_state(
        conn, run, get, "ny", NY, sources.NY_LIST, ny.parse_list, text_limit=text_limit
    )


def load_nc(conn: Any, run: Run, get: Get, *, text_limit: int = DEFAULT_TEXT_LIMIT) -> None:
    _load_paged_state(
        conn, run, get, "nc", NC, sources.NC_LIST, nc.parse_list, text_limit=text_limit
    )


def load_va(conn: Any, run: Run, get: Get, *, text_limit: int = DEFAULT_TEXT_LIMIT) -> None:
    _load_state(conn, run, get, "va", VA, sources.VA_LIST, va.parse_list, text_limit=text_limit)


def load_wi(conn: Any, run: Run, get: Get, *, text_limit: int = DEFAULT_TEXT_LIMIT) -> None:
    _load_state(conn, run, get, "wi", WI, sources.WI_LIST, wi.parse_list, text_limit=text_limit)


def load_sc(conn: Any, run: Run, get: Get, *, text_limit: int = DEFAULT_TEXT_LIMIT) -> None:
    _load_state(conn, run, get, "sc", SC, sources.SC_LIST, sc.parse_list, text_limit=text_limit)


def load_ut(conn: Any, run: Run, get: Get, *, text_limit: int = DEFAULT_TEXT_LIMIT) -> None:
    _load_state(conn, run, get, "ut", UT, sources.UT_LIST, ut.parse_list, text_limit=text_limit)


def load_vt(conn: Any, run: Run, get: Get, *, text_limit: int = DEFAULT_TEXT_LIMIT) -> None:
    _load_paged_state(
        conn, run, get, "vt", VT, sources.VT_LIST, vt.parse_list, text_limit=text_limit
    )


def load_wv(conn: Any, run: Run, get: Get, *, text_limit: int = DEFAULT_TEXT_LIMIT) -> None:
    _load_state(conn, run, get, "wv", WV, sources.WV_LIST, wv.parse_list, text_limit=text_limit)


# Each loader takes (conn, run, get, *, text_limit=...); the rest of its keywords are for tests.
LOADERS: dict[str, tuple[str, str, Callable[..., None]]] = {
    "federal": (sources.FEDERAL_ADAPTER, US, load_federal),
    "wa": (sources.WA_ADAPTER, WA, load_wa),
    "ne": (sources.NE_ADAPTER, NE, load_ne),
    "nj": (sources.NJ_ADAPTER, NJ, load_nj),
    "mt": (sources.MT_ADAPTER, MT, load_mt),
    "sd": (sources.SD_ADAPTER, SD, load_sd),
    "ia": (sources.IA_ADAPTER, IA, load_ia),
    "la": (sources.LA_ADAPTER, LA, load_la),
    "md": (sources.MD_ADAPTER, MD, load_md),
    "nv": (sources.NV_ADAPTER, NV, load_nv),
    "nm": (sources.NM_ADAPTER, NM, load_nm),
    "ct": (sources.CT_ADAPTER, CT, load_ct),
    "hi": (sources.HI_ADAPTER, HI, load_hi),
    "az": (sources.AZ_ADAPTER, AZ, load_az),
    "de": (sources.DE_ADAPTER, DE, load_de),
    "fl": (sources.FL_ADAPTER, FL, load_fl),
    "ga": (sources.GA_ADAPTER, GA, load_ga),
    "mi": (sources.MI_ADAPTER, MI, load_mi),
    "pr": (sources.PR_ADAPTER, PR, load_pr),
    "al": (sources.AL_ADAPTER, AL, load_al),
    "ak": (sources.AK_ADAPTER, AK, load_ak),
    "ar": (sources.AR_ADAPTER, AR, load_ar),
    "ca": (sources.CA_ADAPTER, CA, load_ca),
    "mo": (sources.MO_ADAPTER, MO, load_mo),
    "ny": (sources.NY_ADAPTER, NY, load_ny),
    "nc": (sources.NC_ADAPTER, NC, load_nc),
    "va": (sources.VA_ADAPTER, VA, load_va),
    "wi": (sources.WI_ADAPTER, WI, load_wi),
    "sc": (sources.SC_ADAPTER, SC, load_sc),
    "ut": (sources.UT_ADAPTER, UT, load_ut),
    "vt": (sources.VT_ADAPTER, VT, load_vt),
    "wv": (sources.WV_ADAPTER, WV, load_wv),
}


def _polite_fetcher(client: Any) -> Any:
    """Wrap PoliteClient as a Fetcher for Loader."""
    from kestrel_ingest.backfill.fetch import Fetcher, Response

    class _PoliteAdapter(Fetcher):
        def __init__(self, polite: Any) -> None:
            self._client = polite

        def get(self, url: str) -> Response:
            reply = self._client.get(url)
            return Response(
                url=reply.url,
                status=reply.status,
                media_type=reply.media_type,
                body=reply.body,
            )

    return _PoliteAdapter(client)


def _one(name: str, args: argparse.Namespace, client: Any | None = None) -> int:
    from kestrel_ingest.backfill.db import connect
    from kestrel_ingest.backfill.fetch import user_agent
    from kestrel_ingest.backfill.loader import Loader
    from kestrel_ingest.backfill.rawstore import default_store
    from kestrel_ingest.http import PoliteClient

    adapter, jurisdiction_id, load = LOADERS[name]
    conn = connect()
    run = Run(conn, adapter, "live", jurisdiction_id)
    conn.commit()
    status = None
    try:
        fetcher = None if args.offline else _polite_fetcher(client or PoliteClient(user_agent()))
        loader = Loader(conn, default_store(), run, adapter, fetcher)
        load(conn, run, loader.get, text_limit=args.text_limit)
        conn.commit()
    except BaseException as err:
        conn.rollback()
        run.error("run", f"{type(err).__name__}: {err}")
        status = "failed"
    finally:
        run.finish(status)
        conn.commit()
        print(f"run {run.id} {adapter}: {dict(run.counts)} errors={len(run.errors)}")
        for e in run.errors[:20]:
            print(f"  {e['where']}: {e['message']}", file=sys.stderr)
        conn.close()
    return 0 if not run.errors else 1


def main(argv: list[str] | None = None) -> int:
    from kestrel_ingest.backfill.fetch import user_agent
    from kestrel_ingest.http import PoliteClient

    parser = argparse.ArgumentParser(prog="python -m kestrel_ingest.orders")
    parser.add_argument("source", choices=[*LOADERS, "all"])
    parser.add_argument("--text-limit", type=int, default=DEFAULT_TEXT_LIMIT)
    parser.add_argument("--offline", action="store_true", help="reuse stored payloads")
    args = parser.parse_args(argv)
    names = list(LOADERS) if args.source == "all" else [args.source]
    if len(names) == 1:
        return _one(names[0], args)
    # Independent state hosts run concurrently while one shared PoliteClient enforces
    # 1 req/s per host (rule 12). One source's failure must not stop the next.
    client = None if args.offline else PoliteClient(user_agent())
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda n: _one(n, args, client=client), names))
    return max(results)


if __name__ == "__main__":
    sys.exit(main())
