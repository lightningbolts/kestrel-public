"""The latency report counted in Python, as it was before K-1132. The report is now one
SQL statement; test_benchmark_db.py checks it against this on random samples."""

from collections.abc import Iterable

from kestrel_ingest.benchmark.report import CLOCKS, HISTORICAL_LAG_DAYS, HOPS, Row

# The read as it was: every sample, sent here.
SAMPLES = """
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
    where s.detected_at < %s order by s.detected_at
"""


def metrics(row: Row) -> Row:
    out = {}
    for hop in HOPS:
        a, b = (row.get(CLOCKS.get(k, k + "_at")) for k in hop.split("_to_"))
        out[hop + "_ms"] = round((b - a).total_seconds() * 1000, 3) if a and b else None
    out["date_lag_days"] = row.get("date_lag_days")
    return out


def stats(values: list[float], total: int) -> Row:
    values.sort()
    n = len(values)

    def pct(p: int) -> float | None:
        if not n:
            return None
        i, r = divmod((n - 1) * p, 100)
        return round(values[i] + (values[min(i + 1, n - 1)] - values[i]) * r / 100, 3)

    return dict(
        count=n,
        coverage=n / total if total else None,
        missing_rate=1 - n / total if total else None,
        p50=pct(50),
        p95=pct(95),
        p99=pct(99),
        max=pct(100),
    )


def summarize(rows: Iterable[Row]) -> dict[str, Row]:
    def group() -> Row:
        return dict(
            samples=0,
            within_target=0,
            compared=0,
            within_subminute=0,
            subminute_compared=0,
            within_subminute_detect=0,
            subminute_detect_compared=0,
            date_lag_future_count=0,
            date_lag_historical_count=0,
            metrics={k: [] for k in metrics({})},
        )

    groups = {"overall": group()}
    for row in rows:
        name = row["jurisdiction"]
        if name not in groups:
            groups[name] = group()
        values = metrics(row)
        for g in (groups["overall"], groups[name]):
            g["samples"] += 1
            for k, v in values.items():
                if v is not None:
                    g["metrics"][k].append(v)
            delay = values["posted_to_detected_ms"]
            if row.get("target_ms") is not None and delay is not None and delay >= 0:
                g["compared"] += 1
                g["within_target"] += delay <= row["target_ms"]
            if delay is not None and delay >= 0:
                g["subminute_detect_compared"] += 1
                g["within_subminute_detect"] += delay <= 60_000
            total_delay = values["posted_to_delivered_ms"]
            if total_delay is not None and total_delay >= 0:
                g["subminute_compared"] += 1
                g["within_subminute"] += total_delay <= 60_000
            lag = values["date_lag_days"]
            if lag is not None:
                if lag < 0:
                    g["date_lag_future_count"] += 1
                elif lag > HISTORICAL_LAG_DAYS:
                    g["date_lag_historical_count"] += 1
    for g in groups.values():
        g["metrics"] = {k: stats(v, g["samples"]) for k, v in g["metrics"].items()}
    return groups
