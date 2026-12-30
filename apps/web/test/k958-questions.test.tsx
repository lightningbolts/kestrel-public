// K-958 (decision 0860): the question buttons, the first view, the votes filter, the plain
// no-votes sentence, and where names are written, from pure functions and the server's own HTML.
import { readFileSync } from "node:fs";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => undefined }), usePathname: () => "/connections" }));

import { ConnectionsExplorer } from "@/components/ConnectionsExplorer";
import type { ConnectionEdge, ConnectionEdgeKind, ConnectionNode, ConnectionsGraph, EntityKind } from "@/lib/data/connections";
import { connectionEdgeStyle, type ConnectionTheme } from "@/lib/connections/connectionCanvas";
import { connectionEdgeLabelText, firstView } from "@/lib/connections/graphView";
import { placeConnectionLabels, segmentHitsBox, type ConnectionLabelInput } from "@/lib/connections/labels";
import { answerable, openingQuestion, questionHref, questionKinds, questionsFor } from "@/lib/connections/questions";
import { parseView } from "@/lib/connections/view";

const node = (kind: EntityKind, id: string, extra: Partial<ConnectionNode> = {}): ConnectionNode => ({
  key: `${kind}:${id}`, id, kind, label: `${kind} ${id}`, sublabel: "", href: `/x/${id}`, ...extra,
});
/** A map whose center has `counts[kind]` links of each kind, each to its own record. */
function map(center: ConnectionNode, counts: Partial<Record<ConnectionEdgeKind, number>>, extra: Partial<ConnectionsGraph> = {}): ConnectionsGraph {
  const other: Partial<Record<ConnectionEdgeKind, EntityKind>> = {
    lobbied: "organization", testified: "organization", vote_break: center.kind === "bill" ? "person" : "bill", votes_with: "person",
    statute: "statute", sponsor: center.kind === "bill" ? "person" : "bill", lobbyist_for: "lobbyist", agency_lobbied: "agency",
    rule_statute: "statute", rule_section: "rule",
  };
  const nodes = [center];
  const edges: ConnectionEdge[] = [];
  for (const [kind, n] of Object.entries(counts) as [ConnectionEdgeKind, number][]) {
    for (let i = 0; i < n; i++) {
      const to = node(other[kind] ?? "bill", `${kind}-${i}`, kind === "rule_section" ? { ruleType: "section" } : {});
      nodes.push(to);
      edges.push({ from: center.key, to: to.key, kind, label: `${kind} ${i}` });
    }
  }
  return { center, nodes, edges, asOf: "2026-12-22T12:00:00Z", ...extra };
}
const BILL = node("bill", "b");
const PERSON = node("person", "p", { party: "dem" });
const render = (g: ConnectionsGraph, ask: string | null = null, view?: "table") =>
  renderToStaticMarkup(<ConnectionsExplorer initialGraph={g} initialAsk={ask} initialView={view} />);
const asks = (html: string) => [...html.matchAll(/class="conn-ask"[^>]*>([^<]+)</g)].map((m) => m[1]);

describe("K-958 the questions", () => {
  it("asks each kind of record its own questions, each a set of links", () => {
    const labels = (n: ConnectionNode) => questionsFor(n).map((q) => [q.label, ...q.kinds]);
    expect(labels(BILL)).toEqual([
      ["Who is working on it?", "lobbied", "testified", "lobbyist_bill"],
      ["Who crossed party lines?", "vote_break"],
      ["What law does it change?", "statute"],
      ["What is like it?", "similar", "companion", "policy_same", "policy_opposing"],
    ]);
    expect(labels(PERSON)).toEqual([
      ["Who votes like them?", "votes_with"],
      ["Where did they break with their party?", "vote_break"],
      ["What have they sponsored?", "sponsor"],
    ]);
    expect(labels(node("organization", "o"))).toEqual([
      ["What do they lobby on?", "lobbied", "testified"],
      ["Who lobbies for them?", "lobbyist_for"],
      ["Which agencies?", "agency_lobbied"],
    ]);
    expect(labels(node("rule", "r", { ruleType: "rulemaking" }))).toEqual([
      ["Which law is behind it?", "rule_statute", "rule_bill"],
      ["What sections change?", "rule_section"],
    ]);
  });

  it("offers only questions the loaded map answers", () => {
    expect(answerable(map(BILL, { vote_break: 1, statute: 2, sponsor: 9 })).map((q) => q.id)).toEqual(["crossed", "law"]);
    expect(asks(render(map(BILL, { vote_break: 1, statute: 2, sponsor: 9 })))).toEqual([
      "Who crossed party lines?", "What law does it change?", "Everything",
    ]);
    // A link between two other records is no answer about this one.
    const far = map(BILL, { statute: 1 });
    far.edges.push({ from: "person:x", to: "bill:y", kind: "vote_break", label: "" });
    expect(answerable(far).map((q) => q.id)).toEqual(["law"]);
  });

  it("opens on the first strong answer in order, else the fullest, else on a small map whole", () => {
    expect(openingQuestion(map(BILL, { lobbied: 2, vote_break: 3, similar: 8 }), null)).toBe("crossed");
    expect(openingQuestion(map(BILL, { lobbied: 1, statute: 2, sponsor: 9 }), null)).toBe("law");
    expect(openingQuestion(map(PERSON, { votes_with: 13, vote_break: 8, sponsor: 8 }), null)).toBe("votes");
    expect(openingQuestion(map(BILL, { lobbied: 3, similar: 2 }), null)).toBe("all");
    expect(openingQuestion(map(BILL, { sponsor: 12 }), null)).toBe("all");
  });

  it("follows the address when the map can answer it, and falls back when it cannot", () => {
    const g = map(BILL, { lobbied: 5, statute: 4 });
    expect(openingQuestion(g, "law")).toBe("law");
    expect(openingQuestion(g, "all")).toBe("all");
    expect(openingQuestion(g, "crossed")).toBe("working");
    expect(openingQuestion(g, "nonsense")).toBe("working");
    expect([...questionKinds(g, "law")!]).toEqual(["statute"]);
    expect(questionKinds(g, "all")).toBeNull();
  });

  it("gives every question a real address that keeps the scope, workspace, and view", () => {
    expect(questionHref(BILL, "law", "all", "acme", "table")).toBe("/connections?kind=bill&id=b&scope=all&ws=acme&ask=law&view=table");
    const html = render(map(BILL, { lobbied: 5, statute: 4 }), "law");
    expect(html).toContain('href="/connections?kind=bill&amp;id=b&amp;scope=state&amp;ask=working"');
    expect(html).toMatch(/aria-current="true"[^>]*>What law does it change\?</);
    expect(["web", "tree", "table", "x", undefined].map(parseView)).toEqual(["web", "tree", "table", "auto", "auto"]);
  });
});

describe("K-958 the page", () => {
  const big = map(PERSON, { votes_with: 13, vote_break: 8, sponsor: 8 }, {
    more: [{ edge: "vote_break", kind: "bill", shown: 8, total: 20, label: "votes against their party" }],
  });

  it("puts only the pickers, the questions, and the view switch above the graph", () => {
    const html = render(big);
    const at = (s: string) => html.indexOf(s);
    for (const above of ['id="conn-from"', "conn-asks", 'aria-label="View mode"']) expect(at(above)).toBeLessThan(at("<canvas"));
    for (const below of ["conn-legend", "Filter links", "Expand all", "source", "<table"]) expect(at(below), below).toBeGreaterThan(at("<canvas"));
  });

  it("shows one question's links in the table and says what it leaves out", () => {
    const html = render(big, "broke");
    expect(html).toContain("vote_break 0");
    expect(html).not.toContain("votes_with 0");
    expect(html).toContain("+12 more votes against their party.");
    expect(html).toContain("In this view: Votes. Not in this view:");
    expect(html).toContain("Not in this view: Sponsors &amp; overlap (8 Bills), Votes together (13 Legislators).");
    expect(render(big, "votes")).not.toContain("+12 more");
  });

  it("lists in the key only the shapes and lines drawn now", () => {
    const html = render(big, "votes");
    expect([...html.matchAll(/data-line="([a-z_]+)"/g)].map((m) => m[1])).toEqual(["votes_with"]);
    expect(html).toContain("Voting alike does not say they agree.");
    expect(html).not.toContain("/>Bill</span>");
  });

  it("offers a Votes filter, and no filter for a kind with no links", () => {
    const html = render(big);
    expect(html).toContain('<span class="conn-chip-label">Votes</span>');
    const chips = [...html.matchAll(/<button[^>]*class="conn-chip[^>]*>/g)].map((m) => m[0]);
    expect(chips.filter((c) => !c.includes("hidden"))).toHaveLength(2);
    expect(readFileSync("app/styles/dashboards.css", "utf8")).toContain(".conn-chip[hidden] { display: none; }");
    expect(render(map(BILL, { statute: 9 }))).not.toContain('<span class="conn-chip-label">Votes</span>');
  });

  it("says in one sentence that no votes are stored, and links the full roll call", () => {
    const none = render({ ...map(PERSON, { sponsor: 2 }), voteNotes: ["No roll call vote by this legislator is stored."] });
    expect(none).toContain("No roll call vote by this legislator is stored.");
    expect(asks(none)).toEqual(["What have they sponsored?", "Everything"]);
    const bill = render({ ...map(BILL, { vote_break: 8 }), rollCalls: [{ label: "How every member voted on House passage, March 3, 2026", href: "/votes/v1" }] });
    expect(bill).toMatch(/href="\/votes\/v1"[^>]*>How every member voted on House passage/);
  });

  it("puts a vote's words, its detail, and its roll call in the table, told from the center", () => {
    const g = map(PERSON, {});
    const bill = node("bill", "x", { label: "WA HB 9" });
    g.nodes.push(bill);
    g.edges.push({ from: bill.key, to: PERSON.key, kind: "vote_break", label: "Broke with party: Nay on final passage", side: "nay", detail: "March 3, 2026", proof: { label: "Roll call", href: "/votes/v1" } });
    const html = render(g, null, "table");
    expect(html).not.toContain("<canvas");
    const row = html.slice(html.indexOf("<tbody>"));
    expect(row).toContain("Broke with party: Nay on final passage");
    expect(row).toContain('href="/votes/v1"');
    expect(row.indexOf(">person p<")).toBeLessThan(row.indexOf(">WA HB 9<"));
    expect(connectionEdgeLabelText(g.edges[0]!)).toBe("Nay");
    expect(connectionEdgeLabelText({ from: "a", to: "b", kind: "votes_with", label: "", agreement: { same: 178, compared: 212 } })).toBe("84%");
  });

  it("keeps navy, amber, red, and blue off every vote line", () => {
    const theme = { navy: "navy", amber: "amber", dem: "dem", rep: "rep", s2: "s2", s3: "s3", muted: "muted", ink2: "ink2" } as ConnectionTheme;
    for (const kind of ["votes_with", "vote_break", "voted"] as const) {
      expect(["navy", "amber", "dem", "rep"]).not.toContain(connectionEdgeStyle(kind, theme).color);
    }
  });
});

describe("K-958 the first view", () => {
  it("draws a few of each kind of link, the center always, and all of a small map", () => {
    const g = map(BILL, { similar: 20, lobbied: 20, statute: 2 });
    const small = firstView(g, 8);
    expect(small.nodes).toHaveLength(9);
    expect(small.nodes[0]!.key).toBe(BILL.key);
    const kinds = small.edges.map((e) => e.kind);
    expect([kinds.filter((k) => k === "similar").length, kinds.filter((k) => k === "lobbied").length, kinds.filter((k) => k === "statute").length]).toEqual([3, 3, 2]);
    expect(firstView(g, 42)).toBe(g);
  });

  it("offers to draw the rest", () => {
    expect(render(map(BILL, { lobbied: 30 }))).toContain("Show all 30 records");
    expect(render(map(BILL, { lobbied: 8 }))).not.toContain("Show all");
  });
});

describe("K-958 where names are written", () => {
  const label = (id: string, x: number, cy: number): ConnectionLabelInput => ({
    id, x, y: cy + 20, cy, reach: 9, head: id, headW: 60, sub: null, subW: 0, priority: 0, keepBoth: false,
  });
  const circle = (x: number, y: number) => ({ left: x - 9, right: x + 9, top: y - 9, bottom: y + 9 });

  it("tells a line that crosses a box from one that passes it", () => {
    const box = { left: 0, right: 10, top: 0, bottom: 10 };
    expect(segmentHitsBox({ x1: -5, y1: 5, x2: 15, y2: 5 }, box)).toBe(true);
    expect(segmentHitsBox({ x1: -5, y1: 12, x2: 15, y2: 12 }, box)).toBe(false);
    expect(segmentHitsBox({ x1: -5, y1: 8, x2: 3, y2: 20 }, box)).toBe(false);
  });

  it("writes a name above its record when its own line runs below it", () => {
    const line = { x1: 200, y1: 100, x2: 200, y2: 300 };
    const [placed] = placeConnectionLabels([label("top", 200, 100)], [circle(200, 100)], [line], 400, 400);
    expect(placed!.y).toBeLessThan(100);
    const [below] = placeConnectionLabels([label("low", 200, 300)], [circle(200, 300)], [line], 400, 400);
    expect(below!.y).toBe(320);
  });

  it("writes a triangle's name under it, not off to its side", () => {
    // A triangle's own box reaches lower than the line its base is drawn on (a reach of 11, a base at 7).
    const box = { left: 188, right: 212, top: 88, bottom: 112 };
    const line = { x1: 200, y1: 0, x2: 200, y2: 100 };
    const [placed] = placeConnectionLabels([{ ...label("rule", 200, 100), y: 118, reach: 11 }], [box], [line], 400, 400);
    expect(placed!.x).toBe(200);
    expect(placed!.y).toBe(120);
  });

  it("never writes the center's name where it reads as another record's", () => {
    // Six records on a phone: the only corners free for a wide name reach under a neighbor.
    const inputs: ConnectionLabelInput[] = [{ ...label("center", 170, 200), reach: 18, y: 233, headW: 110, sub: "Purpose", subW: 45, priority: 3, keepBoth: true }];
    const circles = [{ left: 152, right: 188, top: 182, bottom: 218 }];
    const lines = [];
    for (let i = 0; i < 6; i++) {
      const [x, y] = [170 + Math.cos((i * Math.PI) / 3) * 138, 200 + Math.sin((i * Math.PI) / 3) * 138];
      inputs.push({ ...label(`n${i}`, x, y), headW: 90 });
      circles.push(circle(x, y));
      lines.push({ x1: 170, y1: 200, x2: x, y2: y });
    }
    const gap = (a: { left: number; right: number; top: number; bottom: number }, b: typeof a) =>
      Math.hypot(Math.max(0, a.left - b.right, b.left - a.right), Math.max(0, a.top - b.bottom, b.top - a.bottom));
    const placed = placeConnectionLabels(inputs, circles, lines, 340, 420);
    expect(placed.length).toBeGreaterThanOrEqual(6);
    for (const p of placed.filter((x) => x.id === "center")) {
      const box = { left: p.headBox.x0, right: p.headBox.x1, top: p.headBox.y0, bottom: p.headBox.y1 };
      for (const other of circles.slice(1)) expect(gap(box, other)).toBeGreaterThan(Math.min(7.9, gap(box, circles[0]!)));
    }
  });

  it("names the center and every record of a small map, whichever way its lines run", () => {
    const missing: string[] = [];
    for (let around = 1; around <= 8; around++) {
      for (let turn = 0; turn < 12; turn++) {
        const inputs: ConnectionLabelInput[] = [{ ...label("center", 520, 280), reach: 18, y: 313, headW: 80, sub: "What the bill is about", subW: 280, priority: 3, keepBoth: true }];
        const circles = [{ left: 502, right: 538, top: 262, bottom: 298 }];
        const lines = [];
        for (let i = 0; i < around; i++) {
          const angle = ((i + turn / 12) / around) * Math.PI * 2;
          const [x, y] = [520 + Math.cos(angle) * 190, 280 + Math.sin(angle) * 190];
          inputs.push({ ...label(`n${i}`, x, y), headW: 110, sub: "Its second line", subW: 150, keepBoth: true });
          circles.push(circle(x, y));
          lines.push({ x1: 520, y1: 280, x2: x, y2: y });
        }
        const placed = placeConnectionLabels(inputs, circles, lines, 1040, 560);
        const names = new Set(placed.map((p) => p.id));
        for (const n of inputs) if (!names.has(n.id)) missing.push(`${around} around, turn ${turn}: ${n.id}`);
        for (const p of placed) {
          const box = { left: p.headBox.x0, right: p.headBox.x1, top: p.headBox.y0, bottom: p.headBox.y1 };
          expect(lines.some((s) => segmentHitsBox(s, box))).toBe(false);
        }
      }
    }
    expect(missing).toEqual([]);
  });

  it("never lets a name leave the canvas, cover a line, or cover another name", () => {
    const inputs: ConnectionLabelInput[] = [];
    const lines = [];
    const circles = [circle(150, 150)];
    for (let i = 0; i < 24; i++) {
      const x = 150 + Math.cos(i * 0.26) * 120;
      const y = 150 + Math.sin(i * 0.26) * 120;
      inputs.push(label(`n${i}`, x, y));
      circles.push(circle(x, y));
      lines.push({ x1: 150, y1: 150, x2: x, y2: y });
    }
    const placed = placeConnectionLabels(inputs, circles, lines, 300, 300);
    expect(placed.length).toBeGreaterThan(4);
    const boxes = placed.map((p) => ({ left: p.headBox.x0, right: p.headBox.x1, top: p.headBox.y0, bottom: p.headBox.y1 }));
    for (const [i, a] of boxes.entries()) {
      expect(a.left).toBeGreaterThanOrEqual(0);
      expect(a.right).toBeLessThanOrEqual(300);
      expect(lines.some((s) => segmentHitsBox(s, a))).toBe(false);
      for (const b of boxes.slice(i + 1)) expect(a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom).toBe(false);
    }
  });
});

describe("K-958 ways in", () => {
  it("links the explorer from the rule section, filing, and agency pages, and names it in the menu", () => {
    const page = (path: string) => readFileSync(`app/(public)/rules/${path}/page.tsx`, "utf8");
    expect(page("[state]/[cite]")).toContain("/connections?kind=rule&id=${node.id}");
    expect(page("filings/[id]")).toContain("/connections?kind=rule&id=${rulemaking.id}");
    expect(page("agencies/[id]")).toContain("/connections?kind=agency&id=${agency.id}");
    expect(readFileSync("components/PublicNav.ts", "utf8")).toContain("See how bills, legislators, votes, lobbying, rules, and laws connect");
  });
});
