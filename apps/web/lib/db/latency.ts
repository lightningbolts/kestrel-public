// Alert latency benchmarks (K-870, decision 0778): reads the latest precomputed rollup from
// ingest.latency_benchmark_runs, written on a schedule by `python -m kestrel_ingest.benchmark`.
// Runs one cheap single-row query so /health never scans raw events or deliveries (AGENTS.md rule 25).
import { readPublic } from "./index";

export type HopStats = {
  count: number;
  coverage: number | null;
  missing_rate: number | null;
  p50: number | null;
  p95: number | null;
  p99: number | null;
  max: number | null;
};

export type LatencyGroup = {
  jurisdiction: string;
  samples: number;
  within_target: number;
  compared: number;
  within_subminute?: number;
  subminute_compared?: number;
  within_subminute_detect?: number;
  subminute_detect_compared?: number;
  date_lag_future_count?: number;
  date_lag_historical_count?: number;
  metrics: Record<string, HopStats>;
};

export type LatencyBenchmarkReport = {
  asOf: Date | null;
  since: Date | null;
  until: Date | null;
  overall: LatencyGroup | null;
  jurisdictions: LatencyGroup[];
};

type RawSummaryGroup = {
  samples: number;
  within_target: number;
  compared: number;
  within_subminute?: number;
  subminute_compared?: number;
  within_subminute_detect?: number;
  subminute_detect_compared?: number;
  date_lag_future_count?: number;
  date_lag_historical_count?: number;
  metrics: Record<string, HopStats>;
};

type BenchmarkRunRow = {
  created_at: Date;
  since: Date | null;
  until: Date;
  summary: Record<string, RawSummaryGroup> | null;
};

export const LATENCY_SQL = `
select created_at, since, until, summary
from ingest.latency_benchmark_runs
where event_type is null
order by created_at desc
limit 1`;

export async function readLatencyBenchmarks(): Promise<LatencyBenchmarkReport> {
  const rows = await readPublic<BenchmarkRunRow>(LATENCY_SQL);
  const row = rows[0];
  if (!row || !row.summary) {
    return { asOf: null, since: null, until: null, overall: null, jurisdictions: [] };
  }
  const summary = row.summary;
  const overallRaw = summary.overall;
  const overall: LatencyGroup | null = overallRaw ? { jurisdiction: "overall", ...overallRaw } : null;
  const jurisdictions: LatencyGroup[] = Object.entries(summary)
    .filter(([key]) => key !== "overall")
    .map(([jurisdiction, group]) => ({ jurisdiction, ...group }))
    .sort((a, b) => a.jurisdiction.localeCompare(b.jurisdiction));
  return {
    asOf: row.created_at,
    since: row.since,
    until: row.until,
    overall,
    jurisdictions,
  };
}
