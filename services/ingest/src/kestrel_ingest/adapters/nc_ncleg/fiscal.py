"""The fiscal notes a North Carolina bill page names (K-477, decision 0529).

The bill page the adapter fetches for every bill (`BillLookUp/<year>/<H34>`) prints its editions
in a card whose second column, "Fiscal Note", links each note the Fiscal Research Division wrote
for that edition: PDFs under `/Sessions/<year>/FiscalNotes/<House|Senate>/PDF/`, named by chamber,
kind, number and edition (`SFN257v4` a fiscal note, `SIN257v4` an incarceration note, `SAR`/`SAH`
actuarial notes on retirement and health plans, `SFN257v4r1n1` a revised note). robots.txt
disallows only `/WHPTest/` and `/Ethics/`. Kestrel links to each note and does not read it
(decision 0301's link-only tier), so nothing more is fetched. A note is keyed by its year and file
name ('2025/SFN257v4'), and its label names the edition and the kind of note ('Edition 4: Fiscal
Note'), so the panel shows each kind of each edition.
"""

from __future__ import annotations

import html
import re
from collections.abc import Iterator
from typing import Any

from kestrel_ingest.fiscal.link_fill import Found, Missing, Reader, bill_keys, latest_raw
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.snapshot import FiscalLinkSnap

WWW = "https://www.ncleg.gov"
_NOTE = re.compile(
    r'<a href="(?P<path>/Sessions/(?P<year>\d{4})/FiscalNotes/(?:House|Senate)/PDF/'
    r'(?P<file>(?P<chamber>[HS])[A-Z]{2,3}(?P<num>\d+)v(?P<ed>\d+)[a-z0-9]*)\.pdf)"[^>]*>'
    r"(?P<text>[^<]*)</a>",
    re.I,
)
_EDITION = re.compile(
    r'<a href="/Sessions/\d{4}/Bills/(?:House|Senate)/PDF/(?P<key>[HS]\d+v\d+)\.pdf">'
    r"(?P<label>[^<]+)</a>"
)


def _text(fragment: str) -> str:
    return " ".join(html.unescape(fragment).split())


def fiscal_links(page: bytes) -> tuple[FiscalLinkSnap, ...]:
    """The notes the editions card links, each with its edition's label."""
    body = page.decode("utf-8", errors="replace")
    editions = {m["key"]: _text(m["label"]) for m in _EDITION.finditer(body)}
    out: dict[str, FiscalLinkSnap] = {}
    for m in _NOTE.finditer(body):
        kind = _text(m["text"]) or "Fiscal Note"
        edition = editions.get(f"{m['chamber'].upper()}{m['num']}v{m['ed']}", f"Edition {m['ed']}")
        key = f"{m['year']}/{m['file']}"
        out.setdefault(
            key,
            FiscalLinkSnap(
                source="nc-frd",
                source_key=key,
                title=kind if "note" in kind.lower() else f"{kind} Note",
                url=WWW + m["path"],
                version_key=f"{edition}: {kind}",
            ),
        )
    return tuple(out.values())


def _read(conn: Any, store: RawStore) -> Iterator[Found | Missing]:
    from kestrel_ingest.adapters.nc_ncleg.parse import NC, SOURCE, bill_ref, page_url

    cur = conn.cursor()
    keys = [key for _, key in bill_keys(cur, SOURCE, NC)]
    conn.commit()
    for key in keys:  # '2025/H34'
        year, code = key.split("/", 1)
        bill = bill_ref(f"/BillLookUp/{key}")
        if not year.isdigit() or bill is None or bill.code != code:
            continue
        raw = latest_raw(cur, SOURCE, page_url(int(year), bill))
        conn.commit()
        if raw is None:
            continue
        raw_id, object_key = raw
        try:
            body = store.get(object_key)
        except Exception as e:
            yield Missing(key, f"{type(e).__name__}: {e}")
            continue
        yield Found(key, raw_id, fiscal_links(body))


READER = Reader("nc-ncleg", "ocd-jurisdiction/country:us/state:nc/government", _read)
