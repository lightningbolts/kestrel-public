// K-475 (decision 0527): the dashboards map's time slider. The dashboard job stores each
// legislature's bills and actions by week (ml.dashboard_weeks); the map reads them once as counts
// (GET /dashboards/weeks) and adds up the weeks between the two handles in the browser, so the map,
// its legend, and its panel follow a handle at once. Every range number links to its bills
// (/dashboards/range/<abbr>). The DB tests read what the real job wrote for the dashboard seed.
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { Client } from "pg";
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => {}, replace: () => {} }), notFound: () => { throw new Error("NEXT_NOT_FOUND"); } }));
import { KestrelMap } from "@/components/map/KestrelMap";
import { RangeSlider } from "@/components/map/RangeSlider";
import { figureHref } from "@/lib/figureHref";
import { initialState } from "@/lib/map/state";
import { clampSpan, rangeHref, rangeStates, weekEnd, weekStart, type WeekSeries } from "@/lib/map/range";
import { shadeStates, shadedValue } from "@/lib/map/modes";
import type { MapLegislature } from "@/lib/map/mapStates";
import { mondayOf, weekSeries } from "@/lib/data/dashboardWeeks";
import { PUBLIC_ROUTES } from "@/lib/route";
import { DASHBOARD_DB, DASHBOARD_TODAY } from "./dashboards-setup";

const host = process.env.KESTREL_DB_HOST ?? "localhost";
process.env.KESTREL_WEB_DATABASE_URL = `postgres://kestrel_web:kestrel_web@${host}:5432/${DASHBOARD_DB}`;

const zeros = (n: number) => new Array<number>(n).fill(0);
function series(): WeekSeries {
  const w = () => ({ i: zeros(10), e: zeros(10), ie: zeros(10), a: zeros(10), b: zeros(10) });
  const wa = w();
  wa.i[2] = 30;
  wa.i[3] = 10;
  wa.ie[2] = 4;
  wa.e[5] = 6;
  wa.a[2] = 70;
  wa.a[3] = 10;
  wa.b[2] = 25;
  wa.b[3] = 8;
  const or = w();
  or.i[3] = 5;
  return { first: "2026-01-05", weeks: 10, computedAt: "2026-03-11T12:00:00Z", states: { wa, or } };
}

function leg(abbr: string, seats = 10): MapLegislature {
  return {
    abbr,
    name: abbr.toUpperCase(),
    sources: [],
    timeZone: "America/Los_Angeles",
    notCurrent: [],
    reasons: {},
    makeup: null,
    senators: [],
    figures: {
      introduced: { id: `${abbr}-i`, measure: "introduced", value: 999, bills: 999 },
      acted_7d: { id: `${abbr}-r`, measure: "acted_7d", value: 3, bills: 3 },
    },
    chambers: [{ id: `${abbr}-lower`, name: "House", majority: "Democratic", seats: [{ id: "s", measure: "seats", value: seats, grp: "Democratic" }] }],
    representation: {},
  } as unknown as MapLegislature;
}

describe("K-475 the range's figures", () => {
  it("adds up the weeks between the handles, both included", () => {
    const [wa, or, id] = rangeStates([leg("wa"), leg("or"), leg("id")], series(), { from: 2, to: 3 });
    expect(wa!.figures.introduced!.value).toBe(40);
    expect(wa!.figures.enacted!.value).toBe(0);
    expect(wa!.figures.enactment_rate!.value).toBe(10);
    expect(wa!.figures.actions_per_week!.value).toBe(40);
    // The 20-bill rule reads the fewest bills the span can hold: the busiest week's.
    expect(wa!.figures.actions_per_week!.bills).toBe(25);
    expect(or!.figures.introduced!.value).toBe(5);
    // A legislature with no stored weeks counts 0, and has no rate to give.
    expect(id!.figures.introduced!.value).toBe(0);
    expect(id!.figures.enactment_rate).toBeUndefined();
    // The session's other figures stay as they were.
    expect(wa!.figures.acted_7d!.value).toBe(3);
  });

  it("puts the handles in order and inside the weeks", () => {
    expect(clampSpan({ from: 7, to: 2 }, 10)).toEqual({ from: 2, to: 7 });
    expect(clampSpan({ from: -3, to: 40 }, 10)).toEqual({ from: 0, to: 9 });
  });

  it("names each week by its Monday and Sunday", () => {
    expect(weekStart(series(), 0)).toBe("2026-01-05");
    expect(weekEnd(series(), 1)).toBe("2026-01-18");
    expect(mondayOf("2026-11-20")).toBe("2026-11-16");
  });

  it("links every range figure to its bills", () => {
    const [wa] = rangeStates([leg("wa")], series(), { from: 2, to: 3 }, "bills");
    const href = rangeHref("wa", "introduced", "2026-01-19", "2026-02-01", "bills");
    // The last week ends on the day the weeks were counted, not the Sunday after.
    expect(rangeStates([leg("wa")], series(), { from: 0, to: 9 })[0]!.figures.introduced!.id).toContain("to=2026-03-11");
    expect(wa!.figures.introduced!.id).toBe(href);
    expect(figureHref(wa!.figures.introduced!.id)).toBe(href);
    expect(wa!.figures.enacted!.id).toContain("measure=enacted");
    expect(wa!.figures.actions_per_week!.id).toContain("measure=acted");
    // A stored figure still links to its figure page.
    expect(figureHref("0b0b0b0b-0000-0000-0000-000000000000")).toBe("/dashboards/figures/0b0b0b0b-0000-0000-0000-000000000000");
  });

  it("shades the map by the span, per seat as well as by count", () => {
    const states = rangeStates([leg("wa", 10), leg("or", 5)], series(), { from: 2, to: 3 });
    expect(shadedValue(states[0]!, "bills", "count")).toBe(40);
    expect(shadedValue(states[0]!, "bills", "rate")).toBe(4);
    expect(shadedValue(states[1]!, "bills", "rate")).toBe(1);
    const sm = shadeStates(states, "bills", "lower", "count");
    expect(sm.shades.find((x) => x.abbr === "wa")!.value).toBe(40);
  });
});

describe("K-475 the slider", () => {
  it("has a From and a To handle that report each step", () => {
    const html = renderToStaticMarkup(<RangeSlider series={series()} span={{ from: 2, to: 3 }} onChange={() => {}} />);
    expect(html).toContain('aria-label="From"');
    expect(html).toContain('aria-label="To"');
    expect(html.match(/type="range"/g)).toHaveLength(2);
    expect(html).toContain("Jan 19, 2026");
    expect(html).toContain('value="01/19/2026"');
    expect(html).toContain("Feb 1, 2026");
  });

  it("stops its last date at the day the weeks were counted", () => {
    const html = renderToStaticMarkup(<RangeSlider series={series()} span={{ from: 0, to: 9 }} onChange={() => {}} />);
    expect(html).toContain("Mar 11, 2026");
    expect(html).not.toContain("Mar 15, 2026");
  });

  it("sits under the toolbar in the States view and keeps its row in the Districts view", () => {
    const render = (view: string) =>
      renderToStaticMarkup(<KestrelMap tilesUrl="https://tiles.example/" initial={initialState({ view })} states={[]} />);
    const states = render("states");
    expect(states).toMatch(/class="kmap-range"/);
    expect(states.indexOf("kmap-range")).toBeGreaterThan(states.indexOf("kmap-controls"));
    expect(render("districts")).toMatch(/class="kmap-range" hidden=""/);
  });

  it("is not on a district map page", () => {
    const html = renderToStaticMarkup(
      <KestrelMap
        tilesUrl="https://tiles.example/"
        initial={initialState({})}
        district={{ key: "wa-lower", name: "Washington, House", chamberId: "wa-lower", layer: "lower", bbox: [], data: { maps: [], districts: [] } as never }}
      />,
    );
    expect(html).not.toContain("kmap-range");
  });

  it("lists its routes as public", () => {
    expect(PUBLIC_ROUTES).toContain("/dashboards/weeks");
    expect(PUBLIC_ROUTES).toContain("/dashboards/range/[abbr]");
  });
});

describe("K-475 the stored weeks", () => {
  let db: Client;
  beforeAll(async () => {
    db = new Client({ connectionString: `postgres://kestrel:kestrel@${host}:5432/${DASHBOARD_DB}` });
    await db.connect();
  });
  afterAll(async () => {
    await db.end();
  });

  it("reads every legislature's weeks as counts ending with the week the job ran", async () => {
    const w = await weekSeries(db, "all");
    expect(w.weeks).toBe(104);
    // The window ends with the week of the count. The seed's job runs "as of" an earlier day, so its
    // weeks all sit at or before the window's end.
    expect(weekStart(w, 103)).toBe(mondayOf(w.computedAt!));
    expect(mondayOf(DASHBOARD_TODAY) <= weekStart(w, 103)).toBe(true);
    const wa = w.states.wa!;
    expect(wa.i).toHaveLength(104);
    const stored = (
      await db.query<{ n: number }>(
        "select coalesce(sum(cardinality(introduced)), 0)::int as n from ml.dashboard_weeks where scope = 'wa' and bill_type = 'all'",
      )
    ).rows[0]!.n;
    expect(wa.i.reduce((a, b) => a + b, 0)).toBe(stored);
    expect(stored).toBeGreaterThan(0);
  });

  it("serves the weeks from a public JSON route, cached a few minutes", async () => {
    const { GET } = await import("@/app/(public)/dashboards/weeks/route");
    const res = (await GET(new Request("https://k.test/dashboards/weeks?type=bills"))) as Response;
    expect(res.status).toBe(200);
    expect(res.headers.get("cache-control")).toBe("public, max-age=300");
    const body = (await res.json()) as WeekSeries;
    expect(body.weeks).toBe(104);
    expect(Object.keys(body.states)).toContain("wa");
  });

  it("lists the bills behind a range figure, as many as the figure counts", async () => {
    const w = await weekSeries(db, "all");
    const wa = w.states.wa!;
    const [x] = rangeStates([leg("wa")], w, { from: 0, to: 103 });
    const Page = (await import("@/app/(public)/dashboards/range/[abbr]/page")).default;
    const href = new URL(x!.figures.introduced!.id, "https://k.test");
    const sp = Object.fromEntries(href.searchParams);
    const html = renderToStaticMarkup(await Page({ params: Promise.resolve({ abbr: "wa" }), searchParams: Promise.resolve(sp) }));
    const total = wa.i.reduce((a, b) => a + b, 0);
    expect(html).toContain(`${total} bill${total === 1 ? "" : "s"} introduced`);
    expect((html.match(/class="bill-no"/g) ?? []).length).toBe(Math.min(total, 50));
    expect(html).toContain("Counted");
  });

  it("refuses an address that names no list", async () => {
    const Page = (await import("@/app/(public)/dashboards/range/[abbr]/page")).default;
    await expect(
      Page({ params: Promise.resolve({ abbr: "wa" }), searchParams: Promise.resolve({ measure: "nope", from: "2026-01-01", to: "2026-02-01" }) }),
    ).rejects.toThrow("NEXT_NOT_FOUND");
  });
});
