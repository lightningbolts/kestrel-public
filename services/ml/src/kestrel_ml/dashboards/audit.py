"""Audit the district map scores (K-173): for every map and legislator measure, whether the map
has figures today, and what the session rule of decision 0266 gives in a dry run.

    python -m kestrel_ml.dashboards.audit            # print the grid
    python -m kestrel_ml.dashboards.audit --sql      # print the query, to run it elsewhere

Read-only: the query runs in a read-only transaction and writes nothing. It connects with
KESTREL_AUDIT_DATABASE_URL (a read-only role), else the local kestrel_ml database.

Each cell is `ok` (the map has figures for the measure), a reason from maps.REASONS, or
`missing` (no figures and no reason: the blank state this task removes). "before" reads the
stored figures and the reasons the job wrote; "after" is the dry run: the vote session per
chamber and the bill session per legislature (figure_session), and the same tests as
maps.score_reasons. The dry run counts a vote score as present when a current member of the
chamber has a counted cast, and party unity when a current member is also a Democrat or a
Republican; the job itself decides from the figures it writes.
"""

from __future__ import annotations

import argparse
import os
import sys
from typing import Any

from kestrel_ml.dashboards.figures import CURRENT_ROLE, FIGURE_SESSION_KIND, FLOOR_ROLL_CALL
from kestrel_ml.dashboards.maps import ACTIVITY_MEASURES, LABELLED_PARTY, SCORE_MEASURES
from kestrel_ml.dashboards.sessions import session_start
from kestrel_ml.db import connect, ml_url

COUNTED = "('aye', 'nay', 'present', 'not_voting', 'excused', 'absent', 'paired_aye', 'paired_nay')"
PARTISAN = "(r.party ilike 'dem%' or r.party ilike 'rep%' or r.party in ('D', 'R'))"


NO_PARTY = "(case when x0.labelled then 'no_major_parties' else 'nonpartisan' end)"


def audit_sql() -> str:
    """One row per map: state, map key, then before and after for each of SCORE_MEASURES."""
    role = CURRENT_ROLE.format(r="r", day="current_date")
    before = ",\n".join(
        f"""  case when exists (select from ml.dashboard_figures f where f.scope = x0.map_key
                                and f.panel = 'district_map' and f.measure = '{x}') then 'ok'
         else coalesce(p.facts -> 'reasons' ->> '{x}', 'missing') end as "{x}_before\""""
        for x in SCORE_MEASURES
    )
    test = {"enactment_rate": "x0.prime", "median_days": "x0.passed"}
    activity = ",\n".join(
        f"""  case when x0.bsid is null then 'no_bills'
       when not x0.sponsors then 'sponsors_unlinked'
       when {test.get(x, "true")} then 'ok'
       when not x0.prime then 'no_sponsored_bills' else 'no_passed_bills' end as "{x}_after\""""
        for x in ACTIVITY_MEASURES
    )
    return f"""
with s as (
  select * from (
    select s.id, s.jurisdiction_id, s.identifier, s.name, {session_start("s")} as start_date,
           {FIGURE_SESSION_KIND.format(s="s")} = 'special' as special
      from core.sessions s
     where s.parent_id is null) s
   where s.start_date <= current_date
),
vs as (
  select v.session_id, v.chamber_id from core.votes v where {FLOOR_ROLL_CALL.format(v="v")}
   group by 1, 2
),
bs as (select session_id from ml.bill_counts where bills > 0),
m as (
  select m.map_key, m.chamber_id, j.abbr, ch.jurisdiction_id as jur
    from ml.district_maps m
    join core.jurisdictions j on j.id = m.jurisdiction_id
    join core.chambers ch on ch.id = m.chamber_id
),
pick as (
  select m.*,
    (select x.id from s x
      where x.jurisdiction_id = m.jur
        and exists (select from vs where vs.session_id = x.id and vs.chamber_id = m.chamber_id)
        and (not x.special or not coalesce((
          select exists (select from vs where vs.session_id = p.id and vs.chamber_id = m.chamber_id)
            from s p where p.jurisdiction_id = x.jurisdiction_id and not p.special
                       and p.start_date <= x.start_date
           order by p.start_date desc, p.identifier desc limit 1), false))
      order by x.start_date desc, x.special, x.identifier desc limit 1) as vsid,
    (select x.id from s x
      where x.jurisdiction_id = m.jur and exists (select from bs where bs.session_id = x.id)
        and (not x.special or not coalesce((
          select exists (select from bs where bs.session_id = p.id)
            from s p where p.jurisdiction_id = x.jurisdiction_id and not p.special
                       and p.start_date <= x.start_date
           order by p.start_date desc, p.identifier desc limit 1), false))
      order by x.start_date desc, x.special, x.identifier desc limit 1) as bsid
    from m
),
f as (
  select pick.*,
    exists (select from core.vote_casts vc join core.votes v on v.id = vc.vote_id
             where v.session_id = pick.vsid and v.chamber_id = pick.chamber_id
               and {FLOOR_ROLL_CALL.format(v="v")}) as casts,
    exists (select from core.vote_casts vc join core.votes v on v.id = vc.vote_id
             where v.session_id = pick.vsid and v.chamber_id = pick.chamber_id
               and {FLOOR_ROLL_CALL.format(v="v")} and vc.person_id is not null) as linked,
    exists (select from core.vote_casts vc join core.votes v on v.id = vc.vote_id
              join core.person_roles r on r.person_id = vc.person_id and {role}
              join ml.district_shapes ds on ds.district_id = r.district_id
                                        and ds.map_key = pick.map_key
             where v.session_id = pick.vsid and v.chamber_id = pick.chamber_id
               and {FLOOR_ROLL_CALL.format(v="v")} and vc.position in {COUNTED}) as cur,
    exists (select from ml.district_shapes ds
              join core.person_roles r on r.district_id = ds.district_id and {role}
             where ds.map_key = pick.map_key and {PARTISAN}) as partisan,
    exists (select from ml.district_shapes ds
              join core.person_roles r on r.district_id = ds.district_id and {role}
             where ds.map_key = pick.map_key and {LABELLED_PARTY.format(p="r.party")}) as labelled,
    exists (select from core.bill_sponsors bs join core.bills b on b.id = bs.bill_id
             where b.session_id = pick.bsid and b.removed_at is null and bs.removed_on is null
               and bs.person_id is not null) as sponsors,
    exists (select from core.bill_sponsors bs join core.bills b on b.id = bs.bill_id
             where b.session_id = pick.bsid and b.removed_at is null and bs.removed_on is null
               and bs.kind = 'cosponsor') as cosponsors,
    exists (select from ml.district_shapes ds
              join core.person_roles r on r.district_id = ds.district_id and {role}
              join core.bill_sponsors bs on bs.person_id = r.person_id and bs.kind = 'primary'
                                        and bs.removed_on is null
              join core.bills b on b.id = bs.bill_id
             where ds.map_key = pick.map_key and b.session_id = pick.bsid
               and b.removed_at is null
               and (select count(distinct o.person_id) from core.bill_sponsors o
                     where o.bill_id = b.id and o.removed_on is null and o.person_id is not null
                       and o.kind in ('primary', 'cosponsor')) >= 2) as cosponsored,
    exists (select from ml.district_shapes ds
              join core.person_roles r on r.district_id = ds.district_id and {role}
              join core.bill_sponsors bs on bs.person_id = r.person_id and bs.kind = 'primary'
                                        and bs.removed_on is null
              join core.bills b on b.id = bs.bill_id
             where ds.map_key = pick.map_key and b.session_id = pick.bsid
               and b.removed_at is null) as prime,
    exists (select from ml.district_shapes ds
              join core.person_roles r on r.district_id = ds.district_id and {role}
              join core.bill_sponsors bs on bs.person_id = r.person_id and bs.kind = 'primary'
                                        and bs.removed_on is null
              join core.bills b on b.id = bs.bill_id
             where ds.map_key = pick.map_key and b.session_id = pick.bsid
               and b.removed_at is null and b.introduced_on is not null
               and (select min(ac.acted_on) from core.bill_actions ac
                     where ac.bill_id = b.id and ac.removed_at is null
                       and 'passage' = any(ac.classification)
                       and ac.chamber_id = b.origin_chamber_id) >= b.introduced_on) as passed
    from pick
)
select x0.abbr, x0.map_key,
       (select name from core.sessions where id = x0.vsid) as votes_session,
       (select name from core.sessions where id = x0.bsid) as bills_session,
{before},
  case when x0.bsid is null then 'no_bills' else 'ok' end as "sponsored_after",
  case when x0.vsid is null then 'no_roll_calls' when not x0.casts then 'no_casts'
       when not x0.linked then 'casts_unlinked' when not x0.cur then 'casts_not_current'
       when not x0.partisan then {NO_PARTY}
       else 'ok' end as "unity_after",
  case when x0.vsid is null then 'no_roll_calls' when not x0.casts then 'no_casts'
       when not x0.linked then 'casts_unlinked' when not x0.cur then 'casts_not_current'
       else 'ok' end as "missed_rate_after",
  case when x0.bsid is null then 'no_bills' when not x0.sponsors then 'sponsors_unlinked'
       when not x0.partisan then {NO_PARTY}
       when x0.cosponsored then 'ok' when not x0.cosponsors then 'prime_only'
       when not x0.cosponsored then 'no_cosponsored_bills'
       else 'ok' end as "cosponsor_bipartisan_after",
{activity}
  from f x0
  left join ml.dashboard_panels p on p.scope = x0.map_key and p.panel = 'district_map'
 order by x0.abbr, x0.map_key
"""


def grid(rows: list[tuple[Any, ...]]) -> str:
    """The rows as a fixed-width table, one line per map, before -> after for each measure."""
    head = ["state", "map", *SCORE_MEASURES, "vote session (after)"]
    lines = [head]
    n = len(SCORE_MEASURES)
    for r in rows:
        abbr, key, vsess, _bsess = r[:4]
        before, after = r[4 : 4 + n], r[4 + n : 4 + 2 * n]
        cells = [b if b == a else f"{b} -> {a}" for b, a in zip(before, after, strict=True)]
        lines.append([abbr, key, *cells, vsess or "-"])
    widths = [max(len(str(x[i])) for x in lines) for i in range(len(head))]
    out = [" | ".join(str(c).ljust(w) for c, w in zip(x, widths, strict=True)) for x in lines]
    blank = sum(1 for r in rows for c in r[4 + n : 4 + 2 * n] if c == "missing")
    out.append(f"\n{len(rows)} maps; cells blank without a reason after the rule: {blank}")
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m kestrel_ml.dashboards.audit")
    parser.add_argument("--sql", action="store_true", help="print the query and exit")
    args = parser.parse_args(argv)
    if args.sql:
        print(audit_sql())
        return 0
    conn = connect(os.environ.get("KESTREL_AUDIT_DATABASE_URL") or ml_url())
    try:
        cur = conn.cursor()
        cur.execute("start transaction read only")
        cur.execute(audit_sql())
        rows = list(cur.fetchall())
        conn.rollback()
    finally:
        conn.close()
    print(grid(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
