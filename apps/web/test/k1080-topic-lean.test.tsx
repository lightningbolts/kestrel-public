// K-1080 (decision 0938): which party sponsors a topic's bills in each legislature, on a map and in groups.
import { PassThrough } from "node:stream";
import { renderToPipeableStream } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { TopicPeoplePanel } from "@/components/topics/TopicPeople";
import type { PartyRow } from "@/lib/data/topicPeople";
import { buildStyle, COLOR_TOKENS, type MapColors, type TileManifest } from "@/lib/map/style";
import { parseTopicAddress } from "@/lib/topics/address";
import { LEANS, leanGroups, leanOf } from "@/lib/topics/lean";

const row = (abbr: string, name: string, dem: number, rep: number, over: Partial<PartyRow> = {}): PartyRow => ({ abbr, name, dem, rep, other: 0, unknown: 0, demLaw: 0, repLaw: 0, law: 0, ...over });

describe("a legislature's lean", () => {
  it.each([
    [15, 5, "dem"], [14, 6, "dem-some"], [11, 9, "even"], [56, 44, "dem-some"], [10, 10, "even"], [9, 11, "even"], [6, 14, "rep-some"], [5, 15, "rep"],
    [4, 0, "few"], [5, 0, "dem"], [0, 5, "rep"], [0, 0, "few"],
  ] as const)("%i Democratic and %i Republican is %s", (dem, rep, key) => expect(leanOf({ dem, rep }).key).toBe(key));
  it("groups each legislature once, most Democratic first, too few last", () => {
    const groups = leanGroups([row("tx", "Texas", 1, 30), row("wa", "Washington", 30, 1), row("ca", "California", 30, 2), row("ne", "Nebraska", 1, 1, { other: 40 })]);
    expect(groups.map((g) => [g.lean.key, g.rows.map((r) => r.abbr)])).toEqual([["dem", ["ca", "wa"]], ["rep", ["tx"]], ["few", ["ne"]]]);
  });
  it("gives every shade a fill on the map", () => {
    const colors = Object.fromEntries(Object.keys(COLOR_TOKENS).map((k) => [k, k])) as MapColors;
    const manifest: TileManifest = {
      basemap: { key: "basemap/20261122.pmtiles", build: "20261122", built_at: "x" },
      glyphs: "fonts/{fontstack}/{range}.pbf",
      shapes: {
        layers: {
          states: "shapes/a/states.pmtiles",
          congress: "shapes/a/congress.pmtiles",
          upper: "shapes/a/upper.pmtiles",
          lower: "shapes/a/lower.pmtiles",
        },
        hash: "a",
        built_at: "x",
      },
    };
    const style = JSON.stringify(buildStyle("https://t.example/", manifest, colors, { shapes: "states", split: [], stale: [] }));
    for (const l of LEANS) if (l.shade !== "none") expect(style).toContain(`"${l.shade}",`);
  });
});

describe("the section", () => {
  const addr = parseTopicAddress({ q: "taxes" }, "/dashboards/topics");
  const draw = (parties: PartyRow[]) =>
    new Promise<string>((resolve, reject) => {
      const out = new PassThrough();
      let html = "";
      out.on("data", (d: Buffer) => (html += d.toString())).on("end", () => resolve(html.replace(/<!-- -->/g, "")));
      const ok = <T,>(value: T) => Promise.resolve({ kind: "ok" as const, value });
      const stream = renderToPipeableStream(<TopicPeoplePanel reads={{ sponsors: ok({ parties, sponsors: [] }), orgs: ok([]), testimony: ok([]) }} addr={addr} sources={null} />, { onAllReady: () => stream.pipe(out), onError: reject });
    });
  const text = (html: string) => html.replace(/<[^>]+>/g, "").replace(/\s+/g, " ");
  it("says where each party sponsors more, what became law, and what it does not mean", async () => {
    const html = await draw([row("wa", "Washington", 30, 4, { law: 5, demLaw: 4, repLaw: 1 }), row("tx", "Texas", 2, 40, { law: 3, repLaw: 2 }), row("nv", "Nevada", 10, 10), row("ak", "Alaska", 1, 1)]);
    expect(text(html)).toContain("Democrats sponsor more of these bills in 1 legislature, Republicans in 1, and 1 is close to even. 1 has too few bills to tell.");
    expect(text(html)).toContain("Of the 8 bills that became law, Democrats sponsored 4 and Republicans 3.");
    expect(text(html)).toContain("It does not say which way a bill goes");
    expect(html).toMatch(/data-lean="dem"[\s\S]*Washington[\s\S]*data-lean="rep"[\s\S]*Texas[\s\S]*data-lean="few"[\s\S]*Alaska/);
    expect(text(html)).toContain("5 (4 D, 1 R)");
    // Every legislature opens its own bills.
    for (const abbr of ["wa", "tx", "nv", "ak"]) expect(html).toContain(`state=${abbr}`);
  });
  it("draws no map for a handful of bills", async () => {
    const html = await draw([row("wa", "Washington", 9, 4)]);
    expect(html).not.toContain("data-lean");
    expect(html).toContain("Which party sponsors them");
  });
});
