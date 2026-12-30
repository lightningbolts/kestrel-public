// K-943 review (decision 0844): the findings in the explorer, the bill panel, and the picker search.
// A bill with no related bills still asks for its lobbying and rules (1); a two-letter search uses
// only prefixes and whole words, never an unanchored substring (4); a slow center or path response
// never overwrites a newer one (9); collapsing removes what hung off the collapsed record (10); the
// cap counts what every expansion left out, and keeps each expansion's "+N more" and sources (11).
import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { ClientBase } from "pg";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => undefined }), usePathname: () => "/x" }));

import { BillConnections } from "@/components/BillConnections";
import { BillConnectionsLobbyRules } from "@/components/BillConnectionsLobbyRules";
import { combineConnectionsGraphs, moreNote } from "@/lib/connections/graphView";
import { searchRuleEntities } from "@/lib/data/connectionsLobbyRules";
import type { ConnectionEdge, ConnectionNode, ConnectionsGraph, EntityKind } from "@/lib/data/connections";
import type { BillGraphData } from "@/lib/data/billGraph";

const node = (kind: EntityKind, id: string): ConnectionNode => ({ key: `${kind}:${id}`, id, kind, label: `${kind} ${id}`, sublabel: "", href: `/x/${id}` });
const link = (a: ConnectionNode, b: ConnectionNode, kind: ConnectionEdge["kind"] = "lobbied"): ConnectionEdge => ({ from: a.key, to: b.key, kind, label: "" });
const graph = (center: ConnectionNode, nodes: ConnectionNode[], edges: ConnectionEdge[], extra: Partial<ConnectionsGraph> = {}): ConnectionsGraph => ({
  center,
  nodes: [center, ...nodes],
  edges,
  asOf: "2026-12-22T00:00:00Z",
  ...extra,
});

describe("K-943 review 1: a bill with no related bills", () => {
  it("still asks for its lobbying and rules, drawing its own section", () => {
    const empty = { centerId: "b1", nodes: [], edges: [] } as unknown as BillGraphData;
    const el = BillConnections({
      graph: empty,
      billPath: "/bills/wa/2025-26/hb-1",
      view: "graph",
      mine: false,
      workspace: null,
      overlay: null,
      billSource: { adapter: null, asOf: null },
    }) as { type: unknown; props: { billId: string; standalone?: boolean } } | null;
    expect(el?.type).toBe(BillConnectionsLobbyRules);
    expect(el?.props).toEqual({ billId: "b1", standalone: true });
  });
});

describe("K-943 review 4: a two-letter picker search", () => {
  it("matches only prefixes and whole words, never an unanchored two-letter substring", async () => {
    const sent: { sql: string; params: unknown[] }[] = [];
    const fake = { query: async (sql: string, params: unknown[] = []) => (sent.push({ sql, params }), { rows: [] }) } as unknown as ClientBase;
    await searchRuleEntities(fake, "of");
    const reads = sent.filter((q) => /^\s*(select|with)/i.test(q.sql));
    expect(reads.length).toBeGreaterThan(0);
    for (const q of reads) {
      for (const p of q.params) {
        if (typeof p !== "string" || !p.includes("%")) continue;
        // A pattern may end in % (a prefix); one that also starts with % needs three letters.
        if (p.startsWith("%")) expect(p.replace(/%/g, "").length, `${p} in ${q.sql}`).toBeGreaterThanOrEqual(3);
      }
    }
    // The agencies are still reachable by the start of their name.
    expect(reads.some((q) => /from core\.agencies/.test(q.sql) && q.params.includes("of%"))).toBe(true);
  });
});

describe("K-943 review 9: a slow response never overwrites a newer one", () => {
  it("checks that a center or path request is still the newest before using its answer", () => {
    const src = readFileSync(join(__dirname, "..", "components/ConnectionsExplorer.tsx"), "utf8");
    const body = (from: string, to: string) => src.slice(src.indexOf(from), src.indexOf(to));
    for (const [from, to] of [["const loadEntity", "const runPath"], ["const runPath", "const expandNode"]] as const) {
      const fn = body(from, to);
      expect(fn, from).toMatch(/const gen = \+\+genRef\.current/);
      expect(fn, from).toMatch(/if \(genRef\.current !== gen\) return;[\s\S]*setGraph/);
    }
  });
});

describe("K-943 review 10 and 11: expansions combined from the whole map", () => {
  const bill = node("bill", "b");
  const org = node("organization", "o");
  const lobbyist = node("lobbyist", "pdc-1");
  const bill2 = node("bill", "b2");
  const base = graph(bill, [org], [link(bill, org)]);
  const orgExp = graph(org, [lobbyist], [link(org, lobbyist, "lobbyist_for")]);
  const lobbyExp = graph(lobbyist, [bill2], [link(lobbyist, bill2, "lobbyist_bill")]);

  it("drops what hung off a collapsed record", () => {
    const open = combineConnectionsGraphs(base, [orgExp, lobbyExp], 150);
    expect(open.nodes.map((n) => n.key)).toEqual(expect.arrayContaining([lobbyist.key, bill2.key]));
    // The organization collapsed: the lobbyist's own expansion is still cached, but no longer reaches the bill.
    const collapsed = combineConnectionsGraphs(base, [lobbyExp], 150);
    expect(collapsed.nodes.map((n) => n.key).sort()).toEqual([bill.key, org.key].sort());
    expect(collapsed.omitted).toBe(0);
  });

  it("keeps a map with two centers (a path with none found) whole", () => {
    const other = node("agency", "a");
    const pathGraph = graph(bill, [org, other], [link(bill, org)]);
    const out = combineConnectionsGraphs(pathGraph, [], 150);
    expect(out.nodes.map((n) => n.key)).toContain(other.key);
  });

  it("counts what every expansion left out, not only the last", () => {
    const orgs = Array.from({ length: 40 }, (_, i) => node("organization", `x${i}`));
    const a = graph(bill, orgs, orgs.map((o) => link(bill, o)));
    const first = combineConnectionsGraphs(base, [a], 20);
    expect(first.omitted).toBe(42 - 20);
    const kept = first.nodes.find((n) => n.kind === "organization" && n.key !== org.key)!;
    const five = Array.from({ length: 5 }, (_, i) => node("bill", `y${i}`));
    const b = graph(kept, five, five.map((y) => link(kept, y, "lobbied")));
    const second = combineConnectionsGraphs(base, [a, b], 20);
    expect(second.omitted).toBe(42 + 5 - 20);
    expect(second.byKind.organization! + (second.byKind.bill ?? 0)).toBe(second.omitted);
  });

  it("keeps each expansion's ranked groups and sources", () => {
    const withMore = graph(org, [lobbyist], [link(org, lobbyist, "lobbyist_for")], {
      more: [{ edge: "lobbied", kind: "bill", shown: 10, total: 30, label: "bills its reports name, newest first" }],
      sources: [{ adapter: "wa-pdc", asOf: "2026-12-21T00:00:00Z" }],
    });
    const out = combineConnectionsGraphs({ ...base, sources: [{ adapter: "wa-wsr", asOf: null }] }, [withMore], 150);
    expect(out.sources!.map((s) => s.adapter).sort()).toEqual(["wa-pdc", "wa-wsr"]);
    expect(out.more).toHaveLength(1);
    expect(moreNote(out.more!, bill.key)).toBe("+20 more bills its reports name, newest first (organization o).");
  });
});
