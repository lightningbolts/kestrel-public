"""Lobbying rollups for the public lobbying pages (K-939 decision 0840, K-957 decision 0859, scoped
to the place that changed in K-959, decision 0861).

    python -m kestrel_ingest.lobbying.rollups [--force] [--place wa]

No page adds up lobbying rows when a reader opens it (rule 25): these core tables hold the sums.

- core.lobby_org_periods: per organization, jurisdiction and period (spend, reports, filers, bills)
- core.lobby_org_summaries and core.lobby_org_bills: an organization's page, and the bill pages
- core.lobby_filer_periods and core.lobby_filer_summaries: a lobbyist's or firm's page
- core.lobby_bill_summaries: per bill, how many organizations, firms and lobbyists named it, and
  the first few of each as a bill's connections show them (K-976, decision 0873)
- core.lobby_jurisdiction_periods: totals, top issues and what changed, per period

The sources are the rows of core.lobby_sources, which each loader registers (`register`). The
federal one (core.jurisdictions.kind 'federal') is rolled up from the LDA tables by quarter; every
other one from its core.lobby_reports rows by calendar year. Each place's short key ('us', 'wa')
comes from core.jurisdictions. No row adds one jurisdiction's money to another's.

A refresh takes one place at a time, and a place that did not change is not read beyond its
fingerprint:

1. It runs on a session connection under a session advisory lock (a second rollup says so and
   returns) with its own work_mem, temp_buffers, statement_timeout and lock_timeout. A load names
   its own place; before it ends it also takes any state whose load finished while a rollup ran.
2. It compares the place's fingerprint with its last finished run's, and stops when it did not
   move. The fingerprint covers the place's own rows and, of what places share, only the
   organizations and bill links those rows use: a new organization in one state opens no other
   place, and a merge or a new name opens each place the organization appears in. A source's read
   time is written only then, or once every row is, so a page never states a newer read time than
   its figures have.
3. Otherwise it copies the narrow rows it reads of that place into temp tables, in one
   repeatable-read snapshot, and computes a digest per organization, filer, bill and period: an
   order-free sum of hashes over every derived row that feeds that key's output, with the place
   kind's version (`Place.version`) mixed in.
4. Only keys whose digest moved are recomputed, in batches of BATCH keys. Each batch builds each
   output row in one insert with joined aggregates, writes only the rows that differ, deletes the
   key's rows in this place that are gone, writes the key's digest, and commits. A run stopped half
   way leaves correct rows for the batches it finished, and the next run does the rest.
5. An organization's summary covers every place, so it is rebuilt from its stored period and bill
   rows, the other places' part of its stored summary, and this place's new part.
6. A bill's summary is built after the organizations, from the bill's stored lobby_org_bills rows
   and, for a federal bill, the lobbyists on the activities that name it, from the same snapshot
   as its digest.
7. The jurisdiction rows, only for the periods whose digest moved and the ones after them, which
   state what changed, commit with the last batch of organizations: the list of organizations and
   the figures over it move together (K-978, decision 0875). A run of several batches first marks
   those periods as being rewritten (`UPDATING`), which the overview reads and says. Each issue
   in a period's list carries how many organizations named it, so the list filtered by it counts
   no rows.

Each dollar is counted once (decision 0840):

- Amendments. A federal report key's latest posted filing stands for it (as in sync_report). A
  state row an amendment dropped has removed_at set and is skipped.
- Merged orgs. Every org id is followed along merged_into to the org it was merged into.
- LDA income against expenses. An organization that files for itself reports its whole lobbying
  spend as expenses, outside firms' fees included, so when its own reports give expenses, its
  spend is that figure alone. When they give none (null expenses, or no activity), its spend is
  the income its outside firms report, as for an organization that does not file for itself.
- Federal subcontracts. A firm that hires another firm appears as that firm's client. Its own
  client's money is already in its income, so a report whose client is a firm that period (an
  org that reported income from a client other than itself) is not counted as spending.
- State subcontractors. Where a state has lobby_employments rows (Washington's L-1), a lobbyist the
  prime firm subcontracted (a contractor is named) reports compensation the prime firm already
  reported, so that compensation is not added to the employer's spend; its expenses are.
  Where a report is marked passed_through (Colorado: pay from a lobbying firm), likewise.
- Own funds. A lobbyist's own funds count toward the state total and the lobbyist, never toward
  an organization.
- Washington L-3. Where a state has lobby_employer_years rows, the employer's own annual total is
  kept beside the reports' figure and never added.
- Ranges. A sum that includes a pay range is a range: `spend` is null and `spend_low` and
  `spend_high` hold it (decision 0861, "How a range and a missing amount are stored").

Nothing here writes events (rule 5).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from collections.abc import Iterable
from dataclasses import dataclass, replace
from typing import Any

ADAPTER = "lobby-rollups"
LOCK = 939_840  # session advisory lock key: one rollup at a time
# Mixed into every digest and fingerprint. Changing it recomputes every key of every place, the
# federal side included: change one kind's part in KIND_VERSIONS instead.
ROLLUP_VERSION = "k957-1"
# Added for one kind of place: change it when the output of that kind's code changes. The federal
# part is empty so that the digests stored before K-959 stay valid (decision 0861).
KIND_VERSIONS = {"federal": "", "pdc-l2": "/k959-1", "state-reports": "/k959-1"}
# The version of the bill summaries alone, in their digests, the fingerprint and the cursor.
# Changing it opens each place once and rebuilds only its bill summaries.
BILL_VERSION = "k976-1"
# The same for the jurisdiction rows alone: it opens each place once and rebuilds only its periods.
PERIOD_VERSION = "k978-1"
# Where an organization with no amount in one of two years is left out of what changed, and never
# compared with nothing: Maryland, Oregon and Idaho (`comparesBothYears` in the web app, decisions
# 0890 and 0926).
BOTH_YEARS = frozenset(
    f"ocd-jurisdiction/country:us/state:{abbr}/government" for abbr in ("md", "or", "id")
)
# Their addition to PERIOD_VERSION, so that no other place's periods are rebuilt for it.
BOTH_YEARS_VERSION = "/k1022-1"
# How many a bill's connections draw of each (LOBBY_RULE_QUOTAS in the web app).
BILL_TOP_ORGS = 8
BILL_TOP_FILERS = 4
FILINGS_PER_ORG = 60
TOP_ISSUES = 20
# A loader refreshes a place at most this often (decision 0840). The module run by hand has no
# such limit.
MIN_HOURS = 20
# After this many runs in a row that stopped early, a load tries only once in MIN_HOURS.
MAX_TRIES = 3
BILLS_PER_FILER = 500
BATCH = 1500  # organizations or filers per committed batch
LIMITS = {
    "work_mem": "32MB",
    "statement_timeout": "5min",
    "lock_timeout": "5s",
    # The disks are SSDs: at the default of 4 a daily batch of 200 organizations reads whole tables
    # to find rows its indexes hold.
    "random_page_cost": "1.1",
}
# Places where one report fills several rows, one for each lobbyist it names, and where filers'
# periods differ in length (New York, decision 0886). There a row's source_key ends in
# ':<client>:<filer>', so the report is the key without its last part, and a row whose two parts are
# equal and that states no pay is the client's own expenses: it has no lobbyist.
SPLIT_REPORTS = ("ny",)
TEMP_BUFFERS = "32MB"  # takes effect only before the session's first temp table

# Each rollup table and its primary key.
TABLES: dict[str, tuple[str, ...]] = {
    "lobby_org_periods": ("org_id", "jurisdiction_id", "period_start"),
    "lobby_org_bills": ("org_id", "bill_id"),
    "lobby_org_summaries": ("org_id",),
    "lobby_filer_periods": ("filer_key", "period_start"),
    "lobby_filer_summaries": ("filer_key",),
    "lobby_bill_summaries": ("bill_id",),
    "lobby_jurisdiction_periods": ("jurisdiction_id", "period_start"),
}
FILER_TABLES = ("lobby_filer_periods", "lobby_filer_summaries")


def _lit(value: str | None) -> str:
    return "null::text" if value is None else "'" + value.replace("'", "''") + "'"


@dataclass(frozen=True)
class Place:
    """One source: its jurisdiction, its short key, and whether it is still registered."""

    jurisdiction: str
    abbr: str
    federal: bool
    adapter: str
    registered: bool = True  # a source no longer registered has its rows removed
    federal_place: Place | None = None  # for an organization's filings in other places
    states: tuple[Place, ...] = ()

    @property
    def basis(self) -> str:
        if self.federal:
            return "federal"
        return "pdc-l2" if self.adapter == "wa-pdc" else "state-reports"

    @property
    def version(self) -> str:
        return ROLLUP_VERSION + KIND_VERSIONS[self.basis]

    @property
    def both_years(self) -> bool:
        return self.jurisdiction in BOTH_YEARS

    @property
    def period_version(self) -> str:
        """What this place adds to PERIOD_VERSION."""
        return BOTH_YEARS_VERSION if self.both_years else ""

    def sql(self, text: str) -> str:
        return (
            text.replace(":US_BILLS", US_BILLS)
            .replace(":PERIOD_ADDS", _lit(self.period_version))
            .replace(":BOTH_YEARS", "true" if self.both_years else "false")
            .replace(":VERSION", _lit(self.version))
            .replace(":BASIS", _lit(self.basis))
            .replace(":ABBR", _lit(self.abbr))
            .replace(":FEDERAL", "true" if self.federal else "false")
            .replace(":SPLIT", "true" if self.abbr in SPLIT_REPORTS else "false")
            .replace(":ON", "true" if self.registered else "false")
            .replace(":J", _lit(self.jurisdiction))
        )


# The bills a federal filing `u` names (each once): `m.bill_id`, from the run's own copy.
US_BILLS = """cross join lateral (select distinct x.bill_id from r_us_bills x
                        where x.filing_uuid = u.filing_uuid) m"""

# The registered sources, and those a finished rollup knows that are registered no more.
SOURCES_SQL = """
select j.id, j.abbr, j.kind = 'federal', coalesce(s.adapter, ''), s.jurisdiction_id is not null
from core.jurisdictions j left join core.lobby_sources s on s.jurisdiction_id = j.id
where s.jurisdiction_id is not null or j.id in (
  select c.jurisdiction_id from ingest.cursors c
  where c.adapter = %s and c.jurisdiction_id <> '' and not c.cursor ? 'gone')
order by s.jurisdiction_id is not null, j.kind = 'federal' desc, j.id
"""


def _places(cur: Any) -> list[Place]:
    cur.execute(SOURCES_SQL, (ADAPTER,))
    found = [Place(str(r[0]), str(r[1]), bool(r[2]), str(r[3]), bool(r[4])) for r in cur.fetchall()]
    fed = next((p for p in found if p.federal and p.registered), None)
    states = tuple(p for p in found if not p.federal and p.registered)
    return [replace(p, federal_place=fed, states=states) for p in found]


# The source's newest finished run, read in the snapshot that is rolled up and written when its
# rows are (or when nothing moved), so an unchanged load still moves the pages' as-of time. Until
# a source's first rollup finishes its read_at is null, and the pages say its totals are not ready.
READ_AT_SQL = """
select max(r.finished_at) from ingest.runs r
where r.adapter = %s and r.status in ('succeeded', 'partial')
"""

# States with a finished load that no rollup has read: one was running, or stopped. The federal
# side is left to its own hourly load, so a state's run never does its work.
BEHIND_SQL = """
select s.jurisdiction_id from core.lobby_sources s
join core.jurisdictions j on j.id = s.jurisdiction_id and j.kind <> 'federal'
where (select max(r.finished_at) from ingest.runs r
       where r.adapter = s.adapter and r.status in ('succeeded', 'partial'))
      > coalesce(s.read_at, '-infinity')
"""


def _save_read_time(cur: Any, place: Place, read: Any) -> None:
    cur.execute(
        "update core.lobby_sources set read_at = %s"
        " where jurisdiction_id = %s and read_at is distinct from %s",
        (read, place.jurisdiction, read),
    )


def register(conn: Any, jurisdiction_id: str, adapter: str) -> None:
    """A loader names its jurisdiction and adapter: from then on the rollup reads them."""
    cur = conn.cursor()
    cur.execute(
        "insert into core.lobby_sources (jurisdiction_id, adapter) values (%s, %s)"
        " on conflict (jurisdiction_id) do update set adapter = excluded.adapter"
        " where core.lobby_sources.adapter is distinct from excluded.adapter",
        (jurisdiction_id, adapter),
    )
    conn.commit()


# --- the fingerprints: has anything moved since the place's last finished run? ------------------
# Row counts and the newest changed_at, plus sums over the columns a loader changes without moving
# changed_at (an org relink, a bill link, a mention's bill). Each hash names its row, so two rows
# trading values still move the sum. A filing's activities are rewritten only with the filing, which
# moves its changed_at; who is on each activity is hashed row by row, because a lobbyist's and a
# bill's rows are made of it. Its hash takes no text and no sum: the table is the largest read here,
# and its primary key keeps a row from cancelling another in the xor. The organizations
# count through the ones the place's rows name: where each leads after merges, and that org's name.

# Where each organization in `named` leads after merges, and that org's name, by its key.
LEADS = """leads(org_id, id, name, merged_into, depth) as (
      select n.org_id, o.id, o.name, o.merged_into, 0
      from named n join core.orgs o on o.id = n.org_id
      union all
      select l.org_id, o.id, o.name, o.merged_into, l.depth + 1
      from leads l join core.orgs o on o.id = l.merged_into where l.depth < 20)"""
LEADS_SUM = """(
   select count(*) || '/' || coalesce(sum(hashtextextended((org_id, id, name)::text, 0)), 0)
   from leads where merged_into is null)"""

PRINT_FED = f"""
with recursive named as (
  select org_id from core.lda_clients where org_id is not null
  union select org_id from core.lda_registrants where org_id is not null),
{LEADS}
select concat_ws(':',
  (select count(*) || '/' || coalesce(max(changed_at)::text, '') || '/'
          || coalesce(sum(hashtextextended((filing_uuid, raw_object_id)::text, 0)), 0)
   from core.lda_filings),
  (select count(*) || '/' || coalesce(max(changed_at)::text, '') || '/'
          || coalesce(sum(hashtextextended((id, org_id, name, self_select)::text, 0)), 0)
   from core.lda_clients),
  (select count(*) || '/' || coalesce(max(changed_at)::text, '') || '/'
          || coalesce(sum(hashtextextended((id, org_id, name)::text, 0)), 0)
   from core.lda_registrants),
  (select count(*) || '/' || coalesce(max(changed_at)::text, '') || '/'
          || coalesce(sum(hashtextextended((id, name)::text, 0)), 0)
   from core.lda_lobbyists),
  (select count(*) || '/' || coalesce(sum(hashtextextended(
            (filing_uuid, ordinal, bill_id)::text, 0)), 0)
   from core.lda_bill_mentions where bill_id is not null),
  (select count(*) || '/' || coalesce(bit_xor(hashint8extended(lobbyist_id,
            uuid_hash_extended(filing_uuid, ordinal))), 0)
   from core.lda_activity_lobbyists),
  (select count(*) || '/' || coalesce(sum(hashtextextended(c::text, 0)), 0)
   from core.lda_issue_codes c),
  {LEADS_SUM})
"""

PRINT_STATE = f"""
with recursive reports as materialized (
  select org_id, count(*) as n, max(changed_at) as newest,
         count(*) filter (where removed_at is not null) as gone,
         sum(hashtextextended((source_key, org_id, raw_object_id, filer_key)::text, 0)) as h
  from core.lobby_reports where jurisdiction_id = :J group by org_id),
years as materialized (
  select org_id, count(*) as n, max(changed_at) as newest,
         sum(hashtextextended((source_key, org_id)::text, 0)) as h
  from core.lobby_employer_years where jurisdiction_id = :J group by org_id),
links as materialized (
  select l.org_id, count(*) as n,
         sum(hashtextextended((l.org_id, l.bill_id, l.period_start, l.evidence)::text, 0)) as h
  from core.lobby_bill_links l join core.bills b on b.id = l.bill_id and b.jurisdiction_id = :J
  where l.via = 'report' group by l.org_id),
named as (select org_id from reports where org_id is not null
          union select org_id from years where org_id is not null
          union select org_id from links),
{LEADS}
select concat_ws(':',
  (select coalesce(sum(n), 0) || '/' || coalesce(max(newest)::text, '') || '/'
          || coalesce(sum(gone), 0) || '/' || coalesce(sum(h), 0) from reports),
  (select count(*) || '/' || coalesce(max(changed_at)::text, '') || '/'
          || coalesce(sum(hashtextextended((source_key, org_id)::text, 0)), 0)
   from core.lobby_employments where jurisdiction_id = :J),
  (select coalesce(sum(n), 0) || '/' || coalesce(max(newest)::text, '') || '/'
          || coalesce(sum(h), 0) from years),
  (select coalesce(sum(n), 0) || '/' || coalesce(sum(h), 0) from links),
  {LEADS_SUM})
"""


def fingerprint(cur: Any, place: Place) -> str:
    """What the place's rollup reads, in one value. A source registered no more has none."""
    if not place.registered:
        return "gone"
    cur.execute(place.sql(PRINT_FED if place.federal else PRINT_STATE))
    found = str(cur.fetchone()[0])
    versions = [place.version, BILL_VERSION, PERIOD_VERSION + place.period_version]
    text = json.dumps([*versions, place.abbr, place.adapter, found])
    return hashlib.sha256(text.encode()).hexdigest()


# --- the rows a place's rollup reads, copied once per run ---------------------------------------

# Views first: they depend on the tables.
TEMP_VIEWS = ["r_us_act", "r_state_old"]
TEMP = [
    "r_canon", "r_lob_names", "r_us", "r_us_bills", "r_bill_in", "r_fh", "r_emp",
    "r_state", "r_labels", "r_l3",
    "r_state_bills", "r_said", "r_named", "r_stated", "r_parts", "r_old", "r_digest",
    "r_todo", "b_period", "b_org", "b_filer",
    "b_bill", "b_lob", "b_old", "b_list", "b_filing", "b_more", "b_emp", "r_filer", "r_filer_bills",
    "n_lobby_org_periods", "n_lobby_org_bills", "n_lobby_org_summaries", "n_lobby_filer_periods",
    "n_lobby_filer_summaries", "n_lobby_bill_summaries", "n_lobby_jurisdiction_periods",
]  # fmt: skip

ORGS = [
    # Each org id to the org it was merged into, following merged_into to its end.
    """
    create temp table r_canon as
    with recursive c(id, canon, depth) as (
      select id, id, 0 from core.orgs where merged_into is null
      union all
      select o.id, c.canon, c.depth + 1 from core.orgs o join c on o.merged_into = c.id
      where c.depth < 20)
    select c.id, c.canon, o.name as canon_name from c join core.orgs o on o.id = c.canon
    """,
    "create unique index on r_canon (id)",
    "analyze r_canon",
]

FED_BASE = [
    "create temp table r_lob_names as select id, name from core.lda_lobbyists where :ON",
    "create unique index on r_lob_names (id)",
    # One row per LD-2 report key, from its latest posted filing (decision 0324), and
    # whether it is a subcontract: its client is an org that reported income that quarter from a
    # client other than itself. self_filed is null when the registrant has no org and the
    # client did not tick self_select; such a report is never a subcontract, as in K-939.
    """
    create temp table r_us as
    with l as (
      select distinct on (f.registrant_id, f.client_id, f.filing_year, f.filing_period)
        f.filing_uuid, f.registrant_id, f.client_id, f.period_start, f.period_end, f.income,
        f.expenses, f.no_activity, f.document_url, f.filing_type, f.raw_object_id
      from core.lda_filings f where f.kind <> 'registration' and :ON
      order by f.registrant_id, f.client_id, f.filing_year, f.filing_period,
               f.posted_at desc, f.filing_uuid desc),
    u as (
      select l.filing_uuid, l.registrant_id, l.client_id, l.period_start, l.period_end, l.income,
             l.expenses, l.no_activity, l.document_url, l.filing_type, ro.fetched_at as read,
             cc.canon as client_org, rc.canon as registrant_org,
             coalesce(cc.canon_name, c.name) as client_name, r.name as registrant_name,
             (coalesce(c.self_select, false) or (cc.canon is not null and cc.canon = rc.canon))
               as self_filed
      from l
      join core.lda_clients c on c.id = l.client_id
      join core.lda_registrants r on r.id = l.registrant_id
      left join r_canon cc on cc.id = c.org_id
      left join r_canon rc on rc.id = r.org_id
      left join ingest.raw_objects ro on ro.id = l.raw_object_id),
    firms as (
      select distinct registrant_org as org, period_start from u
      where not self_filed and registrant_org is not null and coalesce(income, 0) > 0)
    select u.*, coalesce(f.org is not null and not u.self_filed
                         and u.client_org is distinct from u.registrant_org, false) as sub
    from u left join firms f on f.org = u.client_org and f.period_start = u.period_start
    """,
    "create unique index on r_us (filing_uuid)",
    "create index on r_us (client_org)",
    "create index on r_us (registrant_id)",
    "analyze r_us",
    """
    create temp view r_us_act as
    select a.filing_uuid, a.ordinal, a.issue_code, coalesce(ic.label, a.issue_code) as label,
           a.government_entities as entities
    from r_us u join core.lda_activities a on a.filing_uuid = u.filing_uuid
    left join core.lda_issue_codes ic on ic.code = a.issue_code
    """,
    # A table, not a view: a mention can be unlinked and linked again while the batches run, which
    # ends with the digest it began with, so a batch that read it live would never be corrected.
    """
    create temp table r_us_bills as
    select m.filing_uuid, m.ordinal, m.bill_id
    from r_us u join core.lda_bill_mentions m on m.filing_uuid = u.filing_uuid
    where m.bill_id is not null
    """,
    "create index on r_us_bills (filing_uuid)",
    "analyze r_us_bills",
    # Each mention with what its bill's summary reads of it: when the filing was posted, and the
    # lobbyists on the activity.
    """
    create temp table r_bill_in as
    select m.bill_id, m.filing_uuid, m.ordinal, f.posted_at,
           (select array_agg(al.lobbyist_id) from core.lda_activity_lobbyists al
            where al.filing_uuid = m.filing_uuid and al.ordinal = m.ordinal) as lobbyists
    from r_us_bills m join core.lda_filings f on f.filing_uuid = m.filing_uuid
    """,
    "create index on r_bill_in (bill_id)",
    "analyze r_bill_in",
]

# Each state registration's contractor flag, by year, and its newest year.
EMPLOYMENTS = """
    select e.registration_id, e.year, e.contractor_pdc_id is not null as sub,
           row_number() over (partition by e.registration_id order by e.year desc) as newest
    from core.lobby_employments e where e.jurisdiction_id = :J and :ON
"""

# Every current state report row, its year, whether its registration is a subcontract, and the
# figure it adds to spending: compensation unless subcontracted, and expenses (null when it
# reports neither, or a pay range). `low` and `high` are the pay range of a row that gives one and
# no exact amount. `fid` is the report, `key` the filer's page: always under its own state's
# prefix, so two states' filers never share a page. The columns before `counted_low` are the ones
# K-957 hashed, in its order (`r_state_old`).
STATE_ROWS = """
    select x.j, x.source_key, x.key, x.lobbyist_name, x.org, x.client_name, x.own, x.compensation,
           x.expenses, x.period_start, x.period_end, x.fid, x.source_url, x.subjects, x.lobbied,
           x.read, x.year_start, x.sub,
           case when (x.sub or x.compensation is null) and x.expenses is null then null
                when not x.sub and x.low is not null then null
                else (case when x.sub then 0 else coalesce(x.compensation, 0) end)
                     + coalesce(x.expenses, 0) end as counted,
           case when not x.sub then x.low + coalesce(x.expenses, 0) end as counted_low,
           case when not x.sub then x.high + coalesce(x.expenses, 0) end as counted_high,
           x.low, x.high
    from (
      select r.jurisdiction_id as j, r.source_key,
             case when :SPLIT and r.compensation is null
                       and split_part(r.source_key, ':', 4) = split_part(r.source_key, ':', 5)
                  then null
                  else coalesce(case when starts_with(r.filer_key, :ABBR || '-') then r.filer_key
                                     else :ABBR || '-' || r.filer_key end,
                                'pdc-' || r.filer_pdc_id) end as key, r.lobbyist_name,
             cc.canon as org, coalesce(cc.canon_name, r.client_name_raw) as client_name,
             r.own_funds as own, r.compensation, r.expenses, r.period_start, r.period_end,
             case when :SPLIT then regexp_replace(r.source_key, ':[^:]*$', '')
                  else coalesce(r.report_id::text,
                                case when :BASIS <> 'pdc-l2' then r.source_key end) end as fid,
             r.source_url, r.subjects, r.lobbied, ro.fetched_at as read,
             make_date(extract(year from r.period_start)::int, 1, 1) as year_start,
             coalesce(case when same.registration_id is not null then same.sub
                           else latest.sub end, false) or r.passed_through as sub,
             case when r.compensation is null then r.compensation_low end as low,
             case when r.compensation is null then r.compensation_high end as high
      from core.lobby_reports r
      left join {emp} same on same.registration_id = r.registration_id
        and same.year = extract(year from r.period_start)::int
      left join {emp} latest on latest.registration_id = r.registration_id and latest.newest = 1
      left join r_canon cc on cc.id = r.org_id and not r.own_funds
      left join ingest.raw_objects ro on ro.id = r.raw_object_id
      where r.jurisdiction_id = :J and r.removed_at is null and {only}) x
"""

STATE_BASE = [
    f"create temp table r_emp as {EMPLOYMENTS}",
    "create index on r_emp (registration_id, year)",
    "analyze r_emp",
    "create temp table r_state as " + STATE_ROWS.format(emp="r_emp", only=":ON"),
    """
    create temp view r_state_old as
    select j, source_key, key, lobbyist_name, org, client_name, own, compensation, expenses,
           period_start, period_end, fid, source_url, subjects, lobbied, read, year_start, sub,
           counted from r_state
    """,
    "create index on r_state (org)",
    "create index on r_state (key)",
    "create index on r_state (source_key)",
    "analyze r_state",
    # The employer's own annual total (Washington's L-3): total_exp already holds compensation.
    """
    create temp table r_l3 as
    select y.jurisdiction_id as j, cn.canon as org, make_date(y.year, 1, 1) as ys,
           sum(coalesce(y.total_expenses, y.compensation)) as total
    from core.lobby_employer_years y join r_canon cn on cn.id = y.org_id
    where y.jurisdiction_id = :J and :ON
      and (y.total_expenses is not null or y.compensation is not null)
    group by 1, 2, 3
    """,
    "create index on r_l3 (org)",
    "analyze r_l3",
    # Each report that names a bill, by the client's org: the report links with their reports.
    """
    create temp table r_state_bills as
    select distinct cn.canon as org, l.bill_id, w.j, w.year_start as period_key,
           w.period_start, w.period_end, w.lobbyist_name as filer, w.key, w.source_url as url,
           w.fid
    from core.lobby_bill_links l
    join core.bills b on b.id = l.bill_id and b.jurisdiction_id = :J
    join r_canon cn on cn.id = l.org_id
    cross join lateral jsonb_array_elements(coalesce(l.evidence->'reports', '[]'::jsonb)) e
    join r_state w on w.source_key = e->>'source_key'
    where l.via = 'report'
    """,
    "create index on r_state_bills (org)",
    "create index on r_state_bills (key)",
    "analyze r_state_bills",
]

# Each position a report states on a bill its links name, for a state whose reports state one
# (Colorado). From the same snapshot and the same links as r_state_bills, so an organization's
# positions and the filings beside them are always of one moment (K-978, decision 0875).
# In steps, each analyzed: in one statement the planner has to guess how many rows three unnested
# lists give, and guesses a join that takes minutes on Colorado's whole history.
STATE_STATED = [
    # What each report states, on the bills Kestrel holds.
    """
    create temp table r_said as
    select w.source_key, w.key, w.fid, w.period_start, p->>'session' as session,
           p->>'type' as bill_type, (p->>'number')::int as number,
           p->>'position' as position, p->>'as_written' as words
    from r_state w join core.lobby_reports r on r.source_key = w.source_key
    cross join lateral jsonb_array_elements(r.positions) p
    where :BASIS = 'state-reports' and r.positions <> '[]' and p ? 'position'
    """,
    "analyze r_said",
    # The bills those reports' links name.
    """
    create temp table r_named as
    select distinct cn.canon as org, l.bill_id, s.identifier as session, b.bill_type,
           b.base_number as number, e->>'source_key' as source_key
    from core.lobby_bill_links l
    join core.bills b on b.id = l.bill_id and b.jurisdiction_id = :J
    join core.sessions s on s.id = b.session_id
    join r_canon cn on cn.id = l.org_id
    cross join lateral jsonb_array_elements(coalesce(l.evidence->'reports', '[]'::jsonb)) e
    where l.via = 'report' and exists (select 1 from r_said)
    """,
    "analyze r_named",
    """
    create temp table r_stated as
    select distinct n.org, n.bill_id, t.key, t.fid, t.period_start, t.position, t.words
    from r_said t join r_named n using (source_key, session, bill_type, number)
    """,
    "create index on r_stated (org)",
    "create index on r_stated (key)",
    "analyze r_stated",
]

# One issue, one name: a source that changes its capitals or spacing ("Health Care", "Health care")
# still means one issue. Of the spellings in the place's current reports, the one shown is the first
# in byte order that is not all capitals, so more reports never change it. The source's own words
# stay in core.lobby_reports.
STATE_LABELS = [
    """
    create temp table r_labels as
    select raw, label from (
      select raw, first_value(clean) over (partition by lower(clean)
               order by clean = upper(clean), clean collate "C") as label
      from (select raw, regexp_replace(btrim(raw), '\\s+', ' ', 'g') as clean
            from (select distinct unnest(subjects) as raw from r_state) s) s) s
    where raw <> label
    """,
    """
    update r_state w set subjects = (
      select array_agg(distinct coalesce(l.label, s)) from unnest(w.subjects) s
      left join r_labels l on l.raw = s)
    where w.subjects && (select array_agg(raw) from r_labels)
    """,
]

# --- digests: one per organization, filer and period --------------------------------------------
# Each part is pre-summed per key; each hashes whole derived rows, so every column a rollup reads
# is in the digest. The federal parts of an organization and a filer are K-957's, unchanged: a
# change here needs a new federal version, which recomputes the whole federal side.

PARTS = "create temp table {name} (kind text not null, key text not null, h numeric, n bigint)"

FED_PARTS = [
    # Each filing's hash: its report row, its activities and the bills they name. An
    # organization's, a registrant's and a quarter's inputs are their filings' hashes.
    """
    create temp table r_fh as
    select u.filing_uuid, u.client_org, u.registrant_id, u.period_start,
           hashtextextended('u' || u::text, 0) + coalesce(a.h, 0) + coalesce(m.h, 0) as fh
    from r_us u
    left join (select filing_uuid, sum(hashtextextended('a' || a::text, 0)) as h
               from r_us_act a group by 1) a on a.filing_uuid = u.filing_uuid
    left join (select filing_uuid, sum(hashtextextended('m' || b::text, 0)) as h
               from r_us_bills b group by 1) m on m.filing_uuid = u.filing_uuid
    """,
    "create unique index on r_fh (filing_uuid)",
    "analyze r_fh",
    """
    insert into r_parts
    select 'org', client_org::text, sum(fh), count(*)
    from r_fh where client_org is not null group by 2
    """,
    """
    insert into r_parts
    select 'filer', 'lda-registrant-' || registrant_id, sum(fh), count(*) from r_fh group by 2
    """,
    "insert into r_parts select 'period', period_start::text, sum(fh), count(*) from r_fh"
    " group by 2",
    # In one pass over the activity lobbyists: each federal lobbyist (every activity it is named
    # on, with that filing's hash and its own name), and each organization's covered positions.
    """
    insert into r_parts
    select case when grouping(al.lobbyist_id) = 0 then 'filer' else 'org' end,
           case when grouping(al.lobbyist_id) = 0 then 'lda-lobbyist-' || al.lobbyist_id
                else f.client_org::text end,
           case when grouping(al.lobbyist_id) = 0 then sum(hashtextextended(
                  'l' || al.lobbyist_id || ':' || al.filing_uuid || ':' || al.ordinal || ':'
                  || coalesce(al.covered_position, '') || ':' || nm.name || ':' || f.fh, 0))
                else sum(hashtextextended('p' || al.lobbyist_id || ':' || al.filing_uuid || ':'
                                          || al.covered_position || ':' || nm.name, 0))
                       filter (where nullif(btrim(al.covered_position), '') is not null) end,
           case when grouping(al.lobbyist_id) = 0 then count(*)
                else count(*) filter (where nullif(btrim(al.covered_position), '') is not null)
           end
    from core.lda_activity_lobbyists al
    join r_fh f on f.filing_uuid = al.filing_uuid
    join r_lob_names nm on nm.id = al.lobbyist_id
    group by grouping sets ((al.lobbyist_id), (f.client_org))
    having grouping(al.lobbyist_id) = 0
        or (f.client_org is not null
            and count(*) filter (where nullif(btrim(al.covered_position), '') is not null) > 0)
    """,
]

# A state's rows: an organization's and a filer's report rows, their bill filings, and an
# organization's employer totals. `rows` is r_state, or r_state_old for K-957's digests.
STATE_PARTS = [
    """
    insert into {parts}
    select 'org', w.org::text, sum(hashtextextended('s' || w::text, 0)), count(*)
    from {rows} w where w.org is not null group by 2
    """,
    """
    insert into {parts}
    select 'filer', w.key, sum(hashtextextended('s' || w::text, 0)), count(*)
    from {rows} w where w.key is not null group by 2
    """,
    """
    insert into {parts}
    select 'period', w.year_start::text, sum(hashtextextended('s' || w::text, 0)), count(*)
    from {rows} w group by 2
    """,
    """
    insert into {parts}
    select k.kind, k.key, sum(hashtextextended('b' || f::text, 0)), count(*)
    from r_state_bills f
    cross join lateral (values ('org', f.org::text), ('filer', f.key),
                               ('period', f.period_key::text)) k(kind, key)
    where k.key is not null
    group by 1, 2
    """,
    """
    insert into {parts}
    select 'org', x.org::text, sum(hashtextextended('3' || x::text, 0)), count(*)
    from r_l3 x group by 2
    """,
]

# A bill's inputs. Federal: each mention with its filing's hash (the client's organization and name,
# the firm, the link) and when the filing was posted, then the lobbyists on that activity. A state:
# the bill's report rows and the organization's name.
FED_BILL_PARTS = [
    f"""
    insert into r_parts
    select 'bill', m.bill_id::text, sum(hashtextextended('{BILL_VERSION}' || m.filing_uuid || ':'
             || m.ordinal || ':' || h.fh || ':' || extract(epoch from m.posted_at), 0)), count(*)
    from r_bill_in m join r_fh h on h.filing_uuid = m.filing_uuid group by 2
    """,
    """
    insert into r_parts
    select 'bill', m.bill_id::text, sum(hashtextextended(
             m.filing_uuid || ':' || m.ordinal || ':' || nm.name, nm.id)), count(*)
    from r_bill_in m cross join lateral unnest(m.lobbyists) l(id)
    join r_lob_names nm on nm.id = l.id group by 2
    """,
]
STATE_BILL_PARTS = [
    f"""
    insert into r_parts
    select 'bill', f.bill_id::text,
           sum(hashtextextended('{BILL_VERSION}' || f::text || ':' || n.canon_name, 0)), count(*)
    from r_state_bills f join r_canon n on n.id = f.org group by 2
    """,
]

# The positions, in the digest of each key that shows them. A state that states none adds nothing.
STATED_PARTS = [
    """
    insert into r_parts
    select k.kind, k.key, sum(hashtextextended('t' || t::text, 0)), count(*)
    from r_stated t
    cross join lateral (values ('org', t.org::text), ('filer', t.key),
                               ('bill', t.bill_id::text)) k(kind, key)
    where k.key is not null
    group by 1, 2
    """,
]

DIGESTS = [
    f"""
    create temp table r_digest as
    select kind, key, decode(md5(:VERSION || case kind
             when 'period' then '/{PERIOD_VERSION}' || :PERIOD_ADDS else '' end
             || ':' || sum(h)::text || ':' || sum(n)::text), 'hex') as digest
    from r_parts group by kind, key
    """,
    "create unique index on r_digest (kind, key)",
    "analyze r_digest",
]

# Digests stored before K-959 name no place and mix an organization's federal and Washington
# inputs (decision 0861). One that still equals the old formula over the same inputs proves the
# stored federal rows current: it becomes the key's federal digest, and nothing is recomputed. The
# rest go; the state's keys get theirs in its own next run.
CARRY_OVER = [
    """
    update core.lobby_rollup_digests s set jurisdiction_id = :J, digest = d.digest
    from r_digest d
    join (select kind, key,
                 decode(md5(:VERSION || ':' || sum(h)::text || ':' || sum(n)::text), 'hex')
                   as digest
          from (select * from r_parts union all select * from r_old) p group by kind, key) o
      on o.kind = d.kind and o.key = d.key
    where s.jurisdiction_id = '' and s.kind = d.kind and s.key = d.key and s.digest = o.digest
      and s.kind <> 'period'
    """,
    "delete from core.lobby_rollup_digests where jurisdiction_id = ''",
]

# The keys to recompute, in numbered batches: every key whose digest moved (every key under
# --force), and every key that has a stored digest, or (on a full run) rows, but no input left.
TODO = """
create temp table r_todo as
select kind, key, digest, ((row_number() over (partition by kind order by key) - 1) / :BATCH)::int
         as batch
from (
  select d.kind, d.key, d.digest from r_digest d
  left join core.lobby_rollup_digests s
    on s.jurisdiction_id = :J and s.kind = d.kind and s.key = d.key
  where d.kind <> 'period' and (:FORCE or s.digest is distinct from d.digest)
  union all
  select k.kind, k.key, null::bytea
  from (select kind, key from core.lobby_rollup_digests where jurisdiction_id = :J
        union select 'org', org_id::text from core.lobby_org_periods
              where :FULL and jurisdiction_id = :J
        union select 'org', org_id::text from core.lobby_org_bills
              where :FULL and jurisdiction_id = :J
        union select 'filer', filer_key from core.lobby_filer_summaries
              where :FULL and jurisdiction_id = :J
        union select 'filer', filer_key from core.lobby_filer_periods
              where :FULL and jurisdiction_id = :J
        union select 'bill', bill_id::text from core.lobby_bill_summaries
              where :FULL and jurisdiction_id = :J) k
  where k.kind <> 'period'
    and not exists (select 1 from r_digest d where d.kind = k.kind and d.key = k.key)) t
"""

# The periods whose totals to rebuild: those whose digest moved or whose rows are gone, and the one
# after each, which states what changed since.
PERIODS = """
create temp table b_period as
with moved as (
  select d.key::date as ps, s.digest is distinct from d.digest as moved from r_digest d
  left join core.lobby_rollup_digests s
    on s.jurisdiction_id = :J and s.kind = d.kind and s.key = d.key
  where d.kind = 'period' and (:FORCE or s.digest is distinct from d.digest)
  union
  select k.ps, true from (
    select key::date as ps from core.lobby_rollup_digests
    where jurisdiction_id = :J and kind = 'period'
    union select period_start from core.lobby_jurisdiction_periods where jurisdiction_id = :J) k
  where not exists (select 1 from r_digest d where d.kind = 'period' and d.key = k.ps::text))
select ps, bool_or(moved) as moved from (
  select ps, moved from moved
  union all select (ps + interval :STEP)::date, false from moved) p
group by ps
"""

# The digest of a period whose rows moved and whose organizations are being written in more than one
# commit (a --force run of rows that did not move marks nothing). No real digest equals it, so a run
# that stops leaves the period to be built again; `_totals` replaces it. The overview reads it by
# key (apps/web/lib/data/lobbyingPublic.ts).
UPDATING = """
insert into core.lobby_rollup_digests (jurisdiction_id, kind, key, digest)
select :J, 'period', ps::text, '\\x00'::bytea from b_period where moved
on conflict (jurisdiction_id, kind, key) do update set digest = excluded.digest
"""

# --- per batch: the keys and the new rows, in temp tables shaped like the core tables ----------

BATCH_TABLES = [
    "create temp table b_org (org uuid primary key, digest bytea) on commit delete rows",
    "create temp table b_bill (bill uuid primary key, digest bytea) on commit delete rows",
    """
    create temp table b_filer (key text primary key, registrant bigint, lobbyist bigint,
                               digest bytea) on commit delete rows
    """,
    *[
        f"create temp table n_{t} (like core.{t} including defaults) on commit delete rows"
        for t in TABLES
    ],
    # By key, for the comparison with the stored rows: a new place's rows are in no statistics yet,
    # so the planner expects none and would otherwise compare every pair.
    *[f"create unique index on n_{t} ({', '.join(key)})" for t, key in TABLES.items()],
    # The batch's stored summaries; this place's new issues, agencies and positions; the newest
    # filings; and the organizations whose other places' filings must be read again.
    """
    create temp table b_old (org uuid primary key, issues jsonb, agencies jsonb, positions jsonb,
                             filings jsonb) on commit delete rows
    """,
    "create temp table b_list (org uuid, what text, list jsonb) on commit delete rows",
    """
    create temp table b_filing (org uuid, ps date, filer text, url text, item jsonb)
      on commit delete rows
    """,
    "create temp table b_more (org uuid primary key) on commit delete rows",
    """
    create temp table b_emp (registration_id bigint, year int, sub boolean, newest bigint)
      on commit delete rows
    """,
    "create index on b_emp (registration_id, year)",
    """
    create temp table r_filer (key text, j text, ps date, pe date, name text, named_on date,
      org uuid, client_name text, amount numeric, expenses numeric, sub boolean, own boolean,
      via text, via_key text, fid text, low numeric, high numeric) on commit delete rows
    """,
    """
    create temp table r_filer_bills (key text, bill_id uuid, ps date, fid text)
      on commit delete rows
    """,
    # A batch's federal lobbyists: each activity they are named on, on the latest filings.
    """
    create temp table b_lob (lobbyist_id bigint, filing_uuid uuid, ordinal smallint,
                             position text) on commit delete rows
    """,
    "create index on r_filer_bills (key, bill_id)",
]

FED_ORG_PERIODS = """
insert into n_lobby_org_periods (org_id, jurisdiction_id, period_start, period_end, name, spend,
  basis, income, expenses, reports, filers, bills, issues, filer_list)
with u as (select u.* from r_us u join b_org b on b.org = u.client_org),
bills as (
  select u.client_org as org, u.period_start as ps, count(distinct m.bill_id) as n
  from u :US_BILLS group by 1, 2),
-- An org's own reports give its spend when they give expenses; otherwise its firms' income
-- does. A no-activity report of its own gives no figure.
fed as (
  select client_org as org, period_start as ps, max(period_end) as pe, min(client_name) as name,
         sum(expenses) filter (where self_filed and not no_activity) as own,
         sum(income) filter (where not self_filed and not sub) as firms,
         count(*) as reports, count(distinct registrant_id) as filers
  from u group by 1, 2),
issues as (
  select u.client_org as org, u.period_start as ps,
         array_agg(distinct a.issue_code order by a.issue_code) as issues
  from u join r_us_act a on a.filing_uuid = u.filing_uuid group by 1, 2),
filers as (
  select org, ps, jsonb_agg(jsonb_build_object('key', key, 'name', name, 'amount', amount,
           'sub', sub, 'self', self) order by amount desc nulls last, name, key) as list
  from (select client_org as org, period_start as ps, 'lda-registrant-' || registrant_id as key,
               min(registrant_name) as name,
               sum(case when self_filed then expenses else income end) as amount,
               bool_or(sub) as sub, bool_or(self_filed) as self
        from u group by 1, 2, 3) f
  group by 1, 2)
select f.org, :J, f.ps, f.pe, f.name, coalesce(f.own, f.firms),
       case when f.own is not null then 'lda-expenses' else 'lda-income' end,
       f.firms, f.own, f.reports, f.filers, coalesce(b.n, 0),
       coalesce(i.issues, '{}'), coalesce(fl.list, '[]'::jsonb)
from fed f
left join issues i on i.org = f.org and i.ps = f.ps
left join filers fl on fl.org = f.org and fl.ps = f.ps
left join bills b on b.org = f.org and b.ps = f.ps
"""

# A sum of state report rows `w` that keeps exact, ranged and missing amounts apart (decision
# 0861): one range among them makes the sum a range, and its exact part is inside both ends.
RANGED = "bool_or({low} is not null)"
EXACT_SUM = f"case when not {RANGED} then sum({{exact}}) end"
LOW_SUM = f"case when {RANGED} then sum(coalesce({{low}}, {{exact}}, 0)) end"
HIGH_SUM = (
    f"case when {RANGED} and not bool_or({{low}} is not null and {{high}} is null)"
    " then sum(coalesce({high}, {exact}, 0)) end"
)
_COUNTED = {"exact": "w.counted", "low": "w.counted_low", "high": "w.counted_high"}
_PAY = {"exact": "w.compensation", "low": "w.low", "high": "w.high"}
SPEND, SPEND_LOW, SPEND_HIGH = (s.format(**_COUNTED) for s in (EXACT_SUM, LOW_SUM, HIGH_SUM))
PAY, PAY_LOW, PAY_HIGH = (s.format(**_PAY) for s in (EXACT_SUM, LOW_SUM, HIGH_SUM))
# Reports that give no amount at all. Washington's pages do not use it, so it stays null there.
NO_AMOUNT = (
    "case when :BASIS = 'state-reports' then count(distinct w.fid) filter (where w.compensation"
    " is null and w.low is null and w.expenses is null) end"
)
# A list entry carries `low` and `high` only when its amount is a range.
RANGE_ITEM = (
    "case when {low} is null then jsonb_build_object()"
    " else jsonb_build_object('low', {low}, 'high', {high}) end"
)

STATE_ORG_PERIODS = f"""
insert into n_lobby_org_periods (org_id, jurisdiction_id, period_start, period_end, name, spend,
  basis, income, expenses, employer_total, reports, filers, bills, issues, filer_list,
  spend_low, spend_high, reports_no_amount)
with w as (select w.* from r_state w join b_org b on b.org = w.org),
bills as (
  select f.org, f.period_key as ps, count(distinct f.bill_id) as n
  from r_state_bills f join b_org b on b.org = f.org group by 1, 2),
st as (
  select org, year_start as ps, min(client_name) as name, {SPEND} as spend,
         {SPEND_LOW} as spend_low, {SPEND_HIGH} as spend_high, {NO_AMOUNT} as no_amount,
         sum(compensation) filter (where not sub) as income, sum(expenses) as expenses,
         count(distinct fid) as reports, count(distinct key) as filers
  from w group by 1, 2),
issues as (
  select w.org, w.year_start as ps, array_agg(distinct s order by s) as issues
  from w, unnest(w.subjects) s group by 1, 2),
filers as (
  select org, ps, jsonb_agg(jsonb_build_object('key', key, 'name', name, 'amount', amount,
           'sub', sub, 'self', false) || {RANGE_ITEM.format(low="low", high="high")}
           order by coalesce(amount, low) desc nulls last, name, key) as list
  from (select org, year_start as ps, key,
               (array_agg(lobbyist_name order by period_start desc, lobbyist_name))[1] as name,
               {PAY} as amount, {PAY_LOW} as low, {PAY_HIGH} as high, bool_or(sub) as sub
        from w where key is not null group by 1, 2, 3) f
  group by 1, 2)
select s.org, :J, s.ps, (s.ps + interval '1 year - 1 day')::date, s.name, s.spend, :BASIS,
       s.income, s.expenses, l3.total, s.reports, s.filers, coalesce(b.n, 0),
       coalesce(i.issues, '{{}}'), coalesce(fl.list, '[]'::jsonb),
       s.spend_low, s.spend_high, s.no_amount
from st s
left join issues i on i.org = s.org and i.ps = s.ps
left join filers fl on fl.org = s.org and fl.ps = s.ps
left join bills b on b.org = s.org and b.ps = s.ps
left join r_l3 l3 on l3.org = s.org and l3.ys = s.ps
"""

# Every filing that names the bill, newest first: the bill pages link to each one.
FED_BILL_FILINGS = """
select u.client_org as org, m.bill_id, u.period_start as period_key, u.period_start, u.period_end,
       u.registrant_name as filer, 'lda-registrant-' || u.registrant_id as key,
       u.document_url as url, u.filing_uuid::text as fid
from r_us u join b_org b on b.org = u.client_org :US_BILLS"""
STATE_BILL_FILINGS = """
select f.org, f.bill_id, f.period_key, f.period_start, f.period_end, f.filer, f.key, f.url, f.fid
from r_state_bills f join b_org b on b.org = f.org"""
ORG_BILLS = """
insert into n_lobby_org_bills (org_id, bill_id, jurisdiction_id, first_period, last_period,
  last_period_end, periods, filing_count, filings)
select org, bill_id, :J, min(period_start), max(period_start), max(period_end),
       count(distinct period_key), count(*),
       jsonb_agg(jsonb_build_object('start', period_start, 'end', period_end,
         'filer', filer, 'key', key, 'url', url) order by period_start desc, filer, fid)
from (select distinct on (f.org, f.bill_id, f.fid) f.*
      from ({filings}) f
      order by f.org, f.bill_id, f.fid, f.period_start desc) f
group by org, bill_id
"""

# The positions stated on each bill, newest first, by `key` of the batch: one entry a position, with
# the words its reports used.
STATED = """
select {key}, bill_id, jsonb_agg(jsonb_build_object('position', position, 'words', words,
         'last', last, 'reports', reports) order by last desc, reports desc, position) as list
from (select t.{key}, t.bill_id, t.position, max(t.period_start) as last,
             count(distinct t.fid) as reports, array_agg(distinct t.words order by t.words desc)
               as words
      from r_stated t join {batch} b on b.{key} = t.{key} group by 1, 2, 3) t
group by 1, 2"""
ORG_STATED = f"""
update n_lobby_org_bills n set positions = s.list
from ({STATED.format(key="org", batch="b_org")}) s
where s.org = n.org_id and s.bill_id = n.bill_id
"""
FILER_STATED = f"""
update n_lobby_filer_summaries n set bills = x.list
from (select f.filer_key, jsonb_agg(case when s.list is null then e.item
               else e.item || jsonb_build_object('positions', s.list) end order by e.ord) as list
      from n_lobby_filer_summaries f
      cross join lateral jsonb_array_elements(f.bills) with ordinality e(item, ord)
      left join ({STATED.format(key="key", batch="b_filer")}) s
        on s.key = f.filer_key and s.bill_id = (e.item->>'billId')::uuid
      group by f.filer_key having bool_or(s.list is not null)) x
where x.filer_key = n.filer_key
"""

# This place's part of each summary: its issues and agencies (the top ones), a federal client's
# covered positions, and its newest filings.
TOP_LIST = f"""
insert into b_list
select org, '{{what}}', jsonb_agg({{item}} order by n desc, {{by}})
from (select t.*, row_number() over (partition by org order by n desc, {{by}}) as rk
      from ({{rows}}) t) t
where rk <= {TOP_ISSUES} group by org
"""
_ISSUES = {
    "what": "issues",
    "by": "code",
    "item": "jsonb_build_object('j', :ABBR, 'code', code, 'label', label, 'reports', n)",
}
_AGENCIES = {
    "what": "agencies",
    "by": "name",
    "item": "jsonb_build_object('j', :ABBR, 'name', name, 'reports', n)",
}
FED_LISTS = [
    TOP_LIST.format(
        **_ISSUES,
        rows="select u.client_org as org, a.issue_code as code, a.label,"
        " count(distinct u.filing_uuid) as n from r_us u join b_org b on b.org = u.client_org"
        " join r_us_act a on a.filing_uuid = u.filing_uuid group by 1, 2, 3",
    ),
    TOP_LIST.format(
        **_AGENCIES,
        rows="select u.client_org as org, g as name, count(distinct u.filing_uuid) as n"
        " from r_us u join b_org b on b.org = u.client_org"
        " join r_us_act a on a.filing_uuid = u.filing_uuid, unnest(a.entities) g group by 1, 2",
    ),
    """
    insert into b_list
    select org, 'positions', jsonb_agg(jsonb_build_object('key', key, 'name', name,
             'position', position, 'last', last) order by last desc, name, position, key)
    from (select t.*, row_number() over (partition by org order by last desc, name, position, key)
                 as rk
          from (select u.client_org as org, 'lda-lobbyist-' || l.lobbyist_id as key, nm.name,
                       l.covered_position as position, max(u.period_start) as last
                from r_us u join b_org b on b.org = u.client_org
                join core.lda_activity_lobbyists l on l.filing_uuid = u.filing_uuid
                join r_lob_names nm on nm.id = l.lobbyist_id
                where nullif(btrim(l.covered_position), '') is not null
                group by 1, 2, 3, 4) t) t
    where rk <= 50 group by org
    """,
]
STATE_LISTS = [
    TOP_LIST.format(
        **_ISSUES,
        rows="select w.org, s as code, s as label, count(distinct w.fid) as n"
        " from r_state w join b_org b on b.org = w.org, unnest(w.subjects) s group by 1, 2, 3",
    ),
    TOP_LIST.format(
        **_AGENCIES,
        rows="select w.org, g as name, count(distinct w.fid) as n"
        " from r_state w join b_org b on b.org = w.org, unnest(w.lobbied) g group by 1, 2",
    ),
]

# An organization's newest filings in one place, at most FILINGS_PER_ORG of them.
NEWEST = f"""
insert into b_filing
select org, ps, filer, url, item
from (select f.*, row_number() over (partition by org order by ps desc, filer, url, item::text)
               as rk
      from ({{rows}}) f) f
where rk <= {FILINGS_PER_ORG}
"""
FED_FILING_ROWS = """
select u.client_org as org, u.period_start as ps, u.registrant_name as filer,
       u.document_url as url,
       jsonb_build_object('j', :ABBR, 'start', u.period_start, 'end', u.period_end,
         'filer', u.registrant_name, 'key', 'lda-registrant-' || u.registrant_id,
         'amount', case when u.self_filed then u.expenses else u.income end,
         'url', u.document_url, 'form', u.filing_type, 'read', u.read) as item
from {rows} u join {orgs} b on b.org = u.client_org"""
STATE_FILING_ROWS = f"""
select org, ps, filer, url,
       jsonb_build_object('j', :ABBR, 'start', ps, 'end', pe, 'filer', filer, 'key', key,
         'amount', amount, 'url', url, 'form', case when :BASIS = 'pdc-l2' then 'L-2' end,
         'read', read) || {RANGE_ITEM.format(low="low", high="high")} as item
from (select w.org, w.period_start as ps, max(w.period_end) as pe, min(w.lobbyist_name) as filer,
             w.key, {SPEND} as amount, {SPEND_LOW} as low, {SPEND_HIGH} as high,
             min(w.source_url) as url, max(w.read) as read
      from {{rows}} w join {{orgs}} b on b.org = w.org
      group by w.org, w.period_start, w.key, w.fid) f"""

OLD_SUMMARIES = """
insert into b_old
select s.org_id, s.issues, s.agencies, s.positions, s.filings
from core.lobby_org_summaries s join b_org b on b.org = s.org_id
"""
# A summary keeps the newest filings of all places together, so an older one of another place may
# have been left out. It is needed again only when this place's rows no longer push it past the
# end: when fewer filings than the summary holds are known to come before the last one stored.
MORE = f"""
insert into b_more
select b.org from b_org b left join b_old o on o.org = b.org
where exists (select 1 from core.lobby_org_periods p
              where p.org_id = b.org and p.jurisdiction_id <> :J)
  and (o.org is null or (jsonb_array_length(o.filings) >= {FILINGS_PER_ORG} and
    (select count(*) from jsonb_array_elements(o.filings) e where e->>'j' <> :ABBR)
    + (select count(*) from b_filing f, lateral (select o.filings->-1 as l) c
       where f.org = b.org and (f.ps > (c.l->>'start')::date or (f.ps = (c.l->>'start')::date
         and (f.filer, f.url) <= (c.l->>'filer', c.l->>'url')))) < {FILINGS_PER_ORG}))
"""
# The other places' filings of those organizations, through the indexes on their org.
MORE_FED = """(
  select distinct on (f.registrant_id, f.client_id, f.filing_year, f.filing_period)
         cc.canon as client_org, f.period_start, f.period_end, r.name as registrant_name,
         f.registrant_id, f.document_url, f.filing_type, ro.fetched_at as read, f.income,
         f.expenses, (coalesce(c.self_select, false) or coalesce(cc.canon = rc.canon, false))
           as self_filed
  from (select n.id, n.canon from r_canon n join b_more m on m.org = n.canon) cc
  join core.lda_clients c on c.org_id = cc.id
  join core.lda_filings f on f.client_id = c.id and f.kind <> 'registration'
  join core.lda_registrants r on r.id = f.registrant_id
  left join r_canon rc on rc.id = r.org_id
  left join ingest.raw_objects ro on ro.id = f.raw_object_id
  order by f.registrant_id, f.client_id, f.filing_year, f.filing_period,
           f.posted_at desc, f.filing_uuid desc)"""
MORE_STATE = (
    "("
    + STATE_ROWS.format(
        emp="b_emp",
        only="r.org_id in (select n.id from r_canon n join b_more m on m.org = n.canon)",
    )
    + ")"
)

ORG_SUMMARIES = f"""
insert into n_lobby_org_summaries (org_id, name, jurisdictions, first_period, last_period,
  reports, bill_count, bill_counts, issues, agencies, positions, filings)
with p as (
  select p.org_id, (array_agg(p.name order by p.period_start desc, p.jurisdiction_id = :J desc))[1]
           as name,
         array_agg(distinct p.jurisdiction_id order by p.jurisdiction_id) as jurisdictions,
         min(p.period_start) as first_period, max(p.period_start) as last_period,
         sum(p.reports) as reports
  from core.lobby_org_periods p join b_org b on b.org = p.org_id group by p.org_id),
bc as (
  select org_id, sum(n) as n, jsonb_object_agg(abbr, n) as counts
  from (select o.org_id, j.abbr, count(*) as n
        from b_org b cross join lateral (
          select x.org_id, x.jurisdiction_id from core.lobby_org_bills x
          where x.org_id = b.org offset 0) o
        join core.jurisdictions j on j.id = o.jurisdiction_id group by 1, 2) c
  group by org_id),
lists as (
  select org, what, jsonb_agg(e order by e->>'j', ord) as list
  from (select l.org, l.what, x.e, x.ord
        from b_list l, jsonb_array_elements(l.list) with ordinality x(e, ord)
        where l.what <> 'positions'
        union all
        select o.org, k.what, x.e, x.ord
        from b_old o cross join lateral (values ('issues', o.issues), ('agencies', o.agencies))
               k(what, list), jsonb_array_elements(k.list) with ordinality x(e, ord)
        where x.e->>'j' <> :ABBR) t
  group by org, what),
fil as (
  select org, jsonb_agg(item order by ps desc, filer, url, item::text) as list
  from (select t.*, row_number() over (partition by org order by ps desc, filer, url, item::text)
                 as rk
        from (select org, ps, filer, url, item from b_filing
              union all
              select o.org, (e->>'start')::date, e->>'filer', e->>'url', e
              from b_old o, jsonb_array_elements(o.filings) e
              where e->>'j' <> :ABBR and not exists (select 1 from b_more m where m.org = o.org)
             ) t) t
  where rk <= {FILINGS_PER_ORG} group by org)
select p.org_id, p.name, p.jurisdictions, p.first_period, p.last_period, p.reports,
       coalesce(bc.n, 0), coalesce(bc.counts, '{{}}'::jsonb), coalesce(iss.list, '[]'::jsonb),
       coalesce(ag.list, '[]'::jsonb),
       coalesce(case when :FEDERAL then pos.list else o.positions end, '[]'::jsonb),
       coalesce(fil.list, '[]'::jsonb)
from p
left join b_old o on o.org = p.org_id
left join bc on bc.org_id = p.org_id
left join lists iss on iss.org = p.org_id and iss.what = 'issues'
left join lists ag on ag.org = p.org_id and ag.what = 'agencies'
left join b_list pos on pos.org = p.org_id and pos.what = 'positions'
left join fil on fil.org = p.org_id
"""

# --- lobbyists and firms ------------------------------------------------------------------------

# One row per filer, period, client and filing, then each bill a filing of theirs names.
FED_FILER_ROWS = [
    """
    insert into b_lob
    select l.lobbyist_id, l.filing_uuid, l.ordinal, l.covered_position
    from core.lda_activity_lobbyists l join b_filer b on b.lobbyist = l.lobbyist_id
    join r_us u on u.filing_uuid = l.filing_uuid
    """,
    "analyze b_lob",
    """
    insert into r_filer
    select 'lda-registrant-' || u.registrant_id, :J, u.period_start, u.period_end,
           u.registrant_name, u.period_start, u.client_org, u.client_name,
           case when u.self_filed then null else u.income end,
           case when u.self_filed then u.expenses end, u.sub, u.self_filed, null, null,
           u.filing_uuid::text
    from r_us u join b_filer b on b.registrant = u.registrant_id
    union all
    select 'lda-lobbyist-' || l.lobbyist_id, :J, u.period_start, u.period_end,
           nm.name, u.period_start, u.client_org, u.client_name, null::numeric, null::numeric,
           u.sub, u.self_filed, u.registrant_name, 'lda-registrant-' || u.registrant_id,
           u.filing_uuid::text
    from (select distinct lobbyist_id, filing_uuid from b_lob) l
    join r_us u on u.filing_uuid = l.filing_uuid
    join r_lob_names nm on nm.id = l.lobbyist_id
    """,
    """
    insert into r_filer_bills
    select 'lda-registrant-' || u.registrant_id, m.bill_id, u.period_start, u.filing_uuid::text
    from r_us u join b_filer b on b.registrant = u.registrant_id :US_BILLS
    where u.client_org is not null
    union
    select 'lda-lobbyist-' || l.lobbyist_id, m.bill_id, u.period_start, u.filing_uuid::text
    from b_lob l join r_us u on u.filing_uuid = l.filing_uuid
    join r_us_bills m on m.filing_uuid = l.filing_uuid and m.ordinal = l.ordinal
    """,
]
STATE_FILER_ROWS = [
    """
    insert into r_filer
    select w.key, :J, w.year_start, (w.year_start + interval '1 year - 1 day')::date,
           w.lobbyist_name, w.period_start, w.org, w.client_name, w.compensation, w.expenses,
           w.sub, w.own, null, null, w.fid, w.low, w.high
    from r_state w join b_filer b on b.key = w.key
    """,
    """
    insert into r_filer_bills
    select distinct f.key, f.bill_id, f.period_key, f.fid
    from r_state_bills f join b_filer b on b.key = f.key
    """,
]

_CLIENT = {"exact": "w.amount", "low": "w.low", "high": "w.high"}
CLIENT, CLIENT_LOW, CLIENT_HIGH = (s.format(**_CLIENT) for s in (EXACT_SUM, LOW_SUM, HIGH_SUM))
# Per filer, period and client first, then per filer and period, each count joined in from its own
# grouped pass.
FILER_PERIODS = f"""
insert into n_lobby_filer_periods (filer_key, jurisdiction_id, period_start, period_end,
  name, clients, compensation, expenses, reports, bills, client_list, compensation_low,
  compensation_high, reports_no_amount)
select c.key, min(c.j), c.ps, max(c.pe), (array_agg(c.name order by c.named_on desc, c.name))[1],
       count(*), min(fr.amount), sum(c.expenses), min(fr.n), coalesce(min(fb.n), 0),
       jsonb_agg(jsonb_build_object('orgId', c.org, 'name', c.client_name,
         'amount', c.amount, 'expenses', c.expenses, 'sub', c.sub, 'own', c.own,
         'via', c.via, 'viaKey', c.via_key) || {RANGE_ITEM.format(low="c.low", high="c.high")}
         order by coalesce(c.amount, c.low) desc nulls last, c.client_name, c.org),
       min(fr.low), min(fr.high),
       case when :BASIS = 'state-reports' then min(fr.no_amount) end
from (select key, j, ps, max(pe) as pe, max(name) as name, max(named_on) as named_on, org,
             client_name, {CLIENT} as amount, {CLIENT_LOW} as low, {CLIENT_HIGH} as high,
             sum(expenses) as expenses, bool_or(sub) as sub, bool_or(own) as own,
             min(via) as via, min(via_key) as via_key
      from r_filer w group by key, j, ps, org, client_name) c
join (select key, ps, count(distinct fid) as n, {CLIENT} as amount, {CLIENT_LOW} as low,
             {CLIENT_HIGH} as high, count(distinct fid) filter (where amount is null
               and low is null and expenses is null) as no_amount
      from r_filer w group by 1, 2) fr
  on fr.key = c.key and fr.ps = c.ps
left join (select key, ps, count(distinct bill_id) as n from r_filer_bills group by 1, 2) fb
  on fb.key = c.key and fb.ps = c.ps
group by c.key, c.ps
"""

FED_FILER_ISSUES = """
select 'lda-registrant-' || u.registrant_id as key, a.issue_code as code, a.label,
       count(distinct u.filing_uuid) as n
from r_us u join b_filer bf on bf.registrant = u.registrant_id
join r_us_act a on a.filing_uuid = u.filing_uuid
group by 1, 2, 3
union all
select 'lda-lobbyist-' || l.lobbyist_id, a.issue_code, coalesce(ic.label, a.issue_code),
       count(distinct l.filing_uuid)
from b_lob l
join core.lda_activities a on a.filing_uuid = l.filing_uuid and a.ordinal = l.ordinal
left join core.lda_issue_codes ic on ic.code = a.issue_code
group by 1, 2, 3"""
STATE_FILER_ISSUES = """
select w.key, s as code, s as label, count(distinct w.fid) as n
from r_state w join b_filer bf on bf.key = w.key, unnest(w.subjects) s
group by 1, 2, 3"""
FILER_SUMMARIES = f"""
insert into n_lobby_filer_summaries (filer_key, jurisdiction_id, name, first_period,
  last_period, reports, bill_count, bills, issues, positions)
with p as (
  select filer_key, min(jurisdiction_id) as j,
         (array_agg(name order by period_start desc))[1] as name,
         min(period_start) as first_period, max(period_start) as last_period,
         sum(reports) as reports
  from n_lobby_filer_periods group by filer_key),
b as (
  select key, count(*) as n,
         jsonb_agg(jsonb_build_object('billId', bill_id, 'last', last, 'reports', reports)
                   order by last desc, bill_id) filter (where rk <= {BILLS_PER_FILER}) as list
  from (select key, bill_id, max(ps) as last, count(distinct fid) as reports,
               row_number() over (partition by key order by max(ps) desc, bill_id) as rk
        from r_filer_bills group by key, bill_id) bb
  group by key),
iss as (
  select key, jsonb_agg(jsonb_build_object('code', code, 'label', label, 'reports', n)
           order by n desc, code) as list
  from (select t.*, row_number() over (partition by key order by n desc, code) as rk
        from ({{issues}}) t) t
  where rk <= {TOP_ISSUES} group by key),
pos as (
  select 'lda-lobbyist-' || l.lobbyist_id as key,
         jsonb_agg(distinct btrim(l.position)) as list
  from b_lob l where nullif(btrim(l.position), '') is not null group by 1)
select p.filer_key, p.j, p.name, p.first_period, p.last_period, p.reports,
       coalesce(b.n, 0), coalesce(b.list, '[]'::jsonb), coalesce(iss.list, '[]'::jsonb),
       coalesce(pos.list, '[]'::jsonb)
from p
left join b on b.key = p.filer_key
left join iss on iss.key = p.filer_key
left join pos on pos.key = p.filer_key
"""

# --- bills ---------------------------------------------------------------------------------------

# What a bill's connections show of its lobbying, counted and ordered as the page's own queries did
# before K-976 (kept in test_k976_bill_summaries.py): organizations by filings, then the newest
# period; firms by the filings that name the bill; and federal individual lobbyists by reports,
# each report's newest filing only (r_us). A bill belongs to one place.
BILL_ITEM = """jsonb_agg(jsonb_build_object('key', key, 'name', name, 'reports', n, 'start', start,
             'url', url) order by rk)"""
BILL_SUMMARIES = f"""
insert into n_lobby_bill_summaries (bill_id, jurisdiction_id, orgs, firms, lobbyists, top_orgs,
  top_firms, top_lobbyists)
with x as (
  select o.* from b_bill b cross join lateral (
    select l.bill_id, l.org_id, l.last_period, l.filing_count, l.filings, l.positions
    from core.lobby_org_bills l where l.bill_id = b.bill offset 0) o),
ranked as (
  select bill_id, org_id, last_period, filing_count, filings->0 as newest, positions,
         row_number() over (partition by bill_id
                            order by filing_count desc, last_period desc, org_id) as rk
  from x),
orgs as (
  select r.bill_id, max(r.rk) as n,
         jsonb_agg(jsonb_build_object('orgId', r.org_id, 'name', o.canon_name,
           'filings', r.filing_count, 'last', r.last_period, 'start', r.newest->'start',
           'filer', r.newest->'filer', 'url', r.newest->'url')
           || case when r.positions = '[]'::jsonb then jsonb_build_object()
                   else jsonb_build_object('positions', r.positions) end order by r.rk)
           filter (where o.id is not null) as list
  from ranked r left join r_canon o on o.id = r.org_id and r.rk <= {BILL_TOP_ORGS}
  group by r.bill_id),
k as (
  select x.bill_id, f->>'key' as key, min(f->>'filer') as name, count(*) as n,
         max(f->>'start') as start,
         (array_agg(f->>'url' order by f->>'start' desc nulls last, f->>'url' desc nulls last))[1]
           as url
  from x cross join lateral jsonb_array_elements(x.filings) f
  where f->>'key' is not null group by 1, 2),
firms as (
  select bill_id, count(*) as n, {BILL_ITEM} filter (where rk <= {BILL_TOP_FILERS}) as list
  from (select k.*, row_number() over (partition by bill_id
                      order by n desc, start desc nulls last, key) as rk from k) k
  group by bill_id),
lobbyists as (
  select bill_id, count(*) as n, {BILL_ITEM} filter (where rk <= {BILL_TOP_FILERS}) as list
  from (select l.*, row_number() over (partition by bill_id
                      order by n desc, start desc nulls last, key) as rk from ({{lobbyists}}) l) l
  group by bill_id)
select b.bill, :J, coalesce(o.n, 0), coalesce(f.n, 0), coalesce(l.n, 0),
       coalesce(o.list, '[]'::jsonb), coalesce(f.list, '[]'::jsonb), coalesce(l.list, '[]'::jsonb)
from b_bill b
left join orgs o on o.bill_id = b.bill
left join firms f on f.bill_id = b.bill
left join lobbyists l on l.bill_id = b.bill
where o.n > 0 or l.n > 0
"""
FED_BILL_LOBBYISTS = """
select a.bill_id, 'lda-lobbyist-' || a.lobbyist_id as key, nm.name, a.n, a.start, a.url
from (select m.bill_id, l.lobbyist_id, count(distinct u.filing_uuid) as n,
             max(u.period_start)::text as start,
             (array_agg(u.document_url order by m.posted_at desc, u.filing_uuid desc))[1] as url
      from b_bill b
      join r_bill_in m on m.bill_id = b.bill
      join r_us u on u.filing_uuid = m.filing_uuid
      cross join lateral unnest(m.lobbyists) l(lobbyist_id)
      group by 1, 2) a
join r_lob_names nm on nm.id = a.lobbyist_id"""
NO_LOBBYISTS = """
select null::uuid as bill_id, null::text as key, null::text as name, null::bigint as n,
       null::text as start, null::text as url where false"""

# --- jurisdictions, last: one grouped pass over the periods to rebuild, and the org rows --------

# Federal totals: each spender once, by the same rule as its own row; each quarter against the
# one before it, from the org rows.
FED_TOTALS = """
insert into n_lobby_jurisdiction_periods (jurisdiction_id, period_start, period_end, spend,
  reports, orgs, filers, bills, issues, changes)
with u as (select u.* from r_us u where u.period_start in (select ps from b_period)),
s as (
  select coalesce(client_org::text, 'c' || client_id) as spender, client_org, period_start,
         max(period_end) as pe, count(*) as reports,
         sum(expenses) filter (where self_filed and not no_activity) as own,
         sum(income) filter (where not self_filed and not sub) as firms
  from u group by 1, 2, 3),
t as (
  select period_start as ps, max(pe) as pe, sum(coalesce(own, firms)) as spend,
         sum(reports) as reports, count(distinct client_org) as orgs
  from s group by 1),
f as (select period_start as ps, count(distinct registrant_id) as n from u group by 1),
b as (
  select u.period_start as ps, count(distinct m.bill_id) as n
  from u :US_BILLS where u.client_org is not null group by 1),
i as (
  select ps, jsonb_agg(jsonb_build_object('code', code, 'label', label, 'reports', n, 'orgs', orgs)
           order by n desc, code) as list
  from (select x.*, row_number() over (partition by ps order by n desc, code) as rk
        from (select u.period_start as ps, a.issue_code as code, a.label,
                     count(distinct u.filing_uuid) as n, count(distinct u.client_org) as orgs
              from u join r_us_act a on a.filing_uuid = u.filing_uuid
              group by 1, 2, 3) x) x
  where rk <= 15 group by ps),
o as (
  select org_id, period_start, name, spend from core.lobby_org_periods
  where jurisdiction_id = :J and period_start in (
    select ps from b_period union select (ps - interval '3 months')::date from b_period)),
c as (
  select ps, jsonb_agg(jsonb_build_object('orgId', org_id, 'name', name, 'now', now_spend,
           'before', before_spend) order by rk) as list
  from (select d.*, row_number() over (partition by ps order by abs(
                 coalesce(now_spend, 0) - coalesce(before_spend, 0)) desc, name, org_id) as rk
        from (select coalesce(a.period_start,
                              (b.period_start + interval '3 months')::date) as ps,
                     coalesce(a.org_id, b.org_id) as org_id,
                     coalesce(a.name, b.name) as name,
                     a.spend as now_spend, b.spend as before_spend
              from o a full join o b on b.org_id = a.org_id
               and b.period_start = (a.period_start - interval '3 months')::date
              where coalesce(a.spend, 0) <> coalesce(b.spend, 0)) d) r
  where rk <= 10 group by ps)
select :J, t.ps, t.pe, t.spend, t.reports, t.orgs, coalesce(f.n, 0), coalesce(b.n, 0),
       coalesce(i.list, '[]'::jsonb),
       jsonb_build_object('basis', 'quarter', 'through', t.pe,
                          'rows', coalesce(c.list, '[]'::jsonb))
from t
left join f on f.ps = t.ps
left join b on b.ps = t.ps
left join i on i.ps = t.ps
left join c on c.ps = t.ps
"""

# A state, by calendar year: the year so far against the same months of the year before. Where
# filers' periods differ in length, a report counts in the month it ends, and the comparison stops
# at the last month that every length of period has reached, so that a half year never stands
# against two months.
STATE_TOTALS = f"""
insert into n_lobby_jurisdiction_periods (jurisdiction_id, period_start, period_end, spend,
  reports, orgs, filers, bills, issues, changes, spend_low, spend_high, reports_no_amount)
with w as (select w.* from r_state w where w.year_start in (select ps from b_period)),
ends as (
  select ps, min(last) as through
  from (select year_start as ps, age(period_end + 1, period_start) as length,
               max(period_end) as last from w where :SPLIT group by 1, 2) x group by 1),
t as (
  select year_start as ps, {SPEND} as spend, {SPEND_LOW} as spend_low,
         {SPEND_HIGH} as spend_high, {NO_AMOUNT} as no_amount, count(distinct fid) as reports,
         count(distinct org) as orgs, count(distinct key) as filers,
         coalesce((select e.through from ends e where e.ps = year_start),
                  (date_trunc('month', max(period_start)) + interval '1 month - 1 day')::date)
           as through
  from w group by 1),
b as (
  select f.period_key as ps, count(distinct f.bill_id) as n
  from r_state_bills f where f.period_key in (select ps from b_period) group by 1),
i as (
  select ps, jsonb_agg(jsonb_build_object('code', code, 'label', label, 'reports', n, 'orgs', orgs)
           order by n desc, code) as list
  from (select x.*, row_number() over (partition by ps order by n desc, code) as rk
        from (select w.year_start as ps, s as code, s as label, count(distinct w.fid) as n,
                     count(distinct w.org) as orgs
              from w, unnest(w.subjects) s group by 1, 2, 3) x) x
  where rk <= 15 group by ps),
m as (
  select org, date_trunc('month', case when :SPLIT then period_end else period_start end)::date
           as m, min(client_name) as name,
         sum(counted) as spend
  from r_state where org is not null and year_start in (
    select ps from b_period union select (ps - interval '1 year')::date from b_period)
  group by 1, 2),
c as (
  select ys, jsonb_agg(jsonb_build_object('orgId', org, 'name', name, 'now', now_spend,
           'before', before_spend) order by rk) as list
  from (select d.*, row_number() over (partition by ys order by abs(
                 coalesce(now_spend, 0) - coalesce(before_spend, 0)) desc, name, org) as rk
        from (select t.ps as ys, m.org, min(m.name) as name,
                     sum(m.spend) filter (where m.m >= t.ps) as now_spend,
                     sum(m.spend) filter (where m.m < t.ps) as before_spend
              from t join m on (m.m >= t.ps and m.m <= t.through)
                    or (m.m >= (t.ps - interval '1 year')::date
                        and m.m <= (t.through - interval '1 year')::date)
              group by t.ps, m.org) d
        where coalesce(now_spend, 0) <> coalesce(before_spend, 0)
          and (not :BOTH_YEARS or (now_spend is not null and before_spend is not null))) r
  where rk <= 10 group by ys)
select :J, t.ps, (t.ps + interval '1 year - 1 day')::date, t.spend, t.reports, t.orgs,
       t.filers, coalesce(b.n, 0), coalesce(i.list, '[]'::jsonb),
       jsonb_build_object('basis', 'year-to-date', 'through', t.through,
                          'rows', coalesce(c.list, '[]'::jsonb)),
       t.spend_low, t.spend_high, t.no_amount
from t
left join b on b.ps = t.ps
left join i on i.ps = t.ps
left join c on c.ys = t.ps
"""


class _Timed:
    """A cursor that times each statement: the seconds of each phase and the slowest statement
    go into the run's counts and its log line."""

    def __init__(self, cur: Any) -> None:
        self.cur = cur
        self.phase = "start"
        self.phases: dict[str, float] = {}
        self.slowest = (0.0, "")

    def execute(self, sql: str, args: Any = ()) -> None:
        started = time.monotonic()
        if args:
            self.cur.execute(sql, args)
        else:
            self.cur.execute(sql)
        took = time.monotonic() - started
        self.phases[self.phase] = self.phases.get(self.phase, 0.0) + took
        if took > self.slowest[0]:
            self.slowest = (took, f"{self.phase}: {' '.join(sql.split())[:70]}")

    def fetchone(self) -> Any:
        return self.cur.fetchone()

    def fetchall(self) -> Any:
        return self.cur.fetchall()


_COLUMNS: dict[str, list[str]] = {}


def _columns(cur: Any, table: str) -> list[str]:
    """A rollup table's columns, read once per process."""
    if table in _COLUMNS:
        return _COLUMNS[table]
    cur.execute(
        "select column_name from information_schema.columns where table_schema = 'core'"
        " and table_name = %s order by ordinal_position",
        (table,),
    )
    _COLUMNS[table] = [str(r[0]) for r in cur.fetchall()]
    return _COLUMNS[table]


def _sync(cur: Any, table: str, batch: str, column: str, key: str, place: Place | None) -> int:
    """Make core.<table> equal n_<table> for the batch's keys (`batch`.`key`, its `column`), in one
    place or in all, writing only the rows that differ, in one statement. Returns the rows
    inserted, changed or deleted.

    The stored rows are found key by key through the index: `offset 0` keeps the planner from
    turning that into a scan of the whole table, and `|| ''` from starting at the place, which
    seems to have no rows while it is too new for the statistics."""
    keys = TABLES[table]
    cols = _columns(cur, table)
    rest = [c for c in cols if c not in keys]
    names = ", ".join(cols)
    sets = ", ".join(f"{c} = excluded.{c}" for c in rest)
    old = ", ".join(f"core.{table}.{c}" for c in rest)
    new = ", ".join(f"excluded.{c}" for c in rest)
    here = "" if place is None else place.sql(" and t.jurisdiction_id || '' = :J")
    cur.execute(
        f"with gone as (delete from core.{table} where ctid = any(array("
        f"   select x.ctid from {batch} b cross join lateral ("
        f"     select t.ctid, {', '.join(f't.{k}' for k in keys)} from core.{table} t"
        f"     where t.{column} = b.{key}{here} offset 0) x"
        f"   where not exists (select 1 from n_{table} n"
        f"     where {' and '.join(f'n.{k} = x.{k}' for k in keys)}))) returning 1),"
        f" put as (insert into core.{table} ({names}) select {names} from n_{table}"
        f"   on conflict ({', '.join(keys)}) do update set {sets}"
        f"   where ({old}) is distinct from ({new}) returning 1)"
        " select (select count(*) from gone) + (select count(*) from put)"
    )
    return int(cur.fetchone()[0])


def _save_digests(cur: Any, place: Place, kind: str, keys: str) -> int:
    """Write the digests of `keys`, a select of (key, digest): one with no input left goes."""
    cur.execute(
        place.sql(
            f"with b as materialized ({keys}),"
            " gone as (delete from core.lobby_rollup_digests where ctid = any(array("
            "   select x.ctid from b cross join lateral ("
            "     select d.ctid from core.lobby_rollup_digests d where d.jurisdiction_id = :J"
            f"      and d.kind = '{kind}' and d.key = b.key offset 0) x"
            "   where b.digest is null)) returning 1),"
            " put as (insert into core.lobby_rollup_digests (jurisdiction_id, kind, key, digest)"
            f"   select :J, '{kind}', b.key, b.digest from b where b.digest is not null"
            "   on conflict (jurisdiction_id, kind, key) do update set digest = excluded.digest"
            "   where core.lobby_rollup_digests.digest is distinct from excluded.digest"
            "   returning 1)"
            " select (select count(*) from gone) + (select count(*) from put)"
        )
    )
    return int(cur.fetchone()[0])


def _batch_done(kind: str, number: int) -> None:
    """Called after each committed batch. Tests replace it to stop a run half way."""


def _org_batch(cur: Any, place: Place, batch: int) -> int:
    cur.execute(
        "insert into b_org (org, digest) select key::uuid, digest from r_todo"
        " where kind = 'org' and batch = %s",
        (batch,),
    )
    cur.execute("analyze b_org")
    fed = place.federal
    cur.execute(place.sql(FED_ORG_PERIODS if fed else STATE_ORG_PERIODS))
    cur.execute(
        place.sql(ORG_BILLS.format(filings=FED_BILL_FILINGS if fed else STATE_BILL_FILINGS))
    )
    if place.basis == "state-reports":
        cur.execute(ORG_STATED)
    written = sum(
        _sync(cur, t, "b_org", "org_id", "org", place)
        for t in ("lobby_org_periods", "lobby_org_bills")
    )
    # The summary: every place's stored rows, just written, and this place's new part.
    cur.execute(OLD_SUMMARIES)
    for sql in FED_LISTS if fed else STATE_LISTS:
        cur.execute(place.sql(sql))
    source, form = ("r_us", FED_FILING_ROWS) if fed else ("r_state", STATE_FILING_ROWS)
    cur.execute(place.sql(NEWEST.format(rows=form.format(rows=source, orgs="b_org"))))
    cur.execute(place.sql(MORE))
    cur.execute("select count(*) from b_more")
    if int(cur.fetchone()[0]):
        cur.execute("analyze b_more")
        others = [p for p in (place.federal_place, *place.states) if p is not None]
        for other in others:
            if other.jurisdiction == place.jurisdiction:
                continue
            source, form = (
                (MORE_FED, FED_FILING_ROWS) if other.federal else (MORE_STATE, STATE_FILING_ROWS)
            )
            if not other.federal:
                cur.execute("delete from b_emp")
                cur.execute(other.sql("insert into b_emp" + EMPLOYMENTS))
                cur.execute("analyze b_emp")
            cur.execute(other.sql(NEWEST.format(rows=form.format(rows=source, orgs="b_more"))))
    cur.execute(place.sql(ORG_SUMMARIES))
    written += _sync(cur, "lobby_org_summaries", "b_org", "org_id", "org", None)
    return written + _save_digests(cur, place, "org", "select org::text as key, digest from b_org")


def _filer_batch(cur: Any, place: Place, batch: int) -> int:
    cur.execute(
        "insert into b_filer (key, registrant, lobbyist, digest)"
        " select key,"
        "  case when key like 'lda-registrant-%%' then substr(key, 16)::bigint end,"
        "  case when key like 'lda-lobbyist-%%' then substr(key, 14)::bigint end, digest"
        " from r_todo where kind = 'filer' and batch = %s",
        (batch,),
    )
    cur.execute("analyze b_filer")
    for sql in FED_FILER_ROWS if place.federal else STATE_FILER_ROWS:
        cur.execute(place.sql(sql))
    cur.execute("analyze r_filer_bills")
    cur.execute(place.sql(FILER_PERIODS))
    issues = FED_FILER_ISSUES if place.federal else STATE_FILER_ISSUES
    cur.execute(place.sql(FILER_SUMMARIES.format(issues=issues)))
    if place.basis == "state-reports":
        cur.execute(FILER_STATED)
    written = sum(_sync(cur, t, "b_filer", "filer_key", "key", place) for t in FILER_TABLES)
    return written + _save_digests(cur, place, "filer", "select key, digest from b_filer")


def _bill_batch(cur: Any, place: Place, batch: int) -> int:
    cur.execute(
        "insert into b_bill (bill, digest) select key::uuid, digest from r_todo"
        " where kind = 'bill' and batch = %s",
        (batch,),
    )
    cur.execute("analyze b_bill")
    lobbyists = FED_BILL_LOBBYISTS if place.federal else NO_LOBBYISTS
    cur.execute(place.sql(BILL_SUMMARIES.format(lobbyists=lobbyists)))
    written = _sync(cur, "lobby_bill_summaries", "b_bill", "bill_id", "bill", place)
    return written + _save_digests(
        cur, place, "bill", "select bill::text as key, digest from b_bill"
    )


def _totals(cur: Any, place: Place) -> int:
    """The totals of the periods in b_period, from the rows copied and the org rows just written."""
    cur.execute("select count(*) from b_period")
    if not int(cur.fetchone()[0]):
        return 0
    cur.execute(place.sql(FED_TOTALS if place.federal else STATE_TOTALS))
    written = _sync(cur, "lobby_jurisdiction_periods", "b_period", "period_start", "ps", place)
    return written + _save_digests(
        cur,
        place,
        "period",
        "select p.ps::text as key, d.digest from b_period p"
        " left join r_digest d on d.kind = 'period' and d.key = p.ps::text",
    )


def _drop_temp(cur: Any) -> None:
    cur.execute("drop view if exists " + ", ".join(TEMP_VIEWS))
    cur.execute("drop table if exists " + ", ".join(TEMP))


def _limits(conn: Any) -> None:
    """This session's own limits. temp_buffers counts only before the session's first temp
    table, so it is set first, and left alone when it cannot change any more."""
    cur = conn.cursor()
    cur.execute("show temp_buffers")
    if cur.fetchone()[0] != TEMP_BUFFERS:
        try:
            cur.execute(f"set temp_buffers = '{TEMP_BUFFERS}'")
            conn.commit()
        except Exception:  # noqa: BLE001 - this session already used a temp table
            conn.rollback()
    for name, value in LIMITS.items():
        cur.execute(f"set {name} = '{value}'")
    conn.commit()


def _reset(conn: Any) -> None:
    cur = conn.cursor()
    for name in LIMITS:
        cur.execute(f"reset {name}")
    conn.commit()


def refresh(
    conn: Any, *, force: bool = False, min_hours: int = 0, place: str | None = None,
    finished: list[str] | None = None,
) -> dict[str, Any] | None:  # fmt: skip
    """Update the rollup rows of every key whose inputs changed, one place after another, and each
    place's read time. `conn` must keep session state between transactions (a direct or
    session-pooled connection): `refresh_quietly` opens one. Returns the run's counts, or None
    when nothing had changed (only the read times moved) or another rollup is running.

    With `place` (a jurisdiction id) only that place is refreshed, then any state with a finished
    load no rollup has read: its own call found this rollup, or an earlier one, running. A call
    refused by a running rollup so loses nothing: that rollup takes the place before it ends, or
    the next load of any source does (the federal one runs hourly). A place registered no more
    has its rows removed by any call.

    With `min_hours`, a place checked less than that ago is left alone, its read time too, so a
    page never claims data its rollup lacks. A source that no finished run has rolled up yet does
    not wait, nor does one whose bill summaries or periods no finished run has built (a new
    BILL_VERSION or PERIOD_VERSION fills them at the next load), unless its last MAX_TRIES runs
    all stopped before the end: then one more is tried each `min_hours`, not one with every hourly
    load."""
    started = time.monotonic()
    if getattr(conn, "transaction_pooled", False) is True:
        raise RuntimeError("the lobbying rollup needs a session connection, not the 6543 pooler")
    if getattr(conn, "_in_transaction", True):  # the caller's open work is its own: keep it
        conn.commit()
    _limits(conn)
    cur = conn.cursor()
    cur.execute("select pg_try_advisory_lock(%s)", (LOCK,))
    locked = bool(cur.fetchone()[0])
    conn.commit()
    if not locked:
        print("lobbying rollups: another rollup is running; this one stops", flush=True)
        _reset(conn)
        return None
    try:
        return _refresh(
            conn, force=force, min_hours=min_hours, only=place, started=started, finished=finished
        )
    finally:
        try:
            conn.rollback()
            cur = conn.cursor()
            _drop_temp(cur)
            cur.execute("select pg_advisory_unlock(%s)", (LOCK,))
            conn.commit()
            _reset(conn)
        except Exception as err:  # noqa: BLE001 - a lost connection drops its lock and tables
            print(f"lobbying rollups: cleanup failed: {err}", file=sys.stderr)


def _refresh(
    conn: Any, *, force: bool, min_hours: int, only: str | None, started: float,
    finished: list[str] | None,
) -> dict[str, Any] | None:  # fmt: skip
    cur = _Timed(conn.cursor())
    counts: dict[str, Any] = {
        "keys": 0, "orgs_recomputed": 0, "filers_recomputed": 0, "bills_recomputed": 0,
        "batches": 0, "rows_written": 0,
    }  # fmt: skip
    moved: list[str] = []
    done: set[str] = set()
    failed: list[Exception] = []

    def take(places: list[Place]) -> None:
        for place in places:
            done.add(place.jurisdiction)
            if not _due(cur, place, 0 if force else min_hours):
                conn.commit()
                continue
            try:
                if _refresh_place(conn, cur, place, counts, force=force):
                    moved.append(place.abbr)
                if finished is not None:
                    finished.append(place.jurisdiction)
            except Exception as err:  # noqa: BLE001 - the other places still go; raised below
                conn.rollback()
                failed.append(err)

    places = _places(cur)
    conn.commit()
    take([p for p in places if only in (None, p.jurisdiction) or not p.registered])
    while only is not None:
        cur.execute(BEHIND_SQL)
        behind = {str(r[0]) for r in cur.fetchall()} - done
        places = _places(cur)
        conn.commit()
        if not behind:
            break
        take([p for p in places if p.jurisdiction in behind])
    if failed:
        raise RuntimeError("; ".join(str(e) for e in failed)) from failed[0]
    if not moved:
        return None
    # The places not opened: every key of theirs is as it was.
    cur.execute(
        "select coalesce(sum((cursor->>'keys')::int), 0) from ingest.cursors"
        " where adapter = %s and jurisdiction_id <> '' and cursor ? 'keys'",
        (ADAPTER,),
    )
    counts["keys"] = max(int(cur.fetchone()[0]), counts["keys"])
    conn.commit()
    counts.update(
        sources_moved=",".join(moved),
        phases={k: round(v, 1) for k, v in cur.phases.items()},
        slowest=f"{cur.slowest[0]:.1f}s {cur.slowest[1]}",
        keys_skipped=counts["keys"] - counts["orgs_recomputed"] - counts["filers_recomputed"],
        seconds=round(time.monotonic() - started, 1),
    )
    return counts


def _due(cur: Any, place: Place, min_hours: int) -> bool:
    if not min_hours or not place.registered:
        return True
    cur.execute(
        "select coalesce(c.cursor ? 'print' and c.cursor->>'bills' = %s"
        "   and c.cursor->>'periods' = %s, false)"
        "   and c.updated_at > now() - make_interval(hours => %s),"
        " coalesce((c.cursor->>'tries')::int, 0) >= %s"
        "   and (c.cursor->>'tried')::timestamptz > now() - make_interval(hours => %s)"
        " from ingest.cursors c where c.adapter = %s and c.jurisdiction_id = %s",
        (BILL_VERSION, PERIOD_VERSION, min_hours, MAX_TRIES, min_hours)
        + (ADAPTER, place.jurisdiction),
    )
    row = cur.fetchone()
    if row is None:
        return True
    if row[1]:
        print(
            f"lobbying rollups: {place.abbr}: {MAX_TRIES} runs stopped early; waiting", flush=True
        )
    return not row[0] and not row[1]


def _cursor(print_: str, keys: int) -> str:
    """What a finished run leaves in the place's cursor row."""
    return json.dumps(
        {"print": print_, "keys": keys, "bills": BILL_VERSION, "periods": PERIOD_VERSION}
    )


def _refresh_place(
    conn: Any, cur: _Timed, place: Place, counts: dict[str, Any], *, force: bool
) -> bool:
    """Bring one place's rows up to date. Returns whether anything it reads had moved."""
    cur.phase = f"{place.abbr} check"
    where = (ADAPTER, place.jurisdiction)
    # Count this try: finishing clears it. A new row starts as never checked, so a failed first
    # run waits for no MIN_HOURS.
    cur.execute(
        "insert into ingest.cursors as c (adapter, jurisdiction_id, cursor, updated_at)"
        " values (%s, %s, jsonb_build_object('tries', 1, 'tried', now()), '-infinity')"
        " on conflict (adapter, jurisdiction_id) do update set cursor = (c.cursor - 'gone') ||"
        " jsonb_build_object('tries', coalesce((c.cursor->>'tries')::int, 0) + 1,"
        " 'tried', now())",
        where,
    )
    conn.commit()

    # One snapshot for the fingerprint and every row copied, so the digests describe exactly
    # the rows the batches roll up.
    cur.execute("set transaction isolation level repeatable read")
    cur.execute(READ_AT_SQL, (place.adapter,))
    read = cur.fetchone()[0]
    print_ = fingerprint(cur, place)
    cur.execute(
        "select cursor from ingest.cursors where adapter = %s and jurisdiction_id = %s", where
    )
    row = cur.fetchone()
    stored = (json.loads(row[0]) if isinstance(row[0], str) else row[0]) if row else {}
    if not force and stored.get("print") == print_ and not stored.get("pending"):
        _save_read_time(cur, place, read)
        cur.execute(
            "update ingest.cursors set cursor = %s::jsonb, updated_at = now()"
            " where adapter = %s and jurisdiction_id = %s",
            (_cursor(print_, stored.get("keys", 0)), *where),
        )
        conn.commit()
        return False
    full = force or "print" not in stored or not place.registered
    _drop_temp(cur)
    cur.phase = f"{place.abbr} base"
    for sql in ORGS + (FED_BASE if place.federal else STATE_BASE + STATE_STATED + STATE_LABELS):
        cur.execute(place.sql(sql))
    cur.phase = f"{place.abbr} digests"
    cur.execute(PARTS.format(name="r_parts"))
    parts = (
        FED_PARTS + FED_BILL_PARTS
        if place.federal
        else _state_parts("r_parts", "r_state") + STATE_BILL_PARTS + STATED_PARTS
    )
    for sql in parts + DIGESTS:
        cur.execute(place.sql(sql))
    if place.federal and place.registered:
        _carry_over(cur, place)
    conn.commit()
    # By hash whatever the statistics say of this place's digests, which may be new.
    cur.execute("set local enable_nestloop = off")
    cur.execute(
        place.sql(
            TODO.replace(":FORCE", "true" if force else "false")
            .replace(":FULL", "true" if full else "false")
            .replace(":BATCH", str(BATCH))
        )
    )
    cur.execute("set local enable_nestloop = on")
    cur.execute("create index on r_todo (kind, batch)")
    cur.execute(
        place.sql(
            PERIODS.replace(":FORCE", "true" if force else "false").replace(
                ":STEP", "'3 months'" if place.federal else "'1 year'"
            )
        )
    )
    for sql in BATCH_TABLES:
        cur.execute(sql)
    cur.execute("select kind, count(*), coalesce(max(batch) + 1, 0) from r_todo group by kind")
    todo = {str(k): (int(n), int(b)) for k, n, b in cur.fetchall()}
    cur.execute("select count(*) from r_digest where kind in ('org', 'filer')")
    keys = int(cur.fetchone()[0])
    if todo:
        cur.execute(
            "update ingest.cursors set cursor = cursor || '{\"pending\": true}'"
            " where adapter = %s and jurisdiction_id = %s",
            where,
        )
    if todo.get("org", (0, 0))[1] > 1:
        cur.execute(place.sql(UPDATING))
    conn.commit()

    for kind, run in (("org", _org_batch), ("filer", _filer_batch), ("bill", _bill_batch)):
        n, count = todo.get(kind, (0, 0))
        counts[f"{kind}s_recomputed"] += n
        if kind == "org" and count == 0:
            # A state row with neither an org nor a filer still moves its period.
            cur.phase = f"{place.abbr} totals"
            counts["rows_written"] += _totals(cur, place)
            conn.commit()
        for number in range(count):
            cur.phase = f"{place.abbr} {kind}s"
            try:
                counts["rows_written"] += run(cur, place, number)
                if kind == "org" and number == count - 1:
                    cur.phase = f"{place.abbr} totals"
                    counts["rows_written"] += _totals(cur, place)
                conn.commit()
            except Exception as err:
                conn.rollback()
                raise RuntimeError(
                    f"{place.abbr}: {kind} batch {number + 1} of {count} failed:"
                    f" {type(err).__name__}: {err}"
                ) from err
            counts["batches"] += 1
            _batch_done(kind, number)

    cur.phase = f"{place.abbr} totals"
    if place.registered:
        _save_read_time(cur, place, read)
        cur.execute(
            "update ingest.cursors set cursor = %s::jsonb, updated_at = now()"
            " where adapter = %s and jurisdiction_id = %s",
            (_cursor(print_, keys), *where),
        )
    else:
        cur.execute(  # the normalizer may not delete a cursor
            "update ingest.cursors set cursor = '{\"gone\": true}', updated_at = now()"
            " where adapter = %s and jurisdiction_id = %s",
            where,
        )
    conn.commit()
    counts["keys"] += keys
    if full:
        for table in TABLES:
            cur.execute(f"select count(*) from core.{table}")
            counts[table] = int(cur.fetchone()[0])
        conn.commit()
    return True


def _state_parts(parts: str, rows: str) -> list[str]:
    return [sql.format(parts=parts, rows=rows) for sql in STATE_PARTS]


def _carry_over(cur: Any, place: Place) -> None:
    """Once, in the first federal run after K-959: keep the digests stored before it."""
    cur.execute(
        "select exists (select 1 from core.lobby_rollup_digests where jurisdiction_id = '')"
    )
    if not cur.fetchone()[0]:
        return
    cur.execute(
        "select cursor->'prints' from ingest.cursors where adapter = %s and jurisdiction_id = ''",
        (ADAPTER,),
    )
    row = cur.fetchone()
    prints = (json.loads(row[0]) if isinstance(row[0], str) else row[0]) if row else None
    cur.execute(PARTS.format(name="r_old"))
    for state in place.states:
        if prints is None or state.jurisdiction not in prints:
            continue
        for sql in STATE_BASE + _state_parts("r_old", "r_state_old"):
            cur.execute(state.sql(sql))
        cur.execute("drop view r_state_old")
        cur.execute("drop table r_emp, r_state, r_l3, r_state_bills")
    for sql in CARRY_OVER:
        cur.execute(place.sql(sql))
    cur.execute(
        "update ingest.cursors set cursor = '{}' where adapter = %s and jurisdiction_id = ''",
        (ADAPTER,),
    )


def _line(counts: dict[str, Any] | None) -> str:
    if counts is None:
        return "lobbying rollups: unchanged"
    shown = ("sources_moved", "orgs_recomputed", "filers_recomputed", "bills_recomputed",
             "keys_skipped", "batches", "rows_written", "seconds", "phases", "slowest")  # fmt: skip
    return "lobbying rollups: " + " ".join(f"{k}={counts.get(k)}" for k in shown)


def refresh_quietly(
    conn: Any = None, *, source: tuple[str, str] | None = None, min_hours: int | None = None,
    finished: list[str] | None = None,
) -> dict[str, Any] | None:  # fmt: skip
    """For a loader: registers its `source` (jurisdiction id, adapter), then refreshes that place
    (every place without one) at most once in MIN_HOURS on its own session connection (the
    loader's may be in transaction mode). A failed rollup is reported and never fails the load,
    whose rows are already committed; the batches it finished stay, and the next run does the
    rest. `finished` gets each place this call brought up to date: none after a failure, or
    while another rollup runs."""
    own = conn is None
    try:
        if own:
            from kestrel_ingest.backfill.db import connect

            conn = connect(session=True)
        if source is not None:
            register(conn, *source)
        hours = MIN_HOURS if min_hours is None else min_hours
        place = source[0] if source else None
        counts = refresh(conn, min_hours=hours, place=place, finished=finished)
    except Exception as err:  # noqa: BLE001 - reported, and the next load continues
        if conn is not None:
            conn.rollback()
        print(f"lobbying rollups failed: {type(err).__name__}: {err}", file=sys.stderr)
        return None
    finally:
        if own and conn is not None:
            conn.close()
    print(_line(counts), flush=True)
    return counts


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m kestrel_ingest.lobbying.rollups")
    parser.add_argument("--force", action="store_true", help="recompute every key")
    parser.add_argument("--place", help="only this place, by its short key ('us', 'wa', 'tx')")
    args = parser.parse_args(list(argv) if argv is not None else None)

    from kestrel_ingest.backfill.db import connect

    conn = connect(session=True)
    try:
        place = None
        if args.place:
            found = [p.jurisdiction for p in _places(conn.cursor()) if p.abbr == args.place]
            conn.commit()
            if not found:
                parser.error(f"no lobbying source is registered for {args.place!r}")
            place = found[0]
        counts = refresh(conn, force=args.force, place=place)
        print(_line(counts), flush=True)
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
