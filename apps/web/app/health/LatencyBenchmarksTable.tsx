// Public alert latency benchmarks section on /health (K-870, decision 0778).
// Shows per-jurisdiction measured hop latencies separately from calendar-day lag.
import { CONGRESS } from "@/lib/congress";
import type { HopStats, LatencyBenchmarkReport, LatencyGroup } from "@/lib/db/latency";
import { formatCount, formatDateTime, plural } from "@/lib/format";

function place(jurisdictionId: string): string {
  if (jurisdictionId === "overall") return "All jurisdictions";
  if (jurisdictionId.endsWith("country:us/government")) return CONGRESS;
  const m = /\/(?:state|territory|district):([a-z]+)\//.exec(jurisdictionId);
  return m?.[1] ? m[1].toUpperCase() : jurisdictionId;
}

/** Format a millisecond latency cleanly: ms, s, min, h, or whole days; em dash when absent. */
export function formatLatencyMs(ms: number | null | undefined): string {
  if (ms === null || ms === undefined || Number.isNaN(ms)) return "—";
  const sign = ms < 0 ? "-" : "";
  const abs = Math.abs(ms);
  if (abs < 1000) return `${sign}${Math.round(abs)} ms`;
  const seconds = abs / 1000;
  if (seconds < 120) return `${sign}${Math.round(seconds)} s`;
  if (seconds < 7200) return `${sign}${Math.round(seconds / 60)} min`;
  if (seconds < 48 * 3600) return `${sign}${Math.round(seconds / 3600)} h`;
  return `${sign}${plural(Math.round(seconds / 86400), "day")}`;
}

function formatDays(days: number | null | undefined): string {
  if (days === null || days === undefined || Number.isNaN(days)) return "—";
  const rounded = Math.round(days * 10) / 10;
  return Number.isInteger(rounded) ? plural(rounded, "day") : `${rounded} days`;
}

function ratio(within: number | undefined, compared: number | undefined): string {
  if (!compared) return "—";
  return `${formatCount(within ?? 0)} / ${formatCount(compared)}`;
}

function formatHop(hop: HopStats | undefined, which: "p50" | "p95", showCount = false): string {
  const formatted = formatLatencyMs(hop?.[which]);
  if (!showCount || formatted === "—" || !hop?.count) return formatted;
  return `${formatted} (n=${formatCount(hop.count)})`;
}

function formatLagCell(group: LatencyGroup): string {
  const base = formatDays(group.metrics.date_lag_days?.p50);
  if (base === "—") return base;
  const notes: string[] = [];
  if (group.date_lag_future_count) notes.push(`${formatCount(group.date_lag_future_count)} future`);
  if (group.date_lag_historical_count) {
    notes.push(`${formatCount(group.date_lag_historical_count)} >14d`);
  }
  return notes.length > 0 ? `${base} (${notes.join(", ")})` : base;
}

export function LatencyBenchmarksTable({ benchmark }: { benchmark: LatencyBenchmarkReport }) {
  const rows: LatencyGroup[] = [
    ...(benchmark.overall ? [benchmark.overall] : []),
    ...benchmark.jurisdictions,
  ];

  return (
    <section className="section" aria-labelledby="alert-latency">
      <h2 id="alert-latency">Alert latency benchmarks</h2>
      <p className="source">
        {benchmark.asOf
          ? `As of ${formatDateTime(benchmark.asOf)}${
              benchmark.since && benchmark.until
                ? ` (${formatDateTime(benchmark.since)} to ${formatDateTime(benchmark.until)})`
                : ""
            }. `
          : "As of never: the latency benchmark has not run yet. "}
        Source: Kestrel&apos;s independent source probes, ingestion run log, and alert delivery log.{" "}
        <strong>Source publish delay</strong> is an upper bound on how long a legislature takes to post an event
        after it happens on the floor (measured when our independent probe first sees it; official roll-call XML often
        takes 1–2 hours, while early floor feeds are much faster). <strong>Kestrel latency</strong> (posted to
        detected, detected to delivered, and Kestrel total) measures our own speed once observed, with separate
        under-1-minute counts for detection and delivery. Counts in parentheses (<code>n=</code>) show how many
        matched observations back each hop so small samples are visible. Calendar-day lag is listed separately
        when a legislature publishes dates without a time of day, noting any future-dated or &gt;14-day-old
        actions included in the window.
      </p>
      {rows.length === 0 ? (
        <p>No alert latency benchmark run is recorded yet.</p>
      ) : (
        <div className="ac-flat scroll-x">
          <table className="t">
            <thead>
              <tr>
                <th scope="col">Jurisdiction</th>
                <th scope="col" className="num">
                  Samples
                </th>
                <th scope="col" className="num">
                  Source publish delay (p50)
                </th>
                <th scope="col" className="num">
                  Posted to detected (p50)
                </th>
                <th scope="col" className="num">
                  Posted to detected (p95)
                </th>
                <th scope="col" className="num">
                  Detected to delivered (p50)
                </th>
                <th scope="col" className="num">
                  Kestrel total (p50)
                </th>
                <th scope="col" className="num">
                  Detected &lt;1 min
                </th>
                <th scope="col" className="num">
                  Delivered &lt;1 min
                </th>
                <th scope="col" className="num">
                  Floor to delivered (p50)
                </th>
                <th scope="col" className="num">
                  Calendar lag (p50)
                </th>
              </tr>
            </thead>
            <tbody>
              {rows.map((g) => {
                const m = g.metrics;
                return (
                  <tr key={g.jurisdiction}>
                    <td>{place(g.jurisdiction)}</td>
                    <td className="num">{formatCount(g.samples)}</td>
                    <td className="num">{formatHop(m.actual_to_posted_ms, "p50", true)}</td>
                    <td className="num">{formatHop(m.posted_to_detected_ms, "p50", true)}</td>
                    <td className="num">{formatHop(m.posted_to_detected_ms, "p95")}</td>
                    <td className="num">{formatHop(m.detected_to_delivered_ms, "p50", true)}</td>
                    <td className="num">{formatHop(m.posted_to_delivered_ms, "p50", true)}</td>
                    <td className="num">{ratio(g.within_subminute_detect, g.subminute_detect_compared)}</td>
                    <td className="num">{ratio(g.within_subminute, g.subminute_compared)}</td>
                    <td className="num">{formatHop(m.actual_to_delivered_ms, "p50", true)}</td>
                    <td className="num">{formatLagCell(g)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
