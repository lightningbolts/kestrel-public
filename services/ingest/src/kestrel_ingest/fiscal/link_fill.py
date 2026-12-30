"""Give a bill adapter's stored bills the fiscal notes their stored payloads name (K-468,
decision 0521).

    python -m kestrel_ingest.fiscal.link_fill <adapter source> [--dry-run]

The bill adapters read each bill again only when it changes, so the bills they already hold would
wait months for the notes their pages name (decisions 0517 and 0521). Each adapter that names
fiscal notes registers a `Reader` here: it reads the payloads stored last for that adapter's bills
from the raw store (rule 3: no request to the legislature) and yields, per bill source key, the
raw object and the links. The fill writes them through the committer's one writer of link-only
packages (`commit.write_fiscal_links`) as a `backfill` run: no events (rule 5). It writes nothing
already stored, so a second run changes nothing. The bills' own hashes are left alone: their next
live read takes the links into them. `--dry-run` writes nothing and opens no run.

A reader may also declare how it names the bills Open States holds in its jurisdiction's current
session (`OpenStatesBills`, decision 0541): those bills get the notes of the pages stored for
them, against the bill Open States wrote.
"""

from __future__ import annotations

import importlib
import sys
from collections import Counter
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from typing import Any, cast

from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.runner import RunResult
from kestrel_ingest.pipeline.runs import finish_run, start_run
from kestrel_ingest.snapshot import FiscalLinkSnap

MODULE = "kestrel_ingest.fiscal.link_fill"


@dataclass(frozen=True)
class Found:
    """One bill's links as its stored payload names them (`links` may be empty)."""

    source_key: str  # core.bill_source_ids.source_key for the adapter
    raw_object_id: int
    links: tuple[FiscalLinkSnap, ...]


class Missing(Exception):
    """A stored payload the raw store no longer holds: an error for that bill, never a fetch."""

    def __init__(self, ref: str, error: str) -> None:
        super().__init__(f"{ref}: {error}")
        self.ref, self.error = ref, error


# A reader yields Found (or Missing, as a value) for the adapter's bills.
ReadFn = Callable[[Any, RawStore], Iterator["Found | Missing"]]


@dataclass(frozen=True)
class OpenStatesBills:
    """How an adapter names the bills Open States holds in its jurisdiction's current session,
    so the fills give them their notes too (decision 0541). Each bill is matched by jurisdiction,
    session, and identity (bill type and base number, rule 6) to the source key the adapter
    would give it."""

    # The bill types whose bills the office writes notes for; any other type (resolutions,
    # appointment messages) is left out, and costs no request.
    types: frozenset[str]
    # (session identifier, bill type, base number) -> the adapter's source key, or None.
    key: Callable[[str, str, int], str | None]
    # The session to cover (core.sessions.identifier); None: the jurisdiction's latest session
    # with bills that is not a special session (`current_session`).
    session: Callable[[Any], str | None] | None = None
    # Several sessions at once, in place of `session` (Virginia's two-year term and its special
    # sessions, decision 0544); `key` is given each bill's own session.
    sessions: Callable[[Any], Sequence[str]] | None = None


@dataclass(frozen=True)
class Reader:
    source: str  # the bill adapter (ingest.runs.adapter, core.bill_source_ids.source)
    jurisdiction_id: str
    read: ReadFn
    open_states: OpenStatesBills | None = None


# Adapter source -> the module whose `READER` reads its stored payloads. Imported on use, so a
# fill for one state loads only that adapter.
READERS: dict[str, str] = {
    "pa-palegis": "kestrel_ingest.adapters.pa_palegis.fiscal",
    "ia-legis": "kestrel_ingest.adapters.ia_legis.fiscal",
    "la-legis": "kestrel_ingest.adapters.la_legis.fiscal",
    "ne-legislature": "kestrel_ingest.adapters.ne_legislature.fiscal",
    "ky-lrc": "kestrel_ingest.adapters.ky_lrc.fiscal",
    "ks-kslegislature": "kestrel_ingest.adapters.ks_kslegislature.fiscal",
    "de-legis": "kestrel_ingest.adapters.de_legis.fiscal",
    "id-legislature": "kestrel_ingest.adapters.id_legislature.fiscal",
    "nm-nmlegis": "kestrel_ingest.adapters.nm_nmlegis.fiscal",
    "mo-legislature": "kestrel_ingest.adapters.mo_legislature.fiscal",
    "il-ilga": "kestrel_ingest.adapters.il_ilga.fiscal",  # decision 0530 (K-478) from here on
    "mi-legislature": "kestrel_ingest.adapters.mi_legislature.fiscal",
    "oh-solar": "kestrel_ingest.adapters.oh_solar.fiscal",
    "nc-ncleg": "kestrel_ingest.adapters.nc_ncleg.fiscal",  # decision 0529 (K-477)
    "va-lis": "kestrel_ingest.adapters.va_lis.fiscal",
    "wi-legis": "kestrel_ingest.adapters.wi_legis.fiscal",
    "az-legservice": "kestrel_ingest.adapters.az_legservice.fiscal",  # decision 0546 (K-496)
}


def reader(source: str) -> Reader:
    if source not in READERS:
        raise KeyError(f"no fiscal link reader for {source!r}; known: {sorted(READERS)}")
    found = importlib.import_module(READERS[source]).READER
    # Check against this module as imported by name: under `python -m` this file also runs as
    # `__main__`, a second copy whose own Reader is a different class from the one adapters import.
    canon = importlib.import_module(MODULE)
    assert isinstance(found, canon.Reader) and found.source == source
    # canon is typed Any, so the isinstance check above leaves `found` as Any.
    return cast(Reader, found)


def latest_raw(cur: Any, source: str, url: str) -> tuple[int, str] | None:
    """The raw object stored last for this adapter under this URL: (id, object key)."""
    cur.execute(
        "select id, object_key from ingest.raw_objects where url = %s and source = %s"
        " order by fetched_at desc, id desc limit 1",
        (url, source),
    )
    row = cur.fetchone()
    return (int(row[0]), str(row[1])) if row else None


def bill_keys(cur: Any, source: str, jurisdiction_id: str) -> list[tuple[str, str]]:
    """(bill id, source key) of every bill the adapter wrote in this jurisdiction."""
    cur.execute(
        "select k.bill_id::text, k.source_key from core.bill_source_ids k"
        " join core.bills b on b.id = k.bill_id"
        " where k.source = %s and b.jurisdiction_id = %s order by k.source_key",
        (source, jurisdiction_id),
    )
    return [(str(a), str(b)) for a, b in cur.fetchall()]


def current_session(cur: Any, jurisdiction_id: str) -> str | None:
    """The jurisdiction's latest session (by start date, then identifier) that has bills, not
    counting special sessions: a special session of a few bills must not hide the regular one
    (North Carolina's 2025E1, Wisconsin's 2026S1)."""
    cur.execute(
        "select s.identifier from core.sessions s where s.jurisdiction_id = %s"
        " and s.kind <> 'special'"
        " and exists (select 1 from core.bills b where b.session_id = s.id)"
        " order by s.start_date desc nulls last, s.identifier desc limit 1",
        (jurisdiction_id,),
    )
    row = cur.fetchone()
    return str(row[0]) if row else None


def open_states_keys(conn: Any, r: Reader) -> list[tuple[str, str]]:
    """(bill id, the adapter's source key) of the bills of the current session that Open States
    holds and the adapter does not, of the types the reader declares (decision 0541)."""
    spec = r.open_states
    if spec is None or not spec.types:
        return []
    cur = conn.cursor()
    if spec.sessions is not None:
        sessions = list(spec.sessions(conn))
    else:
        one = spec.session(conn) if spec.session else current_session(cur, r.jurisdiction_id)
        sessions = [one] if one is not None else []
    if not sessions:
        conn.commit()
        return []
    cur.execute(
        "select b.id::text, s.identifier, b.bill_type, b.base_number from core.bills b"
        " join core.sessions s on s.id = b.session_id"
        " where b.jurisdiction_id = %s and s.identifier = any(%s) and b.bill_type = any(%s)"
        " and exists (select 1 from core.bill_source_ids k"
        "   where k.bill_id = b.id and k.source = 'openstates')"
        " and not exists (select 1 from core.bill_source_ids k"
        "   where k.bill_id = b.id and k.source = %s)"
        " order by s.identifier, b.bill_type, b.base_number",
        (r.jurisdiction_id, sessions, sorted(spec.types), r.source),
    )
    rows = cur.fetchall()
    conn.commit()
    out = []
    for bill_id, session, bill_type, number in rows:
        key = spec.key(str(session), str(bill_type), int(number))
        if key is not None:
            out.append((str(bill_id), key))
    return out


def held(conn: Any, r: Reader) -> list[tuple[str, str]]:
    """(bill id, source key) of every bill the reader covers: the adapter's own, then those Open
    States holds in the current session (`open_states_keys`), by source key."""
    cur = conn.cursor()
    out = {k: b for b, k in bill_keys(cur, r.source, r.jurisdiction_id)}
    conn.commit()
    for b, k in open_states_keys(conn, r):
        out.setdefault(k, b)
    return [(out[k], k) for k in sorted(out)]


def fill(
    conn: Any, store: RawStore, r: Reader, run_id: int | None
) -> tuple[Counter[str], list[dict[str, str]]]:
    from kestrel_ingest.pipeline.commit import write_fiscal_links  # the committer imports us not

    counts: Counter[str] = Counter()
    errors: list[dict[str, str]] = []
    cur = conn.cursor()
    own = {k for _, k in bill_keys(cur, r.source, r.jurisdiction_id)}
    bills = dict((k, b) for b, k in held(conn, r))
    conn.commit()
    for item in r.read(conn, store):
        if isinstance(item, Missing):
            if item.ref not in own and item.error.startswith("no stored"):
                continue  # an Open States bill whose page the page fill has not fetched yet
            errors.append({"ref": item.ref, "error": item.error})
            continue
        bill_id = bills.get(item.source_key)
        if bill_id is None:  # a bill the adapter has not written yet: its live read takes it
            continue
        counts["bills_with_payload"] += 1
        if item.links:
            counts["bills_with_note"] += 1
        if run_id is None:
            continue
        counts["packages_written"] += write_fiscal_links(
            cur, r.source, item.links, bill_id, item.raw_object_id, run_id
        )
        conn.commit()
    conn.commit()
    return counts, errors


def run_fill(conn: Any, store: RawStore, source: str, *, dry_run: bool = False) -> RunResult:
    """One fill, as a `backfill` run of the adapter (none when dry)."""
    r = reader(source)
    if dry_run:
        counts, errors = fill(conn, store, r, None)
        return RunResult(0, "dry_run", counts, errors)
    run_id = start_run(conn, r.source, r.jurisdiction_id, "backfill")
    try:
        counts, errors = fill(conn, store, r, run_id)
    except Exception as e:
        conn.rollback()
        finish_run(conn, run_id, "failed", {}, [{"ref": "", "error": f"{type(e).__name__}: {e}"}])
        raise
    status = "partial" if errors else "succeeded"
    finish_run(conn, run_id, status, dict(counts), errors)
    return RunResult(run_id, status, counts, errors)


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in READERS or argv[1:] not in ([], ["--dry-run"]):
        known = ",".join(sorted(READERS))
        print(f"usage: python -m {MODULE} {{{known}}} [--dry-run]", file=sys.stderr)
        return 2
    from kestrel_ingest.db import connect
    from kestrel_ingest.fast import live as fast

    dry_run = argv[1:] == ["--dry-run"]
    conn = connect(fast.normalizer_url())
    try:
        result = run_fill(conn, fast.raw_store(), argv[0], dry_run=dry_run)
    finally:
        conn.close()
    label = "dry run" if dry_run else f"run {result.run_id}"
    print(f"{label} {argv[0]} fiscal link fill: {result.status} {dict(result.counts)}")
    for e in result.errors[:20]:
        print(f"  {e['ref']}: {e['error']}", file=sys.stderr)
    return 0 if result.status in ("succeeded", "dry_run") else 1


if __name__ == "__main__":
    # Run the copy the adapters import, so Reader, Found, and Missing are one set of classes
    # (`python -m` runs this file as a second module, `__main__`).
    sys.exit(importlib.import_module(MODULE).main(sys.argv[1:]))
