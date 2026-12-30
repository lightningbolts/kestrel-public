// The public ingestion health page (decisions 0001 and 0019): run times, targets, and counts, never
// error text. It sits in the public frame (K-321, decision 0394): the site header, PageShell, and
// sections with the scale's spacing.
import { MenuSelect } from "@/components/MenuSelect";
import { CONGRESS } from "@/lib/congress";
import type { ReactNode } from "react";
import { PageShell } from "@/components/PageShell";
import type { AdapterStatus, HealthReport } from "@/lib/db/health";
import { formatDateTime, plural } from "@/lib/format";

function when(value: Date | string | null): string {
  if (!value) return "Never";
  return formatDateTime(value);
}

/** A target or a lag: seconds, minutes, hours, and past 48 hours whole days ("145 days", K-337). The em dash marks none. */
export function duration(seconds: number | null): string {
  if (seconds === null) return "—";
  if (seconds < 120) return `${seconds} s`;
  if (seconds < 7200) return `${Math.round(seconds / 60)} min`;
  if (seconds < 48 * 3600) return `${Math.round(seconds / 3600)} h`;
  return plural(Math.round(seconds / 86400), "day");
}

const STATUS: Record<AdapterStatus, string> = {
  ok: "On time",
  stale: "Behind target",
  failing: "Failing",
  out_of_session: "Out of session",
  no_target: "No target",
};

function place(jurisdictionId: string): string {
  if (!jurisdictionId) return "All";
  if (jurisdictionId.endsWith("country:us/government")) return CONGRESS;
  const m = /\/(?:state|territory|district):([a-z]+)\//.exec(jurisdictionId);
  return m?.[1] ? m[1].toUpperCase() : jurisdictionId;
}

const filters = { ...STATUS, never: "Never" };
export function HealthTable({ report, children, query = "", status = "" }: {
  report: HealthReport; children?: ReactNode; query?: string; status?: string;
}) {
  const matches = (a: HealthReport["adapters"][number], key: string) =>
    key === "never" ? !a.last_started : a.status === key;
  const needle = query.trim().toLowerCase();
  const rows = report.adapters.filter((a) =>
    (!Object.hasOwn(filters, status) || matches(a, status)) &&
    `${a.adapter} ${place(a.jurisdiction_id)} ${a.jurisdiction_id}`.toLowerCase().includes(needle),
  );
  const failures = report.adapters.flatMap((a) =>
    a.recent_failures.map((f) => ({
      ...f,
      adapter: a.adapter,
      jurisdiction_id: a.jurisdiction_id,
    })),
  );
  failures.sort((x, y) => (x.started_at < y.started_at ? 1 : -1));
  return (
    <PageShell
      crumbs="Kestrel / Ingestion health"
      title="Ingestion health"
      below={
        <p className="source">
          As of {report.asOf ? when(report.asOf) : "never: the health check has not run yet"}. Source: Kestrel&apos;s
          adapter run log and freshness targets, checked every 5 minutes. Backfill runs are excluded.
        </p>
      }
    >
      <div className="ac-page">
        {report.adapters.length > 0 && (
          <div className="pp-stats triage">
            {(["ok", "stale", "failing", "never"] as const).map((key) => (
              <div key={key}>
                <b><a href={`?status=${key}#adapters`}>{report.adapters.filter((a) => matches(a, key)).length}</a></b>
                <span>{key === "never" ? "Never run" : filters[key]}</span>
              </div>
            ))}
          </div>
        )}
        <p className="mt-0">
          Each <code>bill-data</code> row is one legislature. It falls behind when none of its bill sources has fetched
          from the legislature in 2 days, in session or not; a load from the Open States bulk file does not count. In
          session, it also falls behind when its newest action dated on or before today is more than 14 days old.
          Freshness targets below mark when a source is behind; alerts go out only during a major outage (sub-minute pollers probe every 15–30 seconds and write a
          run on changes or on their 5-minute safety sweep); measured detection and delivery speed is in{" "}
          <a href="#alert-latency">Alert latency benchmarks</a> below.
        </p>
        {report.adapters.length === 0 ? (
          <p>No adapter runs are recorded yet.</p>
        ) : (
          <>
            <form id="adapters" className="row gap-8" action="/health#adapters">
              <input key={query} type="search" name="q" size={26} defaultValue={query} placeholder="Adapter or jurisdiction" aria-label="Adapter or jurisdiction" />
              <MenuSelect name="status" label="Status" defaultValue={status}
                options={[{ value: "", label: "All" }, ...Object.entries(filters).map(([value, label]) => ({ value, label }))]} />
              <button className="btn" type="submit">Filter</button>
            </form>
            {!rows.length && <p>No matching adapters. <a href="/health#adapters">Clear filters</a></p>}
            <div className="ac-flat scroll-x">
              <table className="t">
                <thead>
                  <tr>
                    <th scope="col">Adapter</th>
                    <th scope="col">Jurisdiction</th>
                    <th scope="col">Status</th>
                    <th scope="col">Last successful run</th>
                    <th scope="col" className="num">
                      Freshness target
                    </th>
                    <th scope="col" className="num">
                      Behind target
                    </th>
                    <th scope="col" className="num">
                      Failed runs, last 24 h
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((a) => (
                    <tr data-status={a.status} key={`${a.adapter}|${a.jurisdiction_id}`}>
                      <td>{a.adapter}</td>
                      <td>{place(a.jurisdiction_id)}</td>
                      <td>{STATUS[a.status]}</td>
                      <td>{when(a.last_success)}</td>
                      <td className="num">{duration(a.target_seconds)}</td>
                      <td className="num">{duration(a.lag_seconds)}</td>
                      <td className="num">{a.failed_runs_24h}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <section className="section" aria-labelledby="failed-runs">
              <h2 id="failed-runs">Recent failed runs</h2>
              {failures.length === 0 ? (
                <p>No failed runs in the last 24 hours.</p>
              ) : (
                <div className="ac-flat scroll-x">
                  <table className="t">
                    <thead>
                      <tr>
                        <th scope="col">Adapter</th>
                        <th scope="col">Jurisdiction</th>
                        <th scope="col">Started</th>
                        <th scope="col">Finished</th>
                        <th scope="col">Result</th>
                      </tr>
                    </thead>
                    <tbody>
                      {failures.map((f) => (
                        <tr key={`${f.adapter}|${f.jurisdiction_id}|${f.started_at}`}>
                          <td>{f.adapter}</td>
                          <td>{place(f.jurisdiction_id)}</td>
                          <td>{when(f.started_at)}</td>
                          <td>{when(f.finished_at)}</td>
                          <td>{f.status === "partial" ? "Partial" : "Failed"}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>
          </>
        )}
        {children}
      </div>
    </PageShell>
  );
}
