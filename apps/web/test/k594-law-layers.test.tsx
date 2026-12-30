// K-594 (decision 0622): the map's law layers (executive orders, hearings, and code), the measure
// menu's address, and the workspace's own overlays. The counts come from ml.law_counts and the
// insights job's states panel; these are the pure functions and the server-drawn markup.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: () => {}, replace: () => {} }),
  useSearchParams: () => null,
}));

import { KestrelMap } from "@/components/map/KestrelMap";
import { LegislatureTable } from "@/components/NationalMap";
import { WorkspaceMap } from "@/components/map/WorkspaceMap";
import { figureHref } from "@/lib/data/insights";
import { parseOrderFilters } from "@/lib/data/orders";
import type { Legislature } from "@/lib/data/dashboards";
import {
  addDays,
  blankWords,
  isWsMeasure,
  lawFigures,
  layerBlanks,
  layerFigure,
  layerMeasure,
  shadeLayer,
  type LawCountRow,
  type MapLaw,
} from "@/lib/map/law";
import { mapStates } from "@/lib/map/mapStates";
import { binOf, shadeStates, zeroOrQuartileBins } from "@/lib/map/modes";
import { initialState, mapHref, mapQuery } from "@/lib/map/state";
import { withWorkspace, wsFigures, wsInSpan, wsSeries } from "@/lib/map/workspace";

const TODAY = "2026-11-20";

function row(over: Partial<LawCountRow> = {}): LawCountRow {
  return {
    abbr: "wa",
    local_today: TODAY,
    session_start: "2025-01-13",
    orders_total: 9,
    orders_30d: 5,
    orders_year: 7,
    newest_order_on: "2026-11-20",
    orders_source: { adapter: "wa-governor-eo", asOf: "2026-11-19T12:01:00Z" },
    hearings_upcoming: 4,
    hearings_held: 31,
    signins: 120,
    hearings_source: { adapter: "wa-wslws-hearings", asOf: "2026-11-20T06:02:00Z" },
    code_sections: 4200,
    code_changed: 37,
    code_bills: 12,
    code_source: { adapter: "wa-rcw", asOf: "2026-11-16T03:30:00Z" },
    counted_at: "2026-11-20T18:00:00Z",
    time_zone: "America/Los_Angeles",
    ...over,
  };
}

function leg(abbr: string, law?: MapLaw): Legislature {
  return {
    abbr,
    name: abbr === "wa" ? "Washington" : "Oregon",
    title: abbr.toUpperCase(),
    kind: "state",
    sessionName: "2025-26",
    computedAt: null,
    sources: [],
    timeZone: "America/Los_Angeles",
    notCurrent: [],
    reasons: {},
    figures: {},
    chambers: [],
    makeup: null,
    representation: {},
    senators: [],
    ...(law ? { law } : {}),
  } as Legislature;
}

describe("K-594 each law measure links to the records behind it", () => {
  const wa = lawFigures(row(), true);

  it("links orders to the orders list for the same window", () => {
    expect(addDays(TODAY, -29)).toBe("2026-10-22");
    expect(wa.figures.orders_30d).toEqual({
      value: 5,
      href: `/executive-orders?state=wa&from=${addDays(TODAY, -29)}&to=${TODAY}`,
    });
    expect(wa.figures.orders_year?.href).toBe(`/executive-orders?state=wa&from=2026-01-01&to=${TODAY}`);
  });

  it("links hearings to the next 14 days and the session's past", () => {
    expect(wa.figures.hearings_upcoming?.href).toBe(`/hearings?state=wa&to=${addDays(TODAY, 13)}`);
    expect(wa.figures.hearings_held?.href).toBe("/hearings?state=wa&view=past&from=2025-01-13");
  });

  it("links code to the state's law page when Kestrel has one", () => {
    expect(wa.figures.code_sections?.href).toBe("/law/wa");
    const noCode = lawFigures(row({ abbr: "or" }), false);
    expect(noCode.figures.code_sections?.href).toBeNull();
  });

  it("says no data, never 0, when the job stores no record", () => {
    const none = lawFigures(
      row({ orders_total: null, orders_30d: null, orders_year: null, hearings_upcoming: null, hearings_held: null, signins: null }),
      true,
    );
    expect(none.figures.orders_30d).toBeUndefined();
    expect(none.figures.hearings_upcoming).toBeUndefined();
    // A code is stored here, so a change of 0 is a real zero.
    const us = lawFigures(row({ abbr: "us", code_changed: 0, code_source: null }), true);
    expect(us.figures.code_changed).toEqual({ value: 0, href: "/law/us" });
    expect(us.sources.statutes).toBeUndefined();
  });

  it("lets the orders list read the map's state filter, with j still winning", () => {
    expect(parseOrderFilters({ state: "wa" }).filters.j).toEqual(["wa"]);
    expect(parseOrderFilters({ state: "wa", j: "or" }).filters.j).toEqual(["or"]);
  });

  it("keeps each layer's own source and as-of", () => {
    expect(wa.sources.orders?.adapter).toBe("wa-governor-eo");
    expect(wa.sources.hearings?.adapter).toBe("wa-wslws-hearings");
    expect(wa.sources.statutes?.adapter).toBe("wa-rcw");
    expect(wa.countedAt).toBe("2026-11-20T18:00:00Z");
    expect(wa.timeZone).toBe("America/Los_Angeles");
  });
});

describe("K-594 a state with no record stays unshaded", () => {
  const wa = lawFigures(row(), true);
  const or = lawFigures(row({ abbr: "or", orders_total: null, orders_30d: null, orders_year: null }), false);
  const holders = [
    { abbr: "wa", name: "Washington", law: wa },
    { abbr: "or", name: "Oregon", law: or },
  ];

  it("shades a stored count and leaves a missing one blank", () => {
    const { shades, bins } = shadeLayer(holders, "orders_30d", zeroOrQuartileBins, binOf, 20);
    expect(bins.length).toBeGreaterThan(0);
    expect(shades.find((s) => s.abbr === "wa")!.value).toBe(5);
    expect(shades.find((s) => s.abbr === "wa")!.key).not.toBeNull();
    expect(shades.find((s) => s.abbr === "or")).toMatchObject({ value: null, key: null });
  });

  it("names the states a layer leaves blank and why", () => {
    expect(layerBlanks(holders, "orders_30d").map((s) => s.abbr)).toEqual(["or"]);
    expect(blankWords("orders_30d")).toContain("executive orders");
    expect(blankWords("code_sections")).toContain("code");
    expect(blankWords("hearings_upcoming")).toContain("hearing");
  });

  it("shades law modes through shadeStates with the layer's first measure", () => {
    const states = mapStates([leg("wa", wa), leg("or", or)], { wa, or });
    const sm = shadeStates(states, "orders", "lower", null);
    expect(sm.shades.find((s) => s.abbr === "wa")!.value).toBe(5);
    expect(sm.shades.find((s) => s.abbr === "or")!.key).toBeNull();
    expect(layerFigure(states[0]!, layerMeasure("orders", null))!.value).toBe(5);
  });
});

describe("K-594 the map's address keeps the measure", () => {
  it("opens a law mode on its first measure, and a valid one when asked", () => {
    expect(initialState({ mode: "orders" })).toMatchObject({ mode: "orders", measure: "orders_30d" });
    expect(initialState({ mode: "orders", measure: "orders_year" })).toMatchObject({ measure: "orders_year" });
    // A measure from another layer falls back to this layer's first.
    expect(initialState({ mode: "orders", measure: "code_changed" })).toMatchObject({ measure: "orders_30d" });
    // The workspace mode belongs to a workspace map only.
    expect(initialState({ mode: "workspace" }).mode).toBe("bills");
    expect(initialState({ mode: "workspace" }, { workspace: true }).mode).toBe("workspace");
  });

  it("writes the measure into the address only when it is not the layer's first", () => {
    expect(mapQuery(initialState({ mode: "orders" })).measure).toBeNull();
    expect(mapQuery(initialState({ mode: "orders", measure: "orders_year" })).measure).toBe("orders_year");
    expect(mapQuery(initialState({ mode: "bills" })).measure).toBeNull();
  });

  it("keeps a workspace dashboard's own query in its map links", () => {
    const s = initialState({ mode: "hearings", measure: "hearings_held" }, { workspace: true });
    const href = mapHref(s, "/w/acme/insights?client=abc");
    expect(href).toContain("/w/acme/insights?client=abc");
    expect(href).toContain("mode=hearings");
    expect(href).toContain("measure=hearings_held");
  });
});

describe("K-594 the table lists the law layers", () => {
  const wa = lawFigures(row(), true);
  const or = lawFigures(row({ abbr: "or", orders_total: null, orders_30d: null, orders_year: null, code_sections: null }), false);
  const html = renderToStaticMarkup(
    <LegislatureTable
      rows={[
        { ...mapStates([leg("wa", wa)], { wa })[0]!, kind: "state", sessionName: "2025-26" },
        { ...mapStates([leg("or", or)], { or })[0]!, kind: "state", sessionName: "2025-26" },
      ]}
      sort="orders_30d"
      dir="desc"
    />,
  );

  it("has a sortable column for every required measure", () => {
    for (const label of [
      "Orders, last 30 days",
      "Orders this year",
      "Hearings, next 14 days",
      "Hearings held this session",
      "Code sections stored",
      "Code sections changed",
    ]) {
      expect(html).toContain(label);
    }
    expect(html).toContain("sort=orders_30d");
  });

  it("links its numbers and says No data for a state without the layer", () => {
    expect(html).toContain('href="/executive-orders?state=wa');
    expect(html).toContain("No data");
    expect(html).toContain("Washington");
    // The row's source cell names the newest law read, with its own as-of time.
    // Named in plain words since K-605 (finding F16), not by its adapter id.
    expect(html).toContain("Washington Legislative Web Services hearing schedules");
  });
});

describe("K-594 the workspace's own figures and law overlays", () => {
  const row = {
    abbr: "wa",
    billIds: ["a", "b", "c"],
    movedBillIds: ["b"],
    byPosition: { strong_support: ["a"], support: ["a", "b"], oppose: ["c"], none: [] },
    hearingBillIds: ["b"],
    codeBillIds: ["c"],
  };
  const href = (cut: { moved?: boolean; lean?: "support" | "oppose"; position?: "none"; law?: "hearings" | "code" }) =>
    figureHref("acme", { panel: "state", state: "wa", ...cut });

  it("counts each bill once and links every cut to the bills page", () => {
    const ws = wsFigures(row, href, ["2026-01-12"]);
    expect(ws.figures.tracked?.value).toBe(3);
    expect(ws.figures.supported?.value).toBe(2);
    expect(ws.figures.opposed?.value).toBe(1);
    expect(ws.figures.moved?.value).toBe(1);
    expect(ws.figures.hearings?.value).toBe(1);
    expect(ws.figures.code?.value).toBe(1);
    expect(ws.figures.supported?.href).toContain("lean=support");
    expect(ws.figures.hearings?.href).toContain("law=hearings");
    expect(isWsMeasure("hearings")).toBe(true);
  });

  it("adds the workspace figures to the public map's states for shading", () => {
    // The whole-map 20-bill rule: thirty tracked bills, so the map is drawn.
    const big = { ...row, billIds: Array.from({ length: 30 }, (_, i) => `b${i}`) };
    const ws = wsFigures(big, href);
    const states = withWorkspace(mapStates([leg("wa")], {}), new Map([["wa", ws]]));
    const sm = shadeStates(states, "workspace", "lower", null, "tracked");
    expect(sm.shades[0]!.value).toBe(30);
    expect(sm.shades[0]!.key).not.toBeNull();
    // The 20-bill rule reads the workspace's tracked bills on every one of its measures.
    expect(shadeStates(states, "workspace", "lower", null, "supported").shades[0]!.key).not.toBeNull();
  });

  it("counts the slider's span by each bill's introduction day, and links the span", () => {
    const series = wsSeries([{ abbr: "wa", introduced: ["2026-01-12", "2026-02-03", "2026-11-20"] }], TODAY);
    expect(series.weeks).toBe(104);
    expect(series.states.wa!.i.reduce((a, b) => a + b, 0)).toBe(3);
    const ws = wsFigures(row, href, ["2026-01-12", "2026-02-03", "2026-11-20"]);
    const [state] = wsInSpan(withWorkspace(mapStates([leg("wa")], {}), new Map([["wa", ws]])), {
      from: "2026-01-01",
      to: "2026-06-30",
    });
    expect(state!.ws!.figures.tracked!.value).toBe(2);
    expect(state!.ws!.figures.tracked!.href).toContain("from=2026-01-01&to=2026-06-30");
  });
});

describe("K-594 both maps draw the new layers", () => {
  it("shows the measure menu and the measure's words on the public map", () => {
    const html = renderToStaticMarkup(
      <KestrelMap tilesUrl="https://tiles.example/" initial={initialState({ mode: "orders" })} states={[]} />,
    );
    expect(html).toContain('name="measure"');
    expect(html).toContain("Signed, last 30 days");
    expect(html).toContain("Signed this year");
  });

  it("gives the workspace map the same menu and its Tracked bills mode", () => {
    const html = renderToStaticMarkup(
      <WorkspaceMap
        tilesUrl="https://tiles.example/"
        states={[{ abbr: "wa", name: "Washington", tracked: 30, moved: 2, href: "#", movedHref: "#" }]}
      />,
    );
    expect(html).toContain('name="measure"');
    expect(html).toContain("Tracked bills");
    expect(html).toContain("Moved this week");
  });
});
