"""District maps (spec section 7, "District map" and "Maps"): every legislative and
congressional district in effect today, from the Census TIGER shapes in core.districts.

One map per state chamber ('wa-lower') and one per state for the U.S. House ('us-lower-wa').
The MapLibre map draws the districts from PMTiles that the tile job builds (kestrel_ingest.tiles);
this job stores each map's and district's bounding box, who holds each seat, and one figure per
district for each overlay, so the browser joins figures to tile ids and runs no query (AGENTS.md
rule 25). docs/decisions/0082-maplibre-map.md

* Overlays: bills the members sponsor this session; party unity, missed-vote rate, and bipartisan
  cosponsor rate on this session's floor roll calls and bills (section 8 scores, pooled over a
  multi-member district's members); and the Polsby-Popper shape score.
* A bounding box is west, south, east, north. A map that crosses the 180th meridian (Alaska) has
  its west edge below -180, so the box stays one piece.
* Rows are rebuilt when the map is missing, its districts changed, or it is older than
  GEOMETRY_MAX_AGE. Members and figures are rebuilt on every run.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any

from kestrel_ml.dashboards.figures import (
    BILLS,
    BY_TYPE,
    CURRENT_ROLE,
    FLOOR_ROLL_CALL,
    PARTY_ORDER,
    PASSAGE_DAYS,
    PRIMARY_PARTY,
    VOTES,
    FigureSession,
    figure_session,
    insert_figures,
    keep_figures,
    session_fact,
    set_facts,
    set_sources,
    settle_panel,
    start_panel,
)

GEOMETRY_MAX_AGE = "20 hours"

US_LOWER = "us-lower"

# Districts in effect on a day.
IN_EFFECT = "d.valid_from <= %s and (d.valid_to is null or d.valid_to > %s)"

# One map's districts: a chamber, and for the U.S. House one state's code prefix ('WA-7').
MAP_DISTRICTS = (
    "d.chamber_id = %s and (%s::text is null or split_part(d.code, '-', 1) = upper(%s))"
    f" and {IN_EFFECT}"
)

# Districts in their natural order: 1, 2, ... 10, then any codes that are not numbers.
CODE_ORDER = "nullif(substring({c} from '([0-9]+)$'), '')::int nulls last, {c}"


@dataclass(frozen=True)
class MapSpec:
    key: str
    chamber_id: str
    state: str | None  # U.S. House maps only: the state abbreviation
    jurisdiction_id: str  # the state on the map
    name: str
    bills_jurisdiction_id: str  # whose bills the members sponsor (the U.S. for the House)


def map_specs(conn: Any, today: date) -> list[MapSpec]:
    """Every map that has districts in effect today."""
    cur = conn.cursor()
    cur.execute(
        f"""
        select distinct d.chamber_id, ch.name, ch.jurisdiction_id, cj.abbr,
               case when cj.kind = 'federal' then lower(split_part(d.code, '-', 1)) end as st
          from core.districts d
          join core.chambers ch on ch.id = d.chamber_id
          join core.jurisdictions cj on cj.id = ch.jurisdiction_id
         where {IN_EFFECT}
        """,
        (today, today),
    )
    specs: list[MapSpec] = []
    for chamber_id, chamber_name, chamber_jur, _abbr, st in cur.fetchall():
        if st is None:
            cur2 = conn.cursor()
            cur2.execute("select name from core.jurisdictions where id = %s", (chamber_jur,))
            (state_name,) = cur2.fetchone()
            specs.append(
                MapSpec(
                    chamber_id,
                    chamber_id,
                    None,
                    chamber_jur,
                    f"{state_name}, {chamber_name}",
                    chamber_jur,
                )
            )
            continue
        cur2 = conn.cursor()
        cur2.execute(
            "select id, name from core.jurisdictions where abbr = %s"
            " and kind in ('state', 'district', 'territory')",
            (st,),
        )
        row = cur2.fetchone()
        if row is None:
            continue
        specs.append(
            MapSpec(
                f"{chamber_id}-{st}",
                chamber_id,
                st,
                row[0],
                f"{row[1]}, U.S. House districts",
                chamber_jur,
            )
        )
    return sorted(specs, key=lambda s: s.key)


def _needs_geometry(conn: Any, spec: MapSpec, today: date, force: bool) -> bool:
    if force:
        return True
    cur = conn.cursor()
    cur.execute(
        f"""
        select m.computed_at > now() - interval '{GEOMETRY_MAX_AGE}',
               (select array_agg(district_id order by district_id) from ml.district_shapes s
                 where s.map_key = m.map_key)
               is not distinct from
               (select array_agg(d.id order by d.id) from core.districts d where {MAP_DISTRICTS})
          from ml.district_maps m where m.map_key = %s
        """,
        (spec.chamber_id, spec.state, spec.state, today, today, spec.key),
    )
    row = cur.fetchone()
    return row is None or not (row[0] and row[1])


# A bounding box as west, south, east, north from a geometry already shifted to 0-360 degrees
# when it crosses the 180th meridian: such a box's west edge goes below -180.
def _bbox_sql(g: str) -> str:
    return (
        f"case when ST_XMax({g}) > 180 then array[ST_XMin({g}) - 360, ST_YMin({g}),"
        f" ST_XMax({g}) - 360, ST_YMax({g})] else array[ST_XMin({g}), ST_YMin({g}), ST_XMax({g}),"
        f" ST_YMax({g})] end::float8[]"
    )


def _build_geometry(conn: Any, spec: MapSpec, today: date) -> None:
    cur = conn.cursor()
    cur.execute("delete from ml.district_maps where map_key = %s", (spec.key,))
    cur.execute(
        f"""
        with g0 as (
          select d.id, d.code, d.name, d.seats, d.geom::geometry as geom
            from core.districts d where {MAP_DISTRICTS}
        ),
        w as (select max(ST_XMax(geom)) - min(ST_XMin(geom)) > 180 as wrap from g0),
        g1 as (
          select g0.id, g0.code, g0.name, g0.seats,
                 case when w.wrap then ST_ShiftLongitude(g0.geom) else g0.geom end as geom
            from g0, w
        ),
        e as (select ST_Extent(geom)::geometry as e from g1),
        m as (
          insert into ml.district_maps (map_key, jurisdiction_id, chamber_id, name, computed_at,
                                        bbox)
          select %s, %s, %s, %s, now(), {_bbox_sql("e.e")} from e
          returning map_key
        )
        insert into ml.district_shapes (map_key, district_id, code, name, seats, bbox)
        select m.map_key, g1.id, g1.code, g1.name, g1.seats, {_bbox_sql("g1.geom")}
          from g1, m
        """,
        (
            spec.chamber_id,
            spec.state,
            spec.state,
            today,
            today,
            spec.key,
            spec.jurisdiction_id,
            spec.chamber_id,
            spec.name,
        ),
    )


def refresh_map(
    conn: Any, spec: MapSpec, today: date, force_geometry: bool = False, votes: bool = True
) -> None:
    """Rebuild one map's panel: outlines when needed, then members, seats by party, and the bills
    each district's members sponsor this session.

    Without `votes` (no vote recorded since the map's last count that day, decision 0689), the
    party unity and missed-vote scores of the same vote session and the same districts are kept,
    with their bills in today's order, instead of reading every cast of the chamber's session
    again. A U.S. House map read every House cast for one state's districts, once per state."""
    rebuilt = _needs_geometry(conn, spec, today, force_geometry)
    if rebuilt:
        _build_geometry(conn, spec, today)
    # The session each kind of figure describes (K-173, decision 0266): bill counts and
    # sponsorship from the latest started session with bills, votes from the latest started
    # session with floor roll calls in this chamber.
    bills_session = figure_session(conn, spec.bills_jurisdiction_id, today, BILLS)
    votes_session = figure_session(
        conn, spec.bills_jurisdiction_id, today, VOTES, chamber_id=spec.chamber_id
    )
    session_id = bills_session.id if bills_session else None
    cur = conn.cursor()
    cur.execute(
        "select facts -> 'sessions' -> 'votes' ->> 'id' from ml.dashboard_panels"
        " where scope = %s and panel = 'district_map'",
        (spec.key,),
    )
    stored = cur.fetchone()
    keep_votes = (
        not votes
        and not rebuilt
        and votes_session is not None
        and stored is not None
        and stored[0] == votes_session.id
    )
    start_panel(conn, spec.key, "district_map", spec.jurisdiction_id, session_id)
    role_today = CURRENT_ROLE.format(r="r", day="%s::date")
    # Seats by party among the map's members, for the legend; a fusion label counts for its
    # first party.
    insert_figures(
        conn,
        spec.key,
        "district_map",
        f"""
        with m as (
          select {PRIMARY_PARTY.format(col="r.party")} as party, pe.id, pe.sort_name
            from ml.district_shapes s
            join core.person_roles r on r.district_id = s.district_id
            join core.people pe on pe.id = r.person_id
           where s.map_key = %s and {role_today}
        )
        select %s::text as chamber_id, party as grp, party as label, 'seats' as measure,
               count(*)::float8 as value, null::uuid[] as bill_ids,
               array_agg(id order by sort_name, id) as person_ids,
               (row_number() over (order by {PARTY_ORDER.format(col="party")}, party))::int as ord
          from m group by party
        """,
        (spec.key, today, today, spec.chamber_id),
    )
    if session_id is not None:
        insert_figures(
            conn,
            spec.key,
            "district_map",
            f"""
            with s as (select district_id, code, name from ml.district_shapes where map_key = %s),
            x as (
              select distinct s.district_id, b.id as bill, b.last_action_on, b.classification
                from s
                join core.person_roles r on r.district_id = s.district_id and {role_today}
                join core.bill_sponsors bs on bs.person_id = r.person_id and bs.kind = 'primary'
                                          and bs.removed_on is null
                join core.bills b on b.id = bs.bill_id
               where b.session_id = %s and b.removed_at is null
            ),
            xt as (select x.*, ty.bill_type from x {BY_TYPE.format(c="x.classification")}),
            -- Every district gets a count for "All" and for each bill-type group the map's
            -- members sponsor (K-453), zero or more.
            tp as (select 'all'::text as bill_type union select bill_type from xt),
            g as (
              select district_id, bill_type,
                     array_agg(bill order by last_action_on desc nulls last, bill) as ids
                from xt group by district_id, bill_type
            )
            select %s::text as chamber_id, s.district_id::text as grp, s.name as label,
                   'sponsored' as measure, coalesce(cardinality(g.ids), 0)::float8 as value,
                   coalesce(g.ids, '{{}}'::uuid[]) as bill_ids, null::uuid[] as person_ids,
                   (1000 + row_number() over (partition by tp.bill_type
                                              order by {CODE_ORDER.format(c="s.code")}))::int
                     as ord, tp.bill_type
              from s cross join tp
              left join g on g.district_id = s.district_id and g.bill_type = tp.bill_type
            """,
            (spec.key, today, today, session_id, spec.chamber_id),
            typed=True,
        )
        _activity_figures(conn, spec, today, session_id)
    if keep_votes:
        keep_figures(conn, spec.key, "district_map", VOTE_MEASURES)
    _score_figures(
        conn,
        spec,
        today,
        votes_session.id if votes_session and not keep_votes else None,
        session_id,
    )
    _shape_figures(conn, spec, today)
    # The map's figures are all written: what follows reads them (decision 0689).
    settle_panel(conn, spec.key, "district_map")
    reasons = score_reasons(conn, spec, today, votes_session, bills_session)
    type_reasons = _type_reasons(conn, spec, reasons)
    set_facts(
        conn,
        spec.key,
        "district_map",
        {
            "sessions": {
                VOTES: session_fact(votes_session),
                BILLS: session_fact(bills_session),
            },
            "reasons": reasons,
            **({"typeReasons": type_reasons} if type_reasons else {}),
        },
    )
    conn.cursor().execute(
        f"""
        update ml.district_shapes s set
          members = coalesce((
            select jsonb_agg(jsonb_build_object('id', pe.id, 'name', pe.full_name,
                                                'party', r.party, 'seat', r.seat_label)
                             order by r.seat_label nulls last, pe.sort_name)
              from core.person_roles r join core.people pe on pe.id = r.person_id
             where r.district_id = s.district_id and {role_today}), '[]'::jsonb),
          figures = coalesce((
            select jsonb_object_agg(f.measure, jsonb_build_object(
                     'id', f.id, 'value', f.value,
                     'bills', coalesce(cardinality(f.bill_ids), 0)))
              from ml.dashboard_figures f
             where f.scope = s.map_key and f.panel = 'district_map' and f.measure <> 'seats'
               and f.grp = s.district_id::text), '{{}}'::jsonb)
         where s.map_key = %s
        """,
        (today, today, spec.key),
    )
    # Each district's figures for each bill-type group (K-453), read in one grouped pass.
    conn.cursor().execute(
        """
        update ml.district_shapes s set type_figures = coalesce(t.figs, '{}'::jsonb)
          from ml.district_shapes s0
          left join (
            select grp, jsonb_object_agg(bill_type, figs) as figs from (
              select f.grp, f.bill_type,
                     jsonb_object_agg(f.measure, jsonb_build_object(
                       'id', f.id, 'value', f.value, 'bills', cardinality(f.bill_ids))) as figs
                from ml.dashboard_type_figures f
               where f.scope = %s and f.panel = 'district_map'
               group by f.grp, f.bill_type) z
             group by grp) t on t.grp = s0.district_id::text
         where s0.map_key = %s and s.map_key = s0.map_key and s.district_id = s0.district_id
        """,
        (spec.key, spec.key),
    )
    set_sources(conn, spec.key, "district_map", ["census-tiger"])


# The state map's bill measures, counted per district over the bills its current members sponsor
# as prime sponsor in the map's bill session (K-182, decision 0270), with the same definitions as
# the summary panel (panels.summary) and the passage time panel (metrics.passage_time).
ACTIVITY_MEASURES = ("acted_7d", "actions_per_week", "enacted", "enactment_rate", "median_days")


def _activity_figures(conn: Any, spec: MapSpec, today: date, session_id: str) -> None:
    """Per district: bills acted on in the last 7 days, actions a week over the last 28 days,
    bills enacted and the share enacted, and the median days from introduction to the first
    passage in the origin chamber. Written only when the session's sponsors are matched to
    members; otherwise every district would read 0, and score_reasons says why instead."""
    cur = conn.cursor()
    cur.execute(
        "select exists (select from core.bill_sponsors bs join core.bills b on b.id = bs.bill_id"
        " where b.session_id = %s and b.removed_at is null and bs.removed_on is null"
        " and bs.person_id is not null)",
        (session_id,),
    )
    if not cur.fetchone()[0]:
        return
    role_today = CURRENT_ROLE.format(r="r", day="%s::date")
    insert_figures(
        conn,
        spec.key,
        "district_map",
        f"""
        with s as (select district_id, code, name from ml.district_shapes where map_key = %s),
        x as (
          select distinct s.district_id, b.id as bill, b.last_action_on, b.stage,
                 b.classification
            from s
            join core.person_roles r on r.district_id = s.district_id and {role_today}
            join core.bill_sponsors bs on bs.person_id = r.person_id and bs.kind = 'primary'
                                      and bs.removed_on is null
            join core.bills b on b.id = bs.bill_id
           where b.session_id = %s and b.removed_at is null
        ),
        -- Each sponsored bill in each of its bill-type groups (K-453), and the groups on the map.
        xt as (select x.*, ty.bill_type from x {BY_TYPE.format(c="x.classification")}),
        tp as (select 'all'::text as bill_type union select bill_type from xt),
        -- Each sponsored bill once: its actions in the last 28 days, and its days to pass its
        -- first chamber, with the summary's own definition (PASSAGE_DAYS, decision 0509).
        xb as (select distinct bill from x),
        ab as (
          select ac.bill_id as bill, count(*) as n, bool_or(ac.acted_on > %s::date - 7) as r7
            from xb join core.bill_actions ac on ac.bill_id = xb.bill and ac.removed_at is null
           where ac.acted_on > %s::date - 28 and ac.acted_on <= %s::date
           group by ac.bill_id
        ),
        pd as (
          select b.id as bill, {PASSAGE_DAYS.format(b="b", kind="oc.kind")} as days
            from xb join core.bills b on b.id = xb.bill
            left join core.chambers oc on oc.id = b.origin_chamber_id
           where b.introduced_on is not null
        ),
        gx as (
          select xt.district_id, xt.bill_type, count(*) as sponsored,
                 array_agg(xt.bill order by xt.last_action_on desc nulls last, xt.bill)
                   filter (where xt.stage = 'enacted') as enacted
            from xt group by xt.district_id, xt.bill_type
        ),
        ga as (
          select xt.district_id, xt.bill_type, sum(ab.n) as actions_28d,
                 array_agg(xt.bill order by xt.last_action_on desc nulls last, xt.bill)
                   as acted_28d,
                 array_agg(xt.bill order by xt.last_action_on desc nulls last, xt.bill)
                   filter (where ab.r7) as acted_7d
            from xt join ab on ab.bill = xt.bill
           group by xt.district_id, xt.bill_type
        ),
        gp as (
          select xt.district_id, xt.bill_type,
                 round(percentile_cont(0.5) within group (order by pd.days))::float8 as median,
                 array_agg(xt.bill order by xt.last_action_on desc nulls last, xt.bill) as passed
            from xt join pd on pd.bill = xt.bill and pd.days >= 0
           group by xt.district_id, xt.bill_type
        ),
        g as (
          select s.district_id, s.name, s.code, tp.bill_type,
                 coalesce(gx.sponsored, 0) as sponsored,
                 coalesce(gx.enacted, '{{}}') as enacted,
                 coalesce(ga.acted_7d, '{{}}') as acted_7d,
                 coalesce(ga.acted_28d, '{{}}') as acted_28d,
                 coalesce(ga.actions_28d, 0) as actions_28d,
                 gp.median, coalesce(gp.passed, '{{}}') as passed
            from s cross join tp
            left join gx on gx.district_id = s.district_id and gx.bill_type = tp.bill_type
            left join ga on ga.district_id = s.district_id and ga.bill_type = tp.bill_type
            left join gp on gp.district_id = s.district_id and gp.bill_type = tp.bill_type
        )
        select %s::text as chamber_id, g.district_id::text as grp, g.name as label, m.measure,
               m.value, m.ids as bill_ids, null::uuid[] as person_ids,
               (2000 + m.k * 10000 + row_number() over (partition by g.bill_type, m.k
                  order by {CODE_ORDER.format(c="g.code")}))::int as ord, g.bill_type
          from g cross join lateral (values
            ('acted_7d', cardinality(g.acted_7d)::float8, g.acted_7d, 0),
            ('actions_per_week', round(g.actions_28d / 4.0, 1)::float8, g.acted_28d, 1),
            ('enacted', cardinality(g.enacted)::float8, g.enacted, 2),
            ('enactment_rate',
             case when g.sponsored > 0
                  then round(100.0 * cardinality(g.enacted) / g.sponsored, 1)::float8 end,
             g.enacted, 3),
            ('median_days', g.median, g.passed, 4)
          ) as m(measure, value, ids, k)
         where m.value is not null
        """,
        (spec.key, today, today, session_id, today, today, today, spec.chamber_id),
        typed=True,
    )


# The scores _insert_vote_scores writes, from the chamber's casts.
VOTE_MEASURES = ("unity", "missed_rate")


# A party as one letter for the score figures: D, R, or O (independents and others). A vote
# source that records the party as a letter ('D', as the party unity panel also reads) counts.
PARTY_LETTER = (
    "case when {p} ilike 'dem%%' or {p} = 'D' then 'D'"
    " when {p} ilike 'rep%%' or {p} = 'R' then 'R' else 'O' end"
)


# Keep whole roll calls and whole bills together. No cast or sponsor crosses batches.
SCORE_BATCH = 200


def _score_figures(
    conn: Any,
    spec: MapSpec,
    today: date,
    votes_session_id: str | None,
    bills_session_id: str | None,
) -> None:
    """The Legislator score overlay (spec sections 7 and 8), one figure per district, pooled over
    the district's current members. The vote scores read the chamber's vote session and the
    sponsorship score the bill session (figure_session); either may be missing.

    * party unity: the share of floor roll calls this session where a member voted with their
      party majority, among those where they voted aye or nay and their party had one (the
      section 15 formula), in percent; the bills are those voted on;
    * missed-vote rate: the share of the members' floor roll call casts this session that were
      absent, excused, or not voting, in percent; the bills are those voted on;
    * bipartisan cosponsor rate: of the members' bills this session as prime sponsor with two or
      more matched sponsors, the share whose sponsors include a Democrat and a Republican (the
      decision 0070 rule), in percent; the bills are those with two or more sponsors.
    """
    role_today = CURRENT_ROLE.format(r="r", day="%s::date")
    members = f"""
        s as (select district_id, name, code from ml.district_shapes where map_key = %s),
        mem as (
          select s.district_id, r.person_id from s
            join core.person_roles r on r.district_id = s.district_id and {role_today}
        )"""
    votes = f"""
        v as materialized (
          select v.id, v.bill_id,
                 (select last_action_on from core.bills where id = v.bill_id) as acted
            from core.votes v
           where session_id = %s and chamber_id = %s and record_kind = 'roll_call'
             and committee_id is null and removed_at is null and id = any({_BATCH_IDS})
        ),
        -- Each member's latest party in the chamber, for a cast that does not record one. One
        -- hashed lookup, not a subquery per cast: a big chamber has close to a million casts.
        rp as (
          select distinct on (person_id) person_id, party from core.person_roles
           where chamber_id = %s order by person_id, start_date desc
        ),
        -- The vote's bill rides along with each cast, so the counts below never join back to v.
        c0 as (
          select vc.vote_id, v.bill_id, v.acted, vc.person_id, vc.position,
                 coalesce(vc.party_at_vote, rp.party) as p
            from v cross join lateral (
              select person_id, vote_id, position, party_at_vote from core.vote_casts
               where vote_id = v.id and person_id is not null offset 0
            ) vc
            left join rp on rp.person_id = vc.person_id
           where vc.person_id is not null
             and vc.position in ('aye', 'nay', 'present', 'not_voting', 'excused', 'absent',
                                 'paired_aye', 'paired_nay')
        ),
        c1 as (
          select vote_id, bill_id, acted, person_id, position, {PARTY_LETTER.format(p="p")} as party
            from c0
        ),
        -- Each cast with its party's majority on the roll call (aye, nay, or null on a tie), in
        -- one sorted pass. A join to a grouped majority per roll call and party ran as a nested
        -- loop that grouped every cast again for each cast (K-202): the planner guesses a few
        -- hundred casts where a chamber has a hundred thousand or more.
        c as (
          select c1.*,
                 case sign(count(*) filter (where position = 'aye') over w
                           - count(*) filter (where position = 'nay') over w)
                   when 1 then 'aye' when -1 then 'nay' end as maj
            from c1 window w as (partition by vote_id, party)
        )"""
    tail = f"""
        select %s::text as chamber_id, s.district_id::text as grp, s.name as label, x.measure,
               x.value, coalesce(x.bills, '{{}}') as bill_ids,
               null::uuid[] as person_ids,
               (x.base + row_number() over (partition by x.measure/*bt*/
                                            order by {CODE_ORDER.format(c="s.code")}))::int as ord
               /*bt*/
          from x join s on s.district_id = x.district_id"""
    if votes_session_id is not None:
        _insert_vote_scores(conn, spec, today, votes_session_id, members, votes, tail)
    if bills_session_id is not None:
        _insert_cosponsor_score(conn, spec, today, bills_session_id, members, tail)


def _batches(conn: Any, sql: str, params: tuple[Any, ...]) -> int:
    """Keep the ids `sql` finds in the database, in batches of SCORE_BATCH, and return how many
    batches there are. A session's ids were sent here and straight back for every map (K-1132)."""
    cur = conn.cursor()
    cur.execute("""
        create temp table if not exists map_ids (batch int primary key, ids uuid[]) on commit drop
    """)
    cur.execute("truncate pg_temp.map_ids")
    cur.execute(
        f"""insert into pg_temp.map_ids
            select batch, array_agg(id) from (
              select id, (row_number() over () - 1) / %s as batch from ({sql}) f
            ) x group by batch""",
        (SCORE_BATCH, *params),
    )
    return int(cur.rowcount)


# The ids of one batch: an array read once, before the statement's own plan runs.
_BATCH_IDS = "(select ids from pg_temp.map_ids where batch = %s)::uuid[]"


def _insert_vote_scores(
    conn: Any, spec: MapSpec, today: date, session_id: str, members: str, votes: str, tail: str
) -> None:
    cur = conn.cursor()
    cur.execute("""
        create temp table if not exists map_votes (
          district_id uuid, bill_id uuid, acted date,
          aligned bigint, decided bigint, missed bigint, total bigint
        ) on commit drop
    """)
    cur.execute("truncate pg_temp.map_votes")
    batches = _batches(
        conn,
        """select id from core.votes
            where session_id = %s and chamber_id = %s and record_kind = 'roll_call'
              and committee_id is null and removed_at is null""",
        (session_id, spec.chamber_id),
    )
    for batch in range(batches):
        cur.execute(
            f"""
            with {members}, {votes}
            insert into pg_temp.map_votes
            select mem.district_id, c.bill_id, max(c.acted),
                   count(*) filter (where c.party in ('D','R') and c.position = c.maj),
                   count(*) filter (where c.party in ('D','R') and c.maj is not null
                                     and c.position in ('aye','nay')),
                   count(*) filter (where c.position in ('absent','excused','not_voting')),
                   count(*)
              from c join mem using (person_id)
             group by 1, 2
            """,
            (
                spec.key,
                today,
                today,
                session_id,
                spec.chamber_id,
                batch,
                spec.chamber_id,
            ),
        )
    insert_figures(
        conn,
        spec.key,
        "district_map",
        f"""
        with {members}, totals as materialized (
          -- Several batches may include votes on the same bill. List it once.
          select district_id, bill_id, max(acted) as acted, sum(aligned) as aligned,
                 sum(decided) as decided, sum(missed) as missed, sum(total) as total
            from pg_temp.map_votes group by 1, 2
        ), x as (
          select district_id, 'unity' as measure,
                 round(100.0 * sum(aligned) / sum(decided), 1)::float8 as value,
                 array_agg(bill_id order by acted desc nulls last, bill_id)
                   filter (where bill_id is not null) as bills,
                 2000 as base from totals where decided > 0 group by 1
          union all
          select district_id, 'missed_rate', round(100.0 * sum(missed) / sum(total), 1)::float8,
                 array_agg(bill_id order by acted desc nulls last, bill_id)
                   filter (where bill_id is not null), 3000
            from totals group by 1
        )
        {tail}
        """,
        (spec.key, today, today, spec.chamber_id),
    )


def _insert_cosponsor_score(
    conn: Any, spec: MapSpec, today: date, session_id: str, members: str, tail: str
) -> None:
    on_day = CURRENT_ROLE.format(r="r", day="coalesce(sp.introduced_on, %s::date)")
    cur = conn.cursor()
    cur.execute("""
        create temp table if not exists map_sponsors (
          bill uuid, cls text[], acted date, person_id uuid, prime boolean, party text
        ) on commit drop
    """)
    cur.execute("truncate pg_temp.map_sponsors")
    batches = _batches(
        conn,
        """select id from core.bills where session_id = %s and removed_at is null""",
        (session_id,),
    )
    for batch in range(batches):
        cur.execute(
            f"""
            with batch as materialized (
              select id, introduced_on, classification, last_action_on from core.bills
               where session_id = %s and removed_at is null and id = any({_BATCH_IDS})
            ), sp as (
              select b.id as bill, b.introduced_on, b.classification as cls,
                     b.last_action_on as acted, bs.person_id, bs.kind = 'primary' as prime
                from batch b cross join lateral (
                  select person_id, kind from core.bill_sponsors
                   where bill_id = b.id and removed_on is null and person_id is not null
                     and kind in ('primary', 'cosponsor') offset 0
                ) bs
            )
            insert into pg_temp.map_sponsors
            select bill, cls, acted, person_id, prime, (
                     select {PARTY_LETTER.format(p="r.party")}
                       from core.person_roles r join core.chambers ch on ch.id = r.chamber_id
                      where r.person_id = sp.person_id and ch.jurisdiction_id = %s
                      order by ({on_day}) desc, r.start_date desc limit 1)
              from sp
            """,
            (session_id, batch, spec.bills_jurisdiction_id, today, today),
        )
    cur.execute("analyze pg_temp.map_sponsors")
    insert_figures(
        conn,
        spec.key,
        "district_map",
        f"""
        with {members}, pp as not materialized (select * from pg_temp.map_sponsors),
        -- Each bill's sponsor count and parties, grouped once and kept (materialized), then each
        -- prime sponsorship with its bill's facts before the members join. Joining the members
        -- first left the planner guessing one row there, so it ran a nested loop that grouped
        -- every sponsor row again for each member's bill: Wisconsin lists about ten primary
        -- sponsors a bill, and its Senate timed out on every run (K-492). Kept, the grouping runs
        -- once whatever join the planner picks, and the members are the only side a loop can run
        -- over: never more rows than seats.
        bb as materialized (
          select bill, cls, count(distinct person_id) as n,
                 bool_or(party = 'D') and bool_or(party = 'R') as bip
            from pp group by bill, cls
        ),
        pb as materialized (
          select pp.person_id, bb.bill, bb.bip, bb.cls, pp.acted
            from pp join bb on bb.bill = pp.bill and bb.n >= 2
           where pp.prime
        ),
        mb as (
          select distinct mem.district_id, pb.bill, pb.bip, pb.cls, pb.acted
            from mem join pb on pb.person_id = mem.person_id
        ),
        x as (
          select mb.district_id, 'cosponsor_bipartisan' as measure, ty.bill_type,
                 round(100.0 * count(*) filter (where bip) / count(*), 1)::float8 as value,
                 array_agg(bill order by acted desc nulls last, bill) as bills, 4000 as base
            from mb {BY_TYPE.format(c="mb.cls")}
           -- With no Democratic or Republican sponsor at all (Nebraska, Puerto Rico), no bill
           -- can be bipartisan: the map states the reason instead of a 0 in every district.
           where exists (select from pp where pp.party in ('D', 'R'))
           group by mb.district_id, ty.bill_type
        )
        {tail.replace("/*bt*/", ", x.bill_type")}
        """,
        (spec.key, today, today, spec.chamber_id),
        typed=True,
    )


# A party label that names a party: not empty and not "Nonpartisan". `{p}` is the party column.
LABELLED_PARTY = "(coalesce(btrim({p}), '') <> '' and {p} !~* 'non.?partisan')"

# The map's legislator measures. Each has figures for the map or a stated reason it has none, so
# the map never leaves a state blank without saying why (K-173, decision 0266).
SCORE_MEASURES = (
    "sponsored",
    "unity",
    "missed_rate",
    "cosponsor_bipartisan",
    *ACTIVITY_MEASURES,
)

# Why a measure has no figures on a map, in the order they are tested.
REASONS = (
    "no_bills",  # no started session has bills
    "no_roll_calls",  # no started session has floor roll calls in this chamber
    "no_casts",  # roll calls are stored without member votes
    "casts_unlinked",  # member votes are stored, but none is matched to a legislator
    "casts_not_current",  # matched votes, but none by a current member of the chamber
    "nonpartisan",  # no current member has a party (Nebraska)
    "no_major_parties",  # members have parties, but none is a Democrat or a Republican (PR)
    "no_party_majority",  # no roll call where a member's party held a majority to vote with
    "no_sponsors",  # the bill session has bills but no sponsor row (K-348)
    "committee_sponsors",  # most of the session's primary sponsors are committees (K-348)
    "sponsors_unlinked",  # the session's sponsors are not matched to legislators
    "no_cosponsored_bills",  # no current member is prime sponsor of a bill with 2+ sponsors
    "no_sponsored_bills",  # no current member is prime sponsor of a bill this session
    "no_passed_bills",  # no current member's bill has passed its first chamber this session
    "prime_only",  # no bill in the session has two or more sponsor rows of any kind
)

# Read the session once, including unmatched and committee rows (K-348).
SESSION_SPONSORS = """
    sponsors as materialized (
      select bs.* from core.bills b cross join lateral (
        select bill_id, person_id, kind, entity, committee_id from core.bill_sponsors
         where bill_id = b.id and removed_on is null offset 0
      ) bs where b.session_id = %s and b.removed_at is null
    )
"""
SPONSOR_ROW_FACTS = """
          exists (select from sponsors),
          (select count(*) filter (where person_id is null
                                     and (entity = 'committee' or committee_id is not null)) * 2
                             > count(*) from sponsors where kind = 'primary'),
          exists (select from sponsors group by bill_id having count(*) >= 2)
"""


def score_reasons(
    conn: Any,
    spec: MapSpec,
    today: date,
    votes_session: FigureSession | None,
    bills_session: FigureSession | None,
) -> dict[str, str]:
    """For each of SCORE_MEASURES with no figure on the map, the first of REASONS that holds."""
    cur = conn.cursor()
    cur.execute(
        "select distinct measure from ml.dashboard_figures where scope = %s and panel ="
        " 'district_map' and measure = any(%s::text[])",
        (spec.key, list(SCORE_MEASURES)),
    )
    present = {m for (m,) in cur.fetchall()}
    missing = [m for m in SCORE_MEASURES if m not in present]
    if not missing:
        return {}
    role_today = CURRENT_ROLE.format(r="r", day="%s::date")
    # A missed-rate figure proves a current, matched cast. Avoid reading the casts again.
    has_cast = "missed_rate" in present
    cur.execute(
        f"""
        with mem as (
          select r.person_id, r.party from ml.district_shapes s
            join core.person_roles r on r.district_id = s.district_id and {role_today}
           where s.map_key = %s
        ),
        v as (
          select v.id from core.votes v
           where v.session_id = %s and v.chamber_id = %s and {FLOOR_ROLL_CALL.format(v="v")}
        ),
        c as (select vc.person_id, vc.position from v cross join lateral (
          select person_id, position from core.vote_casts where vote_id = v.id offset 0
        ) vc),
        {SESSION_SPONSORS}
        select
          exists (select from c),
          exists (select from c where person_id is not null),
          exists (select from c join mem using (person_id) where c.position in ('aye', 'nay',
                   'present', 'not_voting', 'excused', 'absent', 'paired_aye', 'paired_nay')),
          exists (select from mem where {PARTY_LETTER.format(p="party")} in ('D', 'R')),
          exists (select from mem where {LABELLED_PARTY.format(p="party")}),
          exists (select from sponsors where person_id is not null),
          exists (select from sponsors join mem using (person_id) where kind = 'primary'),
          {SPONSOR_ROW_FACTS}
        """,
        (
            today,
            today,
            spec.key,
            votes_session.id if votes_session and not has_cast else None,
            spec.chamber_id,
            bills_session.id if bills_session else None,
        ),
    )
    (
        casts,
        linked,
        current,
        partisan,
        labelled,
        sponsors,
        prime,
        any_sponsor,
        committees,
        multi,
    ) = cur.fetchone()
    if has_cast:
        casts = linked = current = True
    no_party = "no_major_parties" if labelled else "nonpartisan"

    def vote_reason(measure: str) -> str:
        if votes_session is None:
            return "no_roll_calls"
        if not casts:
            return "no_casts"
        if not linked:
            return "casts_unlinked"
        # A current member's counted cast always gives a missed-vote figure.
        if not current or measure == "missed_rate":
            return "casts_not_current"
        if not partisan:
            return no_party
        return "no_party_majority"

    out: dict[str, str] = {}
    for m in missing:
        if m in ("unity", "missed_rate"):
            out[m] = vote_reason(m)
        elif bills_session is None:
            out[m] = "no_bills"
        elif m == "sponsored":
            out[m] = "no_bills"  # a bill session gives every district a count, zero or more
        elif not any_sponsor:
            out[m] = "no_sponsors"
        elif committees:
            out[m] = "committee_sponsors"
        elif not sponsors:
            out[m] = "sponsors_unlinked"
        elif m in ACTIVITY_MEASURES:
            # With matched sponsors every district has a count; the rate needs a bill sponsored by
            # a member on this map, and the median a passed one.
            out[m] = "no_passed_bills" if prime else "no_sponsored_bills"
        elif not partisan:
            out[m] = no_party
        elif not multi:
            out[m] = "prime_only"
        else:
            out[m] = "no_cosponsored_bills"
    return out


# The district measures written for each bill-type group (K-453); the vote scores and the shape
# count no bills and have only "All" figures.
TYPED_MEASURES = ("sponsored", "cosponsor_bipartisan", *ACTIVITY_MEASURES)


def _type_reasons(conn: Any, spec: MapSpec, reasons: dict[str, str]) -> dict[str, dict[str, str]]:
    """score_reasons for each bill-type group the map's members sponsor (K-453): a measure the
    map has no "All" figure for keeps that reason; one only the group lacks has no bill of the
    type sponsored by a member on the map, none passed, or none with two or more sponsors."""
    cur = conn.cursor()
    cur.execute(
        "select bill_type, array_agg(distinct measure),"
        " bool_or(measure = 'sponsored' and value > 0)"
        " from ml.dashboard_type_figures where scope = %s and panel = 'district_map'"
        " group by bill_type",
        (spec.key,),
    )
    out: dict[str, dict[str, str]] = {}
    for bill_type, measures, sponsored in cur.fetchall():
        missing: dict[str, str] = {}
        for m in TYPED_MEASURES:
            if m in measures:
                continue
            if m in reasons:
                missing[m] = reasons[m]
            elif m == "cosponsor_bipartisan":
                missing[m] = "no_cosponsored_bills"
            elif m in ACTIVITY_MEASURES:
                missing[m] = "no_passed_bills" if sponsored else "no_sponsored_bills"
        if missing:
            out[bill_type] = missing
    return out


def _shape_figures(conn: Any, spec: MapSpec, today: date) -> None:
    """The District shape overlay: the Polsby-Popper score 4 pi A / P squared (spec section 7) of
    each district, on the sphere, to three decimals. A shape has no bills behind it, so the figure
    lists the district's members."""
    role_today = CURRENT_ROLE.format(r="r", day="%s::date")
    insert_figures(
        conn,
        spec.key,
        "district_map",
        f"""
        select %s::text as chamber_id, s.district_id::text as grp, s.name as label,
               'polsby_popper' as measure,
               round((4 * pi() * ST_Area(d.geom, false)
                      / nullif(power(ST_Perimeter(d.geom, false), 2), 0))::numeric, 3)::float8
                 as value,
               null::uuid[] as bill_ids,
               coalesce((select array_agg(r.person_id order by r.seat_label nulls last,
                                          r.person_id)
                           from core.person_roles r
                          where r.district_id = s.district_id and {role_today}), '{{}}')
                 as person_ids,
               (5000 + row_number() over (order by {CODE_ORDER.format(c="s.code")}))::int as ord
          from ml.district_shapes s join core.districts d on d.id = s.district_id
         where s.map_key = %s and ST_Perimeter(d.geom, false) > 0
        """,
        (spec.chamber_id, today, today, spec.key),
    )
