// K-1234, decision 1002: the icicle's second row stays readable under a title with thousands of
// sections, and the web's frame is on the page before its drawing.
import { readFileSync } from "node:fs";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { LawIcicle } from "@/components/LawViews";
import { StatuteWeb } from "@/components/StatuteWeb";
import type { ChildNode, SubTreeNode } from "@/lib/data/statutes";
import { ICICLE_MIN_BAND, icicleBands, icicleRuns } from "@/lib/statutes/views";

const part = (cite: string, sectionCount: number, bills = 0) =>
  ({ cite, level: "chapter", parentCite: "T", heading: null, officialUrl: null, removed: false, depth: 1, sectionCount, children: sectionCount, bills }) as unknown as ChildNode;
const section = (parentCite: string, i: number, bills = 0) =>
  ({ ...part(`${parentCite}-${i}`, 0, bills), level: "section", parentCite, distance: 1 }) as unknown as SubTreeNode;

describe("icicleRuns", () => {
  const items = [
    { key: "a", parent: "T", value: 900 },
    { key: "b", parent: "T", value: 2 },
    { key: "c", parent: "T", value: 98 },
    ...Array.from({ length: 900 }, (_, i) => ({ key: `a${i}`, parent: "a", value: 1 })),
    ...Array.from({ length: 2 }, (_, i) => ({ key: `b${i}`, parent: "b", value: 1 })),
  ];
  const parents = new Map(items.map((i) => [i.key, i.parent]));
  const runs = icicleRuns(icicleBands(items, 1000, 2, "T"), (key) => parents.get(key) ?? null, new Set(["c"]));

  it("joins neighbors until a block can be seen, and loses none", () => {
    const a = runs.filter((r) => r.parent === "a");
    expect(a.flatMap((r) => r.keys)).toEqual(Array.from({ length: 900 }, (_, i) => `a${i}`));
    for (const run of a) expect(run.x1 - run.x0).toBeGreaterThanOrEqual(ICICLE_MIN_BAND);
    expect(a.at(-1)!.x1).toBeCloseTo(900);
  });

  it("draws a narrow part as one block, and a part that was not read as one with no keys", () => {
    expect(runs.filter((r) => r.parent === "b").map((r) => r.keys)).toEqual([["b0", "b1"]]);
    expect(runs.filter((r) => r.parent === "c")).toEqual([{ parent: "c", keys: [], x0: 902, x1: 1000 }]);
  });

  it("leaves wide bands alone", () => {
    const wide = [{ key: "a", parent: "T", value: 2 }, { key: "a0", parent: "a", value: 1 }, { key: "a1", parent: "a", value: 1 }];
    expect(icicleRuns(icicleBands(wide, 1000, 2, "T"), (k) => (k === "a" ? "T" : "a"), new Set()).map((r) => r.keys)).toEqual([["a0"], ["a1"]]);
  });
});

it("shades a joined block by its most changed section and opens the part above it", () => {
  const html = renderToStaticMarkup(
    <LawIcicle abbr="wa" subject="rules" cite="T" view="icicle" capped roots={[part("T-1", 600, 40), part("T-2", 400, 30)]}
      subtree={[...Array.from({ length: 600 }, (_, i) => section("T-1", i, i === 0 ? 25 : 0)), section("T-2", 0)]} />,
  );
  expect(html).toMatch(/href="[^"]*T-1\?view=icicle"[^>]*><title>T-1-0 to T-1-\d+: \d+ sections<\/title><rect[^>]*law-shade-3/);
  // The last part read was cut short, so it is one block with its real count.
  expect(html).toContain("<title>T-2: 400 sections</title>");
  expect(html).not.toContain("T-2-0");
  expect(html).toContain("Neighbors too thin to draw share a block, shaded by the one that changes most.");
});

it("sends the web's frame from the server, with the outline only for scripts off", () => {
  const html = renderToStaticMarkup(
    <StatuteWeb roots={[]} kids={{}} edges={[]} bills={[]} billTotal={0} outlineHref="/law/wa?view=outline" fallback={<p>Outline</p>} />,
  );
  expect(html).toMatch(/<noscript><div class="law-web-fallback"><p>Outline<\/p><\/div><\/noscript>/);
  expect(html).toContain("<canvas");
  expect(html).toContain("law-web-zoom");
  expect(readFileSync("app/styles/dashboards.css", "utf8")).toContain("@media (scripting: none) { .law-web > :not(noscript) { display: none; } }");
});
