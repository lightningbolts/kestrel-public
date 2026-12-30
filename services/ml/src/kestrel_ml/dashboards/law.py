"""Each legislature's executive orders, hearings, and stored code, for the dashboards maps (K-594).

The public dashboards map and the workspace map shade each state by these counts, and the
legislature table lists them; both read ml.law_counts, one row per legislature, so no page counts
core.executive_orders, core.hearings, or core.statute_nodes while a reader waits (AGENTS.md rule
25). The job refreshes each legislature in its own transaction, because "the next 14
days" follows the clock. docs/decisions/0622-law-layers-on-maps.md

A null count means Kestrel stores no record of that kind for the legislature: the map says "No
data", never 0. Each window matches the list its number links to:

* Orders: signed in the 30 days through the legislature's own today, and since 1 January of its
  year (``/executive-orders?j=..&from=..``).
* Hearings: not cancelled, from the start of today (the legislature's zone) through 13 days on
  (``/hearings?state=..&to=..``); and from the current session's start until today
  (``/hearings?state=..&view=past&from=..``), with the people signed in at those.
* Code: sections under every live title, and the cites and bills of the current session that
  change it (``/law/..``).

The current session is the newest top-level one that has started (``session_start`` on or before
the legislature's today) and has bills, as ``figure_session`` picks for bill figures (K-595,
docs/decisions/0623-law-counts-current-session.md). A session seeded ahead, such as Washington's
2027-2028 before January, never replaces the one whose bills the table lists.
"""

from __future__ import annotations

import sys
import traceback
from datetime import datetime
from typing import Any

from kestrel_ml.dashboards.sessions import session_start

# The legislatures the dashboards cover (refresh.LEGISLATURE_KINDS; kept here so the import stays
# one way).
KINDS = ("federal", "state", "district", "territory")

# How far ahead the upcoming hearings count reaches, in days, today included.
AHEAD_DAYS = 14
# How far back a legislature's sign-in records may be and still count as a sign-in source, in
# days: a state that recorded sign-ins last session has a source, even before its first hearing
# of this one.
SIGNIN_LOOKBACK_DAYS = 730

_SOURCE = (
    "case when {a} is null then null else jsonb_build_object('adapter', {a}, 'asOf',"
    " greatest((select r.finished_at from ingest.runs r where r.adapter = {a}"
    "   and r.status = 'succeeded' and coalesce(r.jurisdiction_id, '') = c.id"
    "   and r.finished_at is not null order by r.finished_at desc limit 1),"
    " (select r.finished_at from ingest.runs r where r.adapter = {a}"
    "   and r.status = 'succeeded' and coalesce(r.jurisdiction_id, '') = ''"
    "   and r.finished_at is not null order by r.finished_at desc limit 1)))"
    " end"
)

LAW_SQL = (
    "with j as ("
    "  select j.id, j.abbr, j.timezone, (%s::timestamptz at time zone j.timezone)::date as today"
    "    from core.jurisdictions j where j.id = %s),"
    " cur as ("
    "  select j.*, s.id as session_id, s.start as session_start,"
    "    (j.today::timestamp at time zone j.timezone) as day_start"
    "    from j left join lateral ("
    "      select x.id, " + session_start("x") + " as start from core.sessions x"
    "       where x.jurisdiction_id = j.id and x.kind in ('biennium', 'congress', 'regular')"
    "         and x.parent_id is null and " + session_start("x") + " <= j.today"
    "         and exists (select from core.bills b"
    "                      where b.session_id = x.id and b.removed_at is null offset 0)"
    "       order by " + session_start("x") + " desc, x.identifier desc limit 1"
    "    ) s on true)"
    " select c.id, c.abbr, c.today, c.session_start,"
    "   o.total, o.d30, o.yr, o.newest, " + _SOURCE.format(a="o.adapter") + ","
    "   h.upcoming, h.held, si.n, " + _SOURCE.format(a="h.adapter") + ","
    "   st.sections, links.changed, links.bills, " + _SOURCE.format(a="st.adapter") + ""
    " from cur c"
    " left join lateral ("
    "   select count(*)::int as total,"
    "     (count(*) filter (where e.signed_on > c.today - 30"
    "        and e.signed_on <= c.today))::int as d30,"
    "     (count(*) filter (where e.signed_on >= date_trunc('year', c.today)::date"
    "        and e.signed_on <= c.today))::int as yr,"
    "     max(e.signed_on) as newest,"
    "     (select r.adapter from core.executive_orders y join ingest.runs r on r.id = y.last_run_id"
    "       where y.jurisdiction_id = c.id order by y.changed_at desc limit 1) as adapter"
    "   from core.executive_orders e where e.jurisdiction_id = c.id having count(*) > 0"
    " ) o on true"
    " left join lateral ("
    "   select"
    "     (count(*) filter (where x.starts_at >= c.day_start))::int as upcoming,"
    "     (count(*) filter (where x.starts_at < c.day_start))::int as held,"
    "     (select r.adapter from core.hearings y join ingest.runs r on r.id = y.last_run_id"
    "       where y.jurisdiction_id = c.id and y.removed_at is null"
    "       order by y.starts_at desc limit 1) as adapter"
    "   from core.hearings x where x.jurisdiction_id = c.id and x.removed_at is null"
    "     and x.status <> 'cancelled'"
    "     and x.starts_at >= coalesce(c.session_start::timestamp at time zone c.timezone,"
    "                                  c.day_start)"
    "     and x.starts_at < ((c.today + %s::int)::timestamp at time zone c.timezone)"
    # Even a cancelled or out-of-window hearing establishes coverage.
    " ) h on exists (select from core.hearings y"
    "                 where y.jurisdiction_id = c.id and y.removed_at is null offset 0)"
    # People signed in: each organization's people and the individuals counted (never named, rule
    # 11), at the held hearings above. Null when the legislature has no sign-in record at all in
    # the lookback, so a state without a sign-in source says no data.
    " left join lateral ("
    "   select case when not exists ("
    "       select 1 from core.hearings y cross join lateral ("
    "         select id from core.hearing_items where hearing_id = y.id offset 0) yi"
    "        where y.jurisdiction_id = c.id and y.removed_at is null"
    "          and y.starts_at >= c.day_start - make_interval(days => %s::int)"
    "          and (exists (select 1 from core.testimony t"
    "                       where t.hearing_item_id = yi.id offset 0)"
    "            or exists (select 1 from core.testimony_counts tc"
    "              where tc.hearing_item_id = yi.id offset 0)))"
    "     then null else (select coalesce(sum("
    "       coalesce((select sum(t.people_count) from core.testimony t"
    "                 where t.hearing_item_id = hi.id), 0)"
    "       + coalesce((select sum(tc.individual_count) from core.testimony_counts tc"
    "                   where tc.hearing_item_id = hi.id), 0)), 0)"
    "       from core.hearings x cross join lateral ("
    "         select id from core.hearing_items where hearing_id = x.id offset 0) hi"
    "      where x.jurisdiction_id = c.id and x.removed_at is null and x.status <> 'cancelled'"
    "        and x.starts_at >= (c.session_start::timestamp at time zone c.timezone)"
    "        and x.starts_at < c.day_start) end::int as n"
    " ) si on h.upcoming is not null"
    " left join lateral ("
    "   select sum(n.section_count)::int as sections,"
    "     (select r.adapter from core.statute_nodes y join ingest.runs r on r.id = y.last_run_id"
    "       where y.jurisdiction_id = c.id and y.depth = 0 and y.removed_at is null"
    "       order by y.changed_at desc limit 1) as adapter"
    "   from core.statute_nodes n"
    "  where n.jurisdiction_id = c.id and n.depth = 0 and n.removed_at is null"
    "  having count(*) > 0"
    " ) st on true"
    " left join lateral ("
    "   select count(distinct l.cite)::int as changed, count(distinct l.bill_id)::int as bills"
    "   from core.bills b cross join lateral ("
    "     select cite, bill_id from core.statute_bill_links"
    "      where bill_id = b.id and jurisdiction_id = c.id offset 0) l"
    "   where b.jurisdiction_id = c.id and b.session_id = c.session_id and b.removed_at is null"
    " ) links on st.sections is not null"
)


def _params(now: datetime, jurisdiction: str) -> tuple[Any, ...]:
    return (now, jurisdiction, AHEAD_DAYS, SIGNIN_LOOKBACK_DAYS)


def _legislatures(conn: Any) -> list[tuple[str, str, str]]:
    cur = conn.cursor()
    cur.execute(
        "select id, abbr, name from core.jurisdictions where kind = any(%s::text[]) order by id",
        (list(KINDS),),
    )
    return list(cur.fetchall())


def law_rows(conn: Any, now: datetime | None = None) -> list[tuple[Any, ...]]:
    """Every legislature's counts in ml.law_counts column order less counted_at."""
    now = now or _now(conn)
    cur = conn.cursor()
    result = []
    for jurisdiction, _, _ in _legislatures(conn):
        cur.execute(LAW_SQL, _params(now, jurisdiction))
        result.append(cur.fetchone())
    return result


_COLUMNS = (
    "abbr, local_today, session_start, orders_total, orders_30d, orders_year, newest_order_on,"
    " orders_source, hearings_upcoming, hearings_held, signins, hearings_source,"
    " code_sections, code_changed, code_bills, code_source, counted_at"
)
_UPSERT = (
    f"insert into ml.law_counts (jurisdiction_id, {_COLUMNS})"
    f" select *, now() from ({LAW_SQL}) counts"
    " on conflict (jurisdiction_id) do update set "
    + ", ".join(f"{column} = excluded.{column}" for column in _COLUMNS.split(", "))
)


def refresh_law(conn: Any, now: datetime | None = None, *, failed: list[str] | None = None) -> int:
    """Commit each legislature separately and return the number of rows written (decision 0801)."""
    now = now or _now(conn)
    written = 0
    legislatures = _legislatures(conn)
    # A legislature no longer listed loses its row; every other row stays until replaced.
    cur = conn.cursor()
    cur.execute(
        "delete from ml.law_counts where jurisdiction_id <> all(%s::text[])",
        ([j for j, _, _ in legislatures],),
    )
    conn.commit()
    for jurisdiction, abbr, name in legislatures:
        try:
            cur = conn.cursor()
            cur.execute(_UPSERT, _params(now, jurisdiction))
            count = int(cur.rowcount)
            conn.commit()
            written += count
        except Exception:
            conn.rollback()
            print(f"law counts failed: {name} ({abbr})", file=sys.stderr)
            traceback.print_exc()
            if failed is not None:
                failed.append(f"law:{abbr}")
    return written


def _now(conn: Any) -> datetime:
    cur = conn.cursor()
    cur.execute("select now()")
    return cur.fetchone()[0]  # type: ignore[no-any-return]
