"""Write one bill's testimony record for one hearing (K-469, decisions 0113 and 0522).

The normalizer's writer of `core.hearings`, `core.hearing_items`, `core.testimony` and
`core.testimony_counts` for a witness list source. What reaches it holds no person: an
organization's name and how many people signed in for it, and how many individuals signed in
per position and mode (rule 11). The parser of each source drops the names before this point.

* **Hearing.** One row per meeting, keyed by the source (`source_key`), shared by every bill the
  meeting heard. Status `held`. Its committee is the stored committee the printed name fits
  (`committee_refs.resolve`), else none, and is set later when it can be.
* **Item.** One `public_hearing` item per bill per hearing, found again by `testimony_key` (the
  source's bill key), so its ordinal never moves.
* **Rows.** The item's testimony and counts are replaced exactly: a row the list no longer has
  is deleted, a changed count is updated, a new one inserted. The same list again writes nothing
  (rule 4).
* **Events (K-1041, decision 0911).** A live run names `events_source`: organizations newly signed
  in on the item, or signed in with a new position, record one `testimony.added` per item per day
  through `lobbying.events` (rule 26). Organizations by name, individuals as counts (rule 11). A
  backfill or first read passes none and records nothing (rule 5), and a row only relinked to an
  organization it already named records nothing either.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from kestrel_ingest.lobbying import events
from kestrel_ingest.orgs import OrgMatcher
from kestrel_ingest.pipeline.commit import (
    drop_hearing_items,
    write_hearing_item,
    write_held_hearing,
)
from kestrel_ingest.pipeline.committee_refs import CommitteeRow


@dataclass(frozen=True)
class OrgRow:
    name: str
    normalized: str
    position: str  # 'pro', 'con', 'other'
    mode: str  # 'testify', 'position_only', 'written'
    people: int


@dataclass(frozen=True)
class ItemRecord:
    """One bill's record at one hearing."""

    hearing_key: str  # core.hearings.source_key
    jurisdiction_id: str
    session_id: str
    chamber_id: str
    committee: str  # the printed name
    starts_at: datetime
    item_key: str  # core.hearing_items.testimony_key: the bill as the source keys it
    bill_id: str
    orgs: tuple[OrgRow, ...]
    individuals: tuple[tuple[str, str, int], ...]  # (position, mode, count)


def _hearing(
    cur: Any,
    r: ItemRecord,
    committees: list[CommitteeRow],
    raw_object_id: int | None,
    run_id: int,
    counts: Counter[str],
) -> str:
    hearing_id, outcome = write_held_hearing(
        cur,
        source_key=r.hearing_key,
        jurisdiction_id=r.jurisdiction_id,
        session_id=r.session_id,
        chamber_id=r.chamber_id,
        committee=r.committee,
        starts_at=r.starts_at,
        committees=committees,
        raw_object_id=raw_object_id,
        run_id=run_id,
    )
    if outcome != "unchanged":
        counts[f"hearings_{outcome}"] += 1
    return hearing_id


def _item(cur: Any, hearing_id: str, r: ItemRecord, counts: Counter[str]) -> str:
    item_id, added = write_hearing_item(cur, hearing_id, r.item_key, r.bill_id)
    if added:
        counts["items_added"] += 1
    return item_id


def write_item(
    cur: Any,
    matcher: OrgMatcher,
    r: ItemRecord,
    committees: list[CommitteeRow],
    *,
    raw_object_id: int | None,
    run_id: int,
    events_source: str | None = None,
) -> Counter[str]:
    """Write one item's record. The caller commits. With `events_source` (a live run), record
    testimony.added for organizations new to the item or to a position on it."""
    counts: Counter[str] = Counter()
    hearing_id = _hearing(cur, r, committees, raw_object_id, run_id, counts)
    item_id = _item(cur, hearing_id, r, counts)

    want: dict[str, tuple[str, str, str, int]] = {}  # source_key -> (org, position, mode, n)
    for o in r.orgs:
        org_id, _ = matcher.match(cur, o.name)
        if org_id is None:
            continue
        key = f"{r.hearing_key}/{r.item_key}/{o.position}/{o.mode}/{o.normalized}"
        want[key] = (org_id, o.position, o.mode, o.people)
    cur.execute(
        "select id::text, source_key, org_id::text, position, mode, people_count,"
        " bill_id::text from core.testimony where hearing_item_id = %s",
        (item_id,),
    )
    have = {str(x[1]): x for x in cur.fetchall()}
    # (org, position) pairs the item held before this list: a new pair is news (K-1041).
    held_pairs = {(str(x[2]), str(x[3])) for x in have.values()}
    news: dict[tuple[str, str], int] = {}
    gone = [str(x[0]) for k, x in have.items() if k not in want]
    if gone:
        cur.execute("delete from core.testimony where id = any(%s::uuid[])", (gone,))
        counts["testimony_removed"] += len(gone)
    for key, (org_id, position, mode, n) in want.items():
        old = have.get(key)
        if old is None:
            cur.execute(
                "insert into core.testimony (hearing_item_id, bill_id, org_id, position, mode,"
                " people_count, source_key, raw_object_id, last_run_id)"
                " values (%s, %s, %s, %s, %s, %s, %s, %s, %s)"
                " on conflict (source_key) do update"
                " set hearing_item_id = excluded.hearing_item_id, bill_id = excluded.bill_id,"
                " org_id = excluded.org_id,"
                " people_count = excluded.people_count, raw_object_id = excluded.raw_object_id,"
                " last_run_id = excluded.last_run_id",
                (item_id, r.bill_id, org_id, position, mode, n, key, raw_object_id, run_id),
            )
            counts["testimony_added"] += 1
            if (org_id, position) not in held_pairs:
                news[(org_id, position)] = news.get((org_id, position), 0) + n
        elif (old[2], int(old[5]), old[6]) != (org_id, n, r.bill_id):
            cur.execute(
                "update core.testimony set org_id = %s, people_count = %s, bill_id = %s,"
                " raw_object_id = %s, last_run_id = %s where id = %s",
                (org_id, n, r.bill_id, raw_object_id, run_id, old[0]),
            )
            counts["testimony_changed"] += 1

    wanted = {(p, m): n for p, m, n in r.individuals if n > 0}
    cur.execute(
        "select position, mode, individual_count from core.testimony_counts"
        " where hearing_item_id = %s",
        (item_id,),
    )
    held = {(str(x[0]), str(x[1])): int(x[2]) for x in cur.fetchall()}
    for p, m in held.keys() - wanted.keys():
        cur.execute(
            "delete from core.testimony_counts where hearing_item_id = %s and position = %s"
            " and mode = %s",
            (item_id, p, m),
        )
        counts["counts_removed"] += 1
    for (p, m), n in wanted.items():
        if held.get((p, m)) == n:
            continue
        cur.execute(
            "insert into core.testimony_counts (hearing_item_id, position, mode,"
            " individual_count, last_run_id) values (%s, %s, %s, %s, %s)"
            " on conflict (hearing_item_id, position, mode) do update"
            " set individual_count = excluded.individual_count, last_run_id = excluded.last_run_id",
            (item_id, p, m, n, run_id),
        )
        counts["counts_written"] += 1
    if events_source and news:
        counts.update(_record(cur, r, item_id, news, events_source, run_id))
    return counts


def _record(
    cur: Any, r: ItemRecord, item_id: str, news: dict[tuple[str, str], int], source: str,
    run_id: int,
) -> Counter[str]:  # fmt: skip
    """One testimony.added for the item today, naming the organizations by name."""
    cur.execute(
        "select id::text, name from core.orgs where id = any(%s::uuid[])",
        (sorted({o for o, _ in news}),),
    )
    names = {str(i): str(n) for i, n in cur.fetchall()}
    found = [
        events.Named(
            bill_id=r.bill_id, org_id=o, org_name=names[o], kind="signin", position=p, people=n
        )  # fmt: skip
        for (o, p), n in sorted(news.items())
        if o in names
    ]
    individuals: dict[str, int] = {}
    for position, _mode, n in r.individuals:
        individuals[position] = individuals.get(position, 0) + n
    extra = {
        "source": source,
        "sourceLabel": events.SOURCE_LABELS[source],
        "committee": r.committee,
        "startsAt": r.starts_at.isoformat(),
        "individuals": individuals,  # counts only (rule 11)
    }
    outcome = events.record(
        cur, events.TESTIMONY, r.bill_id, f"testimony:{item_id}", found, extra, run_id,
        occurred_on=r.starts_at.date(),
    )  # fmt: skip
    return Counter({f"testimony_events_{outcome}": 1} if outcome != "same" else {})


drop_items = drop_hearing_items  # the committer writes the bill tables
