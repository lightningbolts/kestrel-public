"""Rows and disk size per state after the backfill (TASKS.md K-03, spec section 14).

    python -m kestrel_ingest.openstates.report --manifest dump.json --out docs/decisions/<file>.md

Reads `os` from OS_DATABASE_URL (default STAGING_DATABASE_URL) and core from DATABASE_URL.
"Match" says that core holds exactly the bills, actions, and votes the latest backfill run
built from the dump for that state. Open States rows can exceed core rows for two reasons, both
counted: copies of one bill merged by the numbering rule, and rows the reader rejected.
Per-state bytes are the summed row sizes (pg_column_size) of each state's rows, without
indexes; the table totals below include indexes and TOAST.
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from kestrel_ingest.db import connect
from kestrel_ingest.openstates.backfill import DumpManifest
from kestrel_ingest.openstates.jurisdictions import BY_ID

_OS_COUNTS = """
with s as (select id, jurisdiction_id j from os.opencivicdata_legislativesession),
b as (select s.j, count(*) n, sum(pg_column_size(b.*)) z from os.opencivicdata_bill b
      join s on s.id = b.legislative_session_id group by 1),
a as (select s.j, count(*) n, sum(pg_column_size(a.*)) z from os.opencivicdata_billaction a
      join os.opencivicdata_bill b on b.id = a.bill_id join s on s.id = b.legislative_session_id
      group by 1),
v as (select s.j, count(*) n, sum(pg_column_size(v.*)) z from os.opencivicdata_voteevent v
      join s on s.id = v.legislative_session_id group by 1),
c as (select s.j, sum(pg_column_size(c.*)) z from os.opencivicdata_votecount c
      join os.opencivicdata_voteevent v on v.id = c.vote_event_id
      join s on s.id = v.legislative_session_id group by 1),
p as (select s.j, count(*) n, sum(pg_column_size(p.*)) z from os.opencivicdata_personvote p
      join os.opencivicdata_voteevent v on v.id = p.vote_event_id
      join s on s.id = v.legislative_session_id group by 1)
select b.j, b.n, coalesce(a.n, 0), coalesce(v.n, 0), coalesce(p.n, 0),
       b.z + coalesce(a.z, 0) + coalesce(v.z, 0) + coalesce(c.z, 0) + coalesce(p.z, 0)
from b left join a using (j) left join v using (j) left join c using (j) left join p using (j)
"""

_CORE_COUNTS = """
with b as (select jurisdiction_id j, count(*) n, sum(pg_column_size(b.*)) z
           from core.bills b group by 1),
a as (select b.jurisdiction_id j, count(*) n, sum(pg_column_size(a.*)) z
      from core.bill_actions a join core.bills b on b.id = a.bill_id
      where a.removed_at is null group by 1),
v as (select s.jurisdiction_id j, count(*) n, sum(pg_column_size(v.*)) z
      from core.votes v join core.sessions s on s.id = v.session_id
      where v.removed_at is null group by 1),
c as (select s.jurisdiction_id j, count(*) n, sum(pg_column_size(c.*)) z
      from core.vote_casts c join core.votes v on v.id = c.vote_id
      join core.sessions s on s.id = v.session_id group by 1),
i as (select b.jurisdiction_id j, sum(pg_column_size(i.*)) z
      from core.bill_source_ids i join core.bills b on b.id = i.bill_id group by 1)
select b.j, b.n, coalesce(a.n, 0), coalesce(v.n, 0), coalesce(c.n, 0),
       b.z + coalesce(a.z, 0) + coalesce(v.z, 0) + coalesce(c.z, 0) + coalesce(i.z, 0)
from b left join a using (j) left join v using (j) left join c using (j) left join i using (j)
"""

_RUNS = """
select distinct on (jurisdiction_id) jurisdiction_id, id, status, counts
from ingest.runs where adapter = 'openstates' and kind = 'backfill'
  and status in ('succeeded', 'partial')
order by jurisdiction_id, id desc
"""

# Identifiers that repeat across one state's Open States sessions with the same title: the
# carry-over candidates a numbering rule (kestrel_ingest.openstates.numbering) may merge.
_REPEATS = """
select s.jurisdiction_id, count(*) from (
  select s.jurisdiction_id, b.identifier, b.title
  from os.opencivicdata_bill b join os.opencivicdata_legislativesession s
    on s.id = b.legislative_session_id
  group by 1, 2, 3 having count(distinct s.id) > 1) s
group by 1
"""

_OS_TABLES = """
select c.relname, pg_total_relation_size(c.oid) from pg_class c
join pg_namespace n on n.oid = c.relnamespace
where n.nspname = %s and c.relkind in ('r', 'p') order by 2 desc
"""


# The core tables the Open States backfill writes.
BACKFILL_TABLES = {
    "jurisdictions",
    "chambers",
    "sessions",
    "committees",
    "bills",
    "bill_source_ids",
    "bill_actions",
    "votes",
    "vote_casts",
}


def _rows(conn: Any, sql: str, *params: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, params)
    return [tuple(r) for r in cur.fetchall()]


def _mb(n: int | None) -> str:
    return f"{(n or 0) / 1_000_000:,.1f}"


def build_report(source: Any, target: Any, manifest: DumpManifest) -> str:
    os_counts = {r[0]: r[1:] for r in _rows(source, _OS_COUNTS)}
    core = {r[0]: r[1:] for r in _rows(target, _CORE_COUNTS)}
    runs = {r[0]: r[1:] for r in _rows(target, _RUNS)}
    repeats = dict(_rows(source, _REPEATS))
    now = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        "# Open States backfill: rows and disk size per state",
        "",
        f"- Generated: {now}",
        f"- Dump: {manifest.url}",
        f"- SHA-256: `{manifest.sha256}`, {manifest.bytes:,} bytes, R2 key `{manifest.object_key}`",
        "- Made by `python -m kestrel_ingest.openstates.report` (K-03).",
        "",
        "## Rows",
        "",
        "Match: core holds exactly what the latest backfill run built from the dump. Merged:",
        "Open States copies of one bill folded together by the numbering rule. Rejected: rows",
        "the reader could not read; the run's `errors` lists them.",
        "",
        "| State | os bills | core bills | os actions | core actions | os votes | core votes"
        " | merged | rejected | match |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    totals = [0] * 8
    skipped = []
    for jid in sorted(os_counts, key=lambda j: BY_ID[j].abbr if j in BY_ID else j):
        if jid not in BY_ID:
            skipped.append(jid)
            continue
        ob, oa, ov, _op, _oz = os_counts[jid]
        cb, ca, cv, _cc, _cz = core.get(jid, (0, 0, 0, 0, 0))
        counts = runs.get(jid, (None, None, {}))[2] or {}
        expected = (counts.get("bills"), counts.get("actions"), counts.get("votes"))
        match = "yes" if expected == (cb, ca, cv) else "no"
        merged, rejected = counts.get("merged_bills", 0), counts.get("errors", 0)
        values = [ob, cb, oa, ca, ov, cv, merged, rejected]
        totals = [t + v for t, v in zip(totals, values, strict=True)]
        lines.append(
            f"| {BY_ID[jid].abbr} | " + " | ".join(str(v) for v in values) + f" | {match} |"
        )
    lines.append("| **All** | " + " | ".join(f"**{t}**" for t in totals) + " | |")
    if skipped:
        lines += ["", "Jurisdictions in the dump that Kestrel does not load: " + ", ".join(skipped)]

    lines += [
        "",
        "## Disk per state",
        "",
        "Summed row sizes in MB (1 MB = 1,000,000 bytes), indexes not included. os counts bills,",
        "actions, vote events, vote counts, and person votes; core counts bills, source ids,",
        "actions, votes, and vote casts.",
        "",
        "| State | os MB | core MB | core vote casts | carry-over candidates |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    os_total = core_total = 0
    for jid in sorted((j for j in os_counts if j in BY_ID), key=lambda j: BY_ID[j].abbr):
        oz = os_counts[jid][4] or 0
        cc, cz = core.get(jid, (0, 0, 0, 0, 0))[3:5]
        os_total += oz
        core_total += cz or 0
        lines.append(
            f"| {BY_ID[jid].abbr} | {_mb(oz)} | {_mb(cz)} | {cc} | {repeats.get(jid, 0)} |"
        )
    lines.append(f"| **All** | **{_mb(os_total)}** | **{_mb(core_total)}** | | |")

    for label, conn, schema in (("os (staging)", source, "os"), ("core", target, "core")):
        lines += [
            "",
            f"## Table sizes: {label}",
            "",
            "| Table | MB, with indexes |",
            "| --- | ---: |",
        ]
        total = 0
        for name, size in _rows(conn, _OS_TABLES, schema):
            total += size
            if (schema == "os" and size >= 1_000_000) or name in BACKFILL_TABLES:
                lines.append(f"| {schema}.{name} | {_mb(size)} |")
        lines.append(f"| **All {schema}** (every table) | **{_mb(total)}** |")
        (db_size,) = _rows(conn, "select pg_database_size(current_database())")[0]
        lines.append(f"| Whole database | {_mb(db_size)} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    source_url = os.environ.get("OS_DATABASE_URL") or os.environ.get("STAGING_DATABASE_URL")
    target_url = os.environ.get("DATABASE_URL")
    if not source_url or not target_url:
        print("set OS_DATABASE_URL (or STAGING_DATABASE_URL) and DATABASE_URL", file=sys.stderr)
        return 2
    source, target = connect(source_url), connect(target_url)
    try:
        args.out.write_text(build_report(source, target, DumpManifest.load(args.manifest)))
    finally:
        source.close()
        target.close()
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
