// MCP calls today (K-160, decision 0157, point 7): calls by plan and by tool, and the share of
// free calls the shared cache answered, from the counts in MCP_USAGE. Counts only, no user.
import type { UsageReport } from "@/lib/mcp/usage";
import { ALL_TOOLS, PLAN_NAMES, type Tier } from "@/lib/mcp/tiers";
import { formatCount, formatDate } from "@/lib/format";

const TIERS: Tier[] = ["public", "advocate", "team", "firm"];

export function McpUsageTable({ usage }: { usage: UsageReport }) {
  const share = usage.freeCalls ? `${Math.round((usage.freeFromCache / usage.freeCalls) * 100)}%` : "—";
  return (
    <section className="section" aria-labelledby="mcp-usage">
      <h2 id="mcp-usage">Assistant (MCP) calls today</h2>
      <p className="source">
        Day {formatDate(usage.day)} (UTC). From Kestrel&apos;s daily assistant call counts, which are close but not exact. Free calls
        served from the shared cache: {share}
        {usage.freeCalls ? ` (${formatCount(usage.freeFromCache)} of ${formatCount(usage.freeCalls)})` : ""}.
      </p>
      <div className="ac-flat scroll-x">
        <table className="t">
          <thead>
            <tr>
              <th scope="col">Plan</th>
              <th scope="col" className="num">Calls</th>
            </tr>
          </thead>
          <tbody>
            {TIERS.map((t) => (
              <tr key={t}>
                <td>{PLAN_NAMES[t]}</td>
                <td className="num">{formatCount(usage.byTier[t])}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="ac-flat scroll-x mt-5">
        <table className="t">
          <thead>
            <tr>
              <th scope="col">Tool</th>
              <th scope="col" className="num">Calls</th>
            </tr>
          </thead>
          <tbody>
            {ALL_TOOLS.map((t) => (
              <tr key={t}>
                <td>
                  <code>{t}</code>
                </td>
                <td className="num">{formatCount(usage.byTool[t])}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}
