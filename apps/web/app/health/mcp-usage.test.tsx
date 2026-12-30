// K-160 Done when: the health page shows MCP calls by tier and by tool, and the share of free calls
// served from cache.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { memoryKV } from "@/lib/mcp/kv";
import { kvUsage } from "@/lib/mcp/usage";
import { McpUsageTable } from "./McpUsageTable";
import HealthPage from "./page";

describe("MCP calls on the health page", () => {
  it("shows calls by tier and by tool, and the share of free calls from cache", async () => {
    const usage = kvUsage(memoryKV(), () => Date.parse("2026-11-27T15:00:00Z"));
    for (let i = 0; i < 4; i++) await usage.record({ userId: "u1", tier: "public", tool: "get_bill", cached: i > 0 });
    await usage.record({ userId: "u2", tier: "team", tool: "recent_events", cached: null });
    const html = renderToStaticMarkup(<McpUsageTable usage={await usage.today()} />);
    expect(html).toContain("Assistant (MCP) calls today");
    expect(html).toContain("Day Nov 27, 2026 (UTC)");
    expect(html).toContain("Free calls served from the shared cache: 75% (3 of 4)");
    expect(html).toContain("<td>Public</td><td class=\"num\">4</td>");
    expect(html).toContain("<td>Team</td><td class=\"num\">1</td>");
    expect(html).toContain("<td><code>get_bill</code></td><td class=\"num\">4</td>");
    expect(html).toContain("<td><code>recent_events</code></td><td class=\"num\">1</td>");
  });

  it("says so when there are no free calls yet", async () => {
    const html = renderToStaticMarkup(<McpUsageTable usage={await kvUsage(memoryKV()).today()} />);
    expect(html).toContain("Free calls served from the shared cache: —.");
  });

  it("is on the health page", async () => {
    expect(renderToStaticMarkup(await HealthPage())).toContain("Assistant (MCP) calls today");
  });
});
