"""The ingestion health check (spec section 12, Operations; decision 0019).

Each check:

1. Reads every live adapter's runs and freshness target and writes one ingest.adapter_health row
   per adapter and jurisdiction (the /health page reads these rows, rule 25).
2. Opens an incident when an adapter misses its target at two checks in a row ('stale'), or when
   its last two finished live runs failed ('failing'). A target marked in_session_only counts
   only while a core.sessions row of the jurisdiction has started and not ended (a session
   with a dated regular child session counts only through its children, decision 0107).
3. Closes the incident when neither holds any more.
4. Alerts once per new major outage cause (0806). Source and deploy incidents are page-only.
   Recoveries go only to channels that received the alert (decision 0804).
5. Once an hour, warns when the jobs downloaded more than the daily limit from the database in
   24 hours: one message, and no recovery message (K-1053, decision 0921; `downloads.py`).

Each jurisdiction with a `bill-data` target also gets one row (K-222, decision 0303): it is stale
when none of its bill sources (its primary fast adapter, Open States live runs, BILLSTATUS for
Congress) fetched from the legislature within the target, in session or not, or when it is in
session and its newest action dated on or before its own today is more than 14 days old. A bulk
load from the Open States dump is not a fetch, and a future-dated action (an effective date, a
scheduled hearing) never counts as new.

The worker server's code gets one row too, adapter `worker-deploy` (K-439, decision 0497): its
self-update (`infra/worker/update.sh`) records each check in ingest.runs with the commit it runs
and `behind_since`, the commit time of the oldest deployable commit of main it has not reached.
The row is stale, and opens an incident at once, when the host has been behind for over an hour
or has not recorded a check for an hour (a host that is down, or a broken update).
"""

from __future__ import annotations

import hashlib
import json
import math
import sys
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from kestrel_ingest.health.downloads import (
    DEFAULT_LIMIT_BYTES,
    DOWNLOADS,
    download_notice,
    update_downloads,
)
from kestrel_ingest.health.notify import Channel, Notice
from kestrel_ingest.notify.email import EmailError
from kestrel_ingest.notify.slack import SlackError

STALE_CHECKS_TO_ALERT = 2  # spec section 12: "misses its freshness target twice in a row"
RECOVERY_RETRY_WINDOW = timedelta(hours=24)
OUTAGE_NO_SUCCESS = timedelta(minutes=15)
OUTAGE_SOURCES = 5
OUTAGE_SHARE = 0.10
OUTAGE_DOWN_FOR = timedelta(minutes=15)
OUTAGE_CLEAR_FOR = timedelta(minutes=15)
RECENT_FAILURES = 10
BILL_DATA = "bill-data"  # the per-jurisdiction row (decision 0303)
QUIET_AFTER = timedelta(days=14)  # in session, no new action for this long is stale
US_BILL_SOURCE = "govinfo-billstatus"
DEPLOY = "worker-deploy"  # the worker's self-update record (decision 0497)
DEPLOY_LAG = timedelta(hours=1)

SNAPSHOT_SQL = """
with recursive p as (select %s::timestamptz as now, %s::int as recent),
-- Seek past each distinct runs_live_health prefix, even for retired, untargeted sources.
live_keys(adapter, jurisdiction_id) as (
  (select adapter, coalesce(jurisdiction_id, '') from ingest.runs
   where kind = 'live' order by 1, 2 limit 1)
  union all
  select next_key.* from live_keys k
  cross join lateral (
    select adapter, coalesce(jurisdiction_id, '') from ingest.runs
    where kind = 'live'
      and (adapter, coalesce(jurisdiction_id, '')) > (k.adapter, k.jurisdiction_id)
    order by 1, 2 limit 1
  ) next_key
), keys as (
  select adapter, jurisdiction_id from live_keys where adapter <> 'worker-deploy'
  union select adapter, jurisdiction_id from ingest.freshness_targets
  where adapter <> 'bill-data'  -- its own query (decision 0303)
)
select k.adapter, k.jurisdiction_id, t.target, coalesce(t.in_session_only, false),
       exists (
         select 1 from core.sessions s join core.jurisdictions j on j.id = s.jurisdiction_id
         where s.jurisdiction_id = k.jurisdiction_id
           and s.start_date <= ((select now from p) at time zone j.timezone)::date
           and (s.end_date is null
                or s.end_date >= ((select now from p) at time zone j.timezone)::date)
           -- a session with a dated regular child counts only through its children (decision 0107)
           and not exists (select 1 from core.sessions c
                           where c.parent_id = s.id and c.kind = 'regular'
                             and c.start_date is not null)
       ) as in_session,
       (select l.finished_at from ingest.runs l
          where l.kind = 'live' and l.adapter <> 'worker-deploy'
            and l.adapter = k.adapter and coalesce(l.jurisdiction_id, '') = k.jurisdiction_id
            and l.status = 'succeeded' and l.finished_at is not null
          order by l.finished_at desc limit 1) as last_success,
       (select l.started_at from ingest.runs l
          where l.kind = 'live' and l.adapter <> 'worker-deploy'
            and l.adapter = k.adapter and coalesce(l.jurisdiction_id, '') = k.jurisdiction_id
          order by l.started_at desc limit 1) as last_started,
       coalesce((select count(*)::int from ingest.runs l
          where l.kind = 'live' and l.adapter <> 'worker-deploy'
            and l.adapter = k.adapter and coalesce(l.jurisdiction_id, '') = k.jurisdiction_id
            and l.status in ('failed', 'partial')
            and l.started_at > (select now from p) - interval '24 hours'), 0),
       (select coalesce(array_agg(x.status order by x.started_at desc), '{}')
          from (select status, started_at from ingest.runs l
                where l.kind = 'live' and l.adapter <> 'worker-deploy'
                  and l.adapter = k.adapter
                  and coalesce(l.jurisdiction_id, '') = k.jurisdiction_id
                  and l.status <> 'running'
                order by started_at desc limit 2) x) as last_two,
       (select coalesce(jsonb_agg(jsonb_build_object('started_at', f.started_at,
                                                     'finished_at', f.finished_at,
                                                     'status', f.status)
                                  order by f.started_at desc), '[]'::jsonb)
          from (select status, started_at, finished_at from ingest.runs l
                where l.kind = 'live' and l.adapter <> 'worker-deploy'
                  and l.adapter = k.adapter
                  and coalesce(l.jurisdiction_id, '') = k.jurisdiction_id
                  and l.status in ('failed', 'partial')
                  and l.started_at > (select now from p) - interval '24 hours'
                order by started_at desc limit (select recent from p)) f) as recent_failures,
       (select l.errors -> 0 ->> 'error' from ingest.runs l
          where l.kind = 'live' and l.adapter <> 'worker-deploy'
            and l.adapter = k.adapter
            and coalesce(l.jurisdiction_id, '') = k.jurisdiction_id
            and l.status in ('failed', 'partial') and jsonb_array_length(l.errors) > 0
          order by started_at desc limit 1) as last_error,
       coalesce(h.stale_checks, 0)
from keys k
left join ingest.freshness_targets t using (adapter, jurisdiction_id)
left join ingest.adapter_health h using (adapter, jurisdiction_id)
order by 1, 2
"""


@dataclass
class AdapterState:
    adapter: str
    jurisdiction_id: str
    target: timedelta | None
    in_session_only: bool
    in_session: bool
    last_success: datetime | None
    last_started: datetime | None
    failed_runs_24h: int
    last_two: list[str]
    recent_failures: list[dict[str, Any]]
    last_error: str | None
    prior_stale_checks: int

    # Filled by evaluate().
    status: str = "no_target"
    lag: timedelta | None = None
    stale_checks: int = 0
    # Bill data rows only (decision 0303).
    today: date | None = None
    newest_action: date | None = None
    quiet: bool = False
    # The worker-deploy row only (decision 0497).
    deploy: dict[str, Any] | None = None

    @property
    def label(self) -> str:
        j = self.jurisdiction_id.rsplit("/", 2)
        place = j[-2].split(":")[-1].upper() if len(j) >= 2 and ":" in j[-2] else ""
        if self.jurisdiction_id.endswith("country:us/government"):
            place = "Congress"
        return f"{self.adapter} ({place})" if place else self.adapter


def evaluate(s: AdapterState, now: datetime) -> None:
    failing = len(s.last_two) == 2 and all(x == "failed" for x in s.last_two)
    checked = s.target is not None and (s.in_session or not s.in_session_only)
    if s.target is None:
        s.status = "failing" if failing else "no_target"
        return
    if checked:
        age = now - s.last_success if s.last_success else None
        s.lag = max(age - s.target, timedelta(0)) if age is not None else None
        late = age is None or age > s.target
        s.stale_checks = s.prior_stale_checks + 1 if late else 0
    if failing:
        s.status = "failing"
    elif not checked:
        s.status = "out_of_session"
    elif s.stale_checks > 0:
        s.status = "stale"
    else:
        s.status = "ok"


def evaluate_bill_data(s: AdapterState, now: datetime) -> None:
    """A bill data row: stale when no bill source fetched within the target (in session or
    not; never counts as late), or when in session the newest action on or before today is
    older than QUIET_AFTER. The lag is the larger of the two overruns."""
    assert s.target is not None
    age = now - s.last_success if s.last_success else None
    late = age is None or age > s.target
    s.quiet = s.in_session and (
        s.newest_action is None or (s.today is not None and s.today - s.newest_action > QUIET_AFTER)
    )
    overruns = []
    if age is not None:
        overruns.append(max(age - s.target, timedelta(0)))
    if s.quiet and s.newest_action is not None and s.today is not None:
        overruns.append(s.today - s.newest_action - QUIET_AFTER)
    s.lag = None if age is None else max(overruns)
    s.stale_checks = s.prior_stale_checks + 1 if late or s.quiet else 0
    s.status = "stale" if s.stale_checks > 0 else "ok"


DEPLOY_SQL = """
select r.started_at, r.finished_at, r.status, r.counts, r.code_version, r.host,
       (select max(s.finished_at) from ingest.runs s
         where s.adapter = %s and s.status = 'succeeded') as last_success,
       coalesce((select h.stale_checks from ingest.adapter_health h
                 where h.adapter = %s and h.jurisdiction_id = ''), 0)
from ingest.runs r where r.adapter = %s
order by r.started_at desc limit 1
"""


def read_deploy(conn: Any) -> AdapterState | None:
    """The worker's newest self-update record, or None when no host has recorded one."""
    cur = conn.cursor()
    cur.execute(DEPLOY_SQL, (DEPLOY, DEPLOY, DEPLOY))
    row = cur.fetchone()
    conn.commit()
    if row is None:
        return None
    started, finished, status, counts, commit, host, last_success, prior = row
    counts = counts if isinstance(counts, dict) else json.loads(counts or "{}")
    since = counts.get("behind_since")
    s = AdapterState(
        DEPLOY, "", DEPLOY_LAG, False, False, last_success, started, 0, [], [], None, int(prior)
    )
    s.deploy = {
        "commit": commit,
        "host": host or "",
        "checked_at": finished or started,
        "check_status": status,
        "behind_since": datetime.fromisoformat(since) if since else None,
    }
    return s


def evaluate_deploy(s: AdapterState, now: datetime) -> None:
    """Stale when the host has been behind the newest deployable main for over DEPLOY_LAG, or
    has recorded no check for that long. The lag is the larger overrun."""
    assert s.deploy is not None
    since = s.deploy["behind_since"]
    behind = now - since if since else timedelta(0)
    silent = now - s.deploy["checked_at"]
    late = behind > DEPLOY_LAG or silent > DEPLOY_LAG
    s.lag = max(max(behind, silent) - DEPLOY_LAG, timedelta(0))
    s.stale_checks = s.prior_stale_checks + 1 if late else 0
    s.status = "stale" if late else "ok"


def alert_reason(s: AdapterState) -> str | None:
    """Return the current incident reason for a targeted adapter, or None."""
    if s.target is None:
        return None
    if s.adapter == DEPLOY:  # already an hour late when it turns stale (decision 0497)
        return "stale" if s.status == "stale" else None
    if s.status == "failing":
        return "failing"
    if s.stale_checks >= STALE_CHECKS_TO_ALERT:
        return "stale"
    return None


def read_states(conn: Any, now: datetime) -> list[AdapterState]:
    cur = conn.cursor()
    cur.execute(SNAPSHOT_SQL, (now, RECENT_FAILURES))
    out = []
    for row in cur.fetchall():
        failures = row[9] if isinstance(row[9], list) else json.loads(row[9])
        out.append(
            AdapterState(
                row[0],
                row[1],
                row[2],
                bool(row[3]),
                bool(row[4]),
                row[5],
                row[6],
                int(row[7]),
                list(row[8] or []),
                failures,
                row[10],
                int(row[11]),
            )
        )
    return out


BILL_DATA_SQL = """
with p as (select %s::timestamptz as now),
j as (
  select t.jurisdiction_id as id, t.target,
         ((select now from p) at time zone coalesce(jj.timezone, 'UTC'))::date as today
  from ingest.freshness_targets t
  left join core.jurisdictions jj on jj.id = t.jurisdiction_id
  where t.adapter = 'bill-data'
), sources as (
  select key as jurisdiction_id, value as adapter from jsonb_each_text(%s::jsonb)
  union all select id, 'openstates' from j
)
select j.id, j.target, j.today,
       exists (
         select 1 from core.sessions s where s.jurisdiction_id = j.id
           and s.start_date <= j.today and (s.end_date is null or s.end_date >= j.today)
           and not exists (select 1 from core.sessions c
                           where c.parent_id = s.id and c.kind = 'regular'
                             and c.start_date is not null)
       ) as in_session,
       f.last_fetch, f.last_started,
       -- Dated on or before the jurisdiction's own today: an effective date or a scheduled
       -- hearing never makes a state look current.
       (select max(b.last_action_on) from core.bills b
          where b.jurisdiction_id = j.id and b.last_action_on <= j.today) as newest_action,
       coalesce((select h.stale_checks from ingest.adapter_health h
                 where h.adapter = 'bill-data' and h.jurisdiction_id = j.id), 0)
from j
cross join lateral (
  -- Decision 0303: first loads count except Open States dumps. Starts include failures
  -- and unfinished runs, so seek independently of the most recent completed fetch.
  select max(fetched.finished_at) as last_fetch,
         max(case when s.adapter = 'openstates' then
           (select r.started_at from ingest.runs r
            where r.adapter = 'openstates' and coalesce(r.jurisdiction_id, '') = j.id
              and r.kind = 'live'
            order by r.started_at desc limit 1)
         else
           (select r.started_at from ingest.runs r
            where r.adapter = s.adapter and r.jurisdiction_id = j.id
              and r.kind in ('live', 'backfill')
            order by r.started_at desc limit 1)
         end) as last_started
  from sources s
  left join lateral (
    select r.finished_at from ingest.runs r
    where r.adapter = s.adapter and r.jurisdiction_id = j.id
      and (r.kind = 'live' or (r.kind = 'backfill' and r.adapter <> 'openstates'))
      and r.status in ('succeeded', 'partial') and r.finished_at <= (select now from p)
    order by r.finished_at desc limit 1
  ) fetched on true
  where s.jurisdiction_id = j.id
) f
order by 1
"""


def bill_sources() -> str:
    """Encode jurisdiction/adapter pairs for jsonb_each_text. SQL adds Open States."""
    from kestrel_ingest.fast.registry import primary_sources

    return json.dumps(
        {**primary_sources(), "ocd-jurisdiction/country:us/government": US_BILL_SOURCE}
    )


def read_bill_data(conn: Any, now: datetime) -> list[AdapterState]:
    cur = conn.cursor()
    cur.execute(BILL_DATA_SQL, (now, bill_sources()))
    out = []
    for jid, target, today, in_session, last_fetch, last_started, newest, prior in cur.fetchall():
        s = AdapterState(
            BILL_DATA,
            jid,
            target,
            False,
            bool(in_session),
            last_fetch,
            last_started,
            0,
            [],
            [],
            None,
            int(prior),
        )
        s.today, s.newest_action = today, newest
        out.append(s)
    conn.commit()
    return out


UPSERT_SQL = """
insert into ingest.adapter_health (adapter, jurisdiction_id, checked_at, target, in_session,
  last_success, last_started, lag, failed_runs_24h, recent_failures, status, stale_checks)
values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s, %s)
on conflict (adapter, jurisdiction_id) do update set
  checked_at = excluded.checked_at, target = excluded.target, in_session = excluded.in_session,
  last_success = excluded.last_success, last_started = excluded.last_started,
  lag = excluded.lag, failed_runs_24h = excluded.failed_runs_24h,
  recent_failures = excluded.recent_failures, status = excluded.status,
  stale_checks = excluded.stale_checks
"""


def _when(value: datetime | None) -> str:
    return value.strftime("%Y-%m-%d %H:%M UTC") if value else "never"


def _span(value: timedelta | None) -> str:
    if value is None:
        return "none"
    minutes = int(value.total_seconds() // 60)
    return f"{minutes} min" if minutes < 120 else f"{minutes // 60} h {minutes % 60} min"


def _detail(s: AdapterState, reason: str) -> dict[str, Any]:
    out: dict[str, Any] = {
        "reason": reason,
        "label": s.label,
        "last_success": _when(s.last_success),
        "target": _span(s.target),
        "lag": _span(s.lag),
        "failed_runs_24h": s.failed_runs_24h,
        "last_error": (s.last_error or "")[:300],
    }
    if s.adapter == BILL_DATA:
        out["newest_action"] = s.newest_action.isoformat() if s.newest_action else "none"
        out["quiet"] = s.quiet
    if s.deploy is not None:
        since = s.deploy["behind_since"]
        out["label"] = f"worker server code ({s.deploy['host']})"
        out["deployed"] = (s.deploy["commit"] or "")[:12]
        out["behind_since"] = _when(since) if since else "current"
        out["last_check"] = _when(s.deploy["checked_at"])
    return out


def write_snapshot(conn: Any, states: list[AdapterState], now: datetime) -> None:
    if not states:
        return
    cur = conn.cursor()
    cur.execute(
        "insert into ingest.adapter_health (adapter, jurisdiction_id, checked_at, target,"
        " in_session, last_success, last_started, lag, failed_runs_24h, recent_failures,"
        " status, stale_checks)"
        " select a, j, %s, t, ins, ls, lst, lg, fr, rf, st, sc"
        " from unnest(%s::text[], %s::text[], %s::interval[], %s::bool[],"
        " %s::timestamptz[], %s::timestamptz[], %s::interval[], %s::int[],"
        " %s::jsonb[], %s::text[], %s::int[])"
        " as x(a, j, t, ins, ls, lst, lg, fr, rf, st, sc)"
        " on conflict (adapter, jurisdiction_id) do update set"
        " checked_at = excluded.checked_at, target = excluded.target,"
        " in_session = excluded.in_session, last_success = excluded.last_success,"
        " last_started = excluded.last_started, lag = excluded.lag,"
        " failed_runs_24h = excluded.failed_runs_24h,"
        " recent_failures = excluded.recent_failures, status = excluded.status,"
        " stale_checks = excluded.stale_checks",
        (
            now,
            [s.adapter for s in states],
            [s.jurisdiction_id for s in states],
            [s.target for s in states],
            [s.in_session for s in states],
            [s.last_success for s in states],
            [s.last_started for s in states],
            [s.lag for s in states],
            [s.failed_runs_24h for s in states],
            [json.dumps(s.recent_failures, default=str) for s in states],
            [s.status for s in states],
            [s.stale_checks for s in states],
        ),
    )


def update_incidents(conn: Any, states: list[AdapterState], now: datetime) -> dict[str, int]:
    """Open and close incidents. Returns how many opened and closed."""
    cur = conn.cursor()
    cur.execute(
        "select adapter, jurisdiction_id from ingest.health_incidents where closed_at is null"
    )
    open_keys = {(r[0], r[1]) for r in cur.fetchall()}
    opened = closed = 0
    for s in states:
        reason = alert_reason(s)
        key = (s.adapter, s.jurisdiction_id)
        if reason and key not in open_keys:
            cur.execute(
                "insert into ingest.health_incidents (adapter, jurisdiction_id, opened_at, reason,"
                " detail) values (%s, %s, %s, %s, %s::jsonb)",
                (s.adapter, s.jurisdiction_id, now, reason, json.dumps(_detail(s, reason))),
            )
            opened += 1
        elif not reason and key in open_keys:
            cur.execute(
                "update ingest.health_incidents set closed_at = %s,"
                " detail = detail || jsonb_build_object('recovered_success', %s::text)"
                " where adapter = %s and jurisdiction_id = %s and closed_at is null",
                (now, _when(s.last_success), s.adapter, s.jurisdiction_id),
            )
            closed += 1
    return {"opened": opened, "closed": closed}


def update_outage(
    conn: Any, states: list[AdapterState], last_success: datetime | None, now: datetime
) -> None:
    """Count sustained incidents by current state and require continuous clear time to close."""
    cur = conn.cursor()
    cur.execute(
        "select adapter, jurisdiction_id from ingest.health_incidents"
        " where closed_at is null and reason <> 'outage' and opened_at <= %s",
        (now - OUTAGE_DOWN_FOR,),
    )
    sustained = {(adapter, jid) for adapter, jid in cur.fetchall()}
    eligible = [
        s
        for s in states
        if s.adapter not in (BILL_DATA, DEPLOY)
        and s.status != "no_target"
        and s.target is not None
        and (s.status == "failing" or s.target <= timedelta(hours=1))
    ]
    threshold = max(OUTAGE_SOURCES, math.ceil(OUTAGE_SHARE * len(eligible)))
    down = sorted(
        s.label
        for s in eligible
        if s.status in ("failing", "stale") and (s.adapter, s.jurisdiction_id) in sustained
    )
    stopped = last_success is None or now - last_success > OUTAGE_NO_SUCCESS
    broad = len(down) >= threshold
    cur.execute(
        "select detail from ingest.health_incidents where reason = 'outage' and closed_at is null"
    )
    row = cur.fetchone()
    detail: dict[str, Any] = {}
    if row is not None:
        detail = row[0] if isinstance(row[0], dict) else json.loads(row[0])
    if stopped or broad:
        kind = "both" if stopped and broad else "pipeline_stopped" if stopped else "broad_failure"
        detail.pop("clear_since", None)
        detail.setdefault("notified_kinds", [])
        detail.setdefault("started_with", _cause_text(kind, len(down)))
        detail.update(
            kind=kind,
            last_success=_when(last_success),
            down=down[:25],
            down_count=len(down),
            threshold=threshold,
        )
        if row is None:
            cur.execute(
                "insert into ingest.health_incidents"
                " (adapter, jurisdiction_id, opened_at, reason, detail)"
                " values ('major-outage', '', %s, 'outage', %s::jsonb)",
                (now, json.dumps(detail)),
            )
            return
    elif row is None:
        return
    else:
        if since := detail.get("clear_since"):
            if now - datetime.fromisoformat(since) >= OUTAGE_CLEAR_FOR:
                cur.execute(
                    "update ingest.health_incidents set closed_at = %s"
                    " where reason = 'outage' and closed_at is null",
                    (now,),
                )
            return
        detail["clear_since"] = now.isoformat()
    cur.execute(
        "update ingest.health_incidents set detail = %s::jsonb"
        " where reason = 'outage' and closed_at is null",
        (json.dumps(detail),),
    )


def _cause_text(kind: str, count: int) -> str:
    if kind == "pipeline_stopped":
        return "ingestion stopped"
    if kind == "broad_failure":
        return f"{count} sources down"
    return f"ingestion stopped; {count} sources down"


def _notice(
    kind: str,
    adapter: str,
    jurisdiction_id: str,
    opened_at: datetime,
    detail: dict[str, Any],
    health_url: str,
    closed_at: datetime | None = None,
    causes: tuple[str, ...] = (),
) -> Notice:
    key = f"{adapter}|{jurisdiction_id}|{opened_at.isoformat()}|{kind}"
    lines = [f"Started: {_when(opened_at)}"]
    if closed_at is None:
        key += "|" + "+".join(causes)
        cause = causes[0] if len(causes) == 1 else "both"
        subject = "Kestrel major outage: " + _cause_text(cause, detail["down_count"])
        if set(detail["notified_kinds"]).difference(causes):
            lines[0] = (
                f"Outage started earlier at {_when(opened_at)} with {detail['started_with']}."
            )
        lines.append(f"Last successful live run: {detail['last_success']}")
    else:
        subject = "Kestrel outage resolved"
        lines.extend([f"Ended: {_when(closed_at)}", f"Duration: {_span(closed_at - opened_at)}"])
    if detail.get("down"):
        lines.extend(["Sources down during outage:", *detail["down"]])
        more = detail["down_count"] - len(detail["down"])
        if more:
            lines.append(f"and {more} more")
    if health_url:
        lines.append(f"Health page: {health_url}")
    return Notice(kind, subject, "\n".join(lines), key)


IncidentKey = tuple[str, str, datetime]


@dataclass
class Incident:
    key: IncidentKey
    detail: dict[str, Any]
    notices: dict[str, str]
    closed_at: datetime | None

    def pending(self, channel: str, delivery: str) -> tuple[str, ...]:
        """First delivery shares successes. All delivery retries each channel independently."""
        kind = self.detail["kind"]
        current = {"broad_failure", "pipeline_stopped"} if kind == "both" else {kind}
        sent = (
            set(self.detail["notified_kinds"])
            if delivery == "first"
            else {
                cause
                for key in self.notices
                if key.endswith(f":{channel}") and key.startswith("alert+")
                for cause in key.split(":")[0].split("+")[1:]
            }
        )
        return tuple(sorted(current - sent))

    def due(self, kind: str, channel: str, delivery: str) -> bool:
        if kind == "recovery":
            return f"recovery:{channel}" not in self.notices and any(
                key.startswith(("alert+", "alert:")) and key.endswith(f":{channel}")
                for key in self.notices
            )
        return not self.detail.get("clear_since") and bool(self.pending(channel, delivery))


def grouped_notice(
    kind: str, incidents: list[Incident], health_url: str, causes: tuple[str, ...] = ()
) -> Notice:
    if incidents[0].key[0] == DOWNLOADS:  # only one can be open
        return download_notice(incidents[0].key[2], incidents[0].detail)
    # Only delayed recoveries can accumulate across multiple outages.
    if len(incidents) == 1:
        item = incidents[0]
        return _notice(kind, *item.key, item.detail, health_url, item.closed_at, causes)
    messages = [_notice(kind, *i.key, i.detail, "", i.closed_at) for i in incidents]
    subject = messages[0].subject
    lines = [m.text for m in messages]
    if health_url:
        lines.append(f"Health page: {health_url}")
    keys = sorted((a, j, t.isoformat()) for a, j, t in (i.key for i in incidents))
    digest = hashlib.sha256(json.dumps(keys).encode()).hexdigest()
    return Notice(kind, subject, "\n".join(lines), f"{kind}-{digest}")


def send_notices(
    conn: Any, channels: list[Channel], now: datetime, health_url: str, delivery: str
) -> dict[str, int]:
    cur = conn.cursor()
    cur.execute(
        "select adapter, jurisdiction_id, opened_at, closed_at, detail, notices"
        " from ingest.health_incidents"
        " where (reason = 'outage' and (closed_at is null or closed_at > %s))"
        " or (adapter = %s and closed_at is null)"  # no recovery message (decision 0921)
        " order by coalesce(detail->>'label', adapter), opened_at",
        (now - RECOVERY_RETRY_WINDOW, DOWNLOADS),
    )
    # Each group is its own message: outages, their recoveries, and the download warning.
    groups: dict[tuple[str, bool], list[Incident]] = {
        ("alert", False): [],
        ("recovery", False): [],
        ("alert", True): [],
    }
    for adapter, jid, opened_at, closed_at, detail, notices in cur.fetchall():
        detail = detail if isinstance(detail, dict) else json.loads(detail)
        notices = notices if isinstance(notices, dict) else json.loads(notices)
        kind = "alert" if closed_at is None else "recovery"
        groups[kind, adapter == DOWNLOADS].append(
            Incident((adapter, jid, opened_at), detail, notices, closed_at)
        )
    conn.commit()

    sent = failed = 0
    for (kind, _), incidents in groups.items():
        for channel in channels:
            due = [i for i in incidents if i.due(kind, channel.name, delivery)]
            if not due:
                continue
            notice_key = f"{kind}:{channel.name}"
            causes: tuple[str, ...] = ()
            if kind == "alert":
                causes = due[0].pending(channel.name, delivery)
                notice_key = f"alert+{'+'.join(causes)}:{channel.name}"
            notice = grouped_notice(kind, due, health_url, causes)
            try:
                channel.send(notice)
            except Exception as e:
                # Slack and email errors name no URL, so their cause is logged; any other error
                # (an ntfy or Discord URL can be secret) is named by its type only.
                cause = str(e) if isinstance(e, SlackError | EmailError) else type(e).__name__
                print(f"health: {notice_key} failed ({cause})", file=sys.stderr)
                failed += 1
                continue
            if causes:
                item = due[0]
                notified = sorted(set(item.detail["notified_kinds"]).union(causes))
                item.detail["notified_kinds"] = notified
                cur.execute(
                    "update ingest.health_incidents "
                    "set detail = jsonb_set(detail, '{notified_kinds}', %s::jsonb)"
                    " where adapter = %s and jurisdiction_id = %s and opened_at = %s",
                    (json.dumps(notified), *item.key),
                )
            cur.executemany(
                "update ingest.health_incidents"
                " set notices = notices || jsonb_build_object(%s::text, %s::text)"
                " where adapter = %s and jurisdiction_id = %s and opened_at = %s",
                [(notice_key, now.isoformat(), *i.key) for i in due],
            )
            conn.commit()
            sent += 1
            if kind == "alert" and delivery == "first":
                break
    return {"sent": sent, "send_failed": failed}


def run_check(
    conn: Any,
    channels: list[Channel],
    now: datetime,
    health_url: str = "",
    alerting: list[str] | None = None,
    delivery: str = "all",
    download_limit: int = DEFAULT_LIMIT_BYTES,
) -> dict[str, int]:
    """One health check. Commits the snapshot and incidents before any notice is sent.
    `alerting`, when given, receives the label of each source with an open incident, and the
    download measurement when it failed. `download_limit` is in bytes for 24 hours."""
    states = read_states(conn, now)
    # SNAPSHOT_SQL includes all live sources except worker-deploy. Exclude synthetic rows.
    last_success = max((s.last_success for s in states if s.last_success), default=None)
    for s in states:
        evaluate(s, now)
    for s in read_bill_data(conn, now):
        evaluate_bill_data(s, now)
        states.append(s)
    deploy = read_deploy(conn)
    if deploy is not None:
        evaluate_deploy(deploy, now)
        states.append(deploy)
    write_snapshot(conn, states, now)
    counts = update_incidents(conn, states, now)
    update_outage(conn, states, last_success, now)
    conn.commit()
    measured = update_downloads(conn, download_limit, now)
    counts.update(send_notices(conn, channels, now, health_url, delivery))
    counts["adapters"] = len(states)
    counts["unhealthy"] = sum(1 for s in states if s.status in ("stale", "failing"))
    behind = [f"{s.label}: {alert_reason(s)}" for s in states if alert_reason(s)]
    counts["alerting"] = len(behind)
    if alerting is not None:
        alerting.extend(behind)
        if not measured:
            alerting.append(f"{DOWNLOADS}: not measured")
    return counts
