"""Dashboard panels for paying users (K-59, spec section 7): topic trends on the 22 fixed topics,
where bills stall, time to passage, the sponsors whose bills pass, and bipartisan sponsorship.

Each function replaces one panel of one scope inside the caller's transaction, like the panels in
panels.py, and every figure carries the bills behind it. Queries read `core` only and write `ml`
only, as kestrel_ml (AGENTS.md rule 2). docs/decisions/0070-dashboard-metrics.md
"""

from __future__ import annotations

from datetime import date
from typing import Any

from kestrel_ml.dashboards.figures import (
    BY_TYPE,
    CURRENT_ROLE,
    PASSAGE_DAYS,
    SESSION_KIND,
    insert_figures,
    session_bill_types,
    set_facts,
    set_sources,
    settle_panel,
    start_panel,
)
from kestrel_ml.dashboards.maps import LABELLED_PARTY, SESSION_SPONSORS, SPONSOR_ROW_FACTS
from kestrel_ml.dashboards.stem_collision import collides, topic_match
from kestrel_ml.dashboards.topics import TOPICS

# Chambers in reading order: the House (lower) first, then the Senate (as in panels.py).
CHAMBER_ORDER = (
    "case {k} when 'lower' then 0 when 'upper' then 1 when 'unicameral' then 2 else 3 end"
)

# How many rows the ranked panels keep, per chamber.
TOP = 10
# Committees shown per chamber in the bottleneck table.
TOP_COMMITTEES = 15
# A member's rate counts only over this many bills or more, so one bill passed of one is not
# "100 percent".
MIN_SPONSORED = 5

# Where a member a panel names sits, for the name's suffix ("R-FL", "D-43"): the district code,
# or for a U.S. senator, who has no district, the state from the seat ("FL, Class 1"), as the
# national dashboard's senators read it (K-336). `r` is the person_roles row, `d` its district.
MEMBER_PLACE = (
    "coalesce({d}.code, case when {r}.chamber_id = 'us-upper'"
    " then nullif(split_part({r}.seat_label, ',', 1), '') end)"
)
# A topic's leading sponsor needs this many bills on the topic, at least one of them passed.
MIN_TOPIC_BILLS = 3

# Bill stages in the order a bill moves through them, for the "where bills stop" counts.
STAGE_ORDER = (
    "introduced",
    "in_committee",
    "passed_committee",
    "passed_origin",
    "in_second_chamber",
    "passed_both",
    "to_executive",
    "enacted",
    "vetoed",
    "dead",
)
# Stages at or past passing the origin chamber.
PASSED_ORIGIN_STAGES = (
    "passed_origin",
    "in_second_chamber",
    "passed_both",
    "to_executive",
    "enacted",
    "vetoed",
)
# Action classifications that mean a committee let the bill out (a floor passage in the same
# chamber after the referral means it did, even when the report itself is not recorded).
# A committee report. A report that names a committee counts only for that committee; one that
# names none counts for the committees of its chamber. A floor passage in the committee's chamber
# also takes the bill out of committee.
COMMITTEE_REPORTS = (
    "committee-passage",
    "committee-passage-favorable",
    "committee-passage-unfavorable",
)

# The chamber a member sat in when they sponsored a bill (K-318, decision 0391): their role in the
# bill's legislature on the day the bill was introduced, else their latest role there. `{p}` is the
# person id and `{b}` the core.bills alias; takes one parameter, today, for a bill with no dates.
SPONSOR_CHAMBER = """(
  select r.chamber_id from core.person_roles r join core.chambers rc on rc.id = r.chamber_id
   where r.person_id = {p} and rc.jurisdiction_id = {b}.jurisdiction_id
   order by (r.start_date <= coalesce({b}.introduced_on, {b}.last_action_on, %s::date)
             and (r.end_date is null
                  or r.end_date > coalesce({b}.introduced_on, {b}.last_action_on, %s::date))) desc,
            r.start_date desc
   limit 1)"""

# A member's prime sponsorships counted under their own chamber (K-318, decision 0391): `x` holds
# (ch, person_id, id, last_action_on, cls) for each bill a member is prime sponsor of that
# originated in the chamber they sat in, grouped under that chamber, with the bill's
# classification as `cls` for its bill-type groups (K-453). Oklahoma names the second chamber's
# floor author a primary sponsor once a bill passes its first chamber; that author is not credited
# with the first chamber's bills. A bill whose origin is unknown or a joint chamber counts under
# the member's chamber; a member with no role in the legislature counts under the bill's origin.
# `{cols}` adds columns over `b` (their parameters come first), then it takes today twice and
# the session id.
OWN_CHAMBER_PRIMES = (
    """
        x as (
          select distinct coalesce(own.ch, b.origin_chamber_id) as ch, s.person_id, b.id,
                 b.last_action_on, b.classification as cls{cols}
            from core.bill_sponsors s join core.bills b on b.id = s.bill_id
            left join core.chambers oc on oc.id = b.origin_chamber_id
            cross join lateral (select """
    + SPONSOR_CHAMBER.format(p="s.person_id", b="b")
    + """
                                  as ch) own
           where b.session_id = %s and b.removed_at is null and s.kind = 'primary'
             and s.removed_on is null and s.person_id is not null
             and (own.ch is null or oc.id is null or oc.kind = 'joint'
                  or own.ch = b.origin_chamber_id)
        )"""
)


# The fixed topics as a relation: value, label, to_tsquery text, collides flag, list order.
TOPIC_ROWS = (
    "select * from unnest(%s::text[], %s::text[], %s::text[], %s::bool[])"
    " with ordinality as t(value, label, q, c, k)"
)


def _topic_params() -> tuple[list[str], list[str], list[str], list[bool]]:
    queries = [t[2] for t in TOPICS]
    return ([t[0] for t in TOPICS], [t[1] for t in TOPICS], queries, [collides(q) for q in queries])


def _bill_order(alias: str, ids: str) -> str:
    return f"array_agg({ids} order by {alias}.last_action_on desc nulls last, {ids})"


def topics(conn: Any, scope: str, jur: str, session_id: str | None, today: date) -> None:
    """Topics (decision 0066 word lists): each topic's bills this session, the change in its share
    of all bills against the same day of the session before, in points, and its bills acted on in
    the last 7 days. Replaces K-11's panel over core.bill_topics, which few sources fill."""
    start_panel(conn, scope, "topics", jur, session_id)
    if session_id is None:
        set_sources(conn, scope, "topics")
        return
    prior = _prior_for(conn, session_id, today)
    prior_id, prior_name, cut = prior if prior else (None, None, None)
    values, labels, queries, flags = _topic_params()
    by_type = BY_TYPE.format(c="b.classification")
    match = topic_match("b", "to_tsquery('english', t.q)", "t.c")
    insert_figures(
        conn,
        scope,
        "topics",
        f"""
        with t as ({TOPIC_ROWS}),
        tp as (select unnest(%s::text[]) as bill_type),
        cur as (
          select t.value, b.id, b.last_action_on, ty.bill_type
            from t join core.bills b on b.session_id = %s and b.removed_at is null
                                    and {match}
            {by_type}
        ),
        pri as (
          select t.value, ty.bill_type, count(*) as n
            from t join core.bills b on b.session_id = %s::uuid and b.removed_at is null
                                    and (%s::date is null or b.introduced_on <= %s::date)
                                    and {match}
            {by_type}
           group by t.value, ty.bill_type
        ),
        -- Each bill-type group's bills this session and in the session before (K-453).
        tot as (
          select ty.bill_type,
                 count(*) filter (where b.session_id = %s) as n_cur,
                 count(*) filter (where b.session_id = %s::uuid
                                    and (%s::date is null or b.introduced_on <= %s::date)) as n_pri
            from core.bills b {by_type}
           where b.session_id in (%s, %s::uuid) and b.removed_at is null
           group by ty.bill_type
        ),
        -- The topic bills acted on in the last 7 days, each tested once.
        rb as (
          select c.id from (select distinct id from cur) c
           where exists (select from core.bill_actions a where a.bill_id = c.id
                          and a.removed_at is null and a.acted_on > %s::date - 7
                          and a.acted_on <= %s::date)
        ),
        gc as (
          select value, bill_type, {_bill_order("cur", "cur.id")} as ids,
                 {_bill_order("cur", "cur.id")} filter (where cur.id in (select id from rb))
                   as recent
            from cur group by value, bill_type
        ),
        g as (
          select t.value, t.label, t.k, tp.bill_type, coalesce(gc.ids, '{{}}') as ids,
                 coalesce(gc.recent, '{{}}') as recent, coalesce(pri.n, 0) as n_pri
            from t cross join tp
            left join gc on gc.value = t.value and gc.bill_type = tp.bill_type
            left join pri on pri.value = t.value and pri.bill_type = tp.bill_type
        ),
        r as (
          select g.*, row_number() over (partition by g.bill_type
                                         order by cardinality(ids) desc, label) as rk
            from g where cardinality(ids) > 0 or n_pri > 0
        )
        select null::text as chamber_id, r.value as grp, r.label, m.measure, m.value,
               m.ids as bill_ids, null::uuid[] as person_ids, (r.rk * 3 + m.k)::int as ord,
               r.bill_type
          from r join tot on tot.bill_type = r.bill_type
          cross join lateral (values
            ('bills', cardinality(r.ids)::float8, r.ids, 0),
            -- Stored unrounded, so the rising topic is the largest gain, not a rounding tie;
            -- the page rounds it to a tenth of a point.
            ('share_change',
             case when tot.n_cur > 0 and tot.n_pri > 0 then
               (100.0 * cardinality(r.ids) / tot.n_cur - 100.0 * r.n_pri / tot.n_pri)::float8
             end, r.ids, 1),
            ('acted_7d', cardinality(r.recent)::float8, r.recent, 2)
          ) as m(measure, value, ids, k)
         where m.value is not null
        """,
        (
            values,
            labels,
            queries,
            flags,
            session_bill_types(conn, session_id),
            session_id,
            prior_id,
            cut,
            cut,
            session_id,
            prior_id,
            cut,
            cut,
            session_id,
            prior_id,
            today,
            today,
        ),
        typed=True,
    )
    set_facts(
        conn,
        scope,
        "topics",
        {
            "priorSession": prior_name,
            "priorThrough": cut.isoformat() if cut else None,
        },
    )
    set_sources(conn, scope, "topics", _session_adapters(conn, session_id))


def _prior_for(conn: Any, session_id: str, today: date) -> tuple[str, str, date | None] | None:
    """The session before this one, of the same kind, and the day of it that matches today's day
    of this one (None when either has no start date, so the whole prior session counts):
    (id, name, cutoff). A special session Open States did not classify is special
    (SESSION_KIND), so it is never the regular session before another."""
    kind_s, kind_c = SESSION_KIND.format(s="s"), SESSION_KIND.format(s="c")
    cur = conn.cursor()
    cur.execute(
        f"""
        select s.id::text, s.name,
               case when s.start_date is not null and c.start_date is not null then
                 s.start_date + (least(%s::date, coalesce(c.end_date, %s::date)) - c.start_date)
               end
          from core.sessions c join core.sessions s
            on s.jurisdiction_id = c.jurisdiction_id and {kind_s} = {kind_c}
           and s.parent_id is null
           and s.id <> c.id
           and (s.start_date < c.start_date
                or ((s.start_date is null or c.start_date is null) and s.identifier < c.identifier))
         where c.id = %s
         order by s.start_date desc nulls last, s.identifier desc limit 1
        """,
        (today, today, session_id),
    )
    row = cur.fetchone()
    return (row[0], row[1], row[2]) if row else None


def bottlenecks(conn: Any, scope: str, jur: str, session_id: str | None, today: date) -> None:
    """Where bills stop: this session's bills by the furthest stage reached, per origin chamber,
    and for each committee the bills referred to it, how many it reported out (a committee report,
    or a floor passage in its chamber after the referral), the share, and how many it has not."""
    start_panel(conn, scope, "bottlenecks", jur, session_id)
    if session_id is None:
        set_sources(conn, scope, "bottlenecks")
        return
    insert_figures(
        conn,
        scope,
        "bottlenecks",
        f"""
        with b as (
          select b.id, b.origin_chamber_id as ch, b.stage, b.last_action_on, ty.bill_type
            from core.bills b {BY_TYPE.format(c="b.classification")}
           where b.session_id = %s and b.removed_at is null
        ),
        g as (
          select bill_type, ch, stage, {_bill_order("b", "b.id")} as ids
            from b group by bill_type, ch, stage
        )
        select g.ch as chamber_id, g.stage as grp, g.stage as label, 'bills' as measure,
               cardinality(g.ids)::float8 as value, g.ids as bill_ids, null::uuid[] as person_ids,
               (row_number() over (partition by g.bill_type
                  order by {CHAMBER_ORDER.format(k="c.kind")} nulls last, g.ch,
                  array_position(%s::text[], g.stage)))::int as ord, g.bill_type
          from g left join core.chambers c on c.id = g.ch
        """,
        (session_id, list(STAGE_ORDER)),
        typed=True,
    )
    insert_figures(
        conn,
        scope,
        "bottlenecks",
        f"""
        with r as (
          -- Each bill's first referral to each committee. Read through each of this session's
          -- bills, not by scanning every legislature's actions for referrals, which ran past the
          -- statement timeout on a cold cache (K-202).
          select a.committee_id, b.id as bill_id, a.acted_on, c.chamber_id as cch,
                 b.last_action_on, b.classification
            from core.bills b
            cross join lateral (
              select a.committee_id, min(a.acted_on) as acted_on
                from core.bill_actions a
               where a.bill_id = b.id and a.removed_at is null
                 and 'referral-committee' = any(a.classification)
               group by a.committee_id
            ) a
            join core.committees c on c.id = a.committee_id
           where b.session_id = %s and b.removed_at is null
        ),
        x as (
          select r.*, exists (
                   select from core.bill_actions o
                    where o.bill_id = r.bill_id and o.removed_at is null
                      and o.acted_on >= r.acted_on
                      and ((o.classification && %s::text[]
                            and (o.committee_id = r.committee_id
                                 or (o.committee_id is null
                                     and (r.cch is null or o.chamber_id = r.cch))))
                           or ('passage' = any(o.classification)
                               and (r.cch is null or o.chamber_id = r.cch)))) as out
            from r
        ),
        g as (
          select x.committee_id, x.cch, ty.bill_type,
                 {_bill_order("x", "x.bill_id")} as referred,
                 coalesce({_bill_order("x", "x.bill_id")} filter (where out), '{{}}') as reported,
                 coalesce({_bill_order("x", "x.bill_id")} filter (where not out), '{{}}') as waiting
            from x {BY_TYPE.format(c="x.classification")}
           group by x.committee_id, x.cch, ty.bill_type
        ),
        k as (
          select g.*, c.name, ch.kind,
                 row_number() over (partition by g.bill_type, g.cch
                                    order by cardinality(g.referred) desc, c.name, c.id) as rk
            from g join core.committees c on c.id = g.committee_id
            left join core.chambers ch on ch.id = g.cch
        )
        select k.cch as chamber_id, k.committee_id::text as grp, k.name as label, m.measure,
               m.value, m.ids as bill_ids, null::uuid[] as person_ids,
               (1000 + (row_number() over (partition by k.bill_type
                          order by {CHAMBER_ORDER.format(k="k.kind")} nulls last,
                          k.cch, k.rk, m.k)))::int as ord, k.bill_type
          from k cross join lateral (values
            ('referred', cardinality(k.referred)::float8, k.referred, 0),
            ('reported', cardinality(k.reported)::float8, k.reported, 1),
            ('reported_share',
             round(100.0 * cardinality(k.reported) / cardinality(k.referred), 1)::float8,
             k.reported, 2),
            ('waiting', cardinality(k.waiting)::float8, k.waiting, 3)
          ) as m(measure, value, ids, k)
         where k.rk <= %s
        """,
        (session_id, list(COMMITTEE_REPORTS), TOP_COMMITTEES),
        typed=True,
    )
    set_sources(conn, scope, "bottlenecks", _session_adapters(conn, session_id))


def passage_time(conn: Any, scope: str, jur: str, session_id: str | None, today: date) -> None:
    """Time to passage (spec section 7 state mode): median days from introduction to the first
    passage in the origin chamber, for this session's bills that passed it, per chamber and for
    both together, with the count of those bills, for each bill-type group. "All" counts every
    type, resolutions included; "Bills" leaves resolutions out, as decision 0391 did for every
    figure (K-453, decision 0509). A one-chamber legislature's final reading counts when no action
    says passage (PASSAGE_DAYS, decision 0391)."""
    start_panel(conn, scope, "passage_time", jur, session_id)
    if session_id is None:
        set_sources(conn, scope, "passage_time")
        return
    insert_figures(
        conn,
        scope,
        "passage_time",
        f"""
        with p as (
          select b.id, b.origin_chamber_id as ch, b.last_action_on, b.classification,
                 {PASSAGE_DAYS.format(b="b", kind="oc.kind")} as days
            from core.bills b
            left join core.chambers oc on oc.id = b.origin_chamber_id
           where b.session_id = %s and b.removed_at is null and b.introduced_on is not null
        ),
        d as (
          select p.*, ty.bill_type from p {BY_TYPE.format(c="p.classification")}
           where p.days >= 0
        ),
        g as (
          select bill_type, ch,
                 round(percentile_cont(0.5) within group (order by days))::float8 as median,
                 {_bill_order("d", "d.id")} as ids
            from d group by grouping sets ((bill_type, ch), (bill_type))
          having grouping(ch) = 1 or ch is not null
        )
        select g.ch as chamber_id, '*' as grp,
               coalesce(c.name, 'Both chambers') as label, m.measure, m.value,
               g.ids as bill_ids, null::uuid[] as person_ids,
               (row_number() over (partition by g.bill_type
                                   order by g.ch is null, {CHAMBER_ORDER.format(k="c.kind")},
                                   g.ch, m.k))::int as ord, g.bill_type
          from g left join core.chambers c on c.id = g.ch
          cross join lateral (values ('median_days', g.median, 0),
                                     ('passed', cardinality(g.ids)::float8, 1))
            as m(measure, value, k)
         where g.ids is not null
        """,
        (session_id,),
        typed=True,
    )
    set_sources(conn, scope, "passage_time", _session_adapters(conn, session_id))


def sponsor_success(conn: Any, scope: str, jur: str, session_id: str | None, today: date) -> None:
    """The members whose bills pass: per chamber, the share of a member's bills as prime sponsor
    that passed their origin chamber (members with MIN_SPONSORED bills or more), with the bills
    sponsored and enacted; and per topic, the member with the highest share among those with
    MIN_TOPIC_BILLS bills on it."""
    start_panel(conn, scope, "sponsor_success", jur, session_id)
    if session_id is None:
        set_sources(conn, scope, "sponsor_success")
        return
    values, labels, queries, flags = _topic_params()
    sponsored = OWN_CHAMBER_PRIMES.format(
        cols=", b.stage = any(%s::text[]) as passed, b.stage = 'enacted' as enacted"
    )
    insert_figures(
        conn,
        scope,
        "sponsor_success",
        f"""
        with {sponsored},
        g as (
          select x.ch, x.person_id, ty.bill_type, {_bill_order("x", "x.id")} as ids,
                 coalesce({_bill_order("x", "x.id")} filter (where passed), '{{}}') as passed,
                 coalesce({_bill_order("x", "x.id")} filter (where enacted), '{{}}') as enacted
            from x {BY_TYPE.format(c="x.cls")}
           group by x.ch, x.person_id, ty.bill_type having count(*) >= %s
        ),
        r as (
          select g.*, pe.full_name, ch.kind,
                 row_number() over (partition by g.bill_type, g.ch
                   order by cardinality(g.passed)::float8 / cardinality(g.ids) desc,
                            cardinality(g.passed) desc, pe.sort_name, pe.id) as rk
            from g join core.people pe on pe.id = g.person_id
            left join core.chambers ch on ch.id = g.ch
        )
        select r.ch as chamber_id, r.person_id::text as grp, r.full_name as label, m.measure,
               m.value, m.ids as bill_ids, null::uuid[] as person_ids,
               (row_number() over (partition by r.bill_type
                                   order by {CHAMBER_ORDER.format(k="r.kind")} nulls last, r.ch,
                                   r.rk, m.k))::int as ord, r.bill_type
          from r cross join lateral (values
            ('passed_share',
             round(100.0 * cardinality(r.passed) / cardinality(r.ids), 1)::float8, r.passed, 0),
            ('sponsored', cardinality(r.ids)::float8, r.ids, 1),
            ('enacted', cardinality(r.enacted)::float8, r.enacted, 2)
          ) as m(measure, value, ids, k)
         where r.rk <= %s
        """,
        (list(PASSED_ORIGIN_STAGES), today, today, session_id, MIN_SPONSORED, TOP),
        typed=True,
    )
    insert_figures(
        conn,
        scope,
        "sponsor_success",
        f"""
        with {sponsored},
        t as ({TOPIC_ROWS}),
        -- Match the session's bills to the topics once, through the search index as the topics
        -- panel does, then join their sponsors: a legislature that lists several prime sponsors
        -- on a bill (Georgia about six) would otherwise match its text once per sponsor and
        -- topic, past the statement timeout. Matching each sponsored bill's text against every
        -- topic in turn read each bill's search vector 22 times, two minutes and more on a cold
        -- cache (K-202). Materialized, or the planner folds it back into the join with the
        -- sponsors.
        bt as materialized (
          select t.value, t.label as topic, t.k, b.id
            from t join core.bills b on b.session_id = %s and b.removed_at is null
                                    and {topic_match("b", "to_tsquery('english', t.q)", "t.c")}
        ),
        tx as (
          select bt.value, bt.topic, bt.k, x.*, ty.bill_type
            from bt join x on x.id = bt.id {BY_TYPE.format(c="x.cls")}
        ),
        g as (
          select value, topic, k, ch, person_id, bill_type, {_bill_order("tx", "tx.id")} as ids,
                 {_bill_order("tx", "tx.id")} filter (where passed) as passed
            from tx group by value, topic, k, ch, person_id, bill_type
          having count(*) >= %s and count(*) filter (where passed) >= 1
        ),
        r as (
          select g.*, pe.full_name,
                 row_number() over (partition by g.bill_type, g.value
                   order by cardinality(g.passed)::float8 / cardinality(g.ids) desc,
                            cardinality(g.passed) desc, pe.sort_name, pe.id) as rk
            from g join core.people pe on pe.id = g.person_id
        )
        select r.ch as chamber_id, r.value || '|' || r.person_id as grp, r.full_name as label,
               m.measure, m.value, m.ids as bill_ids, null::uuid[] as person_ids,
               (10000 + r.k * 2 + m.k)::int as ord, r.bill_type
          from r cross join lateral (values
            ('passed_share',
             round(100.0 * cardinality(r.passed) / cardinality(r.ids), 1)::float8, r.passed, 0),
            ('sponsored', cardinality(r.ids)::float8, r.ids, 1)
          ) as m(measure, value, ids, k)
         where r.rk = 1
        """,
        (
            list(PASSED_ORIGIN_STAGES),
            today,
            today,
            session_id,
            values,
            labels,
            queries,
            flags,
            session_id,
            MIN_TOPIC_BILLS,
        ),
        typed=True,
    )
    _people_facts(conn, scope, "sponsor_success", today, {t[0]: t[1] for t in TOPICS})
    set_sources(conn, scope, "sponsor_success", _session_adapters(conn, session_id))


def bipartisan(conn: Any, scope: str, jur: str, session_id: str | None, today: date) -> None:
    """Bipartisan sponsorship (spec section 7 state mode): of this session's bills with two or
    more sponsors matched to members, the share whose sponsors include both a Democrat and a
    Republican, per chamber and in all; and per chamber the members whose own bills (as prime
    sponsor, with two or more sponsors) most often draw the other party. A sponsor's party is
    their role on the day the bill was introduced, or their latest role."""
    start_panel(conn, scope, "bipartisan", jur, session_id)
    if session_id is None:
        set_sources(conn, scope, "bipartisan")
        return
    on_day = CURRENT_ROLE.format(r="r", day="coalesce(sp.introduced_on, %s::date)")
    base = f"""
        sp as (
          select distinct b.id as bill, b.origin_chamber_id as ch, b.last_action_on,
                 b.classification as cls,
                 b.introduced_on, s.person_id, s.kind = 'primary' as prime,
                 own.ch as own_ch, oc.id is null or oc.kind = 'joint' as open_origin
            from core.bill_sponsors s join core.bills b on b.id = s.bill_id
            left join core.chambers oc on oc.id = b.origin_chamber_id
            left join lateral (
              select {SPONSOR_CHAMBER.format(p="s.person_id", b="b")} as ch
               where s.kind = 'primary') own on true
           where b.session_id = %s and b.removed_at is null and s.removed_on is null
             and s.person_id is not null and s.kind in ('primary', 'cosponsor')
        ),
        pp as (
          select sp.*, case when rp.party ilike 'dem%%' then 'D'
                            when rp.party ilike 'rep%%' then 'R' else 'O' end as party,
                 {LABELLED_PARTY.format(p="rp.party")} as labelled
            from sp left join lateral (
                   select r.party
                     from core.person_roles r join core.chambers c on c.id = r.chamber_id
                    where r.person_id = sp.person_id and c.jurisdiction_id = %s
                    order by ({on_day}) desc, r.start_date desc limit 1) rp on true
        ),
        bb as (
          select bill, ch, last_action_on, cls, count(distinct person_id) as n,
                 bool_or(party = 'D') and bool_or(party = 'R') as bip
            from pp group by bill, ch, last_action_on, cls
        )"""
    # With sponsors but none a Democrat or a Republican (Puerto Rico, Nebraska), no bill can be
    # bipartisan: no share, and the reason instead of a 0 (K-336, as the district maps do).
    cur = conn.cursor()
    cur.execute(
        f"with {base} select bool_or(party in ('D', 'R')), bool_or(labelled) from pp",
        (today, today, session_id, jur, today, today),
    )
    major, labelled = cur.fetchone()
    reasons: dict[str, str] = {}
    if major is False:
        reasons["bipartisan_share"] = "no_major_parties" if labelled else "nonpartisan"
    insert_figures(
        conn,
        scope,
        "bipartisan",
        f"""
        with {base},
        m2 as (
          select bb.*, ty.bill_type from bb {BY_TYPE.format(c="bb.cls")} where bb.n >= 2
        ),
        g as (
          select bill_type, ch, {_bill_order("m2", "m2.bill")} as multi,
                 coalesce({_bill_order("m2", "m2.bill")} filter (where bip), '{{}}') as bip
            from m2 group by grouping sets ((bill_type, ch), (bill_type))
          having count(*) > 0 and (grouping(ch) = 1 or ch is not null)
        )
        select g.ch as chamber_id, '*' as grp, coalesce(c.name, 'Both chambers') as label,
               m.measure, m.value, m.ids as bill_ids, null::uuid[] as person_ids,
               (row_number() over (partition by g.bill_type
                                   order by g.ch is null, {CHAMBER_ORDER.format(k="c.kind")},
                                   g.ch, m.k))::int as ord, g.bill_type
          from g left join core.chambers c on c.id = g.ch
          cross join lateral (values
            ('bipartisan_share',
             round(100.0 * cardinality(g.bip) / cardinality(g.multi), 1)::float8, g.bip, 0),
            ('multi_sponsor', cardinality(g.multi)::float8, g.multi, 1)
          ) as m(measure, value, ids, k)
         where m.measure <> 'bipartisan_share' or %s
        """,
        (today, today, session_id, jur, today, today, not reasons),
        typed=True,
    )
    if reasons:
        # No member ranking by a share that cannot rise above zero.
        _people_facts(conn, scope, "bipartisan", today, extra={"reasons": reasons})
        set_sources(conn, scope, "bipartisan", _session_adapters(conn, session_id))
        return
    insert_figures(
        conn,
        scope,
        "bipartisan",
        f"""
        with {base},
        -- A member's own bills under their own chamber, as sponsor_success counts them
        -- (OWN_CHAMBER_PRIMES, decision 0391).
        mb as (
          select pp.person_id, coalesce(pp.own_ch, bb.ch) as ch, bb.bill, bb.bip,
                 bb.last_action_on, bb.cls
            from pp join bb on bb.bill = pp.bill
           where pp.prime and bb.n >= 2
             and (pp.own_ch is null or pp.open_origin or pp.own_ch = bb.ch)
        ),
        g as (
          select mb.person_id, mb.ch, ty.bill_type, {_bill_order("mb", "mb.bill")} as multi,
                 coalesce({_bill_order("mb", "mb.bill")} filter (where bip), '{{}}') as bip
            from mb {BY_TYPE.format(c="mb.cls")}
           group by mb.person_id, mb.ch, ty.bill_type having count(*) >= %s
        ),
        r as (
          select g.*, pe.full_name, ch.kind,
                 row_number() over (partition by g.bill_type, g.ch
                   order by cardinality(g.bip)::float8 / cardinality(g.multi) desc,
                            cardinality(g.bip) desc, pe.sort_name, pe.id) as rk
            from g join core.people pe on pe.id = g.person_id
            left join core.chambers ch on ch.id = g.ch
        )
        select r.ch as chamber_id, r.person_id::text as grp, r.full_name as label, m.measure,
               m.value, m.ids as bill_ids, null::uuid[] as person_ids,
               (100 + row_number() over (partition by r.bill_type
                                         order by {CHAMBER_ORDER.format(k="r.kind")} nulls last,
                                         r.ch, r.rk, m.k))::int as ord, r.bill_type
          from r cross join lateral (values
            ('bipartisan_share',
             round(100.0 * cardinality(r.bip) / cardinality(r.multi), 1)::float8, r.bip, 0),
            ('multi_sponsor', cardinality(r.multi)::float8, r.multi, 1)
          ) as m(measure, value, ids, k)
         where r.rk <= %s
        """,
        (today, today, session_id, jur, today, today, MIN_SPONSORED, TOP),
        typed=True,
    )
    _people_facts(conn, scope, "bipartisan", today)
    set_sources(conn, scope, "bipartisan", _session_adapters(conn, session_id))


# The summary figures the national map's new modes read, copied from these panels so a map
# number and its panel number are one count: (panel, measure, summary label).
SUMMARY_COPIES = (
    ("passage_time", "median_days", "Median days to pass the first chamber"),
    ("bipartisan", "bipartisan_share", "Bipartisan share of bills with two or more sponsors"),
    ("bipartisan", "multi_sponsor", "Bills with two or more sponsors"),
)


def summary_extras(conn: Any, scope: str) -> str | None:
    """Copy the map's figures into the summary panel: time to passage and bipartisan sponsorship
    for both chambers, and the topic whose share rose most against the session before (the
    "rising topic"). Returns that topic's value, for the panel facts."""
    # Each bill-type group's figures too (K-453): "All" from ml.dashboard_figures, the other groups
    # from ml.dashboard_type_figures.
    both = """(select 'all'::text as bill_type, scope, panel, chamber_id, grp, label, measure,
                      value, bill_ids
                 from ml.dashboard_figures where scope = %s and panel = %s
               union all
               select bill_type, scope, panel, chamber_id, grp, label, measure, value, bill_ids
                 from ml.dashboard_type_figures where scope = %s and panel = %s)"""
    for ord_, (panel, measure, label) in enumerate(SUMMARY_COPIES, start=10):
        insert_figures(
            conn,
            scope,
            "summary",
            f"""
            select null::text as chamber_id, '*' as grp, %s::text as label, measure, value,
                   bill_ids, null::uuid[] as person_ids, %s::int as ord, bill_type
              from {both} f
             where measure = %s and chamber_id is null and grp = '*'
            """,
            (label, ord_, scope, panel, scope, panel, measure),
            typed=True,
        )
    # The rising topic of each group: the largest gain in share, then the most bills.
    insert_figures(
        conn,
        scope,
        "summary",
        f"""
        select distinct on (bill_type)
               null::text as chamber_id, '*' as grp, label, 'top_topic' as measure, value,
               bill_ids, null::uuid[] as person_ids, 20 as ord, bill_type
          from {both} f
         where measure = 'share_change' and value > 0
         order by bill_type, value desc, cardinality(bill_ids) desc, grp
        """,
        (scope, "topics", scope, "topics"),
        typed=True,
    )
    cur = conn.cursor()
    cur.execute(
        "select grp from ml.dashboard_figures where scope = %s and panel = 'topics'"
        " and measure = 'share_change' and value > 0"
        " order by value desc, cardinality(bill_ids) desc, grp limit 1",
        (scope,),
    )
    row = cur.fetchone()
    return None if row is None else str(row[0])


# Why the summary has no figure for a map mode that can be blank while the session has bills
# (K-182, decision 0270): the national map names the reason for each state it leaves blank.
SUMMARY_REASON_MEASURES = ("bipartisan_share", "median_days")


def summary_reasons(conn: Any, scope: str, session_id: str | None) -> dict[str, str]:
    """For each of SUMMARY_REASON_MEASURES with no summary figure, the first reason that holds:
    no_sponsors (bills but no sponsor row), committee_sponsors (most primary sponsors are
    committees; K-348, decision 0419), sponsors_unlinked (no sponsor matched to a member),
    prime_only (no bill has two or more sponsor rows of any kind), no_major_parties or nonpartisan
    (no sponsor is a Democrat or a Republican, the bipartisan panel's reason), no_cosponsored_bills
    (no bill has two or more matched sponsors), or no_passed_bills (no bill has passed its first
    chamber)."""
    if session_id is None:
        return {}  # the panel says it is not loaded ("loaded": false)
    settle_panel(conn, scope, "summary")
    cur = conn.cursor()
    cur.execute(
        "select distinct measure from ml.dashboard_figures where scope = %s and panel = 'summary'"
        " and measure = any(%s::text[])",
        (scope, list(SUMMARY_REASON_MEASURES)),
    )
    present = {m for (m,) in cur.fetchall()}
    missing = [m for m in SUMMARY_REASON_MEASURES if m not in present]
    if not missing:
        return {}
    cur.execute(
        f"""
        with {SESSION_SPONSORS}
        select exists (select from sponsors where person_id is not null),
               {SPONSOR_ROW_FACTS}
        """,
        (session_id,),
    )
    linked, any_sponsor, committees, multi = cur.fetchone()
    # The bipartisan panel's own reason: no sponsor is a Democrat or a Republican (K-336).
    cur.execute(
        "select facts -> 'reasons' ->> 'bipartisan_share' from ml.dashboard_panels"
        " where scope = %s and panel = 'bipartisan'",
        (scope,),
    )
    row = cur.fetchone()
    no_party = row[0] if row else None
    out: dict[str, str] = {}
    for m in missing:
        if m == "median_days":
            out[m] = "no_passed_bills"
        elif not any_sponsor:
            out[m] = "no_sponsors"
        elif committees:
            out[m] = "committee_sponsors"
        elif not linked:
            out[m] = "sponsors_unlinked"
        elif not multi:
            out[m] = "prime_only"
        elif no_party:
            out[m] = no_party
        else:
            out[m] = "no_cosponsored_bills"
    return out


def summary_type_reasons(
    conn: Any, scope: str, session_id: str | None
) -> dict[str, dict[str, str]]:
    """summary_reasons for each bill-type group other than "All" with bills this session (K-453):
    a measure "All" has no figure for keeps that reason; one only the group lacks has no passed
    bill of the type (median_days) or no bill of the type with two or more matched sponsors."""
    if session_id is None:
        return {}
    every = summary_reasons(conn, scope, session_id)
    cur = conn.cursor()
    cur.execute(
        "select bill_type, array_agg(measure) from ml.dashboard_type_figures"
        " where scope = %s and panel = 'summary' and measure = any(%s::text[])"
        " group by bill_type",
        (scope, list(SUMMARY_REASON_MEASURES)),
    )
    present = {t: set(ms) for t, ms in cur.fetchall()}
    out: dict[str, dict[str, str]] = {}
    for t in session_bill_types(conn, session_id):
        if t == "all":
            continue
        reasons = {
            m: every.get(m, "no_passed_bills" if m == "median_days" else "no_cosponsored_bills")
            for m in SUMMARY_REASON_MEASURES
            if m not in present.get(t, set())
        }
        if reasons:
            out[t] = reasons
    return out


def _session_adapters(conn: Any, session_id: str | None) -> list[str]:
    if session_id is None:
        return []
    cur = conn.cursor()
    cur.execute(
        "select distinct r.adapter from core.bills b join ingest.runs r on r.id = b.last_run_id"
        " where b.session_id = %s and b.removed_at is null",
        (session_id,),
    )
    return [a for (a,) in cur.fetchall()]


def _people_facts(
    conn: Any,
    scope: str,
    panel: str,
    today: date,
    topics: dict[str, str] | None = None,
    extra: dict[str, Any] | None = None,
) -> None:
    """Party and district of each member the panel names (a group of 'topic|person' names the
    person after the bar), for the name's party suffix, and the topic labels."""
    settle_panel(conn, scope, panel)
    cur = conn.cursor()
    cur.execute(
        f"""
        with f as (
          select split_part(grp, '|', -1) as pid from ml.dashboard_figures
           where scope = %s and panel = %s and grp <> '*'
          union
          select split_part(grp, '|', -1) from ml.dashboard_type_figures
           where scope = %s and panel = %s and grp <> '*'
        )
        select f.pid, r.party, {MEMBER_PLACE.format(r="r", d="d")}
          from f
          left join lateral (
            select r.party, r.district_id, r.chamber_id, r.seat_label from core.person_roles r
             where r.person_id = f.pid::uuid
             order by ({CURRENT_ROLE.format(r="r", day="%s::date")}) desc, r.start_date desc
             limit 1) r on true
          left join core.districts d on d.id = r.district_id
        """,
        (scope, panel, scope, panel, today, today),
    )
    people = {pid: {"party": party, "district": code} for pid, party, code in cur.fetchall()}
    facts: dict[str, Any] = {"people": people}
    if topics is not None:
        facts["topics"] = topics
    facts.update(extra or {})
    set_facts(conn, scope, panel, facts)
