"""Writes for the PDC lobbying adapter (K-245, decision 0329). Only the normalizer runs these
(rule 2). Each upsert writes nothing when the content hash is unchanged (rule 4)."""

from __future__ import annotations

import json
from datetime import date
from typing import Any

from kestrel_ingest import follow_events
from kestrel_ingest.identity import WA
from kestrel_ingest.lobbying.pdc import EmployerYear, Employment, LobbyReport, content_hash


def upsert_report(
    cur: Any,
    rep: LobbyReport,
    org_id: str | None,
    raw_id: int,
    run_id: int,
    *,
    backfill: bool = False,
    pairs: set[tuple[str, Any]] | None = None,
) -> str:
    """'added', 'changed', 'unchanged', 'relinked', or 'older' (a newer report holds the key).
    A written row adds its (org, month) pair, and the pair it left, to `pairs`."""
    digest = content_hash(rep.hashed())
    cur.execute(
        "select report_id, content_hash, removed_at, org_id, employer_pdc_id"
        " from core.lobby_reports"
        " where source_key = %s",
        (rep.source_key,),
    )
    row = cur.fetchone()

    def touched() -> None:
        if pairs is not None:
            olds = (org_id, row[3] if row else None)
            pairs.update((str(o), rep.period_start) for o in olds if o is not None)

    values = (
        WA, org_id, rep.client_name_raw, rep.lobbyist_name, rep.period_start, rep.period_end,
        rep.compensation, rep.expenses, rep.subjects, raw_id, run_id, rep.filer_pdc_id,
        rep.employer_pdc_id, rep.own_funds, rep.report_id, rep.sub_lobbyist_payments, rep.issues,
        rep.bill_numbers, rep.bills_as_written, rep.lobbied, rep.source_url, digest,
        rep.registration_id,
    )  # fmt: skip
    if row is None:
        cur.execute(
            "insert into core.lobby_reports (jurisdiction_id, org_id, client_name_raw,"
            " lobbyist_name, period_start, period_end, compensation, expenses, subjects,"
            " raw_object_id, last_run_id, filer_pdc_id, employer_pdc_id, own_funds, report_id,"
            " sub_lobbyist_payments, issues, bill_numbers, bills_as_written, lobbied, source_url,"
            " content_hash, registration_id, changed_at, source_key)"
            " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,"
            " %s, %s, %s, %s, now(), %s)",
            (*values, rep.source_key),
        )
        touched()
        if not backfill:
            follow_events.record_org_filing(
                cur,
                WA,
                org_id=org_id,
                filer_keys=[f"pdc-{rep.filer_pdc_id}"] if rep.filer_pdc_id else [],
                # One event per filer and period for each organization, however many rows it has.
                dedupe_key=f"pdc:{rep.filer_pdc_id}:{rep.period_start}",
                filer=rep.lobbyist_name,
                client=rep.client_name_raw,
                period_start=rep.period_start,
                url=rep.source_url,
                run_id=run_id,
            )
        return "added"
    if int(row[0]) > rep.report_id:
        return "older"
    if bytes(row[1]) == digest and row[2] is None:
        if (None if row[3] is None else str(row[3])) != org_id or row[4] != rep.employer_pdc_id:
            cur.execute(
                "update core.lobby_reports set org_id = %s, employer_pdc_id = %s"
                " where source_key = %s",
                (org_id, rep.employer_pdc_id, rep.source_key),
            )
            touched()
            return "relinked"
        return "unchanged"
    cur.execute(
        "update core.lobby_reports set jurisdiction_id = %s, org_id = %s, client_name_raw = %s,"
        " lobbyist_name = %s, period_start = %s, period_end = %s, compensation = %s,"
        " expenses = %s, subjects = %s, raw_object_id = %s, last_run_id = %s,"
        " filer_pdc_id = %s, employer_pdc_id = %s, own_funds = %s, report_id = %s,"
        " sub_lobbyist_payments = %s, issues = %s, bill_numbers = %s, bills_as_written = %s,"
        " lobbied = %s, source_url = %s, content_hash = %s, registration_id = %s,"
        " changed_at = now(),"
        " removed_at = null where source_key = %s",
        (*values, rep.source_key),
    )
    touched()
    return "changed"


def registration(cur: Any, registration_id: int | None) -> tuple[str, str | None] | None:
    """The employer's PDC id and org for an L-1 registration number, once it is loaded."""
    if registration_id is None:
        return None
    cur.execute(
        "select employer_pdc_id, org_id from core.lobby_employments where registration_id = %s"
        " order by year desc limit 1",
        (registration_id,),
    )
    row = cur.fetchone()
    return (str(row[0]), None if row[1] is None else str(row[1])) if row else None


def report_stored(cur: Any, filer: str, period_start: Any, report_id: int) -> bool:
    """Whether a row of this report is stored, under any funding source's key."""
    cur.execute(
        "select exists (select 1 from core.lobby_reports where filer_pdc_id = %s"
        " and period_start = %s and report_id = %s and jurisdiction_id = %s)",
        (filer, period_start, report_id, WA),
    )
    return bool(cur.fetchone()[0])


# Reports read before the registration they name: take its employer and org once it is loaded.
# The pairs the rows leave and join come back with them. :SCOPE is "true" for the daily repair, or
# limits both sides to the registrations a page changed (lobby_employments_registration and
# lobby_reports_registration).
_ATTACH = """
with old as (
  select r.id, r.org_id as before, e.org_id as after, e.employer_pdc_id, r.period_start
  from core.lobby_reports r
  join (select distinct on (registration_id) registration_id, employer_pdc_id, org_id
        from core.lobby_employments where :SCOPE order by registration_id, year desc) e
    on r.registration_id = e.registration_id
  where (r.employer_pdc_id is distinct from e.employer_pdc_id or r.org_id is distinct from e.org_id)
), done as (
  update core.lobby_reports r set employer_pdc_id = o.employer_pdc_id, org_id = o.after
  from old o where r.id = o.id
)
select before::text, after::text, period_start from old
"""


def attach_registrations(
    cur: Any, pairs: set[tuple[str, Any]] | None = None, registrations: set[int] | None = None
) -> dict[str, int]:
    """Attach the reports of `registrations` (None: of every one, the daily repair), and add the
    (org, month) pairs the attached rows leave and join to `pairs`."""
    if registrations is None:
        cur.execute(_ATTACH.replace(":SCOPE", "true"))
    else:
        cur.execute(
            _ATTACH.replace(":SCOPE", "registration_id = any(%s::bigint[])"),
            (sorted(registrations),),
        )
    rows = cur.fetchall()
    if pairs is not None:
        pairs.update((o, p) for before, after, p in rows for o in (before, after) if o is not None)
    return {"report_rows_attached": len(rows)}


def remove_dropped(
    cur: Any, filer: str, period_start: Any, keep: list[str], report_id: int, run_id: int,
    pairs: set[tuple[str, Any]] | None = None,
) -> int:  # fmt: skip
    """Mark the sources an earlier report for this filer and period named, and this one (an
    amendment) no longer does."""
    cur.execute(
        "update core.lobby_reports set removed_at = now(), changed_at = now(), last_run_id = %s"
        " where filer_pdc_id = %s and period_start = %s and report_id <= %s"
        " and removed_at is null and not (source_key = any(%s))"
        " returning org_id::text, period_start",
        (run_id, filer, period_start, report_id, keep),
    )
    rows = cur.fetchall()
    if pairs is not None:
        pairs.update((o, p) for o, p in rows if o is not None)
    return len(rows)


def _upsert_keyed(
    cur: Any, table: str, key: str, cols: dict[str, Any], digest: bytes, org_id: str | None
) -> str:
    cur.execute(f"select content_hash, org_id from core.{table} where source_key = %s", (key,))
    row = cur.fetchone()
    names = [*cols, "org_id", "content_hash"]
    vals = [*cols.values(), org_id, digest]
    if row is None:
        cur.execute(
            f"insert into core.{table} (source_key, jurisdiction_id, {', '.join(names)},"
            f" changed_at) values (%s, %s, {', '.join(['%s'] * len(vals))}, now())",
            (key, WA, *vals),
        )
        return "added"
    if bytes(row[0]) == digest:
        if (None if row[1] is None else str(row[1])) != org_id:
            cur.execute(f"update core.{table} set org_id = %s where source_key = %s", (org_id, key))
            return "relinked"
        return "unchanged"
    sets = ", ".join(f"{n} = %s" for n in names)
    cur.execute(
        f"update core.{table} set {sets}, changed_at = now() where source_key = %s", (*vals, key)
    )
    return "changed"


def upsert_employment(cur: Any, e: Employment, org_id: str | None, raw_id: int, run_id: int) -> str:
    content = {k: v for k, v in e.__dict__.items() if k != "source_key"}
    cols = {**content, "raw_object_id": raw_id, "last_run_id": run_id}
    return _upsert_keyed(
        cur, "lobby_employments", e.source_key, cols, content_hash(content), org_id
    )


def upsert_employer(cur: Any, e: EmployerYear, org_id: str | None, raw_id: int, run_id: int) -> str:
    content = {k: v for k, v in e.__dict__.items() if k != "source_key"}
    cols = {**content, "amounts": json.dumps(e.amounts, sort_keys=True), "raw_object_id": raw_id,
            "last_run_id": run_id}  # fmt: skip
    return _upsert_keyed(
        cur, "lobby_employer_years", e.source_key, cols, content_hash(content), org_id
    )


# Each current report row's bill numbers, resolved in the Washington biennium of its period
# (rule 6: a Washington base number is unique within a biennium, and the S/E prefixes are
# version labels). One link per org, bill, and month, with every report behind it as evidence.
# A link's evidence is every current report of its org and month, so rebuilding the links of an
# (org, month) pair from that pair's reports alone gives exactly the rows a full pass gives for it
# (K-1041, decision 0911). :REFS_SCOPE and :LINKS_SCOPE are "true" for the full pass, or limit the
# reports read and the links dropped to the pairs in %(orgs)s and %(periods)s, as a semi-join that
# reads lobby_reports_org and the links' primary key (an "or" there made both a sequential scan).
_LINKS = """
with scope as (
  select * from unnest(%(orgs)s::uuid[], %(periods)s::date[]) as s(org_id, period_start)
),
refs as (
  select r.org_id, r.period_start, r.source_key, r.report_id, r.source_url, n,
         case when mod(extract(year from r.period_start)::int, 2) = 1
              then extract(year from r.period_start)::int
              else extract(year from r.period_start)::int - 1 end as y
  from core.lobby_reports r, unnest(r.bill_numbers) n
  where r.jurisdiction_id = %(wa)s and r.removed_at is null and r.org_id is not null
    and :REFS_SCOPE
),
found as (
  select f.org_id, b.id as bill_id, f.period_start,
         jsonb_build_object('reports', jsonb_agg(jsonb_build_object(
           'source_key', f.source_key, 'report_id', f.report_id, 'url', f.source_url)
           order by f.source_key)) as evidence
  from refs f
  join core.sessions s on s.jurisdiction_id = %(wa)s and s.identifier = f.y || '-' || (f.y + 1)
  join core.bills b on b.session_id = s.id and b.base_number = f.n
  group by 1, 2, 3
),
upserted as (
  insert into core.lobby_bill_links (org_id, bill_id, period_start, via, evidence)
  select org_id, bill_id, period_start, 'report', evidence from found
  on conflict (org_id, bill_id, period_start, via) do update set evidence = excluded.evidence
    where core.lobby_bill_links.evidence is distinct from excluded.evidence
  returning org_id, bill_id, period_start, (xmax = 0) as added
),
-- Pairs this statement added that no period linked before (the snapshot holds only older rows).
fresh as (
  select u.org_id, u.bill_id, min(u.period_start) as period_start from upserted u
  where u.added and not exists (select 1 from core.lobby_bill_links o
                                 where o.org_id = u.org_id and o.bill_id = u.bill_id)
  group by 1, 2
),
dropped as (
  delete from core.lobby_bill_links l
  where l.via = 'report'
    and :LINKS_SCOPE
    -- only Washington links: other jurisdictions' report links have their own writer (K-246)
    and exists (select 1 from core.bills b where b.id = l.bill_id and b.jurisdiction_id = %(wa)s)
    and not exists (
    select 1 from found f
    where f.org_id = l.org_id and f.bill_id = l.bill_id and f.period_start = l.period_start)
  returning 1
)
select (select count(*) from found), (select count(*) from upserted),
  (select count(*) from dropped),
  (select coalesce(jsonb_agg(jsonb_build_array(org_id, bill_id, period_start)), '[]') from fresh)
"""

Pairs = set[tuple[str, Any]]  # (org id, period_start) whose links need rebuilding


def link_bills(cur: Any, run_id: int | None = None, pairs: Pairs | None = None) -> dict[str, int]:
    """Rewrite the report links: every one (`pairs` None, the daily repair), or only those of the
    (org, month) pairs this run's report rows touched. A report filed before its bills were
    stored links at the next full pass."""
    full = pairs is None
    ordered = sorted(pairs or (), key=lambda p: (str(p[0]), str(p[1])))
    if not full and not ordered:
        return {"bill_links": 0, "bill_links_written": 0, "bill_links_dropped": 0}
    scoped = (
        "exists (select 1 from scope s"
        " where s.org_id = {t}.org_id and s.period_start = {t}.period_start)"
    )
    sql = _LINKS.replace(":REFS_SCOPE", "true" if full else scoped.format(t="r"))
    sql = sql.replace(":LINKS_SCOPE", "true" if full else scoped.format(t="l"))
    sql = sql.replace("%(wa)s", f"'{WA}'")
    sql = sql.replace("%(orgs)s", "%s").replace("%(periods)s", "%s")
    cur.execute(sql, ([str(o) for o, _ in ordered], [p for _, p in ordered]))
    links, written, dropped, fresh = cur.fetchone()
    if run_id is not None:
        for org_id, bill_id, period_start in json.loads(fresh) if isinstance(fresh, str) else fresh:
            day = date.fromisoformat(period_start)
            follow_events.record_org_bill(cur, WA, org_id, bill_id, day, run_id)
    return {"bill_links": int(links), "bill_links_written": int(written),
            "bill_links_dropped": int(dropped)}  # fmt: skip


# The bills a page's new reports name that no earlier report of the same organization named in that
# biennium: the organization lobbies on the bill for the first time in its session (K-1041). Only
# stored bills count: an event needs a bill. `named` holds what each new report itself named: when
# an amendment replaced it on the same page, a bill counts only if both name it, so one only the
# amendment names records nothing. Earlier is every current Washington report stored before the
# page, and of those the page itself replaced, the ones filed before the new report (the PDC
# numbers reports in filing order). Another state's reports share the table, and its bill numbers
# are other bills.
_FIRST_NAMED = """
with named as (
  select * from unnest(%(keys)s::text[], %(numbers)s::int[]) as k(source_key, number)
),
new as (
  select r.org_id, r.source_url, r.report_id, k.number as n,
         case when mod(extract(year from r.period_start)::int, 2) = 1
              then extract(year from r.period_start)::int
              else extract(year from r.period_start)::int - 1 end as y
  from named k join core.lobby_reports r on r.source_key = k.source_key
  where k.number = any(r.bill_numbers) and r.removed_at is null and r.org_id is not null
)
select distinct on (b.id, o.id) b.id::text, o.id::text, o.name, n.source_url
from new n
join core.orgs o on o.id = n.org_id
join core.sessions s on s.jurisdiction_id = %(wa)s and s.identifier = n.y || '-' || (n.y + 1)
join core.bills b on b.session_id = s.id and b.base_number = n.n
where not exists (
  select 1 from core.lobby_reports p
  where p.org_id = n.org_id and p.jurisdiction_id = %(wa)s and p.removed_at is null
    and p.period_start >= make_date(n.y, 1, 1) and p.period_start < make_date(n.y + 2, 1, 1)
    and n.n = any(p.bill_numbers)
    and not exists (select 1 from named k where k.source_key = p.source_key)
    and not (p.source_key = any(%(replaced)s::text[]) and p.report_id > n.report_id))
order by b.id, o.id, n.report_id, n.source_url
"""


def first_named(
    cur: Any, named: set[tuple[str, int]], replaced: set[str] | None = None
) -> list[Any]:
    """(bill id, org id, org name, report URL) for each bill a page's new reports name first."""
    if not named:
        return []
    ordered = sorted(named)
    sql = _FIRST_NAMED.replace("%(wa)s", f"'{WA}'")
    for name in ("keys", "numbers", "replaced"):
        sql = sql.replace(f"%({name})s", "%s")
    cur.execute(sql, ([k for k, _ in ordered], [n for _, n in ordered], sorted(replaced or ())))
    return [tuple(r) for r in cur.fetchall()]


_RATES = """
with refs as (
  select r.id, r.period_start, n,
         case when extract(year from r.period_start)::int % 2 = 1
              then extract(year from r.period_start)::int
              else extract(year from r.period_start)::int - 1 end as y
  from core.lobby_reports r, unnest(r.bill_numbers) n
  where r.jurisdiction_id = %(wa)s and r.removed_at is null
),
resolved as (
  select f.*, exists (
    select 1 from core.sessions s join core.bills b on b.session_id = s.id
    where s.jurisdiction_id = %(wa)s and s.identifier = f.y || '-' || (f.y + 1)
      and b.base_number = f.n) as hit,
    exists (select 1 from core.sessions s where s.jurisdiction_id = %(wa)s
      and s.identifier = f.y || '-' || (f.y + 1)
      and exists (select 1 from core.bills b where b.session_id = s.id)) as stored
  from refs f
)
select
  (select count(*) from core.lobby_reports where jurisdiction_id = %(wa)s and removed_at is null),
  (select count(*) from core.lobby_reports where jurisdiction_id = %(wa)s and removed_at is null
     and not own_funds),
  (select count(*) from core.lobby_reports where jurisdiction_id = %(wa)s and removed_at is null
     and not own_funds and org_id is not null),
  (select count(*) from core.lobby_reports where jurisdiction_id = %(wa)s and removed_at is null
     and cardinality(bill_numbers) > 0),
  (select count(*) from resolved),
  (select count(*) from resolved where hit),
  (select count(*) from resolved where stored),
  (select count(*) from resolved where stored and hit)
"""


def link_rates(cur: Any) -> dict[str, int]:
    cur.execute(_RATES.replace("%(wa)s", f"'{WA}'"))
    names = ("current_report_rows", "client_reports", "client_reports_with_org",
             "reports_naming_bills",
             "bill_refs", "bill_refs_linked", "bill_refs_in_stored_bienniums",
             "bill_refs_in_stored_bienniums_linked")  # fmt: skip
    return dict(zip(names, (int(v) for v in cur.fetchone()), strict=True))
