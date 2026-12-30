"""Write parsed LDA filings to core (K-246, decision 0324).

Rule 4 throughout: a row is written only when its content hash changes, so re-reading a page
that holds nothing new writes nothing but the run log and the page's raw object.

Each LD-2 report key (registrant, client, year, period) becomes one core.lobby_reports row,
taken from its latest posted filing, so an amendment replaces the report it amends. Each bill
that report names, once the bill is stored, becomes a core.lobby_bill_links row (via 'report')
for the client's org; when several registrants report the same bill for one client in one
period, the link's evidence lists every filing.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Collection, Iterable
from datetime import datetime, timedelta
from typing import Any

from kestrel_ingest import follow_events
from kestrel_ingest.backfill.seed import US
from kestrel_ingest.lobbying.lda_parse import Client, Filing, Lobbyist, Registrant
from kestrel_ingest.orgs import OrgMatcher

Affected = set[tuple[str, Any]]  # (org id, period_start) whose links need a re-sync


def content_hash(fields: Any) -> bytes:
    return hashlib.sha256(json.dumps(fields, sort_keys=True, default=str).encode()).digest()


def _stored(cur: Any, table: str, key: Any) -> tuple[Any, ...] | None:
    cur.execute(f"select name, org_id::text, content_hash from core.{table} where id = %s", (key,))
    row = cur.fetchone()
    return None if row is None else tuple(row)


def upsert_registrant(cur: Any, r: Registrant, orgs: OrgMatcher, run_id: int) -> str | None:
    """Writes the registrant when it changed; returns its org id."""
    old = _stored(cur, "lda_registrants", r.id)
    org_id = old[1] if old is not None and old[0] == r.name else orgs.match(cur, r.name)[0]
    h = content_hash([r.house_registrant_id, r.name, r.state, r.country, org_id])
    if old is None or bytes(old[2]) != h:
        cur.execute(
            "insert into core.lda_registrants (id, house_registrant_id, name, org_id, state,"
            " country, content_hash, last_run_id) values (%s, %s, %s, %s, %s, %s, %s, %s)"
            " on conflict (id) do update set house_registrant_id = excluded.house_registrant_id,"
            " name = excluded.name, org_id = excluded.org_id, state = excluded.state,"
            " country = excluded.country, content_hash = excluded.content_hash,"
            " changed_at = now(), last_run_id = excluded.last_run_id",
            (r.id, r.house_registrant_id, r.name, org_id, r.state, r.country, h, run_id),
        )
    return org_id


def upsert_client(
    cur: Any, c: Client, registrant_id: int, orgs: OrgMatcher, run_id: int, affected: Affected
) -> str | None:
    """Writes the client when it changed; returns its org id. A client whose org changes
    (renamed, or merged by a reviewer) re-syncs the links of the org it left."""
    old = _stored(cur, "lda_clients", c.id)
    org_id = old[1] if old is not None and old[0] == c.name else orgs.match(cur, c.name)[0]
    fields = [registrant_id, c.name, org_id, c.description, c.state, c.country,
              c.government_entity, c.self_select, c.effective_on]  # fmt: skip
    h = content_hash(fields)
    if old is None or bytes(old[2]) != h:
        if old is not None and old[1] and old[1] != org_id:
            cur.execute(
                "select distinct period_start from core.lda_filings where client_id = %s", (c.id,)
            )
            affected.update((old[1], p) for (p,) in cur.fetchall())
        cur.execute(
            "insert into core.lda_clients (id, registrant_id, name, org_id, description, state,"
            " country, government_entity, self_select, effective_on, content_hash, last_run_id)"
            " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
            " on conflict (id) do update set registrant_id = excluded.registrant_id,"
            " name = excluded.name, org_id = excluded.org_id, description = excluded.description,"
            " state = excluded.state, country = excluded.country,"
            " government_entity = excluded.government_entity,"
            " self_select = excluded.self_select, effective_on = excluded.effective_on,"
            " content_hash = excluded.content_hash, changed_at = now(),"
            " last_run_id = excluded.last_run_id",
            (c.id, *fields, h, run_id),
        )
    return org_id


def upsert_lobbyists(cur: Any, lobbyists: Iterable[Lobbyist], run_id: int) -> None:
    for lb in {x.id: x for x in lobbyists}.values():
        h = content_hash([lb.name, lb.first_name, lb.middle_name, lb.last_name, lb.suffix])
        cur.execute(
            "insert into core.lda_lobbyists (id, name, first_name, middle_name, last_name, suffix,"
            " content_hash, last_run_id) values (%s, %s, %s, %s, %s, %s, %s, %s)"
            " on conflict (id) do update set name = excluded.name,"
            " first_name = excluded.first_name, middle_name = excluded.middle_name,"
            " last_name = excluded.last_name, suffix = excluded.suffix,"
            " content_hash = excluded.content_hash, changed_at = now(),"
            " last_run_id = excluded.last_run_id"
            " where core.lda_lobbyists.content_hash <> excluded.content_hash",
            (lb.id, lb.name, lb.first_name, lb.middle_name, lb.last_name, lb.suffix, h, run_id),
        )


def upsert_filing(
    cur: Any,
    f: Filing,
    orgs: OrgMatcher,
    raw_object_id: int,
    run_id: int,
    affected: Affected,
    *,
    backfill: bool = False,
) -> str:
    """Writes one filing and its activities. Returns 'added', 'changed', or 'unchanged'."""
    h = content_hash(f.hash_fields())
    cur.execute("select content_hash from core.lda_filings where filing_uuid = %s", (f.uuid,))
    row = cur.fetchone()
    if row is not None and bytes(row[0]) == h:
        return "unchanged"
    upsert_registrant(cur, f.registrant, orgs, run_id)
    client_org = upsert_client(cur, f.client, f.registrant.id, orgs, run_id, affected)
    upsert_lobbyists(cur, (lb for a in f.activities for lb in a.lobbyists), run_id)
    cur.execute(
        "insert into core.lda_filings (filing_uuid, filing_type, kind, amendment, no_activity,"
        " filing_year, filing_period, period_start, period_end, registrant_id, client_id,"
        " income, expenses, expenses_method, posted_at, termination_on, document_url,"
        " content_hash, raw_object_id, last_run_id)"
        " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
        " on conflict (filing_uuid) do update set filing_type = excluded.filing_type,"
        " kind = excluded.kind, amendment = excluded.amendment,"
        " no_activity = excluded.no_activity, filing_year = excluded.filing_year,"
        " filing_period = excluded.filing_period, period_start = excluded.period_start,"
        " period_end = excluded.period_end, registrant_id = excluded.registrant_id,"
        " client_id = excluded.client_id, income = excluded.income,"
        " expenses = excluded.expenses, expenses_method = excluded.expenses_method,"
        " posted_at = excluded.posted_at, termination_on = excluded.termination_on,"
        " document_url = excluded.document_url, content_hash = excluded.content_hash,"
        " changed_at = now(), raw_object_id = excluded.raw_object_id,"
        " last_run_id = excluded.last_run_id",
        (f.uuid, f.filing_type, f.kind, f.amendment, f.no_activity, f.year, f.period,
         f.period_start, f.period_end, f.registrant.id, f.client.id, f.income, f.expenses,
         f.expenses_method, f.posted_at, f.termination_on, f.document_url, h, raw_object_id,
         run_id),
    )  # fmt: skip
    cur.execute("delete from core.lda_activities where filing_uuid = %s", (f.uuid,))
    for a in f.activities:
        cur.execute(
            "insert into core.lda_activities (filing_uuid, ordinal, issue_code, description,"
            " foreign_entity_issues, government_entities) values (%s, %s, %s, %s, %s, %s)",
            (f.uuid, a.ordinal, a.issue_code, a.description, a.foreign_entity_issues,
             list(a.government_entities)),
        )  # fmt: skip
        for lb in a.lobbyists:
            cur.execute(
                "insert into core.lda_activity_lobbyists (filing_uuid, ordinal, lobbyist_id,"
                " covered_position, is_new) values (%s, %s, %s, %s, %s)",
                (f.uuid, a.ordinal, lb.id, lb.covered_position, lb.is_new),
            )
        for m in a.mentions:
            cur.execute(
                "insert into core.lda_bill_mentions (filing_uuid, ordinal, congress, bill_type,"
                " base_number, mention) values (%s, %s, %s, %s, %s, %s)",
                (f.uuid, a.ordinal, f.congress, m.bill_type, m.base_number, m.text),
            )
    if f.kind != "registration":
        sync_report(cur, f.registrant.id, f.client.id, f.year, f.period, run_id, backfill=backfill)
    if client_org:
        affected.add((client_org, f.period_start))
    return "changed" if row is not None else "added"


def sync_report(cur: Any, registrant_id: int, client_id: int, year: int, period: str,
                run_id: int, *, backfill: bool = False) -> None:  # fmt: skip
    """The core.lobby_reports row of one report key, from its latest posted LD-2."""
    key = f"lda:{registrant_id}:{client_id}:{year}:{period}"
    cur.execute(
        "with latest as ("
        "  select f.* from core.lda_filings f where f.registrant_id = %s and f.client_id = %s"
        "  and f.filing_year = %s and f.filing_period = %s and f.kind <> 'registration'"
        "  order by f.posted_at desc, f.filing_uuid desc limit 1)"
        " insert into core.lobby_reports (jurisdiction_id, org_id, client_name_raw,"
        "  lobbyist_name, period_start, period_end, compensation, expenses, subjects,"
        "  source_key, raw_object_id, last_run_id)"
        " select %s, c.org_id, c.name, r.name, l.period_start, l.period_end, l.income,"
        "  l.expenses, coalesce((select array_agg(distinct a.issue_code order by a.issue_code)"
        "   from core.lda_activities a where a.filing_uuid = l.filing_uuid), '{}'),"
        "  %s, l.raw_object_id, %s"
        " from latest l join core.lda_clients c on c.id = l.client_id"
        " join core.lda_registrants r on r.id = l.registrant_id"
        " on conflict (source_key) do update set org_id = excluded.org_id,"
        "  client_name_raw = excluded.client_name_raw, lobbyist_name = excluded.lobbyist_name,"
        "  period_start = excluded.period_start, period_end = excluded.period_end,"
        "  compensation = excluded.compensation, expenses = excluded.expenses,"
        "  subjects = excluded.subjects, raw_object_id = excluded.raw_object_id,"
        "  last_run_id = excluded.last_run_id"
        " where (core.lobby_reports.org_id, core.lobby_reports.client_name_raw,"
        "  core.lobby_reports.lobbyist_name, core.lobby_reports.period_start,"
        "  core.lobby_reports.period_end, core.lobby_reports.compensation,"
        "  core.lobby_reports.expenses, core.lobby_reports.subjects,"
        "  core.lobby_reports.raw_object_id) is distinct from (excluded.org_id,"
        "  excluded.client_name_raw, excluded.lobbyist_name, excluded.period_start,"
        "  excluded.period_end, excluded.compensation, excluded.expenses, excluded.subjects,"
        "  excluded.raw_object_id)"
        " returning (xmax = 0), org_id::text, lobbyist_name, client_name_raw, period_start",
        (registrant_id, client_id, year, period, US, key, run_id),
    )
    written = cur.fetchone()
    if not backfill and written is not None and written[0]:  # a report not stored before (K-944)
        cur.execute(
            "select distinct al.lobbyist_id from core.lda_activity_lobbyists al"
            " join core.lda_filings f on f.filing_uuid = al.filing_uuid"
            " where f.registrant_id = %s and f.client_id = %s and f.filing_year = %s"
            " and f.filing_period = %s order by 1",
            (registrant_id, client_id, year, period),
        )
        filers = [f"lda-registrant-{registrant_id}"]
        filers += [f"lda-lobbyist-{r[0]}" for r in cur.fetchall()]
        follow_events.record_org_filing(
            cur,
            US,
            org_id=written[1],
            filer_keys=filers,
            dedupe_key=key,
            filer=written[2],
            client=written[3],
            period_start=written[4],
            url=None,
            run_id=run_id,
        )
    cur.execute(
        "update core.lda_filings f set report_id = lr.id from core.lobby_reports lr"
        " where lr.source_key = %s and f.registrant_id = %s and f.client_id = %s"
        " and f.filing_year = %s and f.filing_period = %s and f.kind <> 'registration'"
        " and f.report_id is distinct from lr.id",
        (key, registrant_id, client_id, year, period),
    )


LINK_CURSOR = "us-lda-links"  # ingest.cursors: bills_since (the marker) and full_at
LINK_OVERLAP = timedelta(minutes=5)  # a margin under the marker, on top of open transactions
FULL_EVERY = timedelta(hours=20)  # then every unlinked mention is tried again: once a day

# Read before the bills, so a bill this pass cannot see yet has a changed_at at or after
# `floor`: its transaction was open then, or began later (decision 0871). core.bills.changed_at
# is that transaction's now(), its xact_start.
_MARKER = (
    "select (select cursor from ingest.cursors where adapter = %s"
    " and jurisdiction_id = %s), now(), least(now(), (select min(xact_start) from pg_stat_activity"
    " where datname = current_database() and backend_type = 'client backend'))"
)
_LINK = (
    "update core.lda_bill_mentions m set bill_id = b.id"
    " from core.bills b join core.sessions s on s.id = b.session_id"
    " where m.bill_id is null and b.jurisdiction_id = %s and s.identifier = m.congress::text"
    " and b.bill_type = m.bill_type and b.base_number = m.base_number"
)
# The same from the bills' side: the congress as a number, so the partial index
# lda_bill_mentions_unlinked (congress, bill_type, base_number) finds each bill's mentions.
_LINK_BILLS = (
    "update core.lda_bill_mentions m set bill_id = b.id"
    " from core.bills b join core.sessions s on s.id = b.session_id"
    " where b.id = any(%s::uuid[]) and m.bill_id is null"
    " and m.congress = case when s.identifier ~ '^[0-9]{1,4}$' then s.identifier::smallint end"
    " and m.bill_type = b.bill_type and m.base_number = b.base_number"
)


def link_mentions(
    cur: Any, affected: Affected, written: Collection[str] = (), *, full: bool = False
) -> int:
    """Links unlinked bill mentions to stored federal bills. Returns how many filings gained one.

    A check's pass is a fast path (decision 0871): it tries the filings written in this
    transaction (`written`) and the federal bills added or changed since the marker. Once a day,
    with `full`, or when a stored time is missing or ahead of the database's clock, it tries
    every unlinked mention and so finds whatever the fast path missed. The marker moves in the
    caller's transaction, with the links."""
    cur.execute(_MARKER, (LINK_CURSOR, US))
    stored, now, floor = cur.fetchone()
    since, full_at = (
        datetime.fromisoformat(v) if (v := (stored or {}).get(k)) else None
        for k in ("bills_since", "full_at")
    )
    mark = floor - LINK_OVERLAP
    found: list[Any] = []
    value: dict[str, str] = {}
    if (
        full
        or since is None
        or full_at is None
        or since > now
        or not now - FULL_EVERY < full_at <= now
    ):
        cur.execute(_LINK + " returning m.filing_uuid", (US,))
        found += cur.fetchall()
        value = {"bills_since": mark.isoformat(), "full_at": now.isoformat()}
    else:
        if written:
            cur.execute(
                _LINK + " and m.filing_uuid = any(%s::uuid[]) returning m.filing_uuid",
                (US, list(written)),
            )
            found += cur.fetchall()
        cur.execute(
            "select id::text from core.bills where jurisdiction_id = %s and changed_at >= %s",
            (US, since),
        )
        bills = [r[0] for r in cur.fetchall()]
        if bills:
            cur.execute(_LINK_BILLS + " returning m.filing_uuid", (bills,))
            found += cur.fetchall()
        # An open transaction can hold the floor where it was: then there is nothing to write.
        if bills and mark > since:
            value = {"bills_since": mark.isoformat()}
    if value:
        cur.execute(
            "insert into ingest.cursors (adapter, jurisdiction_id, cursor)"
            " values (%s, %s, %s::jsonb) on conflict (adapter, jurisdiction_id)"
            " do update set cursor = ingest.cursors.cursor || excluded.cursor, updated_at = now()",
            (LINK_CURSOR, US, json.dumps(value)),
        )
    uuids = list({str(r[0]) for r in found})
    if uuids:
        cur.execute(
            "select distinct c.org_id::text, f.period_start from core.lda_filings f"
            " join core.lda_clients c on c.id = f.client_id"
            " where f.filing_uuid = any(%s::uuid[]) and c.org_id is not null",
            (uuids,),
        )
        affected.update((str(o), p) for o, p in cur.fetchall())
    return len(uuids)


_WANT = (
    "with latest as ("
    "  select distinct on (f.registrant_id, f.client_id, f.filing_year, f.filing_period)"
    "   f.filing_uuid, f.document_url, f.registrant_id"
    "  from core.lda_filings f join core.lda_clients c on c.id = f.client_id"
    "  where c.org_id = %s and f.period_start = %s and f.kind <> 'registration'"
    "  order by f.registrant_id, f.client_id, f.filing_year, f.filing_period,"
    "   f.posted_at desc, f.filing_uuid desc),"
    " named as (select distinct l.filing_uuid, l.document_url, r.name registrant, m.bill_id"
    "  from latest l join core.lda_registrants r on r.id = l.registrant_id"
    "  join core.lda_bill_mentions m on m.filing_uuid = l.filing_uuid"
    "  where m.bill_id is not null),"
    " want as (select bill_id, jsonb_build_object('source', 'lda', 'filings',"
    "   jsonb_agg(jsonb_build_object('filing_uuid', filing_uuid, 'registrant', registrant,"
    "   'url', document_url) order by filing_uuid)) evidence from named group by bill_id)"
)


def sync_links(cur: Any, affected: Affected, run_id: int | None = None) -> tuple[int, int]:
    """Re-syncs the LDA lobby_bill_links of each (org, period). Returns (written, removed)."""
    written = removed = 0
    for org_id, period_start in sorted(affected, key=lambda x: (str(x[0]), str(x[1]))):
        cur.execute(
            _WANT + " delete from core.lobby_bill_links x where x.org_id = %s"
            " and x.period_start = %s and x.via = 'report' and x.evidence->>'source' = 'lda'"
            " and x.bill_id in (select id from core.bills where jurisdiction_id = %s)"
            " and not exists (select 1 from want w where w.bill_id = x.bill_id)",
            (org_id, period_start, org_id, period_start, US),
        )
        removed += cur.rowcount
        cur.execute(
            _WANT + " insert into core.lobby_bill_links (org_id, bill_id, period_start, via,"
            " evidence) select %s, bill_id, %s, 'report', evidence from want"
            " on conflict (org_id, bill_id, period_start, via) do update"
            " set evidence = excluded.evidence"
            " where core.lobby_bill_links.evidence is distinct from excluded.evidence"
            " returning bill_id::text, (xmax = 0)",
            (org_id, period_start, org_id, period_start),
        )
        rows = cur.fetchall()
        written += len(rows)
        if run_id is None:
            continue
        for bill_id in [r[0] for r in rows if r[1]]:
            cur.execute(
                "select 1 from core.lobby_bill_links where org_id = %s and bill_id = %s"
                " and via = 'report' and period_start <> %s limit 1",
                (org_id, bill_id, period_start),
            )
            if cur.fetchone() is None:
                follow_events.record_org_bill(cur, US, org_id, bill_id, period_start, run_id)
    affected.clear()
    return written, removed


def upsert_issue_codes(cur: Any, codes: Iterable[tuple[str, str]]) -> int:
    """Writes the new and relabeled codes. An upsert of an unchanged code would still lock its
    row, a write, so the stored ones are read first."""
    cur.execute("select code, label from core.lda_issue_codes")
    stored = {str(code): str(label) for code, label in cur.fetchall()}
    n = 0
    for code, label in codes:
        if stored.get(code) == label:
            continue
        cur.execute(
            "insert into core.lda_issue_codes (code, label) values (%s, %s)"
            " on conflict (code) do update set label = excluded.label"
            " where core.lda_issue_codes.label <> excluded.label",
            (code, label),
        )
        n += cur.rowcount
    return n


# This page's new original filings (registrations and reports, not amendments) that name a stored
# bill no earlier filing for the same organization named: its first lobbying on the bill in that
# Congress, since a bill belongs to one (K-1041, decision 0911). Any registrant's filing for any
# client the organization stands behind counts as earlier lobbying. Earlier is what was stored
# before this page (it may have sent the alert) and, among the filings the page added, what
# LDA.gov posted first: an original goes before an amendment of the same moment, then by id. So a
# filing and its amendment give the same event on one page as on two.
_FIRST_NAMED = (
    "with new as ("
    "  select distinct m.bill_id, c.org_id, f.filing_uuid, f.kind, f.document_url, f.posted_at"
    "  from core.lda_bill_mentions m join core.lda_filings f on f.filing_uuid = m.filing_uuid"
    "  join core.lda_clients c on c.id = f.client_id"
    "  where m.filing_uuid = any(%s::uuid[]) and m.bill_id is not null and c.org_id is not null)"
    " select distinct on (n.bill_id, n.org_id) n.bill_id::text, n.org_id::text, o.name,"
    "  case when n.kind = 'registration' then 'registration' else 'report' end, n.document_url"
    " from new n join core.orgs o on o.id = n.org_id"
    " where not exists (select 1 from core.lda_bill_mentions p"
    "  join core.lda_filings pf on pf.filing_uuid = p.filing_uuid"
    "  join core.lda_clients pc on pc.id = pf.client_id"
    "  where p.bill_id = n.bill_id and pc.org_id = n.org_id"
    "  and (not (p.filing_uuid = any(%s::uuid[]))"
    "       or (pf.posted_at, pf.amendment, pf.filing_uuid) < (n.posted_at, false, n.filing_uuid)))"
    " order by n.bill_id, n.org_id, n.posted_at, n.filing_uuid"
)


def first_named(
    cur: Any, uuids: Collection[str], page: Collection[str] = ()
) -> list[tuple[str, str, str, str, str | None]]:
    """(bill id, org id, org name, 'registration' or 'report', filing URL) per first naming.
    `uuids` are the page's new originals, `page` every filing the page added."""
    if not uuids:
        return []
    cur.execute(_FIRST_NAMED, (sorted(uuids), sorted({*uuids, *page})))
    return [tuple(r) for r in cur.fetchall()]


# Each registration that names a stored bill, as a link of its own kind (`via` 'registration'), so
# an alert about one opens the evidence in the bill's Lobbying section. Nothing that adds up money
# or counts reports reads this kind. :SCOPE limits it to the (org, period) pairs a page touched.
_REGISTRATIONS = """
with scope as (
  select * from unnest(%s::uuid[], %s::date[]) as s(org_id, period_start)
),
named as (
  select distinct c.org_id, f.period_start, m.bill_id, f.filing_uuid, f.document_url,
         f.posted_at, r.name as registrant
  from :FROM core.lda_filings f :ON
  join core.lda_registrants r on r.id = f.registrant_id
  join core.lda_bill_mentions m on m.filing_uuid = f.filing_uuid and m.bill_id is not null
  where f.kind = 'registration' and c.org_id is not null
),
want as (
  select org_id, bill_id, period_start, jsonb_build_object('source', 'lda', 'filings',
           jsonb_agg(jsonb_build_object('filing_uuid', filing_uuid, 'registrant', registrant,
             'url', document_url,
             'posted', (posted_at at time zone 'America/New_York')::date)
             order by posted_at, filing_uuid)) as evidence
  from named group by 1, 2, 3
),
gone as (
  delete from core.lobby_bill_links l
  where l.via = 'registration' and :SCOPE
    and not exists (select 1 from want w where w.org_id = l.org_id and w.bill_id = l.bill_id
                      and w.period_start = l.period_start)
  returning 1
),
put as (
  insert into core.lobby_bill_links (org_id, bill_id, period_start, via, evidence)
  select org_id, bill_id, period_start, 'registration', evidence from want
  on conflict (org_id, bill_id, period_start, via) do update set evidence = excluded.evidence
    where core.lobby_bill_links.evidence is distinct from excluded.evidence
  returning 1
)
select (select count(*) from put) + (select count(*) from gone)
"""


def sync_registrations(cur: Any, affected: Affected | None) -> int:
    """Re-syncs the registration links of each (org, period), or with None every one (the daily
    repair, and the first fill). Returns how many rows it wrote."""
    if affected is not None and not affected:
        return 0
    pairs = sorted(affected or (), key=lambda x: (str(x[0]), str(x[1])))
    if affected is None:
        sql = _REGISTRATIONS.replace(":FROM", "").replace(":SCOPE", "true")
        sql = sql.replace(":ON", "join core.lda_clients c on c.id = f.client_id")
    else:
        sql = _REGISTRATIONS.replace(
            ":FROM", "scope s join core.lda_clients c on c.org_id = s.org_id join"
        ).replace(":ON", "on f.client_id = c.id and f.period_start = s.period_start")
        sql = sql.replace(
            ":SCOPE",
            "exists (select 1 from scope s where s.org_id = l.org_id"
            " and s.period_start = l.period_start)",
        )
    cur.execute(sql, ([str(o) for o, _ in pairs], [p for _, p in pairs]))
    return int(cur.fetchone()[0])
