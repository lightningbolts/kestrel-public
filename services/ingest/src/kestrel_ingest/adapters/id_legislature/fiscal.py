"""The fiscal note an Idaho measure page names (K-468, decision 0521).

The page the adapter reads for every measure (`/sessioninfo/<year>/legislation/<number>/`) links
the measure's "Statement of Purpose / Fiscal Note": one PDF the sponsor files, which carries the
statement of purpose and the fiscal note together, under
`/wp-content/uploads/sessioninfo/<year>/legislation/<number>SOP<suffix>.pdf`. Its anchor id is the
file stem ('H0589SOP'). Kestrel links to it and does not read it (decision 0301's link-only tier),
so nothing more is fetched. The bill text and the 'Legislative Co-sponsors' PDF beside it are not
fiscal notes. A note is keyed by the session year and its file stem ('2026/H0589SOP').

The measures of the current session that only Open States holds are named as the adapter would
name them, and `python -m kestrel_ingest.fiscal.page_fill id-legislature` fetches each one's page
once (K-489, decision 0541).
"""

from __future__ import annotations

import html
import re
from collections.abc import Iterator
from typing import Any

from kestrel_ingest.adapters.id_legislature.endpoints import HOST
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

_LINK = re.compile(r'<a class="plain" id="([^"]+)" href="([^"]+)">(.*?)</a>', re.S)
_NOTE = re.compile(r"/(?P<stem>[A-Z]+\d+SOP[A-Z0-9]*)\.pdf$", re.I)


def fiscal_links(body: bytes, year: int, number: str) -> tuple[FiscalLinkSnap, ...]:
    """The Statement of Purpose / Fiscal Note the measure page names, keyed '<year>/<stem>'."""
    doc = body.decode("utf-8", errors="replace")
    end = doc.find("</main>")
    doc = doc[: end if end >= 0 else len(doc)]
    out: dict[str, FiscalLinkSnap] = {}
    for anchor, href, label in _LINK.findall(doc):
        m = _NOTE.search(href)
        if not m or not anchor.startswith(number) or not m["stem"].startswith(number):
            continue  # the bill text, the co-sponsors, or another measure's file
        stem = m["stem"]
        key = f"{year}/{stem}"
        text = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", label)).split())
        out.setdefault(
            key,
            FiscalLinkSnap(
                source="id-sop",
                source_key=key,
                title=text or "Statement of Purpose / Fiscal Note",
                url=href if href.startswith("http") else HOST + href,
            ),
        )
    return tuple(out.values())


def _pages(conn: Any) -> list[tuple[str, int, str, str]]:
    """(source key, year, measure number, measure page URL) of every measure the fill covers."""
    from kestrel_ingest.adapters.id_legislature import endpoints

    out = []
    for _, key in held(conn, READER):
        year, _, number = key.partition("/")
        if year.isdigit() and number:
            out.append((key, int(year), number, endpoints.bill(int(year), number)))
    return out


def pages(conn: Any) -> list[tuple[str, str]]:
    """(source key, measure page URL) of every measure the fill covers: the page fill's list."""
    return [(key, url) for key, _, _, url in _pages(conn)]


def page_error(body: bytes) -> str | None:
    """Why a fetched page is not a measure page, or None: the page fill's check."""
    if b'class="bill-table"' not in body:
        return "not a measure page (no bill-table)"
    return None


def open_states_key(session: str, bill_type: str, number: int) -> str | None:
    """The adapter's key for an Open States measure: the year and the site's number, four digits
    for a bill ('2026/H0500'), three for any other measure ('2026/HCR020')."""
    if not session.isdigit():
        return None
    return (
        f"{session}/{bill_type}{number:04d}"
        if bill_type in ("H", "S")
        else (f"{session}/{bill_type}{number:03d}")
    )


def _read(conn: Any, store: RawStore) -> Iterator[Found | Missing]:
    from kestrel_ingest.adapters.id_legislature.parse import SOURCE

    cur = conn.cursor()
    for key, year, number, url in _pages(conn):
        raw = latest_raw(cur, SOURCE, url)
        conn.commit()
        if raw is None:
            yield Missing(key, "no stored measure page")
            continue
        raw_id, object_key = raw
        try:
            body = store.get(object_key)
        except Exception as e:
            yield Missing(key, f"{type(e).__name__}: {e}")
            continue
        yield Found(key, raw_id, fiscal_links(body, year, number))


# Every measure the adapter reads has its Statement of Purpose / Fiscal Note; proclamations
# (HP, SP) are left out.
NOTE_TYPES = frozenset({"H", "S", "HCR", "SCR", "HJM", "SJM", "HJR", "SJR", "HR", "SR"})

READER = Reader(
    "id-legislature",
    "ocd-jurisdiction/country:us/state:id/government",
    _read,
    OpenStatesBills(NOTE_TYPES, open_states_key),
)
