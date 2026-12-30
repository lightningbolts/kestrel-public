"""Events for followed rules and organizations that core.rule_events does not hold (K-944,
decision 0845): a comment deadline 7 days or 1 day away, a rule taking effect, and an
organization's new lobbying filing or newly named bill. An executive order
signed or changing status, and new words in a code's sections, are here too (K-1069, decision
0933). All are written through
core.record_follow_event() (rule 26), which skips a repeat and every backfill run (rule 5).

    python -m kestrel_ingest.follow_events

records the dated reminders that are due (K-981, decision 0876). Cron runs it every 15 minutes in
the live lane, so no backfill or catch-up job can hold it up for a day. Each reminder is due on one
day in the jurisdiction's own time zone (rule 7). A day on which nothing ran is made up for up to
LATE_DAYS later, a closing reminder only while comments are still open. A late reminder is only
for a filing that was stored by the day it was due, so loading old filings records nothing (rule 5).
"""

from __future__ import annotations

import json
import os
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from kestrel_ingest.db import connect
from kestrel_ingest.pipeline.runs import finish_run, start_run

# How many days after its own day a missed reminder is still recorded and sent.
LATE_DAYS = 3

MAX_NAMES = 10  # as a bill event (decision 0911)
_INSERT = "core.record_follow_event(%s, %s, %s, %s, %s, %s::jsonb, %s)"

# A filing's comment deadline counts only while no later filing in its rulemaking sets a new one
# or withdraws it: the same test as commentOperativeSql in apps/web/lib/data/rules.ts.
COMMENT_OPERATIVE = """(
  f.comments_close_on is not null and f.kind <> 'withdrawal'
  and not exists (select 1 from core.rulemakings w
                   where w.id = f.rulemaking_id and w.stage = 'withdrawn')
  and (f.rulemaking_id is null or not exists (
    select 1 from core.rule_filings g
     where g.rulemaking_id = f.rulemaking_id and g.id <> f.id
       and (g.kind = 'withdrawal' or g.comments_close_on is not null)
       and (coalesce(g.filed_on, g.published_on, date '0001-01-01'), g.document_number, g.id)
         > (coalesce(f.filed_on, f.published_on, date '0001-01-01'), f.document_number, f.id))))"""

# The outer date ranges are constants (a day wider than any time zone needs), so each half reads one
# index range: rule_filings_open_comments and rule_filings_effective. `due_on` is a reminder's own
# day. A 7-day reminder has always been allowed one day late, also for a filing just stored. A
# reminder already recorded is left out here, so a run with nothing new writes nothing.
_DUE = f"""
with at as (select %s::timestamptz as t),
here as (
  select j.id, j.timezone, (at.t at time zone j.timezone)::date as today
    from core.jurisdictions j, at
),
due as (
  select f.jurisdiction_id, x.type, f.document_number, f.comments_close_on as on_date, f.id
    from core.rule_filings f
    join here h on h.id = f.jurisdiction_id
    cross join lateral (values ('rule.closes_1', f.comments_close_on - 1, 0),
                               ('rule.closes_7', f.comments_close_on - 7, 1))
      as x(type, due_on, grace)
   where f.comments_close_on between %s::date - 1 and %s::date + 8
     and f.comments_close_on >= h.today
     and x.due_on between h.today - {LATE_DAYS} and h.today
     and (x.due_on >= h.today - x.grace
          or (f.first_seen_at at time zone h.timezone)::date <= x.due_on)
     and {COMMENT_OPERATIVE}
  union all
  select f.jurisdiction_id, 'rule.effective', f.document_number, f.effective_on, f.id
    from core.rule_filings f
    join here h on h.id = f.jurisdiction_id
   where f.kind in ('final', 'emergency')
     and f.effective_on between %s::date - {LATE_DAYS + 1} and %s::date + 1
     and f.effective_on between h.today - {LATE_DAYS} and h.today
     and (f.effective_on = h.today
          or (f.first_seen_at at time zone h.timezone)::date <= f.effective_on)
     and not exists (select 1 from core.rulemakings w
                      where w.id = f.rulemaking_id and w.stage = 'withdrawn')
)
select core.record_follow_event(d.jurisdiction_id, d.type, d.document_number, d.on_date::text,
                                d.on_date, jsonb_build_object('filingId', d.id), null)
  from due d
 where not exists (select 1 from core.follow_events e
                    where e.jurisdiction_id = d.jurisdiction_id and e.type = d.type
                      and e.subject = d.document_number and e.dedupe_key = d.on_date::text)
"""


def due_params(at: datetime) -> tuple[Any, ...]:
    day = at.astimezone(UTC).date()
    return (at, day, day, day, day)


def record_due(conn: Any, at: datetime | None = None) -> int:
    """Record the deadline and effective-date reminders that are due. Returns how many were new."""
    cur = conn.cursor()
    cur.execute(_DUE, due_params(at or datetime.now(UTC)))
    new = sum(1 for r in cur.fetchall() if r[0] is not None)
    conn.commit()
    return new


def record_org_filing(
    cur: Any,
    jurisdiction_id: str,
    *,
    org_id: str | None,
    filer_keys: list[str],
    dedupe_key: str,
    filer: str | None,
    client: str | None,
    period_start: date,
    url: str | None,
    run_id: int,
) -> None:
    """A lobbying report not stored before, for its organization and its lobbyists."""
    subject = org_id or (filer_keys[0] if filer_keys else None)
    if subject is None:
        return
    payload = {
        "orgId": org_id,
        "filerKeys": filer_keys,
        "filer": filer,
        "client": client,
        "periodStart": period_start.isoformat(),
        "url": url,
    }
    cur.execute(
        "select " + _INSERT,
        (
            jurisdiction_id,
            "org.filing",
            subject,
            dedupe_key,
            period_start,
            json.dumps(payload, sort_keys=True),
            run_id,
        ),
    )


SET = 500  # rows one statement writes
# Each row through core.record_follow_event, in the order given: the null ids are the refused.
_ORG_DAYS = (
    "select x.subject, core.record_follow_event(%s, 'org.filing', x.subject, %s, x.occurred_on,"
    " x.payload, %s) from jsonb_to_recordset(%s::jsonb)"
    " as x(subject text, occurred_on date, payload jsonb)"
)
# The refused days, locked in the order given.
_ORG_DAYS_HELD = (
    "select f.subject, f.id, f.payload from unnest(%s::text[]) with ordinality as u(subject, n)"
    " join core.follow_events f on f.jurisdiction_id = %s and f.type = 'org.filing'"
    " and f.subject = u.subject and f.dedupe_key = %s order by u.n for update of f"
)
_ORG_DAYS_EXTEND = (
    "update core.follow_events f set payload = x.payload"
    " from jsonb_to_recordset(%s::jsonb) as x(id bigint, payload jsonb) where f.id = x.id"
)


@dataclass(frozen=True)
class OrgDay:
    """One organization's new state filings of one day."""

    subject: str
    org_id: str | None
    filers: dict[str, str]  # page key to name
    filings: list[str]
    bill_ids: list[str]  # bills the organization's filings had never named
    client: str | None
    period_start: date
    url: str | None

    def payload(self) -> dict[str, Any]:
        names = sorted(set(self.filers.values()))[:MAX_NAMES]
        return {
            "orgId": self.org_id, "client": self.client,
            "periodStart": self.period_start.isoformat(), "url": self.url,
            "filerKeys": sorted(self.filers), "filers": names,
            "filer": names[0] if names else None,
            "filings": self.filings, "count": len(self.filings), "billIds": self.bill_ids,
        }  # fmt: skip


def _extended(old: dict[str, Any], new: dict[str, Any]) -> dict[str, Any]:
    merged: dict[str, Any] = dict(old)
    for name in ("filerKeys", "filings", "billIds"):
        merged[name] = sorted(set(old.get(name) or []) | set(new[name]))
    merged["filers"] = sorted(set(old.get("filers") or []) | set(new["filers"]))[:MAX_NAMES]
    merged["count"] = len(merged["filings"])
    merged["periodStart"] = max(old.get("periodStart") or "", new["periodStart"])
    return merged


def record_org_days(
    cur: Any, jurisdiction_id: str, day: str, days: Sequence[OrgDay], run_id: int
) -> dict[str, int]:
    """Each organization's new state filings of one day, and the bills they are first to name, in
    one `org.filing` event, so a follower gets one alert (K-1098, decision 0956). A later run that
    day adds to it. Written SET at a time. Returns how many were 'added', 'extended' or 'same'.
    The caller's run is never a backfill."""
    key = f"state:{day}"
    counts = {"added": 0, "extended": 0, "same": 0}
    for start in range(0, len(days), SET):
        new = {d.subject: d for d in days[start : start + SET]}
        rows = [
            {"subject": s, "occurred_on": d.period_start.isoformat(), "payload": d.payload()}
            for s, d in new.items()
        ]
        cur.execute(
            _ORG_DAYS, (jurisdiction_id, key, run_id, json.dumps(rows, sort_keys=True))
        )  # fmt: skip
        made = {r[0] for r in cur.fetchall() if r[1] is not None}
        counts["added"] += len(made)
        refused = [s for s in new if s not in made]
        if not refused:
            continue
        cur.execute(_ORG_DAYS_HELD, (refused, jurisdiction_id, key))
        changed = []
        for subject, event_id, payload in cur.fetchall():
            old = payload if isinstance(payload, dict) else json.loads(payload)
            merged = _extended(old, new[subject].payload())
            if merged != old:
                changed.append({"id": event_id, "payload": merged})
        if changed:
            cur.execute(_ORG_DAYS_EXTEND, (json.dumps(changed, sort_keys=True),))
        counts["extended"] += len(changed)
        counts["same"] += len(refused) - len(changed)  # a backfill run records nothing
    return counts


def record_org_bill(
    cur: Any, jurisdiction_id: str, org_id: str, bill_id: str, period_start: date, run_id: int
) -> None:
    """A bill an organization's lobbying had never named. Once per organization and bill."""
    cur.execute(
        "select " + _INSERT,
        (
            jurisdiction_id,
            "org.bill",
            org_id,
            bill_id,
            period_start,
            json.dumps({"orgId": org_id, "billId": bill_id}, sort_keys=True),
            run_id,
        ),
    )


# An order is news while it is this recent: a state's first load, or an old order the source adds
# late, is history (rule 5).
ORDER_NEWS_DAYS = 45


def record_order(
    cur: Any,
    jurisdiction_id: str,
    order_id: str,
    number: str,
    signed_on: date,
    status: str,
    was: str | None,
    run_id: int,
) -> None:
    """An executive order stored for the first time (`was` is None), or one whose status changed."""
    if was is None:
        cur.execute(
            "select (now() at time zone timezone)::date from core.jurisdictions where id = %s",
            (jurisdiction_id,),
        )
        row = cur.fetchone()
        if row is None or (row[0] - signed_on).days > ORDER_NEWS_DAYS:
            return
        kind, key = "order.signed", "signed"
    else:
        kind, key = "order.status", f"{status}:{run_id}"
    payload = {"orderId": order_id, "status": status, "was": was}
    cur.execute(
        "select " + _INSERT,
        (
            jurisdiction_id,
            kind,
            number,
            key,
            signed_on,
            json.dumps(payload, sort_keys=True),
            run_id,
        ),
    )


def record_law_changes(cur: Any, jurisdiction_id: str, cites: list[str], run_id: int) -> None:
    """The sections whose words this load changed, one event for each part they sit in, so a yearly
    update of a chapter is one alert. New spacing, notes, or history alone is not news, and
    neither is a backfill, which is not compared at all (K-1191)."""
    if not cites:
        return
    cur.execute("select 1 from ingest.runs where id = %s and kind = 'backfill'", (run_id,))
    if cur.fetchone():
        return
    cur.execute(
        "with last as ("
        " select s.cite, s.body, s.sha256, s.as_of,"
        "        lead(s.body) over w as before, row_number() over w as n"
        "   from core.statutes s where s.jurisdiction_id = %s and s.cite = any(%s)"
        " window w as (partition by s.cite order by s.as_of desc))"
        " select coalesce(d.parent_cite, a.cite), array_agg(a.cite order by d.sort_key, a.cite),"
        "        max(a.as_of),"
        "        encode(sha256(string_agg(a.sha256, ''::bytea order by a.cite)), 'hex')"
        "   from last a"
        "   left join core.statute_nodes d on d.jurisdiction_id = %s and d.cite = a.cite"
        "  where a.n = 1 and a.before is not null"
        "    and regexp_replace(a.body, '\\s+', ' ', 'g')"
        "        is distinct from regexp_replace(a.before, '\\s+', ' ', 'g')"
        "  group by 1 order by 1",
        (jurisdiction_id, cites, jurisdiction_id),
    )
    for part, changed, as_of, digest in cur.fetchall():
        cur.execute(
            "select " + _INSERT,
            (jurisdiction_id, "law.changed", part, digest, as_of,
             json.dumps({"part": part, "cites": changed}), run_id),
        )  # fmt: skip


def main() -> int:
    url = os.environ.get("KESTREL_NORMALIZER_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not url:
        print("set KESTREL_NORMALIZER_DATABASE_URL", file=sys.stderr)
        return 2
    conn = connect(url)
    try:
        run_id = start_run(conn, "rule-reminders", None, "live")
        try:
            new = record_due(conn)
        except Exception as e:
            conn.rollback()
            error = {"ref": "", "error": f"{type(e).__name__}: {e}"}
            finish_run(conn, run_id, "failed", {}, [error])
            raise
        finish_run(conn, run_id, "succeeded", {"rule_reminders": new}, [])
        if new:
            print(f"rule reminders: {new}")
        return 0
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
