// K-943 (decision 0844): the explorer's view of lobbying and rules. New kinds differ by shape and
// label, not only color, and hold 3:1 contrast in both themes; party colors stay with legislators;
// navy and amber mark only a testifying organization's own stated position; the cap keeps a busy map
// mixed with an exact "+N more"; pickers and recent picks take the new kinds; an unknown kind is a 400.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => undefined }), usePathname: () => "/connections" }));
vi.mock("next/headers", () => ({ cookies: async () => ({ get: () => undefined }) }));
vi.mock("@/lib/auth", () => ({ currentUserId: async () => null }));

import { ConnectionsExplorer, fitPad } from "@/components/ConnectionsExplorer";
import type { ConnectionEdge, ConnectionNode, ConnectionsGraph, EntityKind } from "@/lib/data/connections";
import { capConnectionsGraph, connectionEdgeLabelText, moreNote } from "@/lib/connections/graphView";
import {
  connectionEdgeStyle,
  connectionNodeFill,
  connectionNodeHollow,
  connectionNodeShape,
  type ConnectionTheme,
} from "@/lib/connections/connectionCanvas";
import { orderOptions, readRecent } from "@/lib/connections/search";
import type { SearchItem } from "@/lib/search";

const node = (kind: EntityKind, id: string, label: string, extra: Partial<ConnectionNode> = {}): ConnectionNode => ({
  key: `${kind}:${id}`,
  id,
  kind,
  label,
  sublabel: `${label} sublabel`,
  href: `/x/${id}`,
  ...extra,
});

const bill = node("bill", "b1", "WA HB 1000");
const org = node("organization", "o1", "Acme Growers");
const lobbyist = node("lobbyist", "pdc-7", "Smith Firm");
const rule = node("rule", "r1", "Rule 27-07-001", { ruleType: "rulemaking" });
const sectionNode = node("rule", "s1", "WAC 16-104-150", { ruleType: "section" });
const agency = node("agency", "a1", "Department of Agriculture");
const person = node("person", "p1", "Alex Rivera", { party: "dem" });

const GRAPH: ConnectionsGraph = {
  center: bill,
  nodes: [bill, org, lobbyist, rule, sectionNode, agency, person],
  edges: [
    { from: bill.key, to: org.key, kind: "lobbied", label: "Lobbied: 3 filings, latest 2027", proof: { label: "Smith Firm report, 2027", href: "https://pdc.example/r/3" } },
    { from: bill.key, to: org.key, kind: "testified", label: "Signed in: 2 pro", position: "pro", counts: { pro: 2, con: 0, other: 0 }, proof: { label: "Committee sign-in", href: "/bills/wa/x#hearings" } },
    { from: bill.key, to: lobbyist.key, kind: "lobbyist_bill", label: "Named the bill in 3 reports", proof: { label: "Smith Firm report", href: "https://pdc.example/r/3" } },
    { from: bill.key, to: rule.key, kind: "rule_bill", label: "Follows from HB 1000", proof: { label: "Filing 27-07-001", href: "/rules/filings/f1" } },
    { from: rule.key, to: sectionNode.key, kind: "rule_section", label: "Amends", proof: { label: "Filing 27-07-001", href: "/rules/filings/f1" } },
    { from: agency.key, to: rule.key, kind: "agency_rule", label: "Filed by", proof: { label: "Filing 27-07-001", href: "/rules/filings/f1" } },
    { from: bill.key, to: person.key, kind: "sponsor", label: "Primary sponsor" },
  ],
  asOf: "2026-12-22T12:00:00Z",
  more: [{ edge: "lobbied", kind: "organization", shown: 8, total: 12, label: "organizations that lobbied on it, ranked by filings" }],
  sources: [{ adapter: "wa-pdc", asOf: "2026-12-21T08:00:00Z" }],
};

const THEME: ConnectionTheme = {
  surface: "#faf9f7", line: "#dcd8d0", lineStrong: "#b8b2a8", ink: "#1a2332", ink2: "#3a4556", muted: "#5c6573",
  navy: "#1f3d61", s2: "#93aaca", s3: "#5d7faa", sans: "sans", amber: "#b45309", neutral: "#847d72", s1: "#c9d5e3", dem: "#2563eb",
  rep: "#dc2626", ind: "#6b7280", mono: "mono",
};

describe("K-943 node shapes and colors", () => {
  it("draws each new kind in its own shape, the old kinds as circles", () => {
    const shapes = [org, lobbyist, rule, agency].map(connectionNodeShape);
    expect(new Set(shapes).size).toBe(4);
    expect(shapes).not.toContain("circle");
    for (const n of [bill, person, node("committee", "c", "Ways"), node("statute", "s", "1.1")]) {
      expect(connectionNodeShape(n)).toBe("circle");
    }
    // A code section is the rule shape, hollow, so it reads apart from a rulemaking.
    expect(connectionNodeShape(sectionNode)).toBe(connectionNodeShape(rule));
    expect(connectionNodeHollow(sectionNode)).toBe(true);
    expect(connectionNodeHollow(rule)).toBe(false);
  });

  it("keeps party, navy, and amber off every new kind", () => {
    const forbidden = [THEME.dem, THEME.rep, THEME.ind, THEME.navy, THEME.amber];
    for (const n of [org, lobbyist, rule, sectionNode, agency]) {
      expect(forbidden).not.toContain(connectionNodeFill({ ...n, party: undefined }, THEME));
    }
    expect(connectionNodeFill(person, THEME)).toBe(THEME.dem);
  });

  it("colors a testimony line navy or amber only for the organization's own stated position", () => {
    const edge = (position: ConnectionEdge["position"]): ConnectionEdge => ({ from: "a", to: "b", kind: "testified", label: "", position });
    expect(connectionEdgeStyle("testified", THEME, edge("pro")).color).toBe(THEME.navy);
    expect(connectionEdgeStyle("testified", THEME, edge("con")).color).toBe(THEME.amber);
    for (const p of ["mixed", "other", undefined] as const) {
      expect([THEME.navy, THEME.amber]).not.toContain(connectionEdgeStyle("testified", THEME, edge(p)).color);
    }
    for (const kind of ["lobbied", "lobbyist_for", "lobbyist_bill", "agency_lobbied", "agency_rule", "rule_statute", "rule_bill", "rule_section", "section_statute"] as const) {
      expect([THEME.navy, THEME.amber, THEME.dem, THEME.rep]).not.toContain(connectionEdgeStyle(kind, THEME).color);
    }
  });

  it("holds 3:1 contrast against the page in both themes for every new kind's fill", () => {
    const css = readFileSync(join(__dirname, "..", "app/globals.css"), "utf8");
    const light = css.slice(css.indexOf(":root"), css.indexOf("@media (prefers-color-scheme: dark)"));
    const dark = css.slice(css.indexOf("@media (prefers-color-scheme: dark)"));
    const token = (block: string, name: string) => new RegExp(`--${name}:\\s*(#[0-9a-f]{6})`, "i").exec(block)![1]!;
    const lum = (hex: string) => {
      const c = [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16) / 255).map((v) => (v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
      return 0.2126 * c[0]! + 0.7152 * c[1]! + 0.0722 * c[2]!;
    };
    const ratio = (a: string, b: string) => {
      const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p);
      return (x! + 0.05) / (y! + 0.05);
    };
    for (const block of [light, dark]) {
      for (const name of ["ink-2", "muted", "s3"]) {
        expect(ratio(token(block, name), token(block, "surface")), name).toBeGreaterThanOrEqual(3);
      }
    }
  });
});

describe("K-943 the explorer", () => {
  const html = renderToStaticMarkup(<ConnectionsExplorer initialGraph={GRAPH} />);

  it("names the new kinds in the legend with their shapes", () => {
    for (const label of ["Organization", "Lobbyist or firm", "Rulemaking", "Code section", "Agency"]) expect(html).toContain(label);
    for (const shape of ["square", "diamond", "triangle", "bar"]) expect(html).toContain(`data-shape="${shape}"`);
  });

  it("adds Lobbying, Testimony, and Rules chips when the map holds those lines", () => {
    for (const label of ["Lobbying", "Testimony", "Rules"]) expect(html).toContain(`<span class="conn-chip-label">${label}</span>`);
    const plain = renderToStaticMarkup(
      <ConnectionsExplorer initialGraph={{ ...GRAPH, nodes: [bill, person], edges: [GRAPH.edges.at(-1)!], more: [], sources: [] }} />,
    );
    expect(plain).not.toContain('<span class="conn-chip-label">Lobbying</span>');
  });

  it("links each line's proof in the table", () => {
    expect(html).toContain('href="https://pdc.example/r/3"');
    expect(html).toContain('href="/rules/filings/f1"');
    expect(html).toContain("Smith Firm report, 2027");
  });

  it("says exactly how many records the cap left out", () => {
    expect(html).toContain("+4 more organizations that lobbied on it, ranked by filings.");
    expect(moreNote(GRAPH.more!)).toBe("+4 more organizations that lobbied on it, ranked by filings.");
  });

  it("cites the lobbying source beside the explorer's own", () => {
    expect(html).toContain("Public Disclosure Commission");
  });

  it("shows the plain empty-table note", () => {
    const empty = renderToStaticMarkup(
      <ConnectionsExplorer
        initialGraph={{ center: agency, nodes: [agency], edges: [], asOf: GRAPH.asOf, notes: ["No rule filings are stored yet, so this agency's rulemakings cannot show."] }}
      />,
    );
    expect(empty).toContain("No rule filings are stored yet, so this agency&#x27;s rulemakings cannot show.");
  });

  it("puts filing and sign-in counts on the line", () => {
    expect(connectionEdgeLabelText({ ...GRAPH.edges[0]!, filingCount: 3 })).toBe("3 filings");
    expect(connectionEdgeLabelText(GRAPH.edges[1]!)).toBe("2 pro");
    expect(connectionEdgeLabelText({ ...GRAPH.edges[1]!, counts: { pro: 1, con: 2, other: 0 }, position: "mixed" })).toBe("1 pro, 2 con");
  });
});

describe("K-943 phone fit", () => {
  it("leaves a phone most of its canvas for the map", () => {
    expect(fitPad(290)).toBe(26);
    expect(fitPad(900)).toBe(80);
    expect(290 - 2 * fitPad(290)).toBeGreaterThan(230);
  });
});

describe("K-943 cap", () => {
  it("keeps a busy map mixed: no single kind fills the cap, and the count left out is exact", () => {
    const center = node("bill", "c", "WA HB 1");
    const nodes: ConnectionNode[] = [center];
    const edges: ConnectionEdge[] = [];
    for (let i = 0; i < 300; i++) {
      const o = node("organization", `o${i}`, `Org ${i}`);
      nodes.push(o);
      edges.push({ from: center.key, to: o.key, kind: "lobbied", label: "" });
    }
    for (let i = 0; i < 20; i++) {
      const b = node("bill", `b${i}`, `HB ${i}`);
      nodes.push(b);
      edges.push({ from: center.key, to: b.key, kind: "similar", label: "" });
    }
    for (let i = 0; i < 10; i++) {
      const r = node("rule", `r${i}`, `Rule ${i}`);
      nodes.push(r);
      edges.push({ from: center.key, to: r.key, kind: "rule_bill", label: "" });
    }
    const capped = capConnectionsGraph(center.key, nodes, edges, 150);
    expect(capped.nodes).toHaveLength(150);
    expect(capped.nodes[0]!.key).toBe(center.key);
    expect(capped.nodes.filter((n) => n.kind === "bill")).toHaveLength(21);
    expect(capped.nodes.filter((n) => n.kind === "rule")).toHaveLength(10);
    expect(capped.omitted).toBe(nodes.length - 150);
    expect(capped.byKind).toEqual({ organization: 181 });
    // Every kept node still reaches the center.
    const keys = new Set(capped.nodes.map((n) => n.key));
    for (const n of capped.nodes.slice(1)) expect(capped.edges.some((e) => e.to === n.key && keys.has(e.from))).toBe(true);
  });
});

describe("K-943 pickers and recent picks", () => {
  it("offers lobbying organizations and lobbyists from search", () => {
    const items: SearchItem[] = [
      { kind: "lobbying", id: "0190a5b4-0000-7000-8000-000000000001", title: "Acme Growers", href: "/lobbying/orgs/0190a5b4-0000-7000-8000-000000000001", context: "Organization" },
      { kind: "lobbying", id: "pdc-7", title: "Smith Firm", href: "/lobbying/lobbyists/pdc-7", context: "Washington lobbyist or firm" },
    ];
    const picks = orderOptions(items, "smith");
    expect(picks.map((p) => p.kind)).toEqual(["organization", "lobbyist"]);
    expect(picks[1]!.id).toBe("pdc-7");
  });

  it("keeps the new kinds in recent picks and drops an unknown kind", () => {
    const raw = JSON.stringify([
      { kind: "organization", id: "o1", label: "Acme", context: "Organization" },
      { kind: "lobbyist", id: "pdc-7", label: "Smith Firm", context: "Lobbyist" },
      { kind: "rule", id: "r1", label: "Rule 27-07-001", context: "Rulemaking" },
      { kind: "agency", id: "a1", label: "Agriculture", context: "Agency" },
      { kind: "widget", id: "w1", label: "Widget", context: "?" },
    ]);
    expect(readRecent(raw).map((p) => p.kind)).toEqual(["organization", "lobbyist", "rule", "agency"]);
  });
});

describe("K-943 /api/connections", () => {
  it("answers 400 to an unknown kind, as a center and in the path finder", async () => {
    const { GET } = await import("@/app/api/connections/route");
    expect((await GET(new Request("http://localhost/api/connections?kind=widget&id=1"))).status).toBe(400);
    expect(
      (await GET(new Request("http://localhost/api/connections?fromKind=bill&fromId=1&toKind=widget&toId=2"))).status,
    ).toBe(400);
  });

  it("answers 400 to an unknown panel mode", async () => {
    const { GET } = await import("@/app/api/connections/route");
    expect((await GET(new Request("http://localhost/api/connections?kind=bill&id=1&only=everything"))).status).toBe(400);
  });

  it("answers 400 to a rules search shorter than two letters", async () => {
    const { GET } = await import("@/app/api/connections/route");
    expect((await GET(new Request("http://localhost/api/connections?q=a"))).status).toBe(400);
  });
});
