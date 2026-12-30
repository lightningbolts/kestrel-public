// Health page data (spec section 12, Operations): each adapter's last successful live run, its lag
// behind the freshness target, and its recent failures. Reads ingest.adapter_health, which the
// health job (python -m kestrel_ingest.health) rewrites every 5 minutes, so the page runs no heavy
// query (AGENTS.md rule 25). docs/decisions/0019-k13-ingest-health.md
import { readPublic } from "./index";

export type AdapterStatus = "ok" | "stale" | "failing" | "out_of_session" | "no_target";

export type RecentFailure = { started_at: string; finished_at: string | null; status: string };

export type AdapterHealth = {
  adapter: string;
  jurisdiction_id: string;
  status: AdapterStatus;
  last_success: Date | null;
  last_started: Date | null;
  target_seconds: number | null;
  /** Seconds past the freshness target; 0 when on time; null when not checked. */
  lag_seconds: number | null;
  failed_runs_24h: number;
  recent_failures: RecentFailure[];
};

/** asOf is when the health job last ran; null when it has never run. */
export type HealthReport = { asOf: Date | null; adapters: AdapterHealth[] };

export const HEALTH_SQL = `
select adapter, jurisdiction_id, status, last_success, last_started,
       extract(epoch from target)::int as target_seconds,
       extract(epoch from lag)::int as lag_seconds,
       failed_runs_24h, recent_failures, checked_at
from ingest.adapter_health
where checked_at = (select max(checked_at) from ingest.adapter_health)
order by adapter, jurisdiction_id`;

export async function readHealth(): Promise<HealthReport> {
  const rows = await readPublic<AdapterHealth & { checked_at: Date }>(HEALTH_SQL);
  const adapters: AdapterHealth[] = rows.map((r) => {
    const a: AdapterHealth & { checked_at?: Date } = { ...r };
    delete a.checked_at;
    return a;
  });
  return { asOf: rows[0]?.checked_at ?? null, adapters };
}
