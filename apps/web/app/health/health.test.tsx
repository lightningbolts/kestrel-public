import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { isPublic } from "@/lib/route";
import { readHealth, type HealthReport } from "@/lib/db/health";
import { readLatencyBenchmarks, type LatencyBenchmarkReport } from "@/lib/db/latency";
import { HealthTable } from "./HealthTable";
import { LatencyBenchmarksTable } from "./LatencyBenchmarksTable";
import HealthPage from "./page";

const REPORT: HealthReport = {
  asOf: new Date("2026-11-20T12:00:00Z"),
  adapters: [
    {
      adapter: "govinfo-billstatus",
      jurisdiction_id: "ocd-jurisdiction/country:us/government",
      status: "stale",
      last_success: new Date("2026-11-20T10:30:00Z"),
      last_started: new Date("2026-11-20T11:58:00Z"),
      target_seconds: 1800,
      lag_seconds: 3600,
      failed_runs_24h: 2,
      recent_failures: [
        { started_at: "2026-11-20T11:00:00+00:00", finished_at: "2026-11-20T11:01:00+00:00", status: "failed" },
        { started_at: "2026-11-20T11:50:00+00:00", finished_at: null, status: "partial" },
      ],
    },
    {
      adapter: "wa-wslws",
      jurisdiction_id: "ocd-jurisdiction/country:us/state:wa/government",
      status: "out_of_session",
      last_success: null,
      last_started: null,
      target_seconds: 300,
      lag_seconds: null,
      failed_runs_24h: 0,
      recent_failures: [],
    },
  ],
};

describe("health page", () => {
  it("reads the health snapshot as kestrel_web and says when the check has not run", async () => {
    const report = await readHealth();
    expect(report).toEqual({ asOf: null, adapters: [] });
    const html = renderToStaticMarkup(<HealthTable report={report} />);
    expect(html).toContain("the health check has not run yet");
    expect(html).toContain("No adapter runs are recorded yet.");
    // K-321: the source names the run log in plain words (copy C-10), not its table names.
    expect(html).toContain("Source: Kestrel&#x27;s adapter run log and freshness targets");
  });

  it("renders the page itself", async () => {
    const html = renderToStaticMarkup(await HealthPage());
    expect(html).toContain("<h1>Ingestion health</h1>");
  });

  it("shows status, last success, lag, and recent failures for each adapter", () => {
    const html = renderToStaticMarkup(<HealthTable report={REPORT} />);
    // K-321: times read as every other page's (formatDateTime), and counts are right-aligned.
    expect(html).toContain("As of Nov 20, 2026, 4:00 AM PST");
    expect(html).toContain(
      "<td>govinfo-billstatus</td><td>Congress</td><td>Behind target</td><td>Nov 20, 2026, 2:30 AM PST</td>" +
        '<td class="num">30 min</td><td class="num">60 min</td><td class="num">2</td>',
    );
    expect(html).toContain("<td>wa-wslws</td><td>WA</td><td>Out of session</td><td>Never</td>");
    // Newest failure first, with no error text (decision 0001: the page is public).
    const recent = html.slice(html.indexOf("Recent failed runs"));
    expect(recent.indexOf("Nov 20, 2026, 3:50 AM PST")).toBeLessThan(recent.indexOf("Nov 20, 2026, 3:00 AM PST"));
    expect(recent).toContain("<td>Partial</td>");
    expect(recent).toContain("<td>Failed</td>");
  });

  it("links the full counts and combines a jurisdiction search with never run", () => {
    const html = renderToStaticMarkup(<HealthTable report={REPORT} query="WA" status="never" />);
    expect(html).toContain('href="?status=stale#adapters">1</a>');
    expect(html).toContain('data-status="out_of_session"');
    expect(html.split("Recent failed runs")[0]).not.toContain("govinfo-billstatus");
    expect(html).toContain("govinfo-billstatus");
  });

  it("is marked public", () => {
    expect(isPublic(HealthPage)).toBe(true);
  });

  it("reads the latency benchmark snapshot as kestrel_web and handles empty state", async () => {
    const benchmark = await readLatencyBenchmarks();
    expect(benchmark).toEqual({ asOf: null, since: null, until: null, overall: null, jurisdictions: [] });
    const html = renderToStaticMarkup(<LatencyBenchmarksTable benchmark={benchmark} />);
    expect(html).toContain("Alert latency benchmarks");
    expect(html).toContain("the latency benchmark has not run yet");
    expect(html).toContain("No alert latency benchmark run is recorded yet.");
  });

  it("renders per-jurisdiction latency benchmarks with separate calendar-day lag", () => {
    const emptyHop = { count: 0, coverage: null, missing_rate: null, p50: null, p95: null, p99: null, max: null };
    const benchmark: LatencyBenchmarkReport = {
      asOf: new Date("2026-12-17T20:00:00Z"),
      since: new Date("2026-11-17T20:00:00Z"),
      until: new Date("2026-12-17T20:00:00Z"),
      overall: {
        jurisdiction: "overall",
        samples: 42,
        within_target: 38,
        compared: 40,
        within_subminute: 28,
        subminute_compared: 30,
        within_subminute_detect: 39,
        subminute_detect_compared: 40,
        date_lag_future_count: 2,
        date_lag_historical_count: 3,
        metrics: {
          actual_to_posted_ms: { count: 5, coverage: 0.12, missing_rate: 0.88, p50: 120_000, p95: 180_000, p99: 180_000, max: 180_000 },
          posted_to_detected_ms: { count: 40, coverage: 0.95, missing_rate: 0.05, p50: 45_000, p95: 240_000, p99: 600_000, max: 900_000 },
          detected_to_delivered_ms: { count: 30, coverage: 0.71, missing_rate: 0.29, p50: 12_000, p95: 30_000, p99: 60_000, max: 90_000 },
          posted_to_delivered_ms: { count: 30, coverage: 0.71, missing_rate: 0.29, p50: 62_000, p95: 270_000, p99: 650_000, max: 950_000 },
          actual_to_delivered_ms: emptyHop,
          date_lag_days: { count: 42, coverage: 1, missing_rate: 0, p50: 1, p95: 2, p99: 3, max: 4 },
        },
      },
      jurisdictions: [
        {
          jurisdiction: "ocd-jurisdiction/country:us/state:wa/government",
          samples: 25,
          within_target: 25,
          compared: 25,
          within_subminute: 20,
          subminute_compared: 20,
          within_subminute_detect: 25,
          subminute_detect_compared: 25,
          metrics: {
            actual_to_posted_ms: { count: 5, coverage: 0.2, missing_rate: 0.8, p50: 135_000, p95: 240_000, p99: 240_000, max: 240_000 },
            posted_to_detected_ms: { count: 25, coverage: 1, missing_rate: 0, p50: 30_000, p95: 180_000, p99: 240_000, max: 300_000 },
            detected_to_delivered_ms: { count: 20, coverage: 0.8, missing_rate: 0.2, p50: 10_000, p95: 20_000, p99: 30_000, max: 40_000 },
            posted_to_delivered_ms: { count: 20, coverage: 0.8, missing_rate: 0.2, p50: 45_000, p95: 200_000, p99: 260_000, max: 320_000 },
            actual_to_delivered_ms: { count: 5, coverage: 0.2, missing_rate: 0.8, p50: 180_000, p95: 300_000, p99: 300_000, max: 300_000 },
            date_lag_days: { count: 25, coverage: 1, missing_rate: 0, p50: 0, p95: 1, p99: 1, max: 1 },
          },
        },
      ],
    };
    const html = renderToStaticMarkup(<LatencyBenchmarksTable benchmark={benchmark} />);
    expect(html).toContain("As of Dec 17, 2026, 12:00 PM PST");
    expect(html).toContain("<td>All jurisdictions</td><td class=\"num\">42</td><td class=\"num\">2 min (n=5)</td><td class=\"num\">45 s (n=40)</td><td class=\"num\">4 min</td><td class=\"num\">12 s (n=30)</td><td class=\"num\">62 s (n=30)</td><td class=\"num\">39 / 40</td><td class=\"num\">28 / 30</td><td class=\"num\">—</td><td class=\"num\">1 day (2 future, 3 &gt;14d)</td>");
    expect(html).toContain("<td>WA</td><td class=\"num\">25</td><td class=\"num\">2 min (n=5)</td><td class=\"num\">30 s (n=25)</td><td class=\"num\">3 min</td><td class=\"num\">10 s (n=20)</td><td class=\"num\">45 s (n=20)</td><td class=\"num\">25 / 25</td><td class=\"num\">20 / 20</td><td class=\"num\">3 min (n=5)</td><td class=\"num\">0 days</td>");
  });
});
