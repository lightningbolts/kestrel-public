"""K-860. Run with --enqueue once, then without it to resume pending batches.

Each job reads one UUID page. The next cursor and the normalizer's updates commit together
when jobs.complete settles this job. Advance past unknown orders too, never page by offset.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import defaultdict
from functools import lru_cache
from typing import Any

from kestrel_ingest import jobs
from kestrel_ingest.adapters.ca_leginfo.parse import vote_time
from kestrel_ingest.adapters.me_legislature import parse as me
from kestrel_ingest.adapters.mn_legislature import parse as mn
from kestrel_ingest.adapters.mo_legislature import journals as mo
from kestrel_ingest.adapters.nh_gencourt import parse as nh
from kestrel_ingest.adapters.nj_njleg import parse as nj
from kestrel_ingest.backfill.db import connect
from kestrel_ingest.fast.live import raw_store
from kestrel_ingest.openstates.source import parse_os_date, vote_sequence
from kestrel_ingest.pipeline.raw_store import RawStore
from kestrel_ingest.pipeline.vote_order import Order, fill_order

KIND = "backfill_vote_order"
_START = "00000000-0000-0000-0000-000000000000"

# Match only the writer's roll-call keys. In particular a Maryland committee sheet names
# the bill, and a Wisconsin committee key does not name a floor roll call.
_KEYS = {
    "wa-wslws": r"wa-wslws:[^:]+:[^:]+:(\d+):.*",
    "al-alison": r"al-alison:[^:]+:[^:]+:(\d+):.*",
    "ms-billstatus": r"ms-billstatus:[^:]+:[^:]+:(\d+):.*",
    "ne-legislature": r"ne-legislature/vote/(\d+)",
    "sd-legislature": r"sd-legislature/vote/(\d+)",
    "id-legislature": r"[^/]+/[^/]+/(\d+)",
    "ak-basis": r"\d+/[HSJ](\d+)",
    "md-mgaleg": r"[^/]+/votes/[^/]+/(\d+)",
    "ma-malegislature-votes": r"ma-malegislature:[^:]+:[^:]+:(\d+)",
    "nm-nmlegis": r"nm-nmlegis:[^:]+:[^:]+:(\d+)",
    "wi-legis": r"[as]v(\d+)",
    "fl-flhouse": r".+/vote/(\d+)",
}


def key_order(writer: str, key: str) -> Order:
    if writer == "ca-leginfo":
        _, stamp, seq, _ = key.split("|")
        return int(seq) if seq else None, vote_time(stamp)
    if writer in _KEYS and (match := re.fullmatch(_KEYS[writer], key)):
        return int(match[1]), None
    return None, None


def raw_sequences(body: bytes, writer: str, scope: str) -> dict[str, int | None]:
    """One read per shared journal, API response or summary. Never refetch a source."""
    if writer == "me-legislature":
        return {
            f"rollcall/{r['RollcallID']}": r["SerialNumber"]
            for item in me.items(body)
            for r in item["Rollcalls"]
        }
    if writer == "mo-legislature-journal":
        _, calls = mo.parse_journal(body, scope)
        return {c.source_key: c.day_seq for c in calls if c.bill}
    if writer == "mn-legislature-votes":
        _, house, session, name = scope.split(":")
        if house == "house":
            return {mn.house_key(session, h): h.day_seq for h in mn.parse_house_details(body)}
        return {mn.senate_key(session, name, s): s.number for s in mn.parse_journal(body)}
    if writer == "nh-gencourt":
        result: dict[str, int | None] = {}
        occurrences: dict[str, int] = defaultdict(int)
        for c in sorted(nh.roll_calls(body), key=lambda r: r.number):
            key = nh.vote_key(c.session, c.body, c.bill, c.voted_at.date(), c.yeas, c.nays)
            # The live parser takes matching summaries in roll order and suffixes repeats.
            occurrences[key] += 1
            n = occurrences[key]
            result[key if n == 1 else f"{key}/{n}"] = c.number
        return result
    # NJ's zip is grouped by bill. Only the separately stored totals have Sequence_Number.
    session, bill = scope.split(":")
    found: dict[str, int | None] = {}
    seen: dict[tuple[Any, ...], int] = defaultdict(int)
    for t in nj.parse_totals(body):
        group = (t.house, t.voted_on, t.action)
        seen[group] += 1
        roll = nj.FloorRollCall(t.house, nj.parse_bill(bill), t.voted_on, t.action, seen[group], ())
        found[roll.source_key(session)] = t.sequence
    return found


def _openstates(cur: Any, keys: list[str]) -> dict[str, Order]:
    if not keys:
        return {}
    cur.execute(
        """select v.source_key, e.identifier, e.extras, coalesce(e.motion_text, v.motion),
                  a."order", e."order", e.start_date, j.timezone, v.voted_on
             from core.votes v
             left join os.opencivicdata_voteevent e on e.id = v.source_key
             left join os.opencivicdata_billaction a on a.id = e.bill_action_id
             join core.chambers ch on ch.id = v.chamber_id
             join core.jurisdictions j on j.id = ch.jurisdiction_id
            where v.source_key = any(%s::text[])""",
        (keys,),
    )
    orders: dict[str, Order] = {}
    for key, identifier, extras, motion, action, order, start, zone, voted_on in cur.fetchall():
        # A replaced dump can lose the event. Its stored motion can still name a roll.
        day, at = parse_os_date(start, zone) if start else (voted_on, None)
        if day == voted_on:
            orders[key] = vote_sequence(identifier or "", extras or {}, motion, action, order), at
    return orders


def _actions(cur: Any, keys: list[str]) -> dict[str, Order]:
    """Recover the bill history position from the stored actions, including House votes
    whose Hawaii parser would need the roster to reconstruct casts from the raw page."""
    if not keys:
        return {}
    cur.execute(
        """select v.source_key, min(a.ordinal)
             from core.votes v join core.bill_actions a
               on a.bill_id = v.bill_id and a.chamber_id = v.chamber_id
              and a.acted_on = v.voted_on and a.removed_at is null
            where v.source_key = any(%s::text[])
              and case when left(v.source_key, 3) = 'ny/' then
                    case when v.motion_kind = 'committee'
                         then 'committee-passage' = any(a.classification)
                         else a.classification && array['passage','failure'] end
                  else starts_with(a.description, regexp_replace(v.motion, ' [(][A-Z/]+[)]$', ''))
                  end
            group by v.source_key having count(*) = 1""",
        (keys,),
    )
    return {key: (ordinal, None) for key, ordinal in cur.fetchall()}


def _put(cur: Any, after: str) -> None:
    cur.execute(
        """insert into ingest.jobs (kind, payload, dedupe_key)
           values (%s, %s::jsonb, %s) on conflict do nothing""",
        (KIND, json.dumps({"after": after}), after),
    )


def enqueue(conn: Any) -> None:
    cur = conn.cursor()
    cur.execute(
        "select 1 from ingest.jobs where kind = %s and status in ('pending','running') limit 1",
        (KIND,),
    )
    if not cur.fetchone():
        _put(cur, _START)
    conn.commit()


def run(conn: Any, store: RawStore, *, batch: int = 500, limit: int = 10000) -> int:
    changed = 0

    @lru_cache(maxsize=32)
    def read(obj: str, writer: str, scope: str) -> dict[str, int | None]:
        return raw_sequences(store.get(obj), writer, scope)

    def handle(job: jobs.Job) -> None:
        nonlocal changed
        cur = conn.cursor()
        cur.execute(
            """select v.id, v.source_key, r.adapter, v.chamber_id, o.object_key
                 from core.votes v join ingest.runs r on r.id = v.last_run_id
                 left join ingest.raw_objects o on o.id = v.raw_object_id
                where v.id > %s::uuid and v.record_kind = 'roll_call' and v.day_seq is null
                order by v.id limit %s""",
            (job.payload["after"], batch),
        )
        rows = cur.fetchall()
        orders = _openstates(cur, [k for _, k, w, _, _ in rows if w == "openstates"])
        actions = {"ny-nysenate", "hi-capitol", "pr-sutra", "nh-gencourt"}
        orders.update(_actions(cur, [k for _, k, w, _, _ in rows if w in actions]))
        # The NJ and NH votes reference the zip and docket respectively. Their
        # separate official summaries are stored by URL. Fetch the keys in one read.
        summaries: dict[str, tuple[str, str, str]] = {}
        for _, key, writer, chamber, obj in rows:
            if writer in _KEYS or writer == "ca-leginfo":
                orders[key] = key_order(writer, key)
            elif writer in ("me-legislature", "mo-legislature-journal", "mn-legislature-votes"):
                scope = ":".join(key.split(":")[:4]) if writer.startswith("mn-") else chamber
                if obj:
                    orders[key] = read(obj, writer, scope).get(key), None
            elif writer in ("nj-njleg-votes", "nh-gencourt"):
                if writer == "nj-njleg-votes":
                    _, session, _, _, bill, _, ordinal = key.split(":")
                    orders[key] = int(ordinal), None
                    url = nj.totals_url(bill, nj.session_years(session)[0])
                    scope = f"{session}:{bill}"
                else:
                    url, scope = nh.url("summary"), ""
                summaries[key] = url, writer, scope
        if summaries:
            cur.execute(
                """select urls.url, r.object_key from unnest(%s::text[]) urls(url)
                     cross join lateral (
                       select object_key from ingest.raw_objects where url = urls.url
                          and http_status = 200 order by fetched_at desc limit 1) r""",
                (sorted({url for url, _, _ in summaries.values()}),),
            )
            objects = dict(cur.fetchall())
            for key, (url, writer, scope) in summaries.items():
                if url in objects:
                    seq = read(objects[url], writer, scope).get(key)
                    if seq is not None:
                        orders[key] = seq, None
        changed += fill_order(cur, orders)
        if len(rows) == batch:
            _put(cur, str(rows[-1][0]))

    counts = jobs.run_pending(conn, {KIND: handle}, limit=limit)
    if counts.get("pending") or counts.get("dead") or counts.get("lost"):
        raise RuntimeError(f"{KIND}: {counts}, see ingest.jobs.last_error")
    return changed


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--enqueue", action="store_true")
    args = parser.parse_args()
    with connect() as conn:
        if args.enqueue:
            enqueue(conn)
        print(f"Filled {run(conn, raw_store())} votes")
