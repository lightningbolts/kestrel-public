"""Refresh the public dashboard tables in `ml` (K-11 and K-51, spec section 7).

    python -m kestrel_ml.dashboards            # what may have changed since its last count
    python -m kestrel_ml.dashboards --all      # every legislature and every district map
    python -m kestrel_ml.dashboards --maps     # every map, and redraw every district outline now

Runs on the worker server from cron every hour (AGENTS.md rule 24), so the pages read only
precomputed rows (rule 25). Connects as kestrel_ml, the only writer of `ml` (rule 2), with
KESTREL_ML_DATABASE_URL. Each dashboard and each map is replaced in its own transaction, so a
reader sees the old rows or the new ones, never half of each. A second copy that starts while
one runs exits at once. docs/decisions/0016-k11-public-dashboards.md and
0061-legislature-dashboards.md

A scope (a legislature or a map) is recounted only when something it reads may have changed
since its last count (decisions 0146 and 0373): a run for its jurisdiction recorded an event, a
backfill for it (or for every jurisdiction) ended, its own day has turned, or the set of its
sources past their freshness target changed. Recounting every scope each hour was the largest
load on the database's disk.

Decision 0689 (K-708): the runs are read once per job, not once per scope; a recount writes only
the figures that changed; and when no run since the last count that day recorded a vote, the vote
figures (party unity, and the maps' unity and missed-vote scores) are kept instead of reading the
chamber's casts again.
"""

from __future__ import annotations

import argparse
import sys
import traceback
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from kestrel_ml.changes import ChangeLog, changed_since, load_change_log, vote_recorded
from kestrel_ml.dashboards.figures import BILLS, VOTES, figure_session, settle_panel
from kestrel_ml.dashboards.law import refresh_law
from kestrel_ml.dashboards.maps import map_specs, refresh_map
from kestrel_ml.dashboards.panels import (
    CONGRESS_PANELS,
    PANELS,
    STATE_PANELS,
    has_roll_calls,
    unity,
)
from kestrel_ml.dashboards.sessions import session_start
from kestrel_ml.dashboards.stem_collision import collides, topic_key, topic_match
from kestrel_ml.dashboards.topics import TOPICS
from kestrel_ml.dashboards.weeks import write_weeks
from kestrel_ml.db import connect, ml_url

# Which legislatures get a dashboard (K-51): Congress, and every state, district, and territory
# legislature in core.jurisdictions. One whose data is not loaded yet gets only its summary row,
# so the national map can say so. docs/decisions/0061-legislature-dashboards.md
LEGISLATURE_KINDS = ("federal", "state", "district", "territory")


def legislatures(conn: Any) -> list[tuple[str, str]]:
    """(abbr, jurisdiction id) of every legislature: Congress first, then by abbreviation."""
    cur = conn.cursor()
    cur.execute(
        "select abbr, id from core.jurisdictions where kind = any(%s::text[])"
        " order by kind <> 'federal', abbr",
        (list(LEGISLATURE_KINDS),),
    )
    return [(a, j) for a, j in cur.fetchall()]


def panels_for(
    conn: Any,
    abbr: str,
    jur: str,
    session_id: str | None,
    today: date,
    votes_session_id: str | None = None,
) -> tuple[str, ...]:
    """The panels a legislature's dashboard shows. Congress has party unity always (spec section
    7); a state has it once its floor roll calls are loaded. A legislature with no session and
    no current members has only its summary."""
    if abbr == "us":
        return (*CONGRESS_PANELS, "summary")
    if session_id is None:
        cur = conn.cursor()
        cur.execute(
            "select exists (select from core.person_roles r join core.chambers ch"
            " on ch.id = r.chamber_id where ch.jurisdiction_id = %s"
            " and r.start_date <= %s and (r.end_date is null or r.end_date > %s))",
            (jur, today, today),
        )
        if not cur.fetchone()[0]:
            return ("summary",)
    unity = ("unity",) if has_roll_calls(conn, votes_session_id) else ()
    return (*STATE_PANELS, *unity, "summary")


LOCK_KEY = 0x6B11  # pg advisory lock: one refresh at a time


def _stale_sources(conn: Any, jur: str) -> list[str]:
    """The adapters of a jurisdiction past their freshness target at the latest health check,
    which the summary panel lists as not current."""
    cur = conn.cursor()
    cur.execute(
        "select h.adapter from ingest.adapter_health h"
        " where h.jurisdiction_id = %s and h.lag > interval '0'"
        "   and h.checked_at = (select max(checked_at) from ingest.adapter_health)"
        " order by h.adapter",
        (jur,),
    )
    return [a for (a,) in cur.fetchall()]


@dataclass(frozen=True)
class Need:
    """Why a scope is counted again. `votes`: whether what its vote figures count may have
    changed; when not, they are kept as they are (decision 0689)."""

    votes: bool


FULL = Need(votes=True)


def count_need(
    conn: Any,
    log: ChangeLog,
    scope: str,
    jurisdictions: Sequence[str],
    today: date,
    vote_jurisdictions: Sequence[str] | None = None,
) -> Need | None:
    """Whether a scope's figures may be out of date, and which (decision 0689), or None.

    Everything, when it was never counted, or last counted for another day (members and their
    parties change with no event, and wait for the day), or a backfill or replay for one of
    `jurisdictions` ended since its count began. When only live runs recorded events since then
    (`ChangeLog.triggers`, decision 0373), everything but the vote figures, unless one of those
    runs for `vote_jurisdictions` (whose votes the scope counts; default `jurisdictions`), or for
    every jurisdiction, recorded a vote. A legislature is also recounted when the set of its
    sources not current changed, since its summary lists them; that changes no vote."""
    cur = conn.cursor()
    cur.execute(
        "select counted_for, refreshed_at from ml.dashboard_refreshes where scope = %s", (scope,)
    )
    row = cur.fetchone()
    if row is None or row[0] != today:
        return FULL
    since = row[1]
    if since < log.floor:
        if changed_since(conn, jurisdictions, since):
            return FULL
    else:
        runs = log.triggers(jurisdictions, since)
        if any(r.kind != "live" for r in runs):
            return FULL
        if runs:
            voters = set(vote_jurisdictions or jurisdictions)
            mine = [r for r in runs if r.jurisdiction_id is None or r.jurisdiction_id in voters]
            return Need(votes=vote_recorded(conn, mine))
    cur.execute(
        "select facts -> 'notCurrent' from ml.dashboard_panels"
        " where scope = %s and panel = 'summary'",
        (scope,),
    )
    summary = cur.fetchone()
    if summary is None:
        return None  # a map: it lists no sources as not current
    stored = sorted(s["adapter"] for s in (summary[0] or []))
    if stored != _stale_sources(conn, jurisdictions[0]):
        return Need(votes=False)
    return None


def needs_count(
    conn: Any,
    scope: str,
    jurisdictions: Sequence[str],
    today: date,
    log: ChangeLog | None = None,
) -> bool:
    """Whether a scope's figures may be out of date (`count_need`)."""
    log = log or load_change_log(conn, "ml.dashboard_refreshes")
    return count_need(conn, log, scope, jurisdictions, today) is not None


def _counted(conn: Any, scope: str, today: date) -> None:
    """Record a scope's count, in the transaction that writes it. now() is when that
    transaction began, before the count read anything."""
    conn.cursor().execute(
        "insert into ml.dashboard_refreshes (scope, counted_for, refreshed_at)"
        " values (%s, %s, now()) on conflict (scope) do update"
        " set counted_for = excluded.counted_for, refreshed_at = excluded.refreshed_at",
        (scope, today),
    )


@dataclass
class Result:
    dashboards: list[str] = field(default_factory=list)
    maps: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    # Scopes left as they were: nothing they read changed since their last count.
    unchanged: list[str] = field(default_factory=list)
    # Dashboards and maps whose refresh raised. Each keeps its last good panels, and the scopes
    # after it still run.
    failed: list[str] = field(default_factory=list)
    panels: dict[str, tuple[str, ...]] = field(default_factory=dict)


def _today(conn: Any, jurisdiction_id: str) -> date:
    cur = conn.cursor()
    cur.execute(
        "select (now() at time zone timezone)::date from core.jurisdictions where id = %s",
        (jurisdiction_id,),
    )
    row = cur.fetchone()
    return row[0]  # type: ignore[no-any-return]


def count_bills(conn: Any, jur: str) -> None:
    """Replace one legislature's rows in ml.bill_counts: each session's bills that are not
    removed, the bill types they carry (decision 0148), and how many are enacted (decision 0616);
    its rows in ml.bill_facet_counts, the same bills by chamber, classification, and stage
    (K-647); and its topics' counts (`count_topics`). The public bill list, the
    /law hub, and /dashboards read them for their totals and type menus instead of counting every
    bill on a cache miss."""
    cur = conn.cursor()
    cur.execute("delete from ml.bill_counts where jurisdiction_id = %s", (jur,))
    cur.execute(
        "insert into ml.bill_counts"
        " (session_id, jurisdiction_id, bills, bill_types, counted_at, enacted)"
        " select b.session_id, %s, count(*)::int,"
        "   coalesce((select array_agg(distinct t order by t) from core.bills x"
        "     cross join lateral unnest(x.classification) t"
        "     where x.session_id = b.session_id and x.removed_at is null), '{}'), now(),"
        "   count(*) filter (where b.stage = 'enacted')::int"
        " from core.bills b where b.jurisdiction_id = %s and b.removed_at is null"
        " group by b.session_id",
        (jur, jur),
    )
    # The same bills by origin chamber kind, whole classification, and stage (K-647), so /bills
    # sums stored rows for a list filtered by chamber, type, or stage instead of counting live.
    cur.execute("delete from ml.bill_facet_counts where jurisdiction_id = %s", (jur,))
    cur.execute(
        "insert into ml.bill_facet_counts"
        " (session_id, jurisdiction_id, chamber, classification, stage, bills, counted_at)"
        " select b.session_id, %s, c.kind, b.classification, b.stage, count(*)::int, now()"
        " from core.bills b left join core.chambers c on c.id = b.origin_chamber_id"
        " where b.jurisdiction_id = %s and b.removed_at is null"
        " group by b.session_id, c.kind, b.classification, b.stage",
        (jur, jur),
    )
    count_topics(conn, jur)
    count_menus(conn, jur)


# How many of a topic's latest last-action days each legislature keeps: more than one page of the
# bill list with its next row (51), so the days still hold a page after a few bills are removed.
TOPIC_NEWEST = 64
TOPIC_VALUES = [t[0] for t in TOPICS]
TOPIC_QUERIES = [t[2] for t in TOPICS]
TOPIC_KEYS = [topic_key(t[2]) for t in TOPICS]
TOPIC_COLLIDES = [collides(t[2]) for t in TOPICS]


def count_topics(conn: Any, jur: str) -> None:
    """Replace one legislature's rows in ml.bill_topic_counts (K-1033, decision 0904): each fixed
    topic's bills, without removed bills and appointments, as the public bill list counts them,
    and the days of its newest ones. A topic with no bills keeps a row of zero, which says it was
    counted. The stored query is the topic's key (decision 0916): its words plus a fixed marker
    when the words collide.

    One pass over the legislature's bills. `|| ''::tsvector` unpacks each bill's search text once
    for its 22 tests; tested as stored, it is unpacked for every topic (K-202). The inner `offset 0`
    keeps Postgres from moving the tests back to the stored column."""
    cur = conn.cursor()
    cur.execute("delete from ml.bill_topic_counts where jurisdiction_id = %s", (jur,))
    match = topic_match("b", "t.words", "t.collides")
    cur.execute(
        "insert into ml.bill_topic_counts"
        " (topic, jurisdiction_id, query, bills, newest, counted_at)"
        " with t as materialized ("
        "   select topic, key, to_tsquery('english', words) as words, collides"
        "     from unnest(%s::text[], %s::text[], %s::text[], %s::bool[])"
        "       as x(topic, words, key, collides)),"
        " n as ("
        "   select m.topic, count(*)::int as bills,"
        "          (array_agg(b.day order by b.day desc)"
        "            filter (where b.day is not null))[1:%s::int] as newest"
        "     from (select last_action_on as day, classification, search || ''::tsvector as search,"
        "                  identifier, title, description, subjects"
        "             from core.bills where jurisdiction_id = %s and removed_at is null offset 0) b"
        f"    cross join lateral (select t.topic from t where {match} offset 0) m"
        "    where not coalesce(b.classification && array['appointment'], false)"
        "    group by m.topic)"
        " select t.topic, %s, t.key, coalesce(n.bills, 0), coalesce(n.newest, '{}'), now()"
        "   from t left join n on n.topic = t.topic",
        (
            TOPIC_VALUES,
            TOPIC_QUERIES,
            TOPIC_KEYS,
            TOPIC_COLLIDES,
            TOPIC_NEWEST,
            jur,
            jur,
        ),
    )


# How many subjects the bill list's subject menu offers (SUBJECT_MENU_SIZE in
# apps/web/lib/data/bill-filters.ts).
SUBJECT_MENU_SIZE = 60

# The legislature's current session, as the web app's currentSession picks it
# (apps/web/lib/data/public.ts): the newest numbering session by `session_start` (decision 0474),
# so an undated '2025-2026' counts as starting 1 January 2025, the same start figure_session uses.
CURRENT_SESSION = (
    "select s.id from core.sessions s"
    " where s.jurisdiction_id = %s and s.kind in ('biennium', 'congress', 'regular')"
    "   and s.parent_id is null"
    " order by " + session_start("s") + " desc nulls last, s.identifier desc"
    " limit 1"
)


def count_menus(conn: Any, jur: str) -> None:
    """Replace one legislature's row in ml.bill_menus (decision 0275): the most used subjects of
    its current session, and each person's live primary sponsorships and cosponsorships of its
    bills. The public bill list reads them for its subject and sponsor menus instead of reading
    every bill on a cache miss. The counts are the same the web app counted live."""
    cur = conn.cursor()
    cur.execute("delete from ml.bill_menus where jurisdiction_id = %s", (jur,))
    cur.execute(
        "with cur as (" + CURRENT_SESSION + "),"
        " subj as ("
        "   select s as name, count(*)::int as bills"
        "     from core.bills b cross join lateral unnest(b.subjects) s"
        "    where b.session_id = (select id from cur) and b.removed_at is null"
        "    group by s order by count(*) desc, s limit %s),"
        " spons as ("
        "   select sp.person_id as id,"
        "          count(*) filter (where sp.kind = 'primary')::int as bills,"
        "          count(*) filter (where sp.kind = 'cosponsor')::int as cosponsored"
        "     from core.bill_sponsors sp join core.bills b on b.id = sp.bill_id"
        "    where b.jurisdiction_id = %s and b.removed_at is null and sp.person_id is not null"
        "      and sp.kind in ('primary', 'cosponsor') and sp.removed_on is null"
        "    group by sp.person_id)"
        " insert into ml.bill_menus (jurisdiction_id, session_id, subjects, sponsors, counted_at)"
        " select %s, (select id from cur),"
        "   coalesce((select jsonb_agg(jsonb_build_object('name', name, 'bills', bills)"
        "     order by bills desc, name) from subj), '[]'),"
        "   coalesce((select jsonb_agg(jsonb_build_object('id', id, 'bills', bills,"
        "     'cosponsored', cosponsored) order by id) from spons), '[]'),"
        "   now()",
        (jur, SUBJECT_MENU_SIZE, jur, jur),
    )


def _bills_uncounted(conn: Any, jur: str) -> bool:
    """True when the legislature has bills but no ml.bill_counts, ml.bill_menus, or
    ml.bill_facet_counts row yet (the first hour after decision 0148, 0275, or K-647), or a topic
    not counted with its words of today (K-1033), so the bill list's totals and menus never wait a
    day for their first count."""
    cur = conn.cursor()
    cur.execute(
        "select exists (select 1 from core.bills where jurisdiction_id = %s and removed_at is null)"
        " and (not exists (select 1 from ml.bill_counts where jurisdiction_id = %s)"
        "      or not exists (select 1 from ml.bill_menus where jurisdiction_id = %s)"
        "      or not exists (select 1 from ml.bill_facet_counts where jurisdiction_id = %s)"
        "      or exists (select 1 from unnest(%s::text[], %s::text[]) as t(topic, query)"
        "                  where not exists (select 1 from ml.bill_topic_counts c"
        "                    where c.topic = t.topic and c.jurisdiction_id = %s"
        "                      and c.query = t.query)))",
        (jur, jur, jur, jur, TOPIC_VALUES, TOPIC_KEYS, jur),
    )
    return bool(cur.fetchone()[0])


def refresh_dashboard(
    conn: Any, abbr: str, jur: str, today: date | None = None, need: Need = FULL
) -> tuple[str, ...]:
    """Replace every panel of one legislature's dashboard in one transaction, and return the
    panels written. Only the figures that changed are written (decision 0689); with a `need`
    that changes no vote, party unity keeps its figures."""
    today = today or _today(conn, jur)
    # The session each panel describes (K-173, decision 0266): party unity the latest started
    # session with floor roll calls, every other panel the latest started session with bills.
    bills = figure_session(conn, jur, today, BILLS)
    votes = figure_session(conn, jur, today, VOTES)
    session_id = bills.id if bills else None
    votes_id = votes.id if votes else None
    names = panels_for(conn, abbr, jur, session_id, today, votes_id)
    cur = conn.cursor()
    # Panels the dashboard no longer shows, with their figures. The others are refreshed in place.
    cur.execute(
        "delete from ml.dashboard_panels where scope = %s and not (panel = any(%s::text[]))",
        (abbr, list(names)),
    )
    for name in names:
        if name == "unity":
            unity(conn, abbr, jur, votes_id, today, recount=need.votes)
        else:
            PANELS[name](conn, abbr, jur, session_id, today)
        settle_panel(conn, abbr, name)
    count_bills(conn, jur)
    # The map's time slider: the legislature's bills and actions by week (K-475, decision 0527).
    write_weeks(conn, abbr, jur, today)
    _counted(conn, abbr, today)
    conn.commit()
    return names


def refresh_national(conn: Any) -> None:
    """Replace the national dashboard table's one row (decision 0278) with what
    ml.national_legislatures() reads now: every legislature's summary, chambers, makeup, and
    sitting U.S. senators. /dashboards and the home page read this row instead of six reads over
    every legislature. Written each run, changed or not, so the senators follow the day."""
    cur = conn.cursor()
    cur.execute(
        "insert into ml.dashboard_national (id, payload, computed_at)"
        " values (true, ml.national_legislatures(), now())"
        " on conflict (id) do update set payload = excluded.payload,"
        " computed_at = excluded.computed_at"
    )


def refresh_home(conn: Any) -> None:
    """Replace the home page's one row (decision 0289) with what ml.home_national() reads now:
    the week's bill actions, the newest floor roll calls, and how many there are in all, across
    every legislature. The home page reads this row instead of scanning them while a reader
    waits. Written each run, changed or not, so "this week" follows the clock."""
    cur = conn.cursor()
    cur.execute(
        "insert into ml.dashboard_home (id, payload, computed_at)"
        " values (true, ml.home_national(), now())"
        " on conflict (id) do update set payload = excluded.payload,"
        " computed_at = excluded.computed_at"
    )


def refresh_all(
    conn: Any, force_geometry: bool = False, today: date | None = None, everything: bool = False
) -> Result:
    """Refresh each dashboard and map that may be out of date (`needs_count`), or all of them
    with `everything`. `force_geometry` redraws every map's outlines, so it recounts every map.
    `today` replaces the current date (tests only)."""
    result = Result()
    cur = conn.cursor()
    cur.execute("select pg_try_advisory_lock(%s)", (LOCK_KEY,))
    if not cur.fetchone()[0]:
        conn.rollback()
        result.skipped.append("another refresh is running")
        return result
    try:
        conn.commit()
        found = legislatures(conn)
        # The runs since the oldest count, read once for every scope (decision 0689).
        log = load_change_log(conn, "ml.dashboard_refreshes")
        conn.commit()
        for abbr, jur in found:
            day = today or _today(conn, jur)
            need = FULL if everything else count_need(conn, log, abbr, [jur], day)
            if need is None and _bills_uncounted(conn, jur):
                need = Need(votes=False)
            if need is None:
                conn.rollback()
                result.unchanged.append(abbr)
                continue
            # One legislature that fails (a statement timeout, say) keeps its last good
            # dashboard, and the legislatures and maps after it still count.
            try:
                result.panels[abbr] = refresh_dashboard(conn, abbr, jur, day, need)
            except Exception:
                conn.rollback()
                print(f"dashboard {abbr} failed:", file=sys.stderr)
                traceback.print_exc()
                result.failed.append(abbr)
                continue
            result.dashboards.append(abbr)
        if today is None:
            cur.execute("select current_date")
            map_day = cur.fetchone()[0]
        else:
            map_day = today
        specs = map_specs(conn, map_day)
        cur.execute("select scope, retry_at > now() from ml.map_retries")
        retries = dict(cur.fetchall())
        for spec in specs:
            if not (everything or force_geometry) and retries.get(spec.key):
                result.failed.append(spec.key)
                continue
            # One map that fails (a statement timeout on a big chamber, say) must not leave every
            # map after it stale: roll back that map alone and go on.
            jurs = list(dict.fromkeys([spec.jurisdiction_id, spec.bills_jurisdiction_id]))
            if everything or force_geometry or spec.key in retries:
                need = FULL
            else:
                need = count_need(conn, log, spec.key, jurs, map_day, [spec.bills_jurisdiction_id])
            if need is None:
                conn.rollback()
                result.unchanged.append(spec.key)
                continue
            try:
                refresh_map(conn, spec, map_day, force_geometry, need.votes)
                _counted(conn, spec.key, map_day)
                cur.execute("delete from ml.map_retries where scope = %s", (spec.key,))
                conn.commit()
            except Exception:
                conn.rollback()
                print(f"map {spec.key} failed:", file=sys.stderr)
                traceback.print_exc()
                cur.execute(
                    """
                    insert into ml.map_retries as r (scope, retry_at)
                    values (%s, now() + interval '6 hours')
                    on conflict (scope) do update set
                      attempts = r.attempts + 1,
                      retry_at = now() + case r.attempts
                        when 1 then interval '12 hours'
                        when 2 then interval '24 hours'
                        else interval '7 days' end
                    """,
                    (spec.key,),
                )
                conn.commit()
                result.failed.append(spec.key)
                continue
            result.maps.append(spec.key)
        # Maps whose districts are no longer in effect, and their panels.
        keys = [s.key for s in specs]
        cur.execute(
            "delete from ml.dashboard_panels where panel = 'district_map'"
            " and not (scope = any(%s::text[]))",
            (keys,),
        )
        cur.execute("delete from ml.map_retries where not (scope = any(%s::text[]))", (keys,))
        cur.execute("delete from ml.district_maps where not (map_key = any(%s::text[]))", (keys,))
        cur.execute(
            "delete from ml.dashboard_refreshes where not (scope = any(%s::text[]))",
            ([a for a, _ in found] + keys,),
        )
        conn.commit()
        refresh_national(conn)
        conn.commit()
        # Each legislature's executive orders, hearings, and code (K-594, decision 0622), apart:
        # a timeout there keeps the last good rows and the national row above.
        try:
            refresh_law(conn, failed=result.failed)
        except Exception:
            conn.rollback()
            print("law counts failed:", file=sys.stderr)
            traceback.print_exc()
            result.failed.append("law")
        # The home page's lists apart, so a timeout there keeps the last good row and leaves the
        # national table's new row in place.
        try:
            refresh_home(conn)
            conn.commit()
        except Exception:
            conn.rollback()
            print("home failed:", file=sys.stderr)
            traceback.print_exc()
            result.failed.append("home")
    except Exception:
        conn.rollback()
        raise
    finally:
        cur.execute("select pg_advisory_unlock(%s)", (LOCK_KEY,))
        conn.commit()
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m kestrel_ml.dashboards")
    parser.add_argument(
        "--all", action="store_true", help="recount every dashboard and map, changed or not"
    )
    parser.add_argument("--maps", action="store_true", help="redraw every district outline now")
    parser.add_argument(
        "--today", type=date.fromisoformat, default=None, help="count as of this date (tests)"
    )
    args = parser.parse_args(argv)
    conn = connect(ml_url())
    try:
        result = refresh_all(conn, force_geometry=args.maps, today=args.today, everything=args.all)
    finally:
        conn.close()
    print(
        f"dashboards: {', '.join(result.dashboards) or 'none'}; maps: {len(result.maps)};"
        f" unchanged: {len(result.unchanged)};"
        f" skipped: {', '.join(result.skipped) or 'none'};"
        f" failed: {', '.join(result.failed) or 'none'}"
    )
    return 1 if result.failed else 0


if __name__ == "__main__":
    sys.exit(main())
