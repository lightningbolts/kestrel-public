"""Shared writes for the dashboard tables: panels, figures, and each panel's sources.

Every number a dashboard shows is one `ml.dashboard_figures` row that carries the bills (or the
members) behind it, so the page can link the number to them (spec section 7, display rules).
A figure's id is derived from its key, so its link stays the same across refreshes.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from typing import Any

from kestrel_ml.dashboards.sessions import session_start

# The columns every figure query returns, in this order.
FIGURE_COLUMNS = "chamber_id, grp, label, measure, value, bill_ids, person_ids, ord"

# A figure's id from its key: scope, panel, chamber, group, and measure, and for a bill-type group
# other than "All" its bill type too, so an "All" figure keeps the id it had before K-453.
FIGURE_ID_SQL = (
    "md5(concat_ws('|', f.sc, f.pn, coalesce(f.chamber_id, ''), f.grp, f.measure,"
    " nullif(f.bill_type, 'all')))::uuid"
)

# Bill-type groups (K-453, decision 0509), in menu order. Every bill is in "all"; a bill whose
# classification has a resolution or memorial kind is in "resolutions" and in its kind's group, and
# any other bill classified 'bill', or not classified at all, is in "bills". A measure of another
# class (a nomination, an appointment) counts only in "all". The web's lib/map/billTypes.ts keeps
# the same list.
BILL_TYPES = (
    "all",
    "bills",
    "resolutions",
    "joint-resolutions",
    "concurrent-resolutions",
    "simple-resolutions",
    "memorials",
)
MEMORIAL_CLASSES = ("memorial", "joint memorial", "concurrent memorial")
RESOLUTION_CLASSES = ("resolution", "joint resolution", "concurrent resolution", *MEMORIAL_CLASSES)


def _sql_array(values: tuple[str, ...]) -> str:
    return "array[" + ", ".join(f"'{v}'" for v in values) + "]::text[]"


# The groups a bill is in, as text[], from its classification column `{c}`.
BILL_TYPE_GROUPS = (
    "array_remove(array['all',"
    f" case when {{c}} && {_sql_array(RESOLUTION_CLASSES)} then 'resolutions'"
    "   when 'bill' = any({c}) or cardinality({c}) = 0 then 'bills' end,"
    " case when 'joint resolution' = any({c}) then 'joint-resolutions'"
    "   when 'concurrent resolution' = any({c}) then 'concurrent-resolutions'"
    "   when 'resolution' = any({c}) then 'simple-resolutions'"
    f"   when {{c}} && {_sql_array(MEMORIAL_CLASSES)} then 'memorials' end], null)"
)

# One row per group a bill is in, as `ty.bill_type`: `cross join lateral` this after the relation
# that has the classification column `{c}`. Each bill is read once and counted in two or three
# groups in the same pass, never once per group.
BY_TYPE = "cross join lateral unnest(" + BILL_TYPE_GROUPS + ") as ty(bill_type)"

# Days from a bill's introduction to its first passage in its origin chamber, one definition for
# the passage time panel and the district maps (K-453, decision 0509). A one-chamber legislature's
# final reading counts when no action says passage (D.C., decision 0391). `{b}` is the core.bills
# alias and `{kind}` the origin chamber's kind.
PASSAGE_DAYS = """(coalesce(
      (select min(a.acted_on) from core.bill_actions a
        where a.bill_id = {b}.id and a.removed_at is null
          and 'passage' = any(a.classification) and a.chamber_id = {b}.origin_chamber_id),
      (select min(a.acted_on) from core.bill_actions a
        where {kind} = 'unicameral' and a.bill_id = {b}.id and a.removed_at is null
          and 'reading-3' = any(a.classification) and a.chamber_id = {b}.origin_chamber_id))
    - {b}.introduced_on)"""


def session_bill_types(conn: Any, session_id: str | None) -> list[str]:
    """The bill-type groups with bills in a session, in BILL_TYPES order ("all" always)."""
    if session_id is None:
        return ["all"]
    cur = conn.cursor()
    cur.execute(
        f"select distinct ty.bill_type from core.bills b {BY_TYPE.format(c='b.classification')}"
        " where b.session_id = %s and b.removed_at is null",
        (session_id,),
    )
    found = {t for (t,) in cur.fetchall()}
    return [t for t in BILL_TYPES if t == "all" or t in found]


# The bill stages that mean "passed the legislature" for session pace.
PASSED_STAGES = ("passed_both", "to_executive", "enacted", "vetoed")

# A party's place in every list: Democrats, then independents and others, then Republicans
# (design spec section 6). `{col}` is the party column.
PARTY_ORDER = "case when {col} ilike 'dem%%' then 0 when {col} ilike 'rep%%' then 2 else 1 end"

# The party a seat counts for: the first party of a fusion label. New York's rosters name a
# member's every ballot line ("Democratic/Working Families", "Republican/Conservative"), so
# grouping on the whole label splits one party's seats and hides its majority (decision 0109).
PRIMARY_PARTY = "btrim(split_part({col}, '/', 1))"

# Roles held on a day: started by then and not yet ended. `{r}` is the person_roles alias and
# `{day}` a date expression.
CURRENT_ROLE = "{r}.start_date <= {day} and ({r}.end_date is null or {r}.end_date > {day})"

# A session's kind, with a special session that Open States did not classify (Georgia's 2026_ss,
# Minnesota's 2025s1, stored 'regular') counted as special by its name (decision 0116). `{s}` is
# the core.sessions alias. kestrel_ingest.openstates.numbering.SPECIAL_NAME is the same test.
SESSION_KIND = (
    r"(case when {s}.kind = 'special' or {s}.name ~* '\mspecial session\M' then 'special'"
    " else {s}.kind end)"
)


# A session's kind for choosing the session a figure describes (K-173, decision 0266): as
# SESSION_KIND, and also a session named an extraordinary, called, or extra session (Mississippi's
# "2026 1st Extraordinary Session" and Missouri's "2025 1st Extraordinary Session" are stored
# 'regular'). The bill numbering test in kestrel_ingest stays as it is.
FIGURE_SESSION_KIND = (
    r"(case when {s}.kind = 'special'"
    r" or {s}.name ~* '\m(special|extraordinary|called|extra) session\M' then 'special'"
    " else {s}.kind end)"
)

# A floor roll call. `{v}` is the core.votes alias.
FLOOR_ROLL_CALL = (
    "{v}.record_kind = 'roll_call' and {v}.committee_id is null and {v}.removed_at is null"
)

VOTES = "votes"
BILLS = "bills"


@dataclass(frozen=True)
class FigureSession:
    id: str
    identifier: str
    name: str


def figure_session(
    conn: Any, jurisdiction_id: str, today: date, basis: str, chamber_id: str | None = None
) -> FigureSession | None:
    """The session a dashboard or map figure describes (K-173, decision 0266), one rule for every
    dashboard and map job.

    * `basis` VOTES (party unity, missed votes): the most recent session that has started
      (`session_start` on or before `today`, so an undated '2025-2026' counts from 2025-01-01)
      and has floor roll calls, in `chamber_id` when given;
    * `basis` BILLS (sponsorship, bill counts, pace): the most recent started session with bills.

    Only top-level sessions count; a session tied to a parent shares its parent's records. A
    special session (FIGURE_SESSION_KIND) counts only when its parent regular session, the latest
    other session that started on or before it, has none of the same records. So a two-day
    extraordinary session with four roll calls never replaces the regular session before it, and
    a seeded session that has not started yet, or has no records yet, is skipped.
    """
    if basis == VOTES:
        has = (
            "exists (select from core.votes v where v.session_id = s.id and "
            + FLOOR_ROLL_CALL.format(v="v")
            + " and (%s::text is null or v.chamber_id = %s) offset 0)"
        )
        has_params: tuple[Any, ...] = (chamber_id, chamber_id)
    elif basis == BILLS:
        has = (
            "exists (select from core.bills b where b.session_id = s.id"
            " and b.removed_at is null offset 0)"
        )
        has_params = ()
    else:
        raise ValueError(f"unknown basis {basis!r}")
    cur = conn.cursor()
    cur.execute(
        f"""
        with s as (
          select * from (
            select s.id, s.identifier, s.name, {session_start("s")} as start_date,
                   {FIGURE_SESSION_KIND.format(s="s")} = 'special' as special
              from core.sessions s
             where s.jurisdiction_id = %s and s.parent_id is null) s
           where s.start_date <= %s
        ),
        d as (select s.*, {has} as has from s),
        e as (
          select d.* from d
           where d.has and (not d.special or not coalesce((
             select p.has from d p
              where not p.special and p.start_date <= d.start_date
              order by p.start_date desc, p.identifier desc limit 1), false))
        )
        select id::text, identifier, name from e
         order by start_date desc, special, identifier desc limit 1
        """,
        (jurisdiction_id, today, *has_params),
    )
    row = cur.fetchone()
    return FigureSession(row[0], row[1], row[2]) if row else None


def session_fact(session: FigureSession | None) -> dict[str, str] | None:
    """A session as the panel facts carry it, for the as-of line."""
    return {"id": session.id, "name": session.name} if session else None


def current_session(conn: Any, jurisdiction_id: str, today: date) -> tuple[str, str] | None:
    """The numbering session in effect today: (id, identifier).

    That is a standalone special session with its own bill numbers while it is open (started
    and not ended), otherwise the newest started biennium, Congress, or regular session. A
    session that has not started yet (the next Congress, seeded ahead) is skipped. A special
    session tied to a parent shares its parent's numbers and is never chosen. A session named a
    special session is special whatever its stored kind (SESSION_KIND). A special session with
    no end date is open only until a later biennium, Congress, or regular session starts
    (decision 0116); an end date, when there is one, counts through that day. Sessions start
    on `session_start` (decision 0474), so an undated '2025-2026' starts 2025-01-01.
    """
    kind, later_kind = SESSION_KIND.format(s="s"), SESSION_KIND.format(s="r")
    start = session_start("s")
    cur = conn.cursor()
    cur.execute(
        "select s.id::text, s.identifier from core.sessions s"
        " where s.jurisdiction_id = %s and s.parent_id is null"
        f"   and ({start} is null or {start} <= %s)"
        f"  and ({kind} in ('biennium', 'congress', 'regular')"
        f"       or ({kind} = 'special' and s.bill_numbering and s.start_date is not null"
        "            and (s.end_date >= %s"
        "                 or (s.end_date is null and not exists ("
        "                   select 1 from core.sessions r"
        "                    where r.jurisdiction_id = s.jurisdiction_id and r.parent_id is null"
        f"                     and {later_kind} <> 'special'"
        "                      and r.start_date > s.start_date and r.start_date <= %s)))))"
        f" order by {kind} = 'special' desc, {start} desc nulls last limit 1",
        (jurisdiction_id, today, today, today),
    )
    row = cur.fetchone()
    return (row[0], row[1]) if row else None


# The figures a panel's refresh has written so far, one transaction long (K-708, decision 0689).
# A refresh no longer deletes a panel's figures and inserts them again: it writes only the rows
# that changed (insert_figures), and `settle_panel` then deletes the panel's rows it did not write.
SEEN_SQL = """
create temp table if not exists figure_seen (
  id uuid primary key, scope text not null, panel text not null
) on commit delete rows;
create temp table if not exists figure_open (
  scope text not null, panel text not null, primary key (scope, panel)
) on commit delete rows
"""


def start_panel(
    conn: Any,
    scope: str,
    panel: str,
    jurisdiction_id: str,
    session_id: str | None,
    facts: dict[str, Any] | None = None,
) -> None:
    """Start a panel's refresh: its row as new (session, time, the given facts, no sources), and
    none of its figures written yet. The figures stay in place until `settle_panel`, so a figure
    that comes out the same is never deleted and written again (decision 0689); each reader of
    the panel's own figures settles it first, so it reads what a delete and insert would leave."""
    cur = conn.cursor()
    cur.execute(SEEN_SQL)
    cur.execute("delete from pg_temp.figure_seen where scope = %s and panel = %s", (scope, panel))
    cur.execute(
        "insert into pg_temp.figure_open (scope, panel) values (%s, %s) on conflict do nothing",
        (scope, panel),
    )
    cur.execute(
        "insert into ml.dashboard_panels (scope, panel, jurisdiction_id, session_id, computed_at,"
        " facts) values (%s, %s, %s, %s, now(), %s::jsonb)"
        " on conflict (scope, panel) do update set jurisdiction_id = excluded.jurisdiction_id,"
        " session_id = excluded.session_id, computed_at = excluded.computed_at,"
        " facts = excluded.facts, sources = '[]'::jsonb",
        (scope, panel, jurisdiction_id, session_id, json.dumps(facts or {})),
    )


def settle_panel(conn: Any, scope: str, panel: str) -> None:
    """Delete the panel's figures this refresh has not written (since `start_panel`), so the
    panel holds exactly what the refresh wrote. Every reader of a panel's own figures calls it
    first; calling it again changes nothing. Outside a refresh of the panel in this transaction
    (a reader called on its own) it does nothing."""
    cur = conn.cursor()
    cur.execute("select to_regclass('pg_temp.figure_open') is not null")
    if not cur.fetchone()[0]:
        return
    for table in ("dashboard_figures", "dashboard_type_figures"):
        cur.execute(
            f"delete from ml.{table} f where f.scope = %s and f.panel = %s"
            "   and exists (select from pg_temp.figure_open o"
            "                where o.scope = f.scope and o.panel = f.panel)"
            "   and not exists (select from pg_temp.figure_seen s where s.id = f.id)",
            (scope, panel),
        )


def keep_figures(conn: Any, scope: str, panel: str, measures: tuple[str, ...]) -> int:
    """Keep the panel's stored "All" figures of `measures` as this refresh's, when nothing they
    count changed (the vote scores with no vote recorded, decision 0689): mark them written, and
    put their bills back in the order every figure lists them, latest action first, since a new
    action on one of them moves it. The bill order is the one each vote figure was written with:
    the bills in core.bills by last_action_on desc nulls last, then id. Returns the rows kept."""
    cur = conn.cursor()
    cur.execute(
        """
        with k as (
          select f.id, f.scope, f.panel, f.bill_ids from ml.dashboard_figures f
           where f.scope = %s and f.panel = %s and f.measure = any(%s::text[])
        ),
        s as (
          insert into pg_temp.figure_seen (id, scope, panel)
          select id, scope, panel from k on conflict do nothing
        ),
        o as (
          select k.id, coalesce((select array_agg(b.id order by b.last_action_on desc nulls last,
                                                           b.id)
                                   from core.bills b where b.id = any(k.bill_ids)),
                                '{}') as ids
            from k where k.bill_ids is not null
        ),
        u as (
          update ml.dashboard_figures f set bill_ids = o.ids
            from o where f.id = o.id and f.bill_ids is distinct from o.ids
        )
        select count(*) from k
        """,
        (scope, panel, list(measures)),
    )
    return int(cur.fetchone()[0])


# The columns of each figure table that a refresh writes, after id.
_ALL_COLS = (
    "scope",
    "panel",
    "chamber_id",
    "grp",
    "label",
    "measure",
    "value",
    "bill_ids",
    "person_ids",
    "ord",
)
_TYPE_COLS = (
    "scope",
    "panel",
    "bill_type",
    "chamber_id",
    "grp",
    "label",
    "measure",
    "value",
    "bill_ids",
    "ord",
)


def _upsert(cols: tuple[str, ...]) -> str:
    """On a figure id already stored, update the row only when a column differs, so a figure that
    did not change is not written (decision 0689)."""
    sets = ", ".join(f"{c} = excluded.{c}" for c in cols)
    old = ", ".join(f"d.{c}" for c in cols)
    new = ", ".join(f"excluded.{c}" for c in cols)
    return f"on conflict (id) do update set {sets} where ({old}) is distinct from ({new})"


def insert_figures(
    conn: Any,
    scope: str,
    panel: str,
    query: str,
    params: tuple[Any, ...],
    typed: bool = False,
) -> int:
    """Write the rows of `query` (FIGURE_COLUMNS) as figures of one panel. With `typed`, the
    query also returns `bill_type` (BILL_TYPES): its "all" rows go to ml.dashboard_figures and the
    other groups' to ml.dashboard_type_figures, from one run of the query (K-453). A figure stored
    with the same id and the same columns is left as it is (decision 0689). Returns the rows the
    query gave."""
    bill_type = "f.bill_type" if typed else "'all'::text"
    cur = conn.cursor()
    cur.execute(
        f"""
        with f as materialized (
          select {FIGURE_ID_SQL} as id, f.* from (
            select f.chamber_id, f.grp, f.label, f.measure, f.value, f.bill_ids, f.person_ids,
                   f.ord, {bill_type} as bill_type, %s::text as sc, %s::text as pn
              from ({query}) f) f
        ),
        a as (
          insert into ml.dashboard_figures as d
            (id, scope, panel, chamber_id, grp, label, measure, value, bill_ids, person_ids, ord)
          select f.id, f.sc, f.pn, f.chamber_id, f.grp, f.label, f.measure, f.value,
                 f.bill_ids, f.person_ids, f.ord
            from f where f.bill_type = 'all'
          {_upsert(_ALL_COLS)}
        ),
        t as (
          insert into ml.dashboard_type_figures as d
            (id, scope, panel, bill_type, chamber_id, grp, label, measure, value, bill_ids, ord)
          select f.id, f.sc, f.pn, f.bill_type, f.chamber_id, f.grp, f.label,
                 f.measure, f.value, f.bill_ids, f.ord
            from f where f.bill_type <> 'all'
          {_upsert(_TYPE_COLS)}
        ),
        s as (
          insert into pg_temp.figure_seen (id, scope, panel)
          select f.id, f.sc, f.pn from f on conflict do nothing
        )
        select count(*) from f
        """,
        (scope, panel, *params),
    )
    return int(cur.fetchone()[0])


def set_facts(conn: Any, scope: str, panel: str, facts: dict[str, Any]) -> None:
    conn.cursor().execute(
        "update ml.dashboard_panels set facts = %s::jsonb where scope = %s and panel = %s",
        (json.dumps(facts), scope, panel),
    )


def set_sources(conn: Any, scope: str, panel: str, extra_adapters: list[str] | None = None) -> None:
    """Record the sources behind a panel: the adapters whose runs last wrote its bills and
    members, plus `extra_adapters` (votes, district shapes), each with the finish time of its
    latest successful run for the panel's jurisdiction. One adapter logs each state on its own
    (Open States), so another state's run never dates this panel; an adapter with no run for
    the jurisdiction falls back to its multi-jurisdiction runs (jurisdiction_id null). An
    adapter that has never finished a run is left out. Each panel ends with it, so it settles
    the panel's figures first (settle_panel)."""
    settle_panel(conn, scope, panel)
    conn.cursor().execute(
        """
        with f as (
          select bill_ids, person_ids from ml.dashboard_figures where scope = %s and panel = %s
        ),
        ad as (
          select r.adapter from f, unnest(f.bill_ids) as b(id)
            join core.bills x on x.id = b.id join ingest.runs r on r.id = x.last_run_id
          union
          select r.adapter from f, unnest(f.person_ids) as p(id)
            join core.people x on x.id = p.id join ingest.runs r on r.id = x.last_run_id
          union
          select unnest(%s::text[])
        ),
        t as (
          select ad.adapter, coalesce(
                   (select max(r.finished_at) from ingest.runs r
                     where r.adapter = ad.adapter and r.jurisdiction_id = j.id
                       and r.status in ('succeeded', 'partial')),
                   (select max(r.finished_at) from ingest.runs r
                     where r.adapter = ad.adapter and r.jurisdiction_id is null
                       and r.status in ('succeeded', 'partial'))) as as_of
            from ad, (select jurisdiction_id as id from ml.dashboard_panels
                       where scope = %s and panel = %s) j
        )
        update ml.dashboard_panels set sources = coalesce(
          (select jsonb_agg(jsonb_build_object('adapter', t.adapter, 'asOf', t.as_of)
                            order by t.adapter)
             from t where t.as_of is not null), '[]'::jsonb)
         where scope = %s and panel = %s
        """,
        (scope, panel, extra_adapters or [], scope, panel, scope, panel),
    )
    # How many different bills stand behind each chart (one chart per chamber and measure), so
    # the page can show a table instead of a chart with fewer than 20 (spec section 7).
    conn.cursor().execute(
        """
        update ml.dashboard_panels p set facts = p.facts || jsonb_build_object('billCounts',
          coalesce((select jsonb_object_agg(k, n) from (
             select coalesce(f.chamber_id, '') || '|' || f.measure as k, count(distinct b.id) as n
               from ml.dashboard_figures f, unnest(f.bill_ids) as b(id)
              where f.scope = p.scope and f.panel = p.panel
              group by 1) c), '{}'::jsonb))
         where p.scope = %s and p.panel = %s
        """,
        (scope, panel),
    )
    # The same for each bill-type group the panel has figures for (K-453), and the groups
    # themselves in BILL_TYPES order, for the bill type menu. A panel with no type figures (the
    # makeup, party unity) gets neither.
    conn.cursor().execute(
        """
        with c as (
          select f.bill_type, coalesce(f.chamber_id, '') || '|' || f.measure as k,
                 count(distinct b.id) as n
            from ml.dashboard_type_figures f, unnest(f.bill_ids) as b(id)
           where f.scope = %s and f.panel = %s
           group by 1, 2
        ),
        t as (
          select distinct bill_type from ml.dashboard_type_figures where scope = %s and panel = %s
        )
        update ml.dashboard_panels p set facts = p.facts || jsonb_build_object(
          'typeBillCounts', coalesce((select jsonb_object_agg(bill_type, counts) from (
             select bill_type, jsonb_object_agg(k, n) as counts from c group by bill_type) x),
             '{}'::jsonb),
          'billTypes', to_jsonb(array['all'] || array(
             select bill_type from t order by array_position(%s::text[], bill_type))))
         where p.scope = %s and p.panel = %s
           and exists (select from t)
        """,
        (scope, panel, scope, panel, list(BILL_TYPES), scope, panel),
    )
