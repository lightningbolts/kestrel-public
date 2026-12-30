// K-892 (decision 0795): the connections explorer's controls — filter chips (swatch, count, check,
// aria-pressed), the node legend in the canvas colors, the fixed side-panel action order, and the
// Scope control in the URL / hidden when scopeAvailable is false.
import { readFileSync } from "node:fs";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { ConnectionsExplorer, panelActionOrder } from "@/components/ConnectionsExplorer";
import type { ConnectionsGraph } from "@/lib/data/connections";

const SAMPLE: ConnectionsGraph = {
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

const counts = (html: string) =>
  [...html.matchAll(/conn-chip-count">(\d+)<\/span>/g)].map((m) => Number(m[1])).sort((a, b) => a - b);

describe("K-892 side-panel action order", () => {
  it("puts Open page first, omits inapplicable actions, and never changes the order", () => {
    expect(panelActionOrder({ isCenter: true, pinned: false, expanded: true, loading: false })).toEqual(["open", "pin"]);
    expect(panelActionOrder({ isCenter: false, pinned: false, expanded: false, loading: false })).toEqual(["open", "center", "expand", "pin"]);
    expect(panelActionOrder({ isCenter: false, pinned: false, expanded: true, loading: false })).toEqual(["open", "center", "collapse", "pin"]);
    expect(panelActionOrder({ isCenter: false, pinned: true, expanded: false, loading: false })).toEqual(["open", "center", "expand", "unpin"]);
    // While a node's expansion loads, Expand is omitted rather than shown disabled.
    expect(panelActionOrder({ isCenter: false, pinned: false, expanded: false, loading: true })).toEqual(["open", "center", "pin"]);
  });

  it("renders Open page before the Pin toggle for the center node", () => {
    const html = renderToStaticMarkup(<ConnectionsExplorer initialGraph={SAMPLE} />);
    expect(html.indexOf("Open page")).toBeGreaterThan(-1);
    expect(html.indexOf("Open page")).toBeLessThan(html.indexOf("Pin"));
  });
});

describe("K-892 filter chips", () => {
  it("renders the five groups as toggle chips with aria-pressed, a swatch, and a count", () => {
    const html = renderToStaticMarkup(<ConnectionsExplorer initialGraph={SAMPLE} />);
    for (const label of ["Similar bills", "Policy direction", "Statutes", "Sponsors &amp; overlap", "Committees"]) {
      expect(html).toContain(label);
    }
    // All five are on by default, so five pressed chips.
    expect((html.match(/conn-chip on/g) ?? []).length).toBe(5);
    // Each chip carries a swatch drawn from the canvas token (a CSS var) and a count.
    expect((html.match(/conn-chip-swatch/g) ?? []).length).toBe(5);
    expect(html).toContain("stroke:var(--");
    expect((html.match(/conn-chip-count/g) ?? []).length).toBe(5);
    // One policy edge, one sponsor edge, one statute edge; no similar or committee edges.
    expect(counts(html)).toEqual([0, 0, 1, 1, 1]);
  });

  it("shows a check and reserves its width on the pressed chips", () => {
    const html = renderToStaticMarkup(<ConnectionsExplorer initialGraph={SAMPLE} />);
    expect((html.match(/conn-chip-check/g) ?? []).length).toBe(5);
    expect(html).toContain("✓");
  });
});

describe("K-892 node legend", () => {
  it("draws the node dots in the exact canvas colors and names the number", () => {
    const html = renderToStaticMarkup(<ConnectionsExplorer initialGraph={SAMPLE} />);
    for (const token of ["var(--s2)", "var(--dem)", "var(--rep)", "var(--ind)", "var(--muted)", "var(--s3)"]) {
      expect(html).toContain(token);
    }
    expect(html).toContain("blue Democrat, red Republican, gray other");
    expect(html).toContain("Number on a line: similarity or bills in common.");
  });
});

describe("K-892 scope control", () => {
  it("is hidden when scopeAvailable is false and shown when true", () => {
    const hidden = renderToStaticMarkup(<ConnectionsExplorer initialGraph={SAMPLE} />);
    expect(hidden).not.toContain("All states");

    const shown = renderToStaticMarkup(
      <ConnectionsExplorer initialGraph={{ ...SAMPLE, scopeAvailable: true }} />,
    );
    expect(shown).toContain("This state");
    expect(shown).toContain("All states");
  });

  it("marks All states pressed when the URL opens on scope=all", () => {
    const html = renderToStaticMarkup(
      <ConnectionsExplorer initialGraph={{ ...SAMPLE, scopeAvailable: true }} initialScope="all" />,
    );
    expect(html).toContain("All states");
    // The All states segment is the pressed one.
    expect(/aria-pressed="true"[^>]*>All states/.test(html)).toBe(true);
  });

  it("keeps the scope in the URL on every request", () => {
    const src = readFileSync("components/ConnectionsExplorer.tsx", "utf8");
    expect(src).toContain("scope: scopeRef.current");
    expect(src).toContain("window.history.replaceState");
  });
});
