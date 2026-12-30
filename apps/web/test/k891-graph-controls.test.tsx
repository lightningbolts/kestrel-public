// K-891 (decision 0794): the shared GraphControls cluster and its wiring into the three graphs.
// Renders the controls directly (buttons, disabled state, title) and checks the components actually
// use them, organize on `o`, auto-organize after Expand all, and that Connections gains Expand all.
import { readFileSync } from "node:fs";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { GraphControls } from "@/lib/graph/GraphControls";
import { connectionEdgeLabelText } from "@/lib/connections/graphView";
import { ConnectionsExplorer } from "@/components/ConnectionsExplorer";
import type { ConnectionsGraph } from "@/lib/data/connections";

const read = (p: string) => readFileSync(new URL(`../${p}`, import.meta.url), "utf8");

const SAMPLE_GRAPH: ConnectionsGraph = {
  center: { key: "bill:1", id: "1", kind: "bill", label: "WA HB 1001", sublabel: "Solar consumer protections", href: "/bills/wa/2025-26/hb-1001" },
  nodes: [
    { key: "bill:1", id: "1", kind: "bill", label: "WA HB 1001", sublabel: "Solar consumer protections", href: "/bills/wa/2025-26/hb-1001" },
    { key: "bill:2", id: "2", kind: "bill", label: "OR HB 2100", sublabel: "Residential solar disclosure", href: "/bills/or/2025/hb-2100" },
    { key: "person:3", id: "3", kind: "person", label: "Jane Doe", sublabel: "D-43", href: "/people/3", party: "dem" },
    { key: "statute:4", id: "4", kind: "statute", label: "19.65.010", sublabel: "Clean Energy Standards", href: "/law/wa/19.65.010" },
  ],
  edges: [
    { from: "bill:1", to: "bill:2", kind: "policy_same", label: "Other state, 86%, both expands", similarity: 0.86 },
    { from: "bill:1", to: "person:3", kind: "sponsor", label: "Primary sponsor" },
    { from: "bill:1", to: "statute:4", kind: "statute", label: "Amends statute" },
  ],
  asOf: "2026-12-18T00:00:00.000Z",
};

describe("GraphControls (K-891)", () => {
  const render = (canOrganize: boolean) =>
    renderToStaticMarkup(
      <GraphControls
        zoomReadoutRef={{ current: null }}
        onZoomOut={() => {}}
        onZoomIn={() => {}}
        onFit={() => {}}
        onOrganize={() => {}}
        onToggleFullscreen={() => {}}
        fullscreen={false}
        canOrganize={canOrganize}
      />,
    );

  it("renders the zoom cluster with the Organize button and its title", () => {
    const html = render(true);
    expect(html).toContain('class="law-web-zoom"');
    expect(html).toContain("Zoom out");
    expect(html).toContain("Zoom in");
    expect(html).toContain("Fit");
    expect(html).toContain("Organize");
    expect(html).toContain('title="Organize layout (O)"');
    expect(html).toContain("Full screen");
    expect(html).toContain('class="law-web-zoom-pct"');
  });

  it("disables Organize under three nodes", () => {
    expect(render(false)).toContain("disabled");
    expect(render(true)).not.toContain('disabled="">Organize');
  });
});

describe("connections edge-label text (K-891)", () => {
  it("shows a percent for similar and policy edges, a bill count for co-sponsor overlap, and nothing for structural edges", () => {
    expect(connectionEdgeLabelText({ from: "a", to: "b", kind: "similar", label: "Similar", similarity: 0.71 })).toBe("71%");
    expect(connectionEdgeLabelText({ from: "a", to: "b", kind: "policy_same", label: "x", similarity: 0.5 })).toBe("50%");
    expect(connectionEdgeLabelText({ from: "a", to: "b", kind: "cosponsor_overlap", label: "88 shared bills", sharedCount: 88 })).toBe("88 bills");
    expect(connectionEdgeLabelText({ from: "a", to: "b", kind: "cosponsor_overlap", label: "1 shared bill", sharedCount: 1 })).toBe("1 bill");
    expect(connectionEdgeLabelText({ from: "a", to: "b", kind: "committee_member", label: "Chair" })).toBe("");
    expect(connectionEdgeLabelText({ from: "a", to: "b", kind: "sponsor", label: "Primary sponsor" })).toBe("");
    expect(connectionEdgeLabelText({ from: "a", to: "b", kind: "statute", label: "Amends" })).toBe("");
    expect(connectionEdgeLabelText({ from: "a", to: "b", kind: "companion", label: "Companion bill" })).toBe("");
  });
});

describe("organize wiring across the three graphs (K-891)", () => {
  it("StatuteWeb, BillGraph, and ConnectionsExplorer all use GraphControls and organize on `o`", () => {
    for (const file of ["components/StatuteWeb.tsx", "components/BillGraph.tsx", "components/ConnectionsExplorer.tsx"]) {
      const src = read(file);
      expect(src).toContain("GraphControls");
      expect(src).toContain("organize");
      expect(src).toContain('e.key === "o"');
    }
  });

  it("StatuteWeb and BillGraph auto-organize after Expand all", () => {
    for (const file of ["components/StatuteWeb.tsx", "components/BillGraph.tsx", "components/ConnectionsExplorer.tsx"]) {
      expect(read(file)).toContain("organizeAfter");
    }
  });

  it("ConnectionsExplorer adds Expand all beside Collapse all", () => {
    const src = read("components/ConnectionsExplorer.tsx");
    expect(src).toContain("Expand all");
    expect(src).toContain("Collapse all");
    const html = renderToStaticMarkup(<ConnectionsExplorer initialGraph={SAMPLE_GRAPH} />);
    expect(html).toContain("Expand all");
    expect(html).toContain("Collapse all");
    expect(html).toContain("Organize");
  });
});
