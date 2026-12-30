// K-1029 (decision 0900): the tab's memory of after-mount answers is small, bounded, keyed by
// request, fresh for 60 s, and never kept on the server; the held-height script holds only on Back
// or Forward, at the same width; a filer's trailing "*" is dropped in display only.
import { afterEach, describe, expect, it } from "vitest";
import { FRESH_MS, MAX_KEPT, forgetAll, recall, remember } from "@/lib/tabMemory";
import { HELD_FN, HELD_KEY } from "@/lib/heldHeights";
import { displayFiler, lobbyRulesView, signedPosition } from "@/components/BillConnectionsLobbyRules";
import { MAX_PLACES, notePlace } from "@/components/BackLink";
import { allIn } from "@/lib/connections/lobby-rules-copy";
import type { ConnectionsGraph } from "@/lib/data/connections";

const g = globalThis as { window?: unknown };
afterEach(() => {
  forgetAll();
  delete g.window;
});

describe("the tab's memory", () => {
  it("keeps nothing on the server", () => {
    remember("/a", 1);
    expect(recall("/a")).toBeUndefined();
  });

  it("is keyed by request, fresh for FRESH_MS, and keeps only the newest MAX_KEPT", () => {
    g.window = {};
    remember("/a", { n: 1 }, 1000);
    expect(recall("/a", 1000 + FRESH_MS - 1)).toEqual({ value: { n: 1 }, fresh: true });
    expect(recall("/a", 1000 + FRESH_MS)).toEqual({ value: { n: 1 }, fresh: false });
    expect(recall("/b")).toBeUndefined();
    for (let i = 0; i < MAX_KEPT; i++) remember(`/k${i}`, i);
    expect(recall("/a")).toBeUndefined();
    expect(recall("/k0")?.value).toBe(0);
    remember("/k0", 0);
    remember("/new", 1);
    expect(recall("/k0")?.value).toBe(0);
    expect(recall("/k1")).toBeUndefined();
  });
});

describe("the held heights", () => {
  function run(type: string, width: number, stored: object) {
    const added: { id: string; textContent: string }[] = [];
    const W = {
      performance: { getEntriesByType: () => [{ type }] },
      sessionStorage: { getItem: (k: string) => (k === HELD_KEY ? JSON.stringify(stored) : null) },
      location: { pathname: "/bills/wa/x/sb-1", search: "" },
      innerWidth: width,
    };
    const D = { createElement: () => ({ id: "", textContent: "" }), head: { appendChild: (s: { id: string; textContent: string }) => added.push(s) } };
    new Function("W", "D", "KEY", `(${HELD_FN})(W, D, KEY)`)(W, D, HELD_KEY);
    return added.map((s) => s.textContent).join("");
  }
  const stored = { "/bills/wa/x/sb-1": { w: 1440, b: { "bill-lobbying": 1200, "bad key!": 5 }, m: { "bill-lobbying": 40 } } };

  it("holds each section on Back or Forward at the same width", () => {
    expect(run("back_forward", 1440, stored)).toBe(
      '[data-held="bill-lobbying"]{min-height:1200px;box-sizing:border-box}',
    );
  });

  it("holds nothing on a new visit, a reload, or another width", () => {
    expect(run("navigate", 1440, stored)).toBe("");
    expect(run("reload", 1440, stored)).toBe("");
    expect(run("back_forward", 375, stored)).toBe("");
  });
});

describe("the panel's view", () => {
  it("drops a trailing star from a filer only", () => {
    expect(displayFiler("GORDON THOMAS HONEYWELL GOV AFFAIRS*")).toBe("GORDON THOMAS HONEYWELL GOV AFFAIRS");
    expect(displayFiler("A*B LLC")).toBe("A*B LLC");
    expect(displayFiler("Pacific Northwest Public Affairs")).toBe("Pacific Northwest Public Affairs");
  });

  it("keeps the rows it draws and the exact totals, and no workspace position", () => {
    const graph = {
      asOf: "2026-12-23T00:00:00Z",
      center: { key: "bill:b", id: "b", kind: "bill", label: "SB 1", sublabel: "", href: "/b", position: "support" },
      nodes: [
        { key: "bill:b", id: "b", kind: "bill", label: "SB 1", sublabel: "", href: "/b", position: "support" },
        { key: "organization:o", id: "o", kind: "organization", label: "WA OIL MARKETERS ASSN", sublabel: "", href: "/lobbying/orgs/o" },
        { key: "organization:s", id: "s", kind: "organization", label: "Climate Solutions", sublabel: "", href: "/lobbying/orgs/s" },
      ],
      edges: [
        {
          from: "organization:o",
          to: "bill:b",
          kind: "lobbied",
          label: "Lobbied: 9 filings, latest 2026",
          filingCount: 9,
          latest: "2026",
          proof: { label: "GORDON THOMAS HONEYWELL GOV AFFAIRS* report, 2026", href: "https://pdc/1" },
          filer: "GORDON THOMAS HONEYWELL GOV AFFAIRS*",
          stated: "Supporting",
          statedAll: "supporting and opposing, earlier monitoring",
        },
        { from: "organization:s", to: "bill:b", kind: "testified", label: "Signed in", counts: { pro: 4, con: 0, other: 0 }, position: "pro" },
      ],
      more: [
        { edge: "lobbied", kind: "organization", shown: 1, total: 45, label: "", stored: true },
        { edge: "testified", kind: "organization", shown: 1, total: 12, label: "" },
      ],
    } as unknown as ConnectionsGraph;
    const v = lobbyRulesView(graph);
    expect(v.lobbied).toEqual({
      total: 45,
      rows: [
        {
          key: "organization:o",
          name: "WA OIL MARKETERS ASSN",
          href: "/lobbying/orgs/o",
          reports: 9,
          latest: "2026",
          filer: { label: "GORDON THOMAS HONEYWELL GOV AFFAIRS", href: "https://pdc/1" },
          stated: "supporting and opposing, earlier monitoring",
        },
      ],
    });
    // The stored lobbying count has a number; the sign-ins' was counted with no bound, so it has none.
    expect(v.signed.total).toBeNull();
    expect(v.signed.rows[0]).toMatchObject({ name: "Climate Solutions", pro: 4 });
    // The workspace overlay (the bill node's "position") is never kept.
    expect(JSON.stringify(v)).not.toContain('"position"');
  });
});

describe("the review's fixes", () => {
  it("labels a sign-in from its people's counts", () => {
    expect(signedPosition({ pro: 3, con: 0, other: 0 })).toEqual({ label: "Support", className: "pos-support" });
    expect(signedPosition({ pro: 0, con: 2, other: 0 })).toEqual({ label: "Oppose", className: "pos-oppose" });
    expect(signedPosition({ pro: 1, con: 1, other: 0 })).toEqual({ label: "Both" });
    // Support and no position is not both sides.
    expect(signedPosition({ pro: 2, con: 0, other: 1 })).toEqual({ label: "Mixed" });
    expect(signedPosition({ pro: 0, con: 0, other: 3 })).toEqual({ label: "Other" });
  });

  it("names a number only when the total is exact without an unbounded count", () => {
    expect(allIn(45, "lobbying")).toBe("See all 45 in Lobbying");
    expect(allIn(null, "signed")).toBe("See all in Who signed in");
    expect(allIn(null, "rules")).toBe("See all in Rules");
  });

  it("keeps one place per history entry, at most MAX_PLACES", () => {
    const m = new Map<string, number>();
    notePlace(m, "e:1", 100);
    notePlace(m, "e:2", 900);
    expect(m.get("e:1")).toBe(100);
    for (let i = 0; i < MAX_PLACES + 5; i++) notePlace(m, `e:x${i}`, i);
    expect(m.size).toBe(MAX_PLACES);
    expect(m.has("e:1")).toBe(false);
  });
});
