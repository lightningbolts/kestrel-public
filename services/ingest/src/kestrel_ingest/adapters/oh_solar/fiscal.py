"""The Legislative Service Commission's fiscal notes an Ohio bill's documents page lists (K-478,
decision 0530).

The SOLAR API this adapter reads names no fiscal note: a version row has only the
`local_impact_statement` flag, and `/legislation/<bill>/` lists the bill's text versions. The
General Assembly's site lists the LSC's notes on the bill's documents page
(`www.legislature.ohio.gov/legislation/136/hb10/documents`), under "Fiscal Notes", one PDF per
version the LSC costed ('As Introduced', 'As Reported By House Committee', ..., 'Final Fiscal
Note'), each at `/download?key=<n>`. So the adapter reads that page with each bill (a fourth
request, on its own host, stored raw first, rule 3). robots.txt there disallows nothing
(`Disallow:` empty, checked 2026-12-04). The page's analyses and other documents are not fiscal
notes and are left out.

Kestrel links each note and does not read it (decision 0301's link-only tier). A note is keyed by
the general assembly, the bill, and the download key ('136/hb10/26705'). Its version key is the
version label it names ('As Passed By House'), as the adapter names the bill's text versions.

Bills the adapter read before K-478 have no stored page: `python -m kestrel_ingest.fiscal.page_fill
oh-solar` fetches the page of each such bill once and writes its links.
"""

from __future__ import annotations

import html
import re
from collections.abc import Iterator
from typing import Any

from kestrel_ingest.adapters.oh_solar.parse import OH, SOURCE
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

SITE = "https://www.legislature.ohio.gov"
_SECTION = re.compile(r'<section class="legislation-section">(.*?)</section>', re.S)
_HEAD = re.compile(r"<h2>\s*Fiscal Notes\s*</h2>")
_LINK = re.compile(r'<a[^>]*href="[^"]*/download\?key=(?P<key>\d+)"[^>]*>(?P<t>.*?)</a>', re.S)
_ICON = re.compile(r'<span class="file-format-icon">.*?</span>', re.S)
_GA = re.compile(r"^general_assembly_(\d+)$")


def ga_number(ga: str) -> str:
    """'general_assembly_136' -> '136'."""
    m = _GA.match(ga)
    if not m:
        raise ValueError(f"not a SOLAR general assembly: {ga!r}")
    return m[1]


def documents_url(ga: str, number: str) -> str:
    return f"{SITE}/legislation/{ga_number(ga)}/{number}/documents"


def fiscal_links(body: bytes, ga: str, number: str) -> tuple[FiscalLinkSnap, ...]:
    """The fiscal notes the documents page lists, newest first as the page orders them."""
    text = body.decode("utf-8", "replace")
    out: dict[str, FiscalLinkSnap] = {}
    for section in _SECTION.findall(text):
        if not _HEAD.search(section):
            continue
        for m in _LINK.finditer(section):
            label = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", _ICON.sub("", m["t"]))).split())
            key = f"{ga_number(ga)}/{number}/{m['key']}"
            version = label if label.startswith("As ") else None
            title = f"Fiscal Note ({label})" if version else (label or "Fiscal Note")
            out.setdefault(
                key,
                FiscalLinkSnap(
                    source="oh-lsc",
                    source_key=key,
                    title=title,
                    url=f"{SITE}/download?key={m['key']}",
                    version_key=version,
                ),
            )
    return tuple(out.values())


def _pairs(conn: Any) -> list[tuple[str, str, str, str]]:
    """(source key, general assembly, bill number, documents page URL) of the held bills."""
    out = []
    for _, key in held(conn, READER):
        ga, _, number = key.partition("/")
        if _GA.match(ga) and number:
            out.append((key, ga, number, documents_url(ga, number)))
    return out


def _read(conn: Any, store: RawStore) -> Iterator[Found | Missing]:
    cur = conn.cursor()
    for key, ga, number, url in _pairs(conn):
        raw = latest_raw(cur, SOURCE, url)
        conn.commit()
        if raw is None:
            yield Missing(key, "no stored documents page")
            continue
        raw_id, object_key = raw
        try:
            links = fiscal_links(store.get(object_key), ga, number)
        except Exception as e:  # a page the store lost
            yield Missing(key, f"{type(e).__name__}: {e}")
            continue
        yield Found(key, raw_id, links)


def pages(conn: Any) -> list[tuple[str, str]]:
    """(source key, documents page URL) of every bill the fill covers: the page fill's list."""
    return [(key, url) for key, _, _, url in _pairs(conn)]


def open_states_key(session: str, bill_type: str, number: int) -> str | None:
    """The adapter's key for an Open States bill of General Assembly '136': 'general_assembly_136/
    hb886'."""
    return f"general_assembly_{session}/{bill_type.lower()}{number}" if session.isdigit() else None


# The LSC writes fiscal notes on bills and joint resolutions; simple and concurrent resolutions
# get none.
NOTE_TYPES = frozenset({"HB", "SB", "HJR", "SJR"})

READER = Reader(SOURCE, OH, _read, OpenStatesBills(NOTE_TYPES, open_states_key))
