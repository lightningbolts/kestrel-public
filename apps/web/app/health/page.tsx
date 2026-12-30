import { one } from "@/lib/page";
import * as route from "@/lib/route";
import { readHealth } from "@/lib/db/health";
import { readLatencyBenchmarks } from "@/lib/db/latency";
import { McpUsageSlot, readMcpUsageToday } from "@/lib/workspace-slots/server";
import { HealthTable } from "./HealthTable";
import { LatencyBenchmarksTable } from "./LatencyBenchmarksTable";

// Read on every request: the page reports live ingestion state.
export const dynamic = "force-dynamic";

export const metadata = {
  title: "Ingestion health",
  description: "Live status, freshness targets, alert latency benchmarks, and recent failures for Kestrel data adapters.",
};

// Public: run times and counts only, no error text (docs/decisions/0001-k01-local-database.md).
export default route.public(async function HealthPage(
  { searchParams }: { searchParams?: Promise<Record<string, string | string[] | undefined>> } = {},
) {
  const sp = await searchParams;
  // The adapter table, latency benchmarks, and MCP counts are independent: read them at once (K-325).
  const [report, benchmark, usage] = await Promise.all([
    readHealth(),
    readLatencyBenchmarks(),
    readMcpUsageToday(),
  ]);
  return (
    <HealthTable report={report} query={one(sp?.q)} status={one(sp?.status)}>
      <LatencyBenchmarksTable benchmark={benchmark} />
      <McpUsageSlot usage={usage} />
    </HealthTable>
  );
});
