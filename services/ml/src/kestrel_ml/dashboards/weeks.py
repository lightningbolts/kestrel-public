"""Each legislature's bills and actions by week, for the dashboards map's time slider (K-475,
decision 0527).

For each bill-type group, one `ml.dashboard_weeks` row per week of the last `WEEKS` weeks that has
anything in it: the bills introduced, the bills enacted, and the bills acted on that week, and the
number of actions, with each list's length and the number of that week's introduced bills enacted by
now, so the map's read sums plain integers. Weeks start on Monday, in the legislature's own dates
(AGENTS.md rule 7). The web app ships the counts to the browser once and adds up a From and To
range there, so moving the slider runs no query (rule 25); a range's bill list reads the bill ids
of the same rows.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from kestrel_ml.dashboards.figures import BY_TYPE

# Two years of weeks: a biennium and the weeks before it began.
WEEKS = 104


def first_week(today: date) -> date:
    """The Monday that starts the oldest week kept, so the window ends with today's week."""
    monday = today - timedelta(days=today.weekday())
    return monday - timedelta(weeks=WEEKS - 1)


def write_weeks(conn: Any, scope: str, jur: str, today: date) -> int:
    """Replace one legislature's weeks and return how many rows were written."""
    cur = conn.cursor()
    cur.execute("delete from ml.dashboard_weeks where scope = %s", (scope,))
    lo = first_week(today)
    by_bill = BY_TYPE.format(c="b.classification")
    cur.execute(
        f"""
        with i as (
          select date_trunc('week', b.introduced_on)::date as wk, ty.bill_type,
                 array_agg(b.id order by b.id) as ids,
                 (count(*) filter (where b.enacted_on <= %s))::int as enacted_by_now
            from core.bills b {by_bill}
           where b.jurisdiction_id = %s and b.removed_at is null
             and b.introduced_on between %s and %s
           group by 1, 2
        ),
        e as (
          select date_trunc('week', b.enacted_on)::date as wk, ty.bill_type,
                 array_agg(b.id order by b.id) as ids
            from core.bills b {by_bill}
           where b.jurisdiction_id = %s and b.removed_at is null
             and b.enacted_on between %s and %s
           group by 1, 2
        ),
        ba as (
          select date_trunc('week', a.acted_on)::date as wk, b.id, b.classification, count(*) as n
            from (select id, classification from core.bills
                   where jurisdiction_id = %s and removed_at is null
                     -- An action in the window is on or before today, so the bill's last
                     -- action (decision 0108) is on or after it: bills_last_action bounds the
                     -- probes to bills acted on in the window (3,049 blocks for New York
                     -- against 140,615 for the old join).
                     and (last_action_on >= %s or last_action_on is null)) b
            cross join lateral (
              select acted_on from core.bill_actions
               where bill_id = b.id and removed_at is null and acted_on between %s and %s
               offset 0
            ) a
           group by 1, 2, 3
        ),
        a as (
          select b.wk, ty.bill_type, array_agg(b.id order by b.id) as ids, sum(b.n)::int as n
            from ba b {by_bill}
           group by 1, 2
        ),
        k as (
          select wk, bill_type from i union select wk, bill_type from e
          union select wk, bill_type from a
        )
        insert into ml.dashboard_weeks
          (scope, bill_type, week, introduced, enacted, acted, actions,
           introduced_count, enacted_count, acted_count, introduced_enacted, computed_at)
        select %s, k.bill_type, k.wk, coalesce(i.ids, '{{}}'), coalesce(e.ids, '{{}}'),
               coalesce(a.ids, '{{}}'), coalesce(a.n, 0),
               coalesce(cardinality(i.ids), 0), coalesce(cardinality(e.ids), 0),
               coalesce(cardinality(a.ids), 0), coalesce(i.enacted_by_now, 0), now()
          from k
          left join i on i.wk = k.wk and i.bill_type = k.bill_type
          left join e on e.wk = k.wk and e.bill_type = k.bill_type
          left join a on a.wk = k.wk and a.bill_type = k.bill_type
        """,
        (today, jur, lo, today, jur, lo, today, jur, lo, lo, today, scope),
    )
    return int(cur.rowcount)
