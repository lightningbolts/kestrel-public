"""After enactment (spec section 18, B7; K-68, decision 0256): store what a Washington session
law says about its dates and vetoes, and record an event on each effective and expiry date.

1. `fetch_text` queues a `parse_enactment` job when it stores the text of a Washington session
   law (`is_session_law`). `queue_existing` queues one for each session law fetched before K-68.
2. The job reads the stored PDF (the raw payload, rule 3), parses it (`text.enactment.parse`),
   and writes core.enactments, core.enactment_dates, and core.vetoed_sections. The rows change
   only when the parsed result's hash changes (rule 4); `first_parsed_at` never moves.
3. Each text worker run calls `record_due_dates`: for every stated effective or expiry date that
   has arrived in the state's time zone, one `law.effective` or `law.expires` event per bill,
   kind, and date, through core.record_event() (rule 26), whose key keeps it to one. A date
   before the law's `first_parsed_at` is history and never alerts (rule 5), so loading old
   session laws writes no events. A date that did not parse has no event: the page shows "Not
   available".

Runs as the normalizer, the only writer of core (rule 2).

    python -m kestrel_ingest.text.after_enactment --queue-existing

queues the jobs for session laws whose text is already stored.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import defaultdict
from dataclasses import asdict
from datetime import UTC, date, datetime
from typing import Any, Literal, Protocol
from urllib.parse import unquote, urlsplit

from kestrel_ingest.jobs import PermanentJobError
from kestrel_ingest.pipeline.commit import record_law_date
from kestrel_ingest.text.enactment import PARSER_VERSION, Enactment, parse

KIND = "parse_enactment"

Outcome = Literal["added", "changed", "unchanged"]


class PdfStore(Protocol):
    def get(self, key: str) -> bytes: ...


def is_session_law(url: str) -> bool:
    """A Washington session law PDF: `lawfilesext.leg.wa.gov/.../Session Laws/House/1710-S3.SL.pdf`
    (the path may be percent-encoded)."""
    parts = urlsplit(url)
    path = unquote(parts.path)
    return (
        (parts.hostname or "").lower() == "lawfilesext.leg.wa.gov"
        and "/Session Laws/" in path
        and path.lower().endswith(".sl.pdf")
    )


def queue_enactment(cur: Any, version_id: str) -> None:
    queue_enactments(cur, [version_id])


def queue_enactments(cur: Any, version_ids: list[str]) -> None:
    """`queue_enactment` for many versions in one statement (decision 0313)."""
    if not version_ids:
        return
    cur.execute(
        "insert into ingest.jobs (kind, payload, dedupe_key)"
        " select %s, jsonb_build_object('version_id', v), %s || v"
        " from unnest(%s::text[]) with ordinality x(v, i) order by i on conflict do nothing",
        (KIND, f"{KIND}:", [str(v) for v in version_ids]),
    )


def content_hash(e: Enactment) -> bytes:
    """SHA-256 of what the page shows: every parsed field except the run log notes."""
    body = asdict(e)
    body.pop("notes")
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).digest()


def store_enactment(cur: Any, version_id: str, bill_id: str, e: Enactment) -> Outcome:
    """Write one session law's parsed result. Unchanged, it writes nothing (rule 4)."""
    h = content_hash(e)
    cur.execute(
        "select content_hash from core.enactments where version_id = %s for update", (version_id,)
    )
    row = cur.fetchone()
    if row is not None and bytes(row[0]) == h:
        return "unchanged"
    if row is None:
        cur.execute(
            "insert into core.enactments (version_id, bill_id, parser_version, content_hash,"
            " approved_on, partial_veto, veto_message) values (%s, %s, %s, %s, %s, %s, %s)",
            (version_id, bill_id, PARSER_VERSION, h, e.approved_on, e.partial_veto, e.veto_message),
        )
    else:
        cur.execute(
            "update core.enactments set parser_version = %s, content_hash = %s, approved_on = %s,"
            " partial_veto = %s, veto_message = %s, changed_at = now() where version_id = %s",
            (PARSER_VERSION, h, e.approved_on, e.partial_veto, e.veto_message, version_id),
        )
        cur.execute("delete from core.enactment_dates where version_id = %s", (version_id,))
        cur.execute("delete from core.vetoed_sections where version_id = %s", (version_id,))
    for i, d in enumerate(e.dates, start=1):
        cur.execute(
            "insert into core.enactment_dates (version_id, ordinal, bill_id, kind, on_date,"
            " sections, except_sections, cite, quote)"
            " values (%s, %s, %s, %s, %s, %s::smallint[], %s::smallint[], %s, %s)",
            (
                version_id,
                i,
                bill_id,
                d.kind,
                d.on_date,
                list(d.sections),
                list(d.except_sections),
                d.cite,
                d.quote,
            ),
        )
    for v in e.vetoed:
        cur.execute(
            "insert into core.vetoed_sections (version_id, section, bill_id, partial, heading,"
            " excerpt) values (%s, %s, %s, %s, %s, %s)",
            (version_id, v.section, bill_id, v.partial, v.heading, v.excerpt),
        )
    return "added" if row is None else "changed"


def parse_enactment(conn: Any, store: PdfStore, version_id: str) -> Outcome:
    """The `parse_enactment` job: parse the stored session law PDF and store the result."""
    cur = conn.cursor()
    cur.execute(
        "select bill_id, url, pdf_object_key from core.bill_versions where id = %s", (version_id,)
    )
    row = cur.fetchone()
    conn.commit()
    if row is None:
        raise PermanentJobError(f"no core.bill_versions row {version_id}")
    bill_id, url, key = str(row[0]), row[1], row[2]
    if key is None:
        raise PermanentJobError(f"{url}: no stored PDF to parse")
    pdf = store.get(key)
    if not pdf.startswith(b"%PDF-"):
        raise PermanentJobError(f"{url}: the stored payload is not a PDF")
    result = parse(pdf)
    try:
        outcome = store_enactment(cur, version_id, bill_id, result)
    except Exception:
        conn.rollback()
        raise
    conn.commit()
    for note in result.notes:
        print(f"parse_enactment {url}: {note}", file=sys.stderr)
    return outcome


_DUE = """
select e.bill_id, d.kind, d.on_date, d.sections, d.except_sections, d.cite, e.version_id,
       b.session_law_cite
  from core.enactment_dates d
  join core.enactments e on e.version_id = d.version_id
  join core.bills b on b.id = e.bill_id
  join core.jurisdictions j on j.id = b.jurisdiction_id
 where d.kind in ('effective', 'expires') and d.on_date is not null
   and d.on_date <= (%s::timestamptz at time zone j.timezone)::date
   and d.on_date >= (e.first_parsed_at at time zone j.timezone)::date
   and not exists (
     select 1 from core.event_keys k
      where k.bill_id = e.bill_id and k.type = 'law.' || d.kind
        and k.dedupe_key = 'enactment:' || d.on_date::text)
 order by e.bill_id, d.on_date, d.kind, d.ordinal
"""


def record_due_dates(conn: Any, run_id: int, at: datetime | None = None) -> int:
    """Record the date events that are due (step 3) and return how many were new."""
    cur = conn.cursor()
    cur.execute(_DUE, (at or datetime.now(UTC),))
    groups: dict[tuple[str, str, date], list[tuple[Any, ...]]] = defaultdict(list)
    for row in cur.fetchall():
        groups[(str(row[0]), row[1], row[2])].append(tuple(row))
    recorded = 0
    try:
        for (bill_id, kind, on_date), rows in groups.items():
            whole = any(not r[3] for r in rows)
            payload = {
                "on_date": on_date.isoformat(),
                "whole_act": whole,
                "sections": sorted({int(s) for r in rows for s in r[3]}),
                "except_sections": sorted({int(s) for r in rows if not r[3] for s in r[4]}),
                "cites": sorted({r[5] for r in rows}),
                "version_id": str(rows[0][6]),
                "session_law": rows[0][7],
            }
            if record_law_date(cur, bill_id, kind, on_date, payload, run_id) is not None:
                recorded += 1
    except Exception:
        conn.rollback()
        raise
    conn.commit()
    return recorded


def queue_existing(conn: Any) -> int:
    """Queue a parse job for each session law whose text was stored before K-68."""
    cur = conn.cursor()
    cur.execute(
        "select v.id, v.url from core.bill_versions v where v.pdf_object_key is not null"
        " and v.removed_at is null and v.url ilike %s"
        " and not exists (select 1 from core.enactments e where e.version_id = v.id)",
        ("%/Session Laws/%",),
    )
    ids = [str(i) for i, url in cur.fetchall() if is_session_law(url)]
    for version_id in ids:
        queue_enactment(cur, version_id)
    conn.commit()
    return len(ids)


def main(argv: list[str] | None = None) -> int:
    from kestrel_ingest.db import connect
    from kestrel_ingest.text.worker import _normalizer_url

    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--queue-existing", action="store_true", required=True)
    parser.parse_args(argv)
    conn = connect(_normalizer_url())
    try:
        print(f"queued {queue_existing(conn)} parse_enactment jobs")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
