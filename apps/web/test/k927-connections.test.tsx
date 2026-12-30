// K-927: the Connections table stacks on a phone like the site's other tables, so the page never
// scrolls sideways.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => undefined }), usePathname: () => "/connections" }));

import { ConnectionsExplorer } from "@/components/ConnectionsExplorer";
import type { ConnectionNode, ConnectionsGraph } from "@/lib/data/connections";

const node = (id: string, label: string, sublabel: string): ConnectionNode => ({
  key: `bill:${id}`,
  id,
  kind: "bill",
  label,
  sublabel,
  href: `/bills/wa/2025-26/${id}`,
});
const center = node("1", "HB 1000", "Concerning residential tenant screening reports");
const other = node("2", "SB 5555", "Concerning comprehensive residential landlord-tenant protections");
const graph: ConnectionsGraph = {
  center,
  nodes: [center, other],
  edges: [{ from: center.key, to: other.key, kind: "similar", label: "Similarity 0.91, same policy direction" }],
  asOf: "2026-12-20T12:00:00Z",
};

describe("the connections table (K-927)", () => {
  const html = renderToStaticMarkup(<ConnectionsExplorer initialGraph={graph} />);

  it("has a key whose longest item may wrap", () => {
    const css = readFileSync(join(__dirname, "..", "app/styles/dashboards.css"), "utf8");
    expect(css.match(/\.conn-legend-item \{[^}]*\}/)?.[0]).not.toContain("nowrap");
  });

  it("is a stack table", () => {
    expect(html).toContain('<table class="t stack">');
  });

  it("names every cell but the row's title once the header is gone", () => {
    const row = html.slice(html.indexOf("<tbody>"), html.indexOf("</tbody>"));
    expect(row).toContain('<td data-label="Connected record">');
    expect(row).toContain('<td data-label="Type">');
    expect(row).toContain('<td data-label="Relationship &amp; metrics">');
    expect(row).toContain('<td data-label="">');
  });
});
