"""Bill events for lobbying and committee sign-ins (K-1041, decision 0911).

Two event types, both through core.record_event() (rule 26):

- `lobbying.reported`: an organization's federal registration or report (LDA.gov) or Washington
  L-2 report names the bill for the first time in its session. One event per bill per day of
  detection in the bill's own time zone (dedupe key `lobbying:<day>`).
- `testimony.added`: organizations signed in on the bill at a hearing, or their positions changed
  (Arizona and Texas). One event per hearing item per day (`testimony:<item>:<day>`).

A later run on the same day adds its organizations to that day's event, so the feed, the bell and
the digests name all of them; an instant email or Slack message already sent keeps its words.

The payload names organizations only, at most MAX_ORGS of them, then a count (`orgCount`). It never
holds a person's name (rule 11): a lobbyist, a registrant contact or a witness is not named, and
individuals who signed in are counts. A position is given only where the source states one.

Callers decide when: never on a backfill, a first load, a repair, a relink of old reports, or an
amendment of a known report (rule 5). `record` refuses a backfill run itself as well.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

MAX_ORGS = 10
SET = 500  # rows one statement writes
# The stored day events of the bills whose key was taken.
_DAY_EVENTS = (
    "select k.bill_id::text, e.event_id, e.detected_at, e.payload"
    " from unnest(%s::uuid[], %s::text[]) as x(bill_id, key)"
    " join core.event_keys k on k.bill_id = x.bill_id and k.type = 'lobbying.reported'"
    " and k.dedupe_key = x.key"
    " join core.bill_events e on e.event_id = k.id"
)
LOBBYING = "lobbying.reported"
TESTIMONY = "testimony.added"
# Each source's own words, shown beside the link.
SOURCE_LABELS = {"lda": "LDA.gov", "pdc": "Washington Public Disclosure Commission",
                 "az-rts": "Arizona Legislature", "tx-witness": "Texas Legislature"}  # fmt: skip


@dataclass(frozen=True)
class Named:
    """One organization newly on a bill."""

    bill_id: str
    org_id: str
    org_name: str
    kind: str  # 'registration' or 'report' (lobbying); 'signin' (testimony)
    url: str | None = None
    position: str | None = None  # 'pro', 'con', 'other': only where the source states it
    people: int | None = None  # how many signed in for the organization (testimony)


def _is_backfill(cur: Any, run_id: int) -> bool:
    cur.execute("select kind = 'backfill' from ingest.runs where id = %s", (run_id,))
    row = cur.fetchone()
    return bool(row and row[0])


def _day(cur: Any, bill_id: str) -> str:
    """Today in the bill's own time zone (rule 7)."""
    cur.execute(
        "select (now() at time zone j.timezone)::date::text from core.bills b"
        " join core.jurisdictions j on j.id = b.jurisdiction_id where b.id = %s",
        (bill_id,),
    )
    return str(cur.fetchone()[0])


def _days(cur: Any, bill_ids: list[str]) -> dict[str, str]:
    """`_day` for many bills."""
    cur.execute(
        "select b.id::text, (now() at time zone j.timezone)::date::text from core.bills b"
        " join core.jurisdictions j on j.id = b.jurisdiction_id where b.id = any(%s::uuid[])",
        (bill_ids,),
    )
    return {str(r[0]): str(r[1]) for r in cur.fetchall()}


def _sets(items: list[str]) -> Iterator[list[str]]:
    for start in range(0, len(items), SET):
        yield items[start : start + SET]


def _entry(n: Named) -> dict[str, Any]:
    out: dict[str, Any] = {"orgId": n.org_id, "name": n.org_name, "kind": n.kind}
    if n.url:
        out["url"] = n.url
    if n.position:
        out["position"] = n.position
    if n.people is not None:
        out["people"] = n.people
    return out


def merge_payload(
    old: dict[str, Any] | None, found: list[Named], extra: dict[str, Any]
) -> dict[str, Any]:
    """The day's payload: every organization's id in `orgIds`, the first MAX_ORGS by name in
    `orgs`, and `orgCount`. An organization already named keeps its first entry."""
    entries: dict[str, dict[str, Any]] = {}
    ids: list[str] = []
    if old:
        for e in old.get("orgs") or []:
            entries[str(e["orgId"])] = e
        ids = [str(i) for i in old.get("orgIds") or []]
    for n in sorted(found, key=lambda x: (x.org_name.lower(), x.org_id)):
        if n.org_id not in ids:
            ids.append(n.org_id)
            entries.setdefault(n.org_id, _entry(n))
        elif n.org_id in entries and n.position and entries[n.org_id].get("position") != n.position:
            entries[n.org_id] = _entry(n)  # a changed position replaces the one shown
    shown = sorted(entries.values(), key=lambda e: (str(e["name"]).lower(), str(e["orgId"])))
    # Keep the shown list to MAX_ORGS; an organization past it is still counted.
    shown = shown[:MAX_ORGS]
    kinds = sorted(set((old or {}).get("kinds") or []) | {n.kind for n in found})
    out = {**(old or {}), **extra, "orgs": shown, "orgIds": ids, "orgCount": len(ids),
           "kinds": kinds}  # fmt: skip
    if not out.get("url"):
        out["url"] = next((e.get("url") for e in shown if e.get("url")), None)
    return out


def record(
    cur: Any,
    type_: str,
    bill_id: str,
    key_prefix: str,
    found: list[Named],
    extra: dict[str, Any],
    run_id: int,
    occurred_on: Any = None,
) -> str:
    """Write or extend the day's event for one bill. Returns 'added', 'extended' or 'same'."""
    if not found or _is_backfill(cur, run_id):
        return "same"
    from kestrel_ingest.pipeline import commit  # the writer of every bill event (rule 26)

    day = _day(cur, bill_id)
    key = f"{key_prefix}:{day}"
    payload = merge_payload(None, found, extra)
    write = commit.record_lobbying_reported if type_ == LOBBYING else commit.record_testimony_added
    # A lobbying filing is no act of the legislature, so it has no occurred_on (the bell and the
    # email then show the detection time); a sign-in carries its hearing's day.
    on = occurred_on
    if write(cur, bill_id, key, on, payload, run_id) is not None:  # with its match_event job
        return "added"
    cur.execute(
        "select e.event_id, e.detected_at, e.payload from core.bill_events e"
        " join core.event_keys k on k.id = e.event_id"
        " where k.bill_id = %s and k.type = %s and k.dedupe_key = %s",
        (bill_id, type_, key),
    )
    row = cur.fetchone()
    if row is None:  # the key's event is in a dropped partition: nothing to extend
        return "same"
    old = row[2] if isinstance(row[2], dict) else json.loads(row[2])
    merged = merge_payload(old, found, extra)
    if merged == old:
        return "same"
    commit.extend_day_event(cur, row[0], row[1], merged)
    return "extended"


def record_lobbying(
    cur: Any, found: list[Named], source: str, run_id: int, *, label: str | None = None
) -> dict[str, int]:
    """One `lobbying.reported` per bill for this run's newly named organizations. The statements
    grow with the bills only by one per SET: a publication can name thousands."""
    counts = {"lobbying_events": 0, "lobbying_events_extended": 0}
    if not found or _is_backfill(cur, run_id):
        return counts
    from kestrel_ingest.pipeline import commit  # the writer of every bill event (rule 26)

    by_bill: dict[str, list[Named]] = {}
    for n in found:
        by_bill.setdefault(n.bill_id, []).append(n)
    extra = {"source": source, "sourceLabel": label or SOURCE_LABELS[source]}
    days = _days(cur, sorted(by_bill))
    for bills in _sets(sorted(by_bill)):
        rows = [
            (b, f"lobbying:{days[b]}", merge_payload(None, by_bill[b], extra)) for b in bills
        ]  # fmt: skip
        made = commit.record_lobbying_reported_set(cur, rows, run_id)
        counts["lobbying_events"] += len(made)
        refused = [(b, key) for b, key, _ in rows if b not in made]
        if not refused:
            continue
        cur.execute(_DAY_EVENTS, ([b for b, _ in refused], [k for _, k in refused]))
        stored = {str(r[0]): r[1:] for r in cur.fetchall()}
        changed = []
        for bill_id, _ in refused:
            if bill_id not in stored:  # the key's event is in a dropped partition
                continue
            event_id, detected_at, payload = stored[bill_id]
            old = payload if isinstance(payload, dict) else json.loads(payload)
            merged = merge_payload(old, by_bill[bill_id], extra)
            if merged != old:
                changed.append((event_id, detected_at, merged))
        if changed:
            commit.extend_day_events(cur, changed)
        counts["lobbying_events_extended"] += len(changed)
    return counts
