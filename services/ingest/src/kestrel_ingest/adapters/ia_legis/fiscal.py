"""The fiscal notes an Iowa bill history names (K-468, decision 0521).

The history page the adapter fetches for every bill (`billTracking/billHistory?ga=<GA>&
billName=<bill>`) prints each of the Legislative Services Agency's fiscal notes as a dated row of
the bill's action table: 'Fiscal note.', linked to a PDF under `/docs/publications/FN/`. Only the
first table is the bill's own (the page also prints the histories of related bills), so only its
rows are read. Kestrel links to the note and does not read it (decision 0301's link-only tier),
so nothing more is fetched. A note is keyed by its file id ('91/FN/1616835'); the row's date is
the day it was published.

Open States wrote the Iowa bills Kestrel holds, and the adapter fetches a history page only for a
bill Session Daily names. So the reader names the current session's Open States bills as the
adapter would (`OpenStatesBills`), and `python -m kestrel_ingest.fiscal.page_fill ia-legis`
fetches each one's history page once (K-489, decision 0541).
"""

from __future__ import annotations

import html
import re
from collections.abc import Iterator
from datetime import datetime
from typing import Any
from urllib.parse import urljoin

from kestrel_ingest.fiscal.link_fill import (
    Found,
    Missing,
    OpenStatesBills,
    Reader,
    held,
    latest_raw,
)
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.snapshot import FiscalLinkSnap

BASE = "https://www.legis.iowa.gov"
_TABLE = re.compile(r'<table class="billActionTable[^"]*"(.*?)</table>', re.S)
_ROW = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S)
_CELL = re.compile(r"<td[^>]*>(.*?)</td>", re.S)
_LINK = re.compile(r"""<a\s[^>]*href=['"](?P<href>[^'"]+)['"][^>]*>(?P<text>.*?)</a>""", re.S)
_NOTE = re.compile(r"/docs/publications/FN/(?P<id>\d+)\.pdf$", re.I)
_DATE = re.compile(r"^[A-Z][a-z]+ \d{1,2}, \d{4}$")
_SESSION = re.compile(r"^(\d{4})-(\d{4})$")


def _text(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", "", fragment)).split())


def fiscal_links(page: bytes, ga: int) -> tuple[FiscalLinkSnap, ...]:
    """The fiscal notes the bill's own action table links, keyed '<GA>/FN/<file id>'."""
    table = _TABLE.search(page.decode("utf-8", "replace"))
    if table is None:
        return ()
    out: dict[str, FiscalLinkSnap] = {}
    for row in _ROW.findall(table[1]):
        cells = _CELL.findall(row)
        if not cells:
            continue
        day = _text(cells[0])
        published = datetime.strptime(day, "%B %d, %Y").date() if _DATE.match(day) else None
        for link in _LINK.finditer(row):
            m = _NOTE.search(link["href"])
            if not m:  # a journal page or a bill text, not a fiscal note
                continue
            key = f"{ga}/FN/{m['id']}"
            out.setdefault(
                key,
                FiscalLinkSnap(
                    source="ia-lsa",
                    source_key=key,
                    title=_text(link["text"]) or "Fiscal note",
                    url=urljoin(BASE + "/", link["href"]),
                    published_on=published,
                ),
            )
    return tuple(out.values())


# --- the bills Open States holds (decision 0541) -------------------------------------------------


def ga_of(session_identifier: str) -> int | None:
    """The General Assembly a core.sessions identifier names ('2025-2026' -> 91), the inverse of
    parse.session_identifier; None for any other form."""
    m = _SESSION.match(session_identifier)
    if m is None:
        return None
    start, end = int(m[1]), int(m[2])
    if end != start + 1 or (start - 2025) % 2:
        return None
    return 91 + (start - 2025) // 2


def open_states_key(session: str, bill_type: str, number: int) -> str | None:
    """The key the adapter gives a bill (`f'{ga}/{bill.name}'`, 'HF2801'), from the session and
    identity of the bill Open States wrote."""
    ga = ga_of(session)
    return f"{ga}/{bill_type}{number}" if ga is not None else None


def _split(key: str) -> tuple[int, str] | None:
    ga_text, _, name = key.partition("/")
    return (int(ga_text), name) if ga_text.isdigit() and name else None


def pages(conn: Any) -> list[tuple[str, str]]:
    """(source key, history URL) of every bill the fill covers: the page fill's list."""
    from kestrel_ingest.adapters.ia_legis.parse import history_url

    return [(key, history_url(*split)) for _, key in held(conn, READER) if (split := _split(key))]


def page_error(body: bytes) -> str | None:
    """Why a fetched page is not a bill history, or None: the page fill's check."""
    if _TABLE.search(body.decode("utf-8", "replace")) is None:
        return "not a bill history page (no billActionTable)"
    return None


def _read(conn: Any, store: RawStore) -> Iterator[Found | Missing]:
    from kestrel_ingest.adapters.ia_legis.parse import SOURCE, history_url

    cur = conn.cursor()
    for _, key in held(conn, READER):
        split = _split(key)
        if split is None:
            continue
        ga, name = split
        raw = latest_raw(cur, SOURCE, history_url(ga, name))
        conn.commit()
        if raw is None:  # no page stored yet: the page fill or a live read stores it
            continue
        raw_id, object_key = raw
        try:
            body = store.get(object_key)
        except Exception as e:
            yield Missing(key, f"{type(e).__name__}: {e}")
            continue
        yield Found(key, raw_id, fiscal_links(body, ga))


# The Legislative Services Agency writes notes on bills, study bills, and joint resolutions; simple
# and concurrent resolutions (HR, SR, HCR, SCR) get none.
NOTE_TYPES = frozenset({"HF", "SF", "HSB", "SSB", "HJR", "SJR"})

READER = Reader(
    "ia-legis",
    "ocd-jurisdiction/country:us/state:ia/government",
    _read,
    OpenStatesBills(NOTE_TYPES, open_states_key),
)
