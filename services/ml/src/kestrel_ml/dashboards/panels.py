"""The legislature and Congress dashboard panels (spec section 7, "Public dashboards"), and
each legislature's summary for the national map (K-51).

Each function replaces one panel of one scope inside the caller's transaction. Queries read
`core` only and write `ml` only, as kestrel_ml (AGENTS.md rule 2).
"""

from __future__ import annotations

from datetime import date
from typing import Any

from kestrel_ml.dashboards import metrics
from kestrel_ml.dashboards.figures import (
    BY_TYPE,
    CURRENT_ROLE,
    PARTY_ORDER,
    PASSED_STAGES,
    PRIMARY_PARTY,
    SESSION_KIND,
    insert_figures,
    keep_figures,
    session_bill_types,
    set_facts,
    set_sources,
    settle_panel,
    start_panel,
)

# Chambers in reading order: the House (lower) first, then the Senate.
CHAMBER_ORDER = (
    "case {k} when 'lower' then 0 when 'upper' then 1 when 'unicameral' then 2 else 3 end"
)

# How many rows the ranked panels keep, per chamber.
TOP = 10


def makeup(conn: Any, scope: str, jur: str, session_id: str | None, today: date) -> None:
    """Chamber makeup by party: voting seats held today, per party and in all, with the members,
    and the delegates without a floor vote apart (decision 0263). A fusion label counts for its
    first party (`PRIMARY_PARTY`)."""
    start_panel(conn, scope, "makeup", jur, session_id)
    insert_figures(
        conn,
        scope,
        "makeup",
        f"""
        with cur as (
          select r.chamber_id, ch.kind, {PRIMARY_PARTY.format(col="r.party")} as party, pe.id,
                 pe.sort_name, r.voting
            from core.person_roles r
            join core.chambers ch on ch.id = r.chamber_id
            join core.people pe on pe.id = r.person_id
           where ch.jurisdiction_id = %s and {CURRENT_ROLE.format(r="r", day="%s::date")}
        ),
        g as (
          select chamber_id, kind, party as grp, party as label, 'seats' as measure,
                 array_agg(id order by sort_name, id) as ids
            from cur where voting group by chamber_id, kind, party
          union all
          select chamber_id, kind, '*', 'All members', 'seats', array_agg(id order by sort_name, id)
            from cur where voting group by chamber_id, kind
          union all
          select chamber_id, kind, '*', 'Delegates (non-voting)', 'delegates',
                 array_agg(id order by sort_name, id)
            from cur where not voting group by chamber_id, kind
        )
        select chamber_id, grp, label, measure, cardinality(ids)::float8 as value,
               null::uuid[] as bill_ids, ids as person_ids,
               (row_number() over (order by {CHAMBER_ORDER.format(k="kind")}, chamber_id,
                  measure = 'delegates', grp = '*', {PARTY_ORDER.format(col="grp")}, grp))::int
                 as ord
          from g
        """,
        (jur, today, today),
    )
    # Which party holds a majority of each chamber's seats. The total is the chamber's stated
    # voting seats (`core.chambers.seats`); vacancies are that total less the voting members
    # sitting. A chamber whose total is not recorded (Puerto Rico's, which grows after an
    # election) counts against the seats filled, and the page says "N seats filled". Trifecta
    # status also needs the governor, whom Kestrel does not load (decision 0016).
    settle_panel(conn, scope, "makeup")
    cur = conn.cursor()
    cur.execute(
        """
        select ch.id, ch.name, nullif(ch.seats, 0) as seats,
               coalesce((select a.value from ml.dashboard_figures a
                          where a.scope = f.scope and a.panel = 'makeup' and a.chamber_id = ch.id
                            and a.grp = '*' and a.measure = 'seats'), 0)::int as filled,
               coalesce((select a.value from ml.dashboard_figures a
                          where a.scope = f.scope and a.panel = 'makeup' and a.chamber_id = ch.id
                            and a.measure = 'delegates'), 0)::int as delegates,
               f.grp, f.value
          from core.chambers ch
          join ml.dashboard_figures f on f.chamber_id = ch.id
         where f.scope = %s and f.panel = 'makeup' and f.grp <> '*' and f.measure = 'seats'
         order by ch.id, f.value desc
        """,
        (scope,),
    )
    control: dict[str, dict[str, Any]] = {}
    for chamber_id, name, seats, filled, delegates, party, value in cur.fetchall():
        c = control.get(chamber_id)
        if c is None:
            c = control[chamber_id] = {
                "name": name,
                "majority": None,
                **seat_counts(seats, filled, delegates),
            }
        base = c["seats"] if c["seats"] is not None else c["filled"]
        if c["majority"] is None and base and value > base / 2:
            c["majority"] = party
    set_facts(conn, scope, "makeup", {"control": control, "governorLoaded": False})
    set_sources(conn, scope, "makeup")


def seat_counts(seats: int | None, filled: int, delegates: int) -> dict[str, int | None]:
    """A chamber's seat facts (decision 0263): the stated voting seats, the voting members
    sitting, the vacancies, the votes a majority needs, and the delegates shown apart. With no
    stated total, the vacancies and the majority are unknown (None)."""
    return {
        "seats": seats,
        "filled": filled,
        "vacant": max(seats - filled, 0) if seats is not None else None,
        "needed": seats // 2 + 1 if seats is not None else None,
        "delegates": delegates,
    }


def pace(conn: Any, scope: str, jur: str, session_id: str | None, today: date) -> None:
    """Session pace: bills introduced and passed to date, against the same day of the three
    sessions before (spec section 7). A bill counts as passed on the day of its last passage
    action once it has passed both chambers."""
    start_panel(conn, scope, "pace", jur, session_id)
    if session_id is None:
        set_sources(conn, scope, "pace")
        return
    cur = conn.cursor()
    cur.execute(
        "select start_date, least(%s::date, coalesce(end_date, %s::date)) from core.sessions"
        " where id = %s",
        (today, today, session_id),
    )
    start, through = cur.fetchone()
    if start is None:
        set_facts(conn, scope, "pace", {"noStartDate": True})
        set_sources(conn, scope, "pace")
        return
    days = (through - start).days
    insert_figures(
        conn,
        scope,
        "pace",
        f"""
        with c as (select * from core.sessions where id = %s),
        ss as (
          select c.id, c.identifier, c.name, c.start_date, 0::bigint as n from c
          union all
          select * from (
            select s.id, s.identifier, s.name, s.start_date,
                   row_number() over (order by s.start_date desc) as n
              from core.sessions s, c
             where s.jurisdiction_id = c.jurisdiction_id
               and {SESSION_KIND.format(s="s")} = {SESSION_KIND.format(s="c")}  -- decision 0116
               and s.parent_id is null and s.start_date < c.start_date) x
           where n <= 3
        ),
        b as (
          select ss.id as sid, ss.start_date + %s::int as cut, b.id, b.introduced_on,
                 b.last_action_on, b.classification,
                 case when b.stage = any(%s::text[]) then coalesce(
                   (select max(a.acted_on) from core.bill_actions a
                     where a.bill_id = b.id and a.removed_at is null
                       and 'passage' = any(a.classification)),
                   b.last_action_on) end as passed_on
            from ss join core.bills b on b.session_id = ss.id and b.removed_at is null
        ),
        -- Each session's bills introduced and passed by the cut, for each bill-type group of the
        -- current session (K-453, decision 0509), in one pass.
        x as (
          select b.sid, ty.bill_type,
                 array_agg(b.id order by b.last_action_on desc nulls last, b.id)
                   filter (where b.introduced_on <= b.cut) as introduced,
                 array_agg(b.id order by b.last_action_on desc nulls last, b.id)
                   filter (where b.passed_on <= b.cut) as passed
            from b {BY_TYPE.format(c="b.classification")}
           group by b.sid, ty.bill_type
        )
        select null::text as chamber_id, ss.identifier as grp, ss.name as label, m.measure,
               coalesce(cardinality(case m.measure when 'introduced' then x.introduced
                                                   else x.passed end), 0)::float8 as value,
               coalesce(case m.measure when 'introduced' then x.introduced else x.passed end,
                        '{{}}'::uuid[]) as bill_ids,
               null::uuid[] as person_ids, (ss.n * 2 + m.k)::int as ord, tp.bill_type
          from ss cross join (values ('introduced', 0), ('passed', 1)) as m(measure, k)
          cross join unnest(%s::text[]) as tp(bill_type)
          left join x on x.sid = ss.id and x.bill_type = tp.bill_type
        """,
        (session_id, days, list(PASSED_STAGES), session_bill_types(conn, session_id)),
        typed=True,
    )
    settle_panel(conn, scope, "pace")
    cur.execute(
        "select s.identifier, (s.start_date + %s::int)::text from ml.dashboard_figures f"
        " join core.sessions s on s.identifier = f.grp and s.jurisdiction_id = %s"
        " where f.scope = %s and f.panel = 'pace' and f.measure = 'introduced'",
        (days, jur, scope),
    )
    cutoffs = {ident: cut for ident, cut in cur.fetchall()}
    set_facts(conn, scope, "pace", {"through": through.isoformat(), "cutoffs": cutoffs})
    set_sources(conn, scope, "pace")


def sponsors(conn: Any, scope: str, jur: str, session_id: str | None, today: date) -> None:
    """Most active sponsors: members with the most bills as prime sponsor, each under the chamber
    they sat in, counting only bills that began there (metrics.OWN_CHAMBER_PRIMES)."""
    start_panel(conn, scope, "sponsors", jur, session_id)
    if session_id is not None:
        insert_figures(
            conn,
            scope,
            "sponsors",
            f"""
            with {metrics.OWN_CHAMBER_PRIMES.format(cols="")},
            g as (
              select x.ch, x.person_id, ty.bill_type,
                     array_agg(x.id order by x.last_action_on desc nulls last, x.id) as ids
                from x {BY_TYPE.format(c="x.cls")}
               group by x.ch, x.person_id, ty.bill_type
            ),
            r as (
              select g.*, pe.full_name, ch.kind,
                     row_number() over (partition by g.bill_type, g.ch
                                        order by cardinality(ids) desc, pe.sort_name, pe.id) as rk
                from g join core.people pe on pe.id = g.person_id
                left join core.chambers ch on ch.id = g.ch
            )
            select ch as chamber_id, person_id::text as grp, full_name as label,
                   'sponsored' as measure, cardinality(ids)::float8 as value, ids as bill_ids,
                   null::uuid[] as person_ids,
                   (row_number() over (partition by bill_type
                                       order by {CHAMBER_ORDER.format(k="kind")}, ch, rk))::int
                     as ord, bill_type
              from r where rk <= %s
            """,
            (today, today, session_id, TOP),
            typed=True,
        )
        _people_facts(conn, scope, "sponsors", today)
    set_sources(conn, scope, "sponsors", _session_adapters(conn, session_id))


def committees(conn: Any, scope: str, jur: str, session_id: str | None, today: date) -> None:
    """Most active committees: committees that acted on the most bills, per chamber (joint
    committees together)."""
    start_panel(conn, scope, "committees", jur, session_id)
    if session_id is not None:
        insert_figures(
            conn,
            scope,
            "committees",
            f"""
            with x as (
              select distinct a.committee_id, b.id as bill, b.last_action_on, b.classification
                from core.bill_actions a join core.bills b on b.id = a.bill_id
               where b.session_id = %s and b.removed_at is null and a.removed_at is null
                 and a.committee_id is not null
            ),
            g as (
              select x.committee_id, ty.bill_type,
                     array_agg(x.bill order by x.last_action_on desc nulls last, x.bill) as ids
                from x {BY_TYPE.format(c="x.classification")}
               group by x.committee_id, ty.bill_type
            ),
            r as (
              select c.chamber_id, c.id, c.name, g.ids, g.bill_type, ch.kind,
                     row_number() over (partition by g.bill_type, c.chamber_id
                                        order by cardinality(g.ids) desc, c.name, c.id) as rk
                from g join core.committees c on c.id = g.committee_id
                left join core.chambers ch on ch.id = c.chamber_id
            )
            select chamber_id, id::text as grp, name as label, 'bills' as measure,
                   cardinality(ids)::float8 as value, ids as bill_ids, null::uuid[] as person_ids,
                   (row_number() over (partition by bill_type
                                       order by {CHAMBER_ORDER.format(k="kind")},
                                       chamber_id, rk))::int as ord, bill_type
              from r where rk <= %s
            """,
            (session_id, TOP),
            typed=True,
        )
    set_sources(conn, scope, "committees", _session_adapters(conn, session_id))


def unity(
    conn: Any, scope: str, jur: str, session_id: str | None, today: date, recount: bool = True
) -> None:
    """Party unity on floor roll calls (spec section 15 formula), per chamber and party.

    A member's unity is the share of roll calls where they voted with their party majority,
    among those where they voted aye or nay and the party had a majority. A tie or an
    independent has no majority. The panel shows each party's mean over its members, and the
    number of roll calls in which the party had a majority; both link to the bills voted on.

    Without `recount` (no vote recorded since the last count, and the same day; decision 0689),
    the stored figures of the same session are kept, with their bills in today's order, instead
    of reading every cast of the session again: 9,552 runs of the count read 19.8 M pages.
    """
    cur = conn.cursor()
    cur.execute(
        "select session_id::text from ml.dashboard_panels where scope = %s and panel = 'unity'",
        (scope,),
    )
    stored = cur.fetchone()
    start_panel(conn, scope, "unity", jur, session_id)
    if session_id is None:
        set_sources(conn, scope, "unity")
        return
    if not recount and stored is not None and stored[0] == session_id:
        keep_figures(conn, scope, "unity", ("unity", "unity_votes"))
    else:
        _count_unity(conn, scope, session_id)
    cur.execute(
        "select distinct r.adapter from core.votes v join ingest.runs r on r.id = v.last_run_id"
        " where v.session_id = %s and v.record_kind = 'roll_call'",
        (session_id,),
    )
    set_sources(conn, scope, "unity", [a for (a,) in cur.fetchall()])


def _count_unity(conn: Any, scope: str, session_id: str) -> None:
    """Write the unity panel's figures from the session's casts."""
    party = (
        "case when p ilike 'd%%' then 'Democratic' when p ilike 'r%%' then 'Republican' else p end"
    )
    insert_figures(
        conn,
        scope,
        "unity",
        f"""
        with v as (
          select id, chamber_id, bill_id, voted_on from core.votes
           where session_id = %s and record_kind = 'roll_call' and committee_id is null
             and removed_at is null
        ),
        -- One lateral read of vote_casts a vote, through its vote_id index; offset 0 keeps the
        -- planner from flattening it. A plain join let the generic plan scan all 22 million
        -- casts (7.5 million pages in 53 calls; K-753).
        c0 as (
          select vc.vote_id, vc.person_id, vc.position,
                 coalesce(vc.party_at_vote,
                          (select r.party from core.person_roles r
                            where r.person_id = vc.person_id and r.chamber_id = v.chamber_id
                              and {CURRENT_ROLE.format(r="r", day="v.voted_on")}
                            limit 1)) as p
            from v cross join lateral (
                   select x.vote_id, x.person_id, x.position, x.party_at_vote
                     from core.vote_casts x
                    where x.vote_id = v.id and x.position in ('aye', 'nay')
                      and x.person_id is not null
                    offset 0) vc
        ),
        c as (select vote_id, person_id, position, {party} as party from c0 where p is not null),
        pm as (
          select vote_id, party,
                 case sign(count(*) filter (where position = 'aye')
                           - count(*) filter (where position = 'nay'))
                   when 1 then 'aye' when -1 then 'nay' end as maj
            from c where party in ('Democratic', 'Republican')
           group by vote_id, party
        ),
        mem as (
          select v.chamber_id, c.party, c.person_id,
                 count(*) filter (where c.position = pm.maj)::float8 / count(*) as unity
            from c join pm on pm.vote_id = c.vote_id and pm.party = c.party
            join v on v.id = c.vote_id
           where pm.maj is not null
           group by v.chamber_id, c.party, c.person_id
        ),
        pv as (
          select v.chamber_id, pm.party, count(distinct v.id) as votes,
                 array_agg(distinct v.bill_id) filter (where v.bill_id is not null) as bills
            from pm join v on v.id = pm.vote_id
           where pm.maj is not null
           group by v.chamber_id, pm.party
        ),
        g as (
          select pv.chamber_id, pv.party, pv.votes,
                 round((avg(mem.unity) * 100)::numeric, 1)::float8 as unity,
                 (select coalesce(array_agg(b.id order by b.last_action_on desc nulls last, b.id),
                                  '{{}}')
                    from core.bills b where b.id = any(pv.bills)) as ids
            from pv join mem on mem.chamber_id = pv.chamber_id and mem.party = pv.party
           group by pv.chamber_id, pv.party, pv.votes, pv.bills
        )
        select g.chamber_id, g.party as grp, g.party as label, m.measure,
               case m.measure when 'unity' then g.unity else g.votes::float8 end as value,
               g.ids as bill_ids, null::uuid[] as person_ids,
               (row_number() over (order by {CHAMBER_ORDER.format(k="ch.kind")}, g.chamber_id,
                  {PARTY_ORDER.format(col="g.party")}, m.k))::int as ord
          from g join core.chambers ch on ch.id = g.chamber_id
          cross join (values ('unity', 0), ('unity_votes', 1)) as m(measure, k)
        """,
        (session_id,),
    )


def summary(conn: Any, scope: str, jur: str, session_id: str | None, today: date) -> None:
    """The legislature's line on the national map (K-51, spec section 7, state modes): bills this
    session, bills enacted and the enactment rate, bills acted on in the last 7 days, and actions
    per week over the last 28 days. Each number carries the bills behind it; a rate links to the
    bills enacted, and actions per week to the bills acted on. The facts say whether any source
    is past its freshness target (ingest.adapter_health), so the map can mark it "Not current"."""
    start_panel(conn, scope, "summary", jur, session_id)
    if session_id is not None:
        # Each figure for every bill-type group with bills this session (K-453, decision 0509),
        # in one pass over the session's bills and the legislature's recent actions.
        insert_figures(
            conn,
            scope,
            "summary",
            f"""
            with tp as (select unnest(%s::text[]) as bill_type),
            b as (
              select b.id, b.stage, b.last_action_on, ty.bill_type
                from core.bills b {BY_TYPE.format(c="b.classification")}
               where b.session_id = %s and b.removed_at is null
            ),
            -- Each bill acted on in the last 28 days, with its actions then and whether one fell
            -- in the last 7.
            a as (
              select x.id, x.last_action_on, x.classification, count(*) as n,
                     bool_or(a.acted_on > %s::date - 7) as r7
                from core.bill_actions a join core.bills x on x.id = a.bill_id
               where x.jurisdiction_id = %s and x.removed_at is null and a.removed_at is null
                 and a.acted_on > %s::date - 28 and a.acted_on <= %s::date
               group by x.id, x.last_action_on, x.classification
            ),
            gb as (
              select bill_type,
                     array_agg(id order by last_action_on desc nulls last, id) as introduced,
                     array_agg(id order by last_action_on desc nulls last, id)
                       filter (where stage = 'enacted') as enacted
                from b group by bill_type
            ),
            ga as (
              select ty.bill_type, sum(a.n) as actions_28d,
                     array_agg(a.id order by a.last_action_on desc nulls last, a.id) as acted_28d,
                     array_agg(a.id order by a.last_action_on desc nulls last, a.id)
                       filter (where a.r7) as acted_7d
                from a {BY_TYPE.format(c="a.classification")}
               group by ty.bill_type
            ),
            n as (
              select tp.bill_type, coalesce(gb.introduced, '{{}}') as introduced,
                     coalesce(gb.enacted, '{{}}') as enacted,
                     coalesce(ga.acted_7d, '{{}}') as acted_7d,
                     coalesce(ga.acted_28d, '{{}}') as acted_28d,
                     coalesce(ga.actions_28d, 0) as actions_28d
                from tp left join gb on gb.bill_type = tp.bill_type
                left join ga on ga.bill_type = tp.bill_type
            )
            select null::text as chamber_id, '*' as grp, m.label, m.measure, m.value,
                   m.ids as bill_ids, null::uuid[] as person_ids, m.ord, n.bill_type
              from n cross join lateral (values
                ('Bills this session', 'introduced', cardinality(n.introduced)::float8,
                 n.introduced, 1),
                ('Enacted', 'enacted', cardinality(n.enacted)::float8, n.enacted, 2),
                ('Enactment rate', 'enactment_rate',
                 case when cardinality(n.introduced) > 0 then round(
                   100.0 * cardinality(n.enacted) / cardinality(n.introduced), 1)::float8 end,
                 n.enacted, 3),
                ('Bills acted on in the last 7 days', 'acted_7d', cardinality(n.acted_7d)::float8,
                 n.acted_7d, 4),
                ('Actions per week, last 28 days', 'actions_per_week',
                 round(n.actions_28d / 4.0, 1)::float8, n.acted_28d, 5)
              ) as m(label, measure, value, ids, ord)
             where m.value is not null
            """,
            (session_bill_types(conn, session_id), session_id, today, jur, today, today),
            typed=True,
        )
    cur = conn.cursor()
    cur.execute(
        "select h.adapter, h.last_success from ingest.adapter_health h"
        " where h.jurisdiction_id = %s and h.lag > interval '0'"
        "   and h.checked_at = (select max(checked_at) from ingest.adapter_health)"
        " order by h.adapter",
        (jur,),
    )
    not_current = [
        {"adapter": a, "lastSuccess": t.isoformat() if t else None} for a, t in cur.fetchall()
    ]
    top_topic = metrics.summary_extras(conn, scope) if session_id is not None else None
    # The Census estimates behind residents per seat are a source of the panel once it shows them.
    # Written before the reasons below, which settle the panel (decision 0689), so a settle never
    # deletes these figures only to write them again; the reasons read none of them.
    census = ["census-population"] if representation(conn, scope, jur, today) else []
    # Why a bill-type group has no figure for a mode (K-453), only when one has none.
    type_reasons = metrics.summary_type_reasons(conn, scope, session_id)
    set_facts(
        conn,
        scope,
        "summary",
        {
            "loaded": session_id is not None,
            "notCurrent": not_current,
            "topTopic": top_topic,
            "reasons": metrics.summary_reasons(conn, scope, session_id),
            **({"typeReasons": type_reasons} if type_reasons else {}),
        },
    )
    set_sources(conn, scope, "summary", _session_adapters(conn, session_id) + census)


def representation(conn: Any, scope: str, jur: str, today: date) -> int:
    """The Representation map mode (spec section 7): residents per seat in each chamber, from the
    Census Bureau's Vintage 2025 population estimate of the chamber's districts in effect today
    (decision 0084), linking to the chamber's members. A chamber with any district whose
    estimate is not loaded gets no figure. The map shows each
    value as a multiple of the national median, which the page takes over every state's figure
    for the chamber kind (a one-chamber legislature counts as both). Returns the figure count."""
    role_today = CURRENT_ROLE.format(r="r", day="%s::date")
    return insert_figures(
        conn,
        scope,
        "summary",
        f"""
        with d as (
          select c.id as chamber_id, c.kind, c.name, sum(d.population_estimate) as pop,
                 sum(d.seats) as seats, bool_and(d.population_estimate is not null) as complete
            from core.chambers c
            join core.districts d on d.chamber_id = c.id
                 and d.valid_from <= %s and (d.valid_to is null or d.valid_to > %s)
           where c.jurisdiction_id = %s and c.kind in ('lower', 'upper', 'unicameral')
           group by c.id, c.kind, c.name
        )
        select d.chamber_id, d.kind as grp, d.name as label, 'residents_per_seat' as measure,
               round(d.pop::numeric / d.seats)::float8 as value, null::uuid[] as bill_ids,
               coalesce((select array_agg(distinct r.person_id) from core.person_roles r
                          where r.chamber_id = d.chamber_id and {role_today}), '{{}}')
                 as person_ids,
               (100 + row_number() over (order by d.kind, d.chamber_id))::int as ord
          from d where d.complete and d.seats > 0 and d.pop > 0
        """,
        (today, today, jur, today, today),
    )


def has_roll_calls(conn: Any, session_id: str | None) -> bool:
    """Whether the session has floor roll calls, so a state dashboard shows party unity."""
    if session_id is None:
        return False
    cur = conn.cursor()
    cur.execute(
        "select exists (select from core.votes where session_id = %s"
        " and record_kind = 'roll_call' and committee_id is null and removed_at is null)",
        (session_id,),
    )
    return bool(cur.fetchone()[0])


def _session_adapters(conn: Any, session_id: str | None) -> list[str]:
    """The adapters that wrote the session's bills, so a panel with nothing to count still says
    where it looked and as of when."""
    if session_id is None:
        return []
    cur = conn.cursor()
    cur.execute(
        "select distinct r.adapter from core.bills b join ingest.runs r on r.id = b.last_run_id"
        " where b.session_id = %s and b.removed_at is null",
        (session_id,),
    )
    return [a for (a,) in cur.fetchall()]


def _people_facts(conn: Any, scope: str, panel: str, today: date) -> None:
    """Party and district of each member a panel names, for the name's party suffix; a U.S.
    senator's state stands in for the district (metrics.MEMBER_PLACE)."""
    settle_panel(conn, scope, panel)
    cur = conn.cursor()
    cur.execute(
        f"""
        select f.grp, r.party, {metrics.MEMBER_PLACE.format(r="r", d="d")}
          from (select grp from ml.dashboard_figures where scope = %s and panel = %s
                union
                select grp from ml.dashboard_type_figures where scope = %s and panel = %s) f
          left join lateral (
            select r.party, r.district_id, r.chamber_id, r.seat_label from core.person_roles r
             where r.person_id = f.grp::uuid
             order by ({CURRENT_ROLE.format(r="r", day="%s::date")}) desc, r.start_date desc
             limit 1) r on true
          left join core.districts d on d.id = r.district_id
        """,
        (scope, panel, scope, panel, today, today),
    )
    people = {grp: {"party": party, "district": code} for grp, party, code in cur.fetchall()}
    set_facts(conn, scope, panel, {"people": people})


# Panels per dashboard. Spec section 7: the state dashboard, and the same panels for Congress
# plus party unity.
PANELS = {
    "makeup": makeup,
    "pace": pace,
    "topics": metrics.topics,
    "bottlenecks": metrics.bottlenecks,
    "passage_time": metrics.passage_time,
    "sponsors": sponsors,
    "sponsor_success": metrics.sponsor_success,
    "bipartisan": metrics.bipartisan,
    "committees": committees,
    "unity": unity,
    "summary": summary,
}
# K-59 adds bottlenecks, time to passage, sponsor success, and bipartisan sponsorship, and moves
# topics to the fixed word lists (docs/decisions/0070-dashboard-metrics.md). The summary runs
# last, since it copies the map's figures from these panels.
STATE_PANELS = (
    "makeup",
    "pace",
    "topics",
    "bottlenecks",
    "passage_time",
    "sponsors",
    "sponsor_success",
    "bipartisan",
    "committees",
)
CONGRESS_PANELS = (*STATE_PANELS, "unity")
