import { describe, expect, it } from "vitest";
import type { ClientBase } from "pg";
import { isAskable } from "@/lib/assistant/askable";
import { orderExactBills, searchAll } from "@/lib/data/search";
import { billKeys, type SearchItem } from "@/lib/search";
import { neighbors, orderOptions, readRecent, mergeRecent, suggestionList, type Picked } from "@/lib/connections/search";

function searchClient() {
  const calls: { sql: string; params: unknown[] }[] = [];
  const client = {
    async query(sql: string, params: unknown[] = []) {
      calls.push({ sql: sql.replace(/\s+/g, " "), params });
      return { rows: sql.includes("from core.committees c")
        ? [{ id: "rules", name: "Rules", stateName: "Washington", active: true }]
        : [] };
    },
  } as unknown as ClientBase;
  return { client, calls };
}

describe("Connections search", () => {
  it.each([
    "Kansas City 2025", "Florida budget 2025", "Texas Senate 2025",
    "Ohio District 12", "US Code 42", "Texas 2025", "195 US",
  ])("keeps %s available for ordinary search and questions", query => {
    expect(billKeys(query)).toEqual([]);
    expect(isAskable(query + "?")).toBe(true);
  });

  it.each(["WA HB 1000", "HB 1000 Washington", "WA E2SHB 1000"])("recognizes %s", query => {
    expect(billKeys(query)).toEqual([{ abbr: "wa", wa: true, billType: "HB", baseNumber: 1000 }]);
  });

  it("returns ordinary matches when a qualified bill is missing", async () => {
    const { client } = searchClient();
    expect(await searchAll(client, "WA HB 1000")).toMatchObject([
      { kind: "committees", items: [{ id: "rules" }] },
    ]);
  });

  it("orders candidates by home, Congress and latest session before limiting", async () => {
    const { client, calls } = searchClient();
    await searchAll(client, "HR 195", { home: "pa" });
    const { sql, params } = calls.find(c => c.sql.includes("b.base_number ="))!;
    const home = params.indexOf("pa") + 1;
    expect(home).toBeGreaterThan(0);
    expect(sql.split(" limit ")[0]).toContain(
      // K-1037 (decision 0907): the shared place (Congress and current sessions, then sessions not
      // begun, then older ones) replaced the newest start date, which put a prefiled bill first.
      `order by b.words desc, (b.abbr = $${home}) desc, b.place desc, b."lastActionOn" desc nulls last`,
    );
    expect(sql).toContain(" limit $");
  });

  it("keeps Congress ahead of newer states and behind home", () => {
    const rows = ["az", "pa", "us"].map((abbr, i) => ({
      abbr, identifier: "HR 195", sessionStart: "2025-01-01", lastActionOn: `2025-02-0${3 - i}`,
    }));
    expect(orderExactBills(rows).map(r => r.abbr)).toEqual(["us", "az", "pa"]);
    expect(orderExactBills(rows, "pa").map(r => r.abbr)).toEqual(["pa", "us", "az"]);
  });

  it.each([
    ["us hr 195", "us"], ["HR 195 Congress", "us"], ["US HR 195", "us"], ["HR 195 US", "us"], ["Congress HR 195", "us"],
    ["PA HR 195", "pa"], ["HR 195 Pennsylvania", "pa"], ["New York HR 195", "ny"],
  ])("qualifies %s", (query, abbr) => {
    expect(billKeys(query)).toEqual([{ abbr, wa: false, billType: "HR", baseNumber: 195 }]);
  });

  it("preserves ordinary, Washington and bare numbers and rejects prose", () => {
    expect(billKeys("HR 195").map(k => k.abbr)).toEqual([undefined, undefined]);
    expect(billKeys("WA ESSB 5001")).toEqual([{ abbr: "wa", wa: true, billType: "SB", baseNumber: 5001 }]);
    expect(billKeys("195")).toEqual([{ wa: null, billType: null, baseNumber: 195 }]);
    expect(billKeys("housing 2025")).toEqual([]);
  });

  it("promotes exact hits and alternates remaining kinds before capping", () => {
    const item = (kind: SearchItem["kind"], id: string): SearchItem =>
      ({ kind, id, title: id, href: "/", context: "Congress" });
    const options = orderOptions([
      ...Array.from({ length: 8 }, (_, i) => item("bills", String(i))),
      { ...item("bills", "HR 195"), exact: true },
      item("legislators", "Thomas Massie"), item("legislators", "Thomas"),
      item("committees", "Rules"),
    ], "thomas massie");
    expect(options.map(o => o.id)).toEqual(["HR 195", "Thomas Massie", "0", "Thomas", "Rules", "1", "2", "3"]);
    expect(options[1]?.context).toBe("Congress");
  });

  it("only suggests immediate neighbors of the selected center in either edge direction", () => {
    const node = (id: string) => ({
      kind: "person" as const, key: `person:${id}`, id, label: id, sublabel: "Congress", href: "/",
    });
    const edge = (from: string, to: string) => ({
      from: node(from).key, to: node(to).key, kind: "cosponsor_overlap" as const, label: "Overlap",
    });
    const graph = {
      center: node("a"), nodes: ["a", "b", "c", "d"].map(node), asOf: "2026-12-20",
      edges: [edge("a", "b"), edge("c", "a"), edge("c", "d")],
    };
    expect(neighbors(graph, graph.center).map(n => n.id)).toEqual(["b", "c"]);
    expect(neighbors(graph, node("d"))).toEqual([]);
  });

  it("keeps five distinct recent picks with the latest choice first", () => {
    const picks: Picked[] = Array.from({ length: 7 }, (_, i) =>
      ({ kind: "bill", id: String(i), label: "HR 195", context: "Congress" }));
    const recent = readRecent(JSON.stringify([picks[0], ...picks]));
    expect(recent.map(p => p.id)).toEqual(["0", "1", "2", "3", "4"]);
    expect(mergeRecent(recent, picks[3]!).map(p => p.id)).toEqual(["3", "0", "1", "2", "4"]);
    expect(mergeRecent(recent, picks[6]!)).toHaveLength(5);
    expect(readRecent("broken")).toEqual([]);
  });

  it("never suggests the record picked in either field (K-906)", () => {
    const bill = (id: string): Picked => ({ kind: "bill", id, label: id });
    const center = bill("hr-195");
    const target = bill("s-10");
    const { map, history } = suggestionList(
      [bill("hr-10463"), center, target],
      [center, bill("hr-10463"), bill("hb-1000"), target],
      [target, center],
    );
    expect(map.map(p => p.id)).toEqual(["hr-10463"]);
    expect(history.map(p => p.id)).toEqual(["hb-1000"]);
    expect(suggestionList([], [center], [null, undefined]).history).toEqual([center]);
  });
});
