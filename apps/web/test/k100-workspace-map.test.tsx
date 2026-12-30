// K-100: the workspace map (decision 0145). The insights job stores one row per client,
// legislature and position; the web app merges them into one row per legislature, counting each
// bill once, and every number on the map and in its table resolves to the bills behind it.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => {} }) }));
import { billsBehind, figureHref, mergeStates, type Insights } from "@/lib/data/insights";
import { WorkspaceMap, wsShades, type WsMapState } from "@/components/map/WorkspaceMap";

const A = "00000000-0000-4000-8000-00000000000a";
const B = "00000000-0000-4000-8000-00000000000b";
const C = "00000000-0000-4000-8000-00000000000c";

// Two clients both hold bill A in Washington (one support, one oppose); B moved this week.
const rows = [
  { abbr: "wa", name: "Washington", position: "support", bill_ids: [A, B], moved_bill_ids: [B] },
  { abbr: "wa", name: "Washington", position: "oppose", bill_ids: [A], moved_bill_ids: [] },
  { abbr: "us", name: "United States", position: "monitor", bill_ids: [C], moved_bill_ids: [] },
  { abbr: "or", name: "Oregon", position: "support", bill_ids: [C], moved_bill_ids: [] },
];

describe("merging the states panel", () => {
  const states = mergeStates(rows);

  it("gives one row per legislature, Congress first, then states by name", () => {
    expect(states.map((s) => s.abbr)).toEqual(["us", "or", "wa"]);
  });

  it("counts a bill once however many clients or positions hold it", () => {
    const wa = states.find((s) => s.abbr === "wa")!;
    expect(wa.billIds).toEqual([A, B]);
    expect(wa.movedBillIds).toEqual([B]);
    expect(wa.byPosition).toEqual({ support: [A, B], oppose: [A] });
  });

  it("resolves every state number to its bills", () => {
    const data = { states } as unknown as Insights;
    expect(billsBehind(data, { panel: "state", state: "wa" })).toEqual([A, B]);
    expect(billsBehind(data, { panel: "state", state: "wa", moved: true })).toEqual([B]);
    expect(billsBehind(data, { panel: "state", state: "wa", position: "oppose" })).toEqual([A]);
    expect(billsBehind(data, { panel: "state", state: "wa", position: "support", moved: true })).toEqual([B]);
    expect(billsBehind(data, { panel: "state", state: "id" })).toEqual([]);
  });

  it("links a state's number to the bills page with its state", () => {
    expect(figureHref("acme", { panel: "state", state: "wa", position: "support", client: null })).toBe(
      "/w/acme/insights/bills?panel=state&position=support&state=wa",
    );
  });
});

describe("shading the workspace map", () => {
  const states: WsMapState[] = [
    { abbr: "wa", name: "Washington", tracked: 40, moved: 3, href: "#", movedHref: "#" },
    { abbr: "or", name: "Oregon", tracked: 10, moved: 0, href: "#", movedHref: "#" },
    { abbr: "id", name: "Idaho", tracked: 0, moved: 0, href: "#", movedHref: "#" },
  ];

  it("uses the ordered s1 to s4 scale, the largest count darkest, and leaves 0 unshaded", () => {
    const { bins, keys } = wsShades(states, "tracked");
    expect(bins.map((b) => b.cls)).toEqual(["s1", "s2", "s3", "s4"]);
    expect(wsShades(states, "moved").bins.map((b) => b.cls)).toEqual(["s2", "s3", "s4"]);
    expect(bins[0]!.lo).toBe(1);
    expect(keys.get("wa")).toBe("s4");
    expect(keys.get("or")).toBe("s1");
    expect(keys.get("id")).toBe("none");
  });

  it("shades by bills that moved forward in the other mode", () => {
    const { keys } = wsShades(states, "moved");
    expect(keys.get("wa")).toBe("s4");
    expect(keys.get("or")).toBe("none");
  });

  it("says so when there are no tiles, and never uses party colors", () => {
    const html = renderToStaticMarkup(<WorkspaceMap tilesUrl={null} states={states} />);
    expect(html).toContain('data-map-fallback="notiles"');
    expect(html).not.toMatch(/--(dem|rep)\b/);
  });
});
