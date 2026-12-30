"""The fiscal notes an Illinois bill status page prints (K-478, decision 0530).

Under the Fiscal Note Act (25 ILCS 50) a member asks for a note on a bill or an amendment and
the state agency it concerns files one. The General Assembly prints each filed note in full on
the bill's status page, the page this adapter already reads for every bill: a heading such as
'Fiscal Note, House Floor Amendment No. 4 (Illinois Commerce Commission)' and the note's text
(the same text is in the BillStatus XML, `<synopsistitle>`). Kestrel links each note to that
page and does not read its text (decision 0301's link-only tier), so nothing more is fetched.

Only fiscal notes are linked: 'Fiscal Note' and 'State Mandates Fiscal Note'. The other notes
the page prints (Pension, Racial Impact, Balanced Budget, Correctional, Judicial, Home Rule,
Housing Affordability Impact, State Debt Impact, Land Conveyance Appraisal) are not fiscal
notes and are left out.

A note is keyed by the General Assembly, the bill, and its heading with the agency's stray
punctuation dropped ('104/SB25/Fiscal Note, House Floor Amendment No. 4 (Illinois Commerce
Commission)'). A heading printed twice on one page gets ' #2'. A note on an amendment carries the
amendment's version label as the adapter names its text ('House Amendment 004'); each chamber
numbers its committee and floor amendments in one series, the text files' 'ham004'.

The adapter holds only the bills that changed since it started; Open States holds the rest. The
reader names the cursor's General Assembly's Open States bills (HB and SB) as the adapter would,
and `python -m kestrel_ingest.fiscal.page_fill il-ilga` fetches each one's status page once at the
10 second Crawl-delay (K-489, decision 0541).
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

from kestrel_ingest.adapters.il_ilga.parse import (
    IL,
    SOURCE,
    Assembly,
    BillRef,
    bill_ref,
    status_page,
    status_url,
)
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

_FISCAL = re.compile(
    r"^(?:State Mandates )?Fiscal Note"
    r"(?:,\s*(?P<amd>(?P<ch>House|Senate) (?:Committee|Floor) Amendment No\. (?P<n>\d+)))?"
    r"\s*\((?P<agency>[^()]*)\)\s*$"
)
_AGENCY = re.compile(r"^(?P<head>.*?)\s*\((?P<agency>[^()]*)\)\s*$")


def _heading(title: str) -> str:
    """'Fiscal Note ()' -> 'Fiscal Note'; '(State Board of Education,)' -> '(State Board of
    Education)'."""
    m = _AGENCY.match(title)
    if not m:
        return title
    agency = m["agency"].strip(" ,;")
    return f"{m['head']} ({agency})" if agency else m["head"]


def fiscal_links(ga: Assembly, bill: BillRef, notes: tuple[str, ...]) -> tuple[FiscalLinkSnap, ...]:
    """The fiscal notes among a status page's note headings, each linked to the page."""
    url = status_url(ga, bill)
    out: dict[str, FiscalLinkSnap] = {}
    for raw in notes:
        m = _FISCAL.match(raw)
        if not m:
            continue
        title = _heading(raw)
        key = f"{ga.number}/{bill.code}/{title}"
        n = 2
        while key in out:
            key = f"{ga.number}/{bill.code}/{title} #{n}"
            n += 1
        version = f"{m['ch']} Amendment {int(m['n']):03d}" if m["amd"] else None
        out[key] = FiscalLinkSnap(
            source="il-agency", source_key=key, title=title, url=url, version_key=version
        )
    return tuple(out.values())


def _assembly(cur: Any) -> Assembly | None:
    """The General Assembly the adapter's cursor names (its status page ids)."""
    cur.execute(
        "select cursor -> 'ga' from ingest.cursors where adapter = %s and jurisdiction_id = %s",
        (SOURCE, IL),
    )
    row = cur.fetchone()
    ga = row[0] if row else None
    if not ga:
        return None
    return Assembly(int(ga["number"]), int(ga["ga_id"]), int(ga["session_id"]))


def _pages(conn: Any) -> tuple[Assembly | None, list[tuple[str, BillRef, str]]]:
    """The cursor's General Assembly, and (source key, bill, status page URL) of each bill of it
    the fill covers: the adapter's own and the Open States bills (decision 0541)."""
    cur = conn.cursor()
    ga = _assembly(cur)
    conn.commit()
    if ga is None:
        return None, []
    out = []
    for _, key in held(conn, READER):
        session, _, code = key.partition("/")
        if session != ga.identifier:
            continue  # a past General Assembly's bill: its page ids are not the cursor's
        try:
            bill = bill_ref(code)
        except ValueError:
            continue
        out.append((key, bill, status_url(ga, bill)))
    return ga, out


def pages(conn: Any) -> list[tuple[str, str]]:
    """(source key, status page URL) of every bill the fill covers: the page fill's list."""
    return [(key, url) for key, _, url in _pages(conn)[1]]


def page_error(body: bytes) -> str | None:
    """Why a fetched page is not a bill status page, or None: the page fill's check."""
    try:
        status_page(body)
    except Exception as e:  # noqa: BLE001 - the parser's refusal, named for that bill
        return f"not a bill status page ({type(e).__name__}: {e})"
    return None


def _session(conn: Any) -> str | None:
    """The cursor's General Assembly, the one whose page ids the adapter knows ('104th')."""
    cur = conn.cursor()
    ga = _assembly(cur)
    conn.commit()
    return ga.identifier if ga else None


def _open_states_key(session: str, bill_type: str, number: int) -> str:
    return f"{session}/{bill_type}{number}"


def _read(conn: Any, store: RawStore) -> Iterator[Found | Missing]:
    cur = conn.cursor()
    ga, todo = _pages(conn)
    if ga is None:
        yield Missing("cursor", "the il-ilga cursor names no General Assembly")
        return
    for key, bill, url in todo:
        raw = latest_raw(cur, SOURCE, url)
        conn.commit()
        if raw is None:
            yield Missing(key, "no stored status page")
            continue
        raw_id, object_key = raw
        try:
            page = status_page(store.get(object_key))
        except Exception as e:  # a page the parser refuses, or one the store lost
            yield Missing(key, f"{type(e).__name__}: {e}")
            continue
        yield Found(key, raw_id, fiscal_links(ga, bill, page.notes))


# The Fiscal Note Act covers bills; resolutions, constitutional amendments, and appointment
# messages ('AM', which the adapter does not read) get none.
NOTE_TYPES = frozenset({"HB", "SB"})

READER = Reader(SOURCE, IL, _read, OpenStatesBills(NOTE_TYPES, _open_states_key, _session))
