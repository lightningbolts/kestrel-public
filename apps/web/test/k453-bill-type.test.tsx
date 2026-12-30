// K-453 (decision 0509): a Bill type choice on the national map (States and Districts) and on each
// legislature's dashboard. It is a URL parameter that carries across views; every figure, the bills
// behind it, and so the shading and the 20-bill rule, are the chosen group's; every number still
// links to the bills behind it, and the /bills links carry the type filter. The pages read what the
// real dashboard job wrote for the dashboard seed (test/dashboards-setup.ts), where every bill is
// unclassified and so counts under Bills, and no legislature has a resolution.
import { readFileSync } from "node:fs";
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { Client } from "pg";
import { BILL_TYPES, billTypeSlug } from "@/lib/bill-filters";
import {
  BILL_TYPE_GROUPS,
  billListQuery,
  billListTypes,
  billTypeOptions,
  factsForType,
  readBillType,
} from "@/lib/map/billTypes";
import { MAP_KEYS, initialState, mapHref, mapQuery, switchView } from "@/lib/map/state";
import { allUnderMinimum, layerUnderMinimum, shadeStates, type LayerData } from "@/lib/map/modes";
import { mapStates } from "@/lib/map/mapStates";
import { legislatures, legislaturesFrom, nationalForType, figurePage, type Figure, type National } from "@/lib/data/dashboards";
import { KestrelMap, layerKey, layerUrl } from "@/components/map/KestrelMap";
import { withBillType } from "@/components/map/BillTypeMenu";
import { DASHBOARD_DB } from "./dashboards-setup";

const host = process.env.KESTREL_DB_HOST ?? "localhost";
process.env.KESTREL_WEB_DATABASE_URL = `postgres://kestrel_web:kestrel_web@${host}:5432/${DASHBOARD_DB}`;

const IndexPage = (await import("@/app/(public)/dashboards/(index)/page")).default;
const DashboardPage = (await import("@/app/(public)/dashboards/[scope]/page")).default;
const MapPage = (await import("@/app/(public)/dashboards/districts/[map]/page")).default;
const { GET: layerGet } = await import("@/app/(public)/dashboards/layers/[layer]/route");

let db: Client;
let typedIds: Set<string>;
/** "All" figures that count no bills: the same in every group. */
let untypedIds: Set<string>;
/** "All" figures that count bills: never shown for another group. */
let allBillIds: Set<string>;

beforeAll(async () => {
  db = new Client({ connectionString: process.env.KESTREL_WEB_DATABASE_URL });
  await db.connect();
  typedIds = new Set((await db.query<{ id: string }>(`select id from ml.dashboard_type_figures`)).rows.map((r) => r.id));
  const all = (await db.query<{ id: string; measure: string }>(`select id, measure from ml.dashboard_figures`)).rows;
  const untyped = ["seats", "delegates", "unity", "unity_votes", "missed_rate", "polsby_popper", "residents_per_seat"];
  untypedIds = new Set(all.filter((f) => untyped.includes(f.measure)).map((f) => f.id));
  allBillIds = new Set(all.filter((f) => !untyped.includes(f.measure)).map((f) => f.id));
});

afterAll(async () => {
  await db.end();
});

async function html(node: Promise<ReactNode> | ReactNode): Promise<string> {
  return renderToStaticMarkup(await node);
}

/** The figure ids a page links to. */
function figureLinks(markup: string): string[] {
  return [...markup.matchAll(/href="\/dashboards\/figures\/([0-9a-f-]{36})"/g)].map((m) => m[1]!);
}

describe("K-453 the bill type parameter", () => {
  it("reads the type from the address, with All the default and anything else All", () => {
    expect(initialState({}).type).toBe("all");
    expect(initialState({ type: "resolutions" }).type).toBe("resolutions");
    expect(initialState({ type: ["memorials", "bills"] }).type).toBe("memorials");
    expect(initialState({ type: "bill" }).type).toBe("all");
    expect(readBillType("joint-resolutions")).toBe("joint-resolutions");
  });

  it("is one of the map's keys, kept in both views, and left out for All", () => {
    expect(MAP_KEYS).toContain("type");
    const s = initialState({ type: "resolutions", mode: "pace" });
    expect(mapQuery(s).type).toBe("resolutions");
    expect(mapQuery(initialState({})).type).toBeNull();
    expect(mapHref(s)).toContain("type=resolutions");
    expect(mapHref(initialState({}))).not.toContain("type=");
    const districts = switchView(s, "districts");
    expect(districts.type).toBe("resolutions");
    expect(mapQuery(districts).type).toBe("resolutions");
    expect(switchView(districts, "states").type).toBe("resolutions");
    // A link the map writes opens the same group.
    expect(initialState(Object.fromEntries(new URL(mapHref(districts), "https://k.test").searchParams)).type).toBe("resolutions");
  });

  it("sets the type in the current address, keeping the rest", () => {
    expect(withBillType("/dashboards?view=states&mode=pace&sort=name", "bills")).toBe("/dashboards?view=states&mode=pace&sort=name&type=bills");
    expect(withBillType("/dashboards/districts/wa-lower?overlay=bills&type=bills", "all")).toBe("/dashboards/districts/wa-lower?overlay=bills");
  });

  it("loads each district layer once for each type", () => {
    expect(layerUrl("lower", "all")).toBe("/dashboards/layers/lower");
    expect(layerUrl("congress", "memorials")).toBe("/dashboards/layers/congress?type=memorials");
    expect(layerKey("lower", "all")).not.toBe(layerKey("lower", "bills"));
  });
});

describe("K-453 the options and the /bills filter", () => {
  it("offers All, Bills, and Resolutions always, a finer kind only where the data has it", () => {
    expect(billTypeOptions([]).map((o) => o.label)).toEqual(["All", "Bills", "Resolutions"]);
    expect(billTypeOptions(["all", "bills", "memorials", "joint-resolutions", "nonsense"]).map((o) => o.value)).toEqual([
      "all",
      "bills",
      "resolutions",
      "joint-resolutions",
      "memorials",
    ]);
    // The current choice stays in its own menu.
    expect(billTypeOptions([], "concurrent-resolutions").map((o) => o.value)).toContain("concurrent-resolutions");
  });

  it("links each group to the /bills type filter for its kinds", () => {
    const slugs = new Set(BILL_TYPES.map((t) => billTypeSlug(t.value)));
    for (const g of BILL_TYPE_GROUPS) for (const t of billListTypes(g)) expect(slugs.has(t)).toBe(true);
    expect(billListTypes("all")).toEqual([]);
    expect(billListTypes("bills")).toEqual(["bill"]);
    expect(billListTypes("simple-resolutions")).toEqual(["resolution"]);
    expect(billListTypes("memorials")).toEqual(["memorial", "joint-memorial", "concurrent-memorial"]);
    expect(billListTypes("resolutions")).toEqual([
      "resolution",
      "joint-resolution",
      "concurrent-resolution",
      "memorial",
      "joint-memorial",
      "concurrent-memorial",
    ]);
    expect(billListQuery("joint-resolutions")).toBe("&type=joint-resolution");
  });

  it("swaps a panel's bills behind and reasons for the group's", () => {
    const facts = {
      billCounts: { "|introduced": 40 },
      reasons: { bipartisan_share: "prime_only" },
      typeBillCounts: { resolutions: { "|introduced": 3 } },
      typeReasons: { resolutions: { median_days: "no_passed_bills" } },
      loaded: true,
    };
    expect(factsForType(facts, "all")).toBe(facts);
    const r = factsForType(facts, "resolutions");
    expect(r.billCounts).toEqual({ "|introduced": 3 });
    expect(r.reasons).toEqual({ bipartisan_share: "prime_only", median_days: "no_passed_bills" });
    expect(r.loaded).toBe(true);
    // A group the legislature has no bill of has no bills behind any figure.
    expect(factsForType(facts, "memorials").billCounts).toEqual({});
  });
});

describe("K-453 shading per type and the whole-map 20-bill rule (decision 0505)", () => {
  const fig = (scope: string, measure: string, value: number, id: string): Figure & { scope: string } => ({
    scope,
    id,
    chamberId: null,
    grp: "*",
    label: "",
    measure: measure as Figure["measure"],
    value,
    kind: "bills",
    ord: 0,
  });
  const ABBRS = ["aa", "bb", "cc"];
  const national: National = {
    rows: ABBRS.map((abbr) => ({
      abbr,
      name: abbr,
      title: abbr,
      kind: "state",
      sessionName: "2026",
      computedAt: null,
      sources: [],
      timeZone: "America/Chicago",
      facts: {
        billCounts: { "|introduced": 40 },
        typeBillCounts: { resolutions: { "|introduced": 3 }, bills: { "|introduced": 37 } },
        billTypes: ["all", "bills", "resolutions"],
      },
    })),
    figures: [
      ...ABBRS.map((a, i) => fig(a, "introduced", 40 + i, `all-${a}`)),
      ...ABBRS.map((a) => ({ ...fig(a, "residents_per_seat", 50000, `rep-${a}`), grp: "lower" })),
    ],
    chambers: [],
    makeup: [],
    seats: [],
    senators: [],
  };
  const typed = (t: string, value: number) => ABBRS.map((a, i) => fig(a, "introduced", value + i, `${t}-${a}`));

  it("shades every state by the group's figures, with the group's bills behind each", () => {
    const all = mapStates(legislaturesFrom(national).states);
    expect(all.map((l) => l.figures.introduced?.bills)).toEqual([40, 40, 40]);
    const bills = mapStates(legislaturesFrom(nationalForType(national, typed("bills", 37), "bills")).states);
    expect(bills.map((l) => [l.figures.introduced?.id, l.figures.introduced?.value, l.figures.introduced?.bills])).toEqual([
      ["bills-aa", 37, 37],
      ["bills-bb", 38, 37],
      ["bills-cc", 39, 37],
    ]);
    // Residents per seat counts no bills, so every group keeps it.
    expect(bills.map((l) => l.representation.lower?.id)).toEqual(["rep-aa", "rep-bb", "rep-cc"]);
    expect(nationalForType(national, [], "bills").figures.map((f) => f.id)).toEqual(["rep-aa", "rep-bb", "rep-cc"]);
    expect(allUnderMinimum(bills, "bills", "count")).toBe(false);
    expect(shadeStates(bills, "bills", "lower", "count").shades.every((x) => x.key !== null)).toBe(true);
  });

  it("reads the 20-bill rule over the whole map for the group: 9 resolutions leave it blank", () => {
    const res = mapStates(legislaturesFrom(nationalForType(national, typed("resolutions", 3), "resolutions")).states);
    expect(res.reduce((n, l) => n + (l.figures.introduced?.bills ?? 0), 0)).toBe(9);
    expect(allUnderMinimum(res, "bills", "count")).toBe(true);
    expect(shadeStates(res, "bills", "lower", "count").shades.every((x) => x.key === null)).toBe(true);
    // The same states under All are shaded.
    const all = mapStates(legislaturesFrom(national).states);
    expect(allUnderMinimum(all, "bills", "count")).toBe(false);
  });

  it("leaves a state with no bill of the group unshaded, not zero", () => {
    const some = mapStates(legislaturesFrom(nationalForType(national, typed("memorials", 30).slice(0, 1), "memorials")).states);
    expect(some.map((l) => l.figures.introduced?.value ?? null)).toEqual([30, null, null]);
  });

  it("reads a district layer's rule from the group's bills behind", () => {
    const district = (id: string, value: number, bills: number) =>
      ({ id, figures: { sponsored: { id: `${id}-s`, value, bills } } }) as unknown as LayerData["districts"][number];
    const all = { maps: [], districts: [district("a", 30, 30), district("b", 12, 12)] } as unknown as LayerData;
    const memorials = { maps: [], districts: [district("a", 2, 2), district("b", 1, 1)] } as unknown as LayerData;
    expect(layerUnderMinimum(all, "sponsored")).toBe(false);
    expect(layerUnderMinimum(memorials, "sponsored")).toBe(true);
  });
});

describe("K-453 the pages, from the dashboard job's rows", () => {
  it("counts the national map's summary for the group, from the group's rows", async () => {
    const { states } = await legislatures(db, "bills");
    const wa = states.find((l) => l.abbr === "wa")!;
    expect(typedIds.has(wa.figures.introduced!.id)).toBe(true);
    const all = (await legislatures(db)).states.find((l) => l.abbr === "wa")!;
    expect(wa.figures.introduced!.value).toBe(all.figures.introduced!.value);
    expect(wa.figures.introduced!.id).not.toBe(all.figures.introduced!.id);
    expect(wa.billTypes).toEqual(["all", "bills"]);
    // No legislature in the seed has a resolution: no bill figure, so no state is shaded.
    const res = (await legislatures(db, "resolutions")).states;
    expect(res.every((l) => Object.keys(l.figures).length === 0)).toBe(true);
    expect(allUnderMinimum(mapStates(res), "bills", "count")).toBe(false);
  });

  it("puts a Bill type menu in the map's control row, on the national map and a district map", async () => {
    const markup = renderToStaticMarkup(
      <KestrelMap tilesUrl="https://tiles.example/" initial={initialState({ type: "bills" })} states={[]} billTypes={billTypeOptions([], "bills")} />,
    );
    const controls = markup.slice(markup.indexOf('class="kmap-controls"'));
    expect(controls).toMatch(/<select name="type" aria-label="Bill type"/);
    expect(controls).toMatch(/<option value="resolutions"[^>]*>Resolutions<\/option>/);
    // With no options, no menu.
    expect(renderToStaticMarkup(<KestrelMap tilesUrl="https://tiles.example/" initial={initialState({})} states={[]} />)).not.toContain(
      'name="type"',
    );
    // The pages pass the menu its options (the test has no tiles, so the map is its fallback); the
    // table under the national map opens each dashboard counting the same group.
    for (const src of ["app/(public)/dashboards/(index)/page.tsx", "app/(public)/dashboards/districts/[map]/page.tsx"]) {
      expect(readFileSync(src, "utf8")).toMatch(/<KestrelMap[^>]*billTypes=\{billTypes\}/);
    }
    const index = await html(IndexPage({ searchParams: Promise.resolve({ type: "bills" }) }));
    expect(index).toContain('href="/dashboards/wa?type=bills"');
    expect(index).toContain('href="/dashboards/districts/wa-lower?type=bills"');
  });

  it("links every number on a group's dashboard to the group's own figure", async () => {
    for (const scope of ["wa", "mt", "us"]) {
      const page = await html(DashboardPage({ params: Promise.resolve({ scope }), searchParams: Promise.resolve({ type: "bills" }) }));
      expect(page).toContain('data-bill-type-switch=""');
      const ids = figureLinks(page);
      expect(ids.length).toBeGreaterThan(0);
      expect(ids.filter((id) => allBillIds.has(id))).toEqual([]);
      expect(ids.every((id) => typedIds.has(id) || untypedIds.has(id))).toBe(true);
    }
  });

  it("carries the type into /bills topic links and the district map links", async () => {
    const mt = await html(DashboardPage({ params: Promise.resolve({ scope: "mt" }), searchParams: Promise.resolve({ type: "bills" }) }));
    expect(mt).toMatch(/href="\/bills\?state=mt[^"]*&amp;topic=[a-z-]+&amp;type=bill"/);
    const wa = await html(DashboardPage({ params: Promise.resolve({ scope: "wa" }), searchParams: Promise.resolve({ type: "bills" }) }));
    expect(wa).toContain('href="/dashboards/districts/wa-lower?type=bills"');
    // The Legislature menu sends the type with the legislature picked.
    expect(wa).toMatch(/data-legislature-switch=""[\s\S]*?<input type="hidden" name="type" value="bills"\/>/);
    // All keeps the links it had.
    const plain = await html(DashboardPage({ params: Promise.resolve({ scope: "wa" }) }));
    expect(plain).toContain('href="/dashboards/districts/wa-lower"');
    expect(plain).not.toMatch(/(\?|&amp;)type=/);
  });

  it("shows no bill figure for a group the legislature has none of, and keeps its seats", async () => {
    const page = await html(DashboardPage({ params: Promise.resolve({ scope: "wa" }), searchParams: Promise.resolve({ type: "resolutions" }) }));
    const ids = figureLinks(page);
    expect(ids.length).toBeGreaterThan(0);
    expect(ids.every((id) => untypedIds.has(id))).toBe(true);
  });

  it("carries the type to the legislature picked", async () => {
    const err = await DashboardPage({
      params: Promise.resolve({ scope: "wa" }),
      searchParams: Promise.resolve({ state: "or", type: "bills" }),
    }).then(
      () => null,
      (e: unknown) => e as { digest?: string },
    );
    expect(err?.digest).toContain(";/dashboards/or?type=bills;");
  });

  it("serves each district layer and map counted for the group", async () => {
    const res = (await layerGet(new Request("https://k.test/dashboards/layers/lower?type=bills"), {
      params: Promise.resolve({ layer: "lower" }),
    })) as Response;
    const data = (await res.json()) as LayerData;
    const sponsored = data.districts.map((d) => d.figures.sponsored).filter((f) => f !== undefined);
    expect(sponsored.length).toBeGreaterThan(0);
    expect(sponsored.every((f) => typedIds.has(f!.id))).toBe(true);
    const all = (await (
      (await layerGet(new Request("https://k.test/dashboards/layers/lower"), { params: Promise.resolve({ layer: "lower" }) })) as Response
    ).json()) as LayerData;
    expect(all.districts.map((d) => d.figures.sponsored?.value ?? null)).toEqual(data.districts.map((d) => d.figures.sponsored?.value ?? null));
    expect(all.districts.map((d) => d.figures.sponsored?.id).filter(Boolean).every((id) => allBillIds.has(id!))).toBe(true);
    // A district map page's links go to the group's figures, and its table matches its map.
    const page = await html(MapPage({ params: Promise.resolve({ map: "wa-lower" }), searchParams: Promise.resolve({ type: "bills" }) }));
    const ids = figureLinks(page);
    expect(ids.length).toBeGreaterThan(0);
    expect(ids.filter((id) => allBillIds.has(id))).toEqual([]);
  });

  it("opens a group's figure with its bills and the group's label", async () => {
    const id = [...typedIds][0]!;
    const page = await figurePage(db, id, 1);
    expect(page?.figure.billType).toBe("bills");
    expect(page?.figure.kind).toBe("bills");
    expect(page!.bills.length).toBe(Math.min(page!.figure.total, page!.pageSize));
  });
});
