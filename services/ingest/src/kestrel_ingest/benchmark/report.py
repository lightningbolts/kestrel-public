"""Exact linear percentiles over events, with a separate denominator for each hop."""

import json
from datetime import UTC, datetime
from typing import Any

type Row = dict[str, Any]
HOPS = (
    "actual_to_posted",
    "posted_to_fetched",
    "fetched_to_detected",
    "detected_to_queued",
    "queued_to_delivered",
    "posted_to_detected",
    "posted_to_delivered",
    "actual_to_detected",
    "actual_to_delivered",
    "detected_to_delivered",
)
CLOCKS = {"actual": "occurred_at", "posted": "source_posted_at"}


HISTORICAL_LAG_DAYS = 14


def _interval(hop: str) -> str:
    a, b = (CLOCKS.get(k, k + "_at") for k in hop.split("_to_"))
    return f"round(extract(epoch from (r.{b} - r.{a})) * 1000, 3)::float8 as {hop}_ms"


_METRICS = (*(hop + "_ms" for hop in HOPS), "date_lag_days")

# Counted in the database (K-1132): the refresh job sent all of about 41,000 samples here
# every 15 minutes to be counted. Each metric comes back as its count and four percentiles.
SUMMARY = f"""
with s as materialized (
    select j.id as jurisdiction,s.occurred_at,s.source_posted_at,s.fetched_at,s.detected_at,
           s.queued_at,s.delivered_at,
           (s.detected_at at time zone j.timezone)::date - s.occurred_on as date_lag_days,
           case when not t.in_session_only or exists (
               select 1 from core.sessions x where x.jurisdiction_id=j.id
               and (x.start_date is null
                    or x.start_date <= (s.detected_at at time zone j.timezone)::date)
               and (x.end_date is null
                    or x.end_date >= (s.detected_at at time zone j.timezone)::date)
           ) then extract(epoch from t.target)::float8*1000 end as target_ms
    from ingest.latency_samples s join core.jurisdictions j on j.id=s.jurisdiction_id
    left join lateral (
        select * from ingest.freshness_targets f where f.adapter=s.adapter
        and f.jurisdiction_id in ('',s.jurisdiction_id)
        order by f.jurisdiction_id desc limit 1
    ) t on true
    where s.detected_at >= coalesce(%s::timestamptz,'-infinity')
    and s.detected_at < %s and s.event_type=coalesce(%s::text,s.event_type)
), m as materialized (
    select r.jurisdiction, r.target_ms, r.date_lag_days, {", ".join(map(_interval, HOPS))} from s r
)
select jurisdiction, count(*),
       count(*) filter (where posted_to_detected_ms >= 0 and posted_to_detected_ms <= target_ms),
       count(*) filter (where posted_to_detected_ms >= 0 and target_ms is not null),
       count(*) filter (where posted_to_delivered_ms >= 0 and posted_to_delivered_ms <= 60000),
       count(*) filter (where posted_to_delivered_ms >= 0),
       count(*) filter (where posted_to_detected_ms >= 0 and posted_to_detected_ms <= 60000),
       count(*) filter (where posted_to_detected_ms >= 0),
       count(*) filter (where date_lag_days < 0),
       count(*) filter (where date_lag_days > {HISTORICAL_LAG_DAYS}),
       {
    ", ".join(
        f"count({k}), percentile_cont(array[0.5,0.95,0.99,1]) within group (order by {k})"
        for k in _METRICS
    )
}
  from m group by grouping sets ((), (jurisdiction))
 order by grouping(jurisdiction) desc, jurisdiction
"""
_COUNTS = (
    "samples",
    "within_target",
    "compared",
    "within_subminute",
    "subminute_compared",
    "within_subminute_detect",
    "subminute_detect_compared",
    "date_lag_future_count",
    "date_lag_historical_count",
)


def _group(row: Any) -> Row:
    n = len(_COUNTS)
    total = row[0]
    found = {}
    for i, k in enumerate(_METRICS):
        count, points = row[n + 2 * i], row[n + 2 * i + 1] or [None] * 4
        p50, p95, p99, top = (None if v is None else round(float(v), 3) for v in points)
        found[k] = dict(
            count=count,
            coverage=count / total if total else None,
            missing_rate=1 - count / total if total else None,
            p50=p50,
            p95=p95,
            p99=p99,
            max=top,
        )
    return {**dict(zip(_COUNTS, row[:n], strict=True)), "metrics": found}


def report(
    conn: Any,
    since: datetime | None = None,
    until: datetime | None = None,
    event_type: str | None = None,
    save: bool = False,
) -> dict[str, Row]:
    until = until or datetime.now(UTC)
    cur = conn.cursor()
    cur.execute(SUMMARY, (since, until, event_type))
    result = {r[0] or "overall": _group(r[1:]) for r in cur.fetchall()}
    if save:
        cur.execute(
            """insert into ingest.latency_benchmark_runs
            (since,until,event_type,summary) values (%s,%s,%s,%s::jsonb)""",
            (since, until, event_type, json.dumps(result)),
        )
        conn.commit()
    return result


def markdown(result: dict[str, Row]) -> str:
    lines = ["# Alert latency", "", "Times in milliseconds. Date lag counts local calendar days."]
    for name, g in result.items():
        lines.extend(
            [
                "",
                f"## {name} ({g['samples']} samples)",
                "",
                f"Within freshness target: {g['within_target']} of {g['compared']} events.",
                f"Calendar lag anomalies: {g.get('date_lag_future_count', 0)} future-dated,"
                f" {g.get('date_lag_historical_count', 0)} over {HISTORICAL_LAG_DAYS} days old.",
                "",
                "| Hop | Count | Coverage | p50 | p95 | p99 | Max |",
                "|---|---:|---:|---:|---:|---:|---:|",
            ]
        )
        for k, v in g["metrics"].items():
            coverage = f"{v['coverage']:.1%}" if v["coverage"] is not None else "—"
            numbers = " | ".join(
                str(v[p]) if v[p] is not None else "—" for p in ("p50", "p95", "p99", "max")
            )
            lines.append(f"| {k} | {v['count']} | {coverage} | {numbers} |")
    return "\n".join(lines)
