import { readFileSync } from "node:fs";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { ConnectionsExplorer } from "@/components/ConnectionsExplorer";
import { entityKey, isEntityKind, type ConnectionsGraph } from "@/lib/data/connections";
import { isPublicPath } from "@/lib/route";

const SAMPLE_GRAPH: ConnectionsGraph = {
  center: {
    key: "bill:01900000-0000-7000-8000-000000000001",
    id: "01900000-0000-7000-8000-000000000001",
    kind: "bill",
    label: "WA HB 1427",
    sublabel: "Solar consumer protections (In committee, expands)",
    href: "/bills/wa/2025-2026/hb-1427",
    direction: "expands",
    position: "support",
  },
  nodes: [
    {
      key: "bill:01900000-0000-7000-8000-000000000001",
      id: "01900000-0000-7000-8000-000000000001",
      kind: "bill",
      label: "WA HB 1427",
      sublabel: "Solar consumer protections (In committee, expands)",
      href: "/bills/wa/2025-2026/hb-1427",
      direction: "expands",
      position: "support",
    },
    {
      key: "bill:01900000-0000-7000-8000-000000000002",
      id: "01900000-0000-7000-8000-000000000002",
      kind: "bill",
      label: "OR HB 2100",
      sublabel: "Residential solar disclosure",
      href: "/bills/or/2025/hb-2100",
      direction: "expands",
    },
    {
      key: "person:01900000-0000-7000-8000-000000000003",
      id: "01900000-0000-7000-8000-000000000003",
      kind: "person",
      label: "Jane Doe",
      sublabel: "D-43",
      href: "/people/01900000-0000-7000-8000-000000000003",
      party: "dem",
    },
  ],
  edges: [
    {
      from: "bill:01900000-0000-7000-8000-000000000001",
      to: "bill:01900000-0000-7000-8000-000000000002",
      kind: "policy_same",
      label: "Other state, 86%, both expands",
      similarity: 0.86,
    },
    {
      from: "bill:01900000-0000-7000-8000-000000000001",
      to: "person:01900000-0000-7000-8000-000000000003",
      kind: "sponsor",
      label: "Primary sponsor",
    },
  ],
  asOf: "2026-12-18T00:00:00.000Z",
};

describe("K-884 universal connections explorer", () => {
  it("validates entity kinds and registers /connections and /api/connections publicly", () => {
    expect(isEntityKind("bill")).toBe(true);
    expect(isEntityKind("person")).toBe(true);
    expect(isEntityKind("committee")).toBe(true);
    expect(isEntityKind("statute")).toBe(true);
    expect(isEntityKind("unknown")).toBe(false);
    expect(entityKey("bill", "abc")).toBe("bill:abc");
    expect(isPublicPath("/connections")).toBe(true);
    expect(isPublicPath("/api/connections")).toBe(true);
  });

  it("renders Web/Tree/Table controls, edge metrics, and workspace position overlay", () => {
    const html = renderToStaticMarkup(<ConnectionsExplorer initialGraph={SAMPLE_GRAPH} />);
    expect(html).toContain("WA HB 1427");
    expect(html).toContain("OR HB 2100");
    expect(html).toContain("Other state, 86%, both expands");
    expect(html).toContain("Primary sponsor");
    expect(html).toContain("workspace: support");
    expect(html).toContain("Web");
    expect(html).toContain("Tree");
    expect(html).toContain("Table");
  });

  it("links to /connections from Bill, Person, Committee, and Statute pages", () => {
    expect(readFileSync("components/BillConnections.tsx", "utf8")).toContain("/connections?kind=bill");
    expect(readFileSync("app/(public)/people/[id]/page.tsx", "utf8")).toContain("/connections?kind=person");
    expect(readFileSync("app/(public)/committees/[id]/page.tsx", "utf8")).toContain("/connections?kind=committee");
    expect(readFileSync("app/(public)/law/[state]/[cite]/page.tsx", "utf8")).toContain("/connections?kind=statute");
  });
});
