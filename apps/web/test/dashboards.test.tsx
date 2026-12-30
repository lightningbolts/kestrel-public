// K-11 Done when: every dashboard panel shows its as-of time and source, and every number links to
// the bills behind it. The pages render from what the real dashboard job wrote for the seed in
// services/ml/tests/fixtures/dashboards_seed.sql (test/dashboards-setup.ts runs it), so this
// checks the job and the pages together, over every panel of both dashboards and every map.
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { Client } from "pg";
import { BarChart, MIN_CHART_BILLS } from "@/components/Dashboard";
import type { Figure } from "@/lib/data/dashboards";
import type { Legislature } from "@/lib/data/dashboards";
import { districtMap, legislatures } from "@/lib/data/dashboards";
import { sortLegislatures } from "@/components/NationalMap";
import { KestrelMap } from "@/components/map/KestrelMap";
import { allUnderMinimum, billsBehind, control, modeBins, quartileBins, seatsFilled, senateKey, shadedValue, shadeDistricts, shadeStates, type Mode } from "@/lib/map/modes";
import { buildStyle, styleUrls, type MapColors } from "@/lib/map/style";
import { initialState } from "@/lib/map/state";
import { DASHBOARD_DB } from "./dashboards-setup";

const host = process.env.KESTREL_DB_HOST ?? "localhost";
// The pages read the scratch database as kestrel_web. Each test file runs in its own process,
// so this does not reach the other files.
process.env.KESTREL_WEB_DATABASE_URL = `postgres://kestrel_web:kestrel_web@${host}:5432/${DASHBOARD_DB}`;

const IndexPage = (await import("@/app/(public)/dashboards/(index)/page")).default;
const DashboardPage = (await import("@/app/(public)/dashboards/[scope]/page")).default;
const MapPage = (await import("@/app/(public)/dashboards/districts/[map]/page")).default;
const FigurePage = (await import("@/app/(public)/dashboards/figures/[id]/page")).default;

type Fig = { id: string; scope: string; panel: string; grp: string; measure: string; value: number; n: number };
let db: Client;
let figures: Fig[];

beforeAll(async () => {
  db = new Client({ connectionString: process.env.KESTREL_WEB_DATABASE_URL });
  await db.connect();
  figures = (
    await db.query<Fig>(
      `select id, scope, panel, grp, measure, value,
              coalesce(cardinality(bill_ids), cardinality(person_ids))::int as n
         from ml.dashboard_figures`,
    )
  ).rows;
});

afterAll(async () => {
  await db.end();
});

async function html(node: Promise<ReactNode> | ReactNode): Promise<string> {
  return renderToStaticMarkup(await node);
}

const dashboard = (scope: string) => html(DashboardPage({ params: Promise.resolve({ scope }) }));
const map = (key: string, overlay?: string) =>
  html(MapPage({ params: Promise.resolve({ map: key }), searchParams: Promise.resolve(overlay ? { overlay } : {}) }));

/** The markup of each `data-panel` section, by panel name. */
function sections(page: string): Map<string, string> {
  const out = new Map<string, string>();
  for (const m of page.matchAll(/<section[^>]*data-panel="([a-z_]+)"[^>]*>([\s\S]*?)<\/section>/g)) {
    out.set(m[1]!, m[2]!);
  }
  return out;
}

/**
 * Digits a reader sees that are not a link. Removed first: links (every number must be one),
 * the source line, dates in <time>, SVG <title> tooltips, and names marked data-label (a session
 * name or a district name holds digits but is not a count).
 */
function unlinkedNumbers(markup: string): string[] {
  let s = markup;
  s = s.replace(/<title>[\s\S]*?<\/title>/g, "");
  s = s.replace(/<time[^>]*>[\s\S]*?<\/time>/g, "");
  s = s.replace(/<p class="source"[\s\S]*?<\/p>/g, "");
  // A panel's other sources, one a line under its source line (K-426).
  s = s.replace(/<div class="source source-list">[\s\S]*?<\/div>/g, "");
  s = s.replace(/<(\w+)[^>]*data-label=""[^>]*>[\s\S]*?<\/\1>/g, "");
  s = s.replace(/<a [\s\S]*?<\/a>/g, "");
  s = s.replace(/<[^>]+>/g, " ").replace(/&#x?[0-9a-f]+;/gi, " ");
  return s.match(/[^\s]*\d[^\s]*/g) ?? [];
}

function linksTo(markup: string, id: string): boolean {
  return markup.includes(`href="/dashboards/figures/${id}"`);
}

// The panels each loaded legislature's page shows, in order (K-51: every legislature).
const STATE = [
  "summary",
  "makeup",
  "pace",
  "topics",
  "bottlenecks",
  "passage_time",
  "sponsors",
  "sponsor_success",
  "bipartisan",
  "committees",
];
const PAGES: Record<string, string[]> = { us: [...STATE, "unity"], wa: STATE, or: STATE, mt: STATE };
// Shares, averages, medians, and changes in share are not a count of the bills they list.
const NOT_COUNTS = [
  "unity",
  "unity_votes",
  "enactment_rate",
  "actions_per_week",
  "median_days",
  "bipartisan_share",
  "reported_share",
  "passed_share",
  "share_change",
  "top_topic",
  "missed_rate",
  "cosponsor_bipartisan",
  "polsby_popper",
  "residents_per_seat",
];

describe("dashboards: every panel shows its as-of time and source, every number links to its bills", () => {
  for (const [scope, panels] of Object.entries(PAGES)) {
    it(`${scope}: all ${panels.length} panels`, async () => {
      const page = await dashboard(scope);
      const found = sections(page);
      expect([...found.keys()]).toEqual(panels);
      for (const [panel, markup] of found) {
        // As of and source: one "As of <time>, from <source>" per source, never "No data is on file".
        expect(markup, panel).toMatch(/<p class="source" data-source="">[^<]*<span>[^<]*As of [A-Z][a-z]{2} \d/);
        expect(markup, panel).not.toContain("No data is on file for this panel yet");
        expect(markup, panel).not.toContain("Not counted yet");
        // Every number the job stored for the panel is on the page as a link to its list.
        const mine = figures.filter((f) => f.scope === scope && f.panel === panel);
        for (const f of mine) expect(linksTo(markup, f.id), `${panel} ${f.measure} ${f.id}`).toBe(true);
        // And no other digits are shown without a link.
        expect(unlinkedNumbers(markup), panel).toEqual([]);
      }
      expect(unlinkedNumbers(page)).toEqual([]);
    });
  }

  it("district maps: every overlay's figures are in the table, each a link", async () => {
    const keys = [...new Set(figures.filter((f) => f.panel === "district_map").map((f) => f.scope))].sort();
    expect(keys).toEqual(["us-lower-wa", "wa-lower", "wa-upper"]);
    for (const key of keys) {
      for (const overlay of [undefined, "bills", "recent", "pace", "enacted", "velocity", "score", "shape"]) {
        const page = await map(key, overlay);
        const markup = sections(page).get("district_map")!;
        expect(markup, key).toMatch(/<p class="source" data-source="">[^<]*<span>[^<]*As of /);
        expect(markup, key).toContain("Census TIGER/Line district maps");
        // The table alone covers every figure: party seats, bills, the three scores, the shape.
        for (const f of figures.filter((x) => x.scope === key)) {
          expect(linksTo(markup, f.id), `${key} ${f.measure}`).toBe(true);
        }
        expect(unlinkedNumbers(page), `${key} ${overlay ?? "party"}`).toEqual([]);
        // The map draws in the browser from the tiles; the page holds no shapes.
        expect(markup).not.toContain("<path");
        expect(markup).toContain('data-districts=""');
      }
    }
    // The table carries the new figures: the shape of each district (the seed has no roll calls on
    // these maps, so the scores are tested in services/ml/tests/test_dashboards.py).
    const measures = new Set(figures.filter((f) => f.panel === "district_map").map((f) => f.measure));
    for (const m of ["seats", "sponsored", "polsby_popper"]) expect(measures, m).toContain(m);
  });

  it("each number's list holds as many bills or members as the number says", async () => {
    expect(figures.length).toBeGreaterThan(40);
    for (const f of figures) {
      const page = await html(
        FigurePage({ params: Promise.resolve({ id: f.id }), searchParams: Promise.resolve({}) }),
      );
      const listed = (page.match(/<tr><td>/g) ?? []).length;
      expect(listed, `${f.scope} ${f.panel} ${f.measure}`).toBe(f.n);
      // A share, an average, or actions a week is not a count of the bills it lists.
      if (!NOT_COUNTS.includes(f.measure)) expect(f.n).toBe(f.value);
      expect(page).toMatch(/As of [A-Z][a-z]{2} \d/);
    }
  }, 120_000);

  it("the unlinked-number check finds a bare count", () => {
    expect(unlinkedNumbers('<td class="num">12</td><td><a href="/x">7</a></td>')).toEqual(["12"]);
    expect(unlinkedNumbers('<td data-label="">District 4</td><time dateTime="2026-01-02">Jan 2</time>')).toEqual([]);
  });
});

describe("dashboards: charts and tables", () => {
  it("shows a table, not a chart, when fewer than 20 bills stand behind it", async () => {
    const wa = sections(await dashboard("wa"));
    // Pace: 35 bills introduced across the sessions (chart), 8 passed (table).
    expect(wa.get("pace")!.match(/data-chart=""/g)).toHaveLength(1);
    expect(wa.get("pace")!.match(/data-chart-table=""/g)).toHaveLength(1);
    // Topics: 12 bills (table). Sponsors and committees: the House's 24 bills chart, the Senate's 6 do not.
    expect(wa.get("topics")).not.toContain('data-chart=""');
    for (const p of ["sponsors", "committees"]) {
      expect(wa.get(p)!.match(/data-chart=""/g), p).toHaveLength(1);
      expect(wa.get(p)!.match(/data-chart-table=""/g), p).toHaveLength(1);
    }
    // Congress has fewer than 20 bills in every panel.
    expect(await dashboard("us")).not.toContain('data-chart=""');

    const fig = (value: number): Figure => ({
      id: `00000000-0000-0000-0000-00000000000${value % 10}`,
      chamberId: null,
      grp: "g",
      label: "Label",
      measure: "bills",
      value,
      kind: "bills",
      ord: 1,
    });
    const rows = [{ fig: fig(5), label: "Label" }];
    const at = (n: number) => renderToStaticMarkup(<BarChart rows={rows} billCount={n} caption="c" valueHeading="Bills" />);
    expect(at(MIN_CHART_BILLS - 1)).toContain("data-chart-table");
    expect(at(MIN_CHART_BILLS)).toContain('data-chart=""');
  });

  it("shades the bills view of a map only with 20 or more bills behind it", async () => {
    const lower = (await districtMap(db, "wa-lower"))!.data;
    expect(shadeDistricts(lower, "bills", "unity").shades.some((x) => /^s\d$/.test(x.key ?? ""))).toBe(true);
    const upper = (await districtMap(db, "wa-upper"))!.data;
    expect(shadeDistricts(upper, "bills", "unity").shades.every((x) => x.key === null)).toBe(true);
    // The shape score always shades; party shades by party only.
    expect(shadeDistricts(upper, "shape", "unity").shades.some((x) => /^s\d$/.test(x.key ?? ""))).toBe(true);
    for (const x of shadeDistricts(lower, "party", "unity").shades) expect(["dem", "rep", "ind", "split", "vacant"]).toContain(x.key);
    for (const x of shadeDistricts(lower, "bills", "unity").shades) expect(["dem", "rep", "ind", "split"]).not.toContain(x.key);
  });

  it("states what it does not show, with no stand-in data", async () => {
    const wa = await dashboard("wa");
    expect(wa).not.toContain("Trifecta status is not shown");
    expect(wa).toContain("No party holds a majority");
    const us = sections(await dashboard("us"));
    expect(us.get("topics")).toContain("No bills this session match a topic yet.");
    expect(us.get("unity")).toContain("Democrats");
    expect(us.get("unity")).toContain(">83%</a>");
  });
});

const index = (sp: Record<string, string> = {}) => html(IndexPage({ searchParams: Promise.resolve(sp) }));

describe("dashboards: every legislature and the national map (K-51)", () => {
  it("a legislature with nothing loaded says so, and an unknown one is not found", async () => {
    const id = await dashboard("id");
    expect(id).toContain("Bills and members for Idaho Legislature are not loaded yet.");
    expect([...sections(id).keys()]).toEqual(["summary"]);
    expect(sections(id).get("summary")).toContain("No bills are recorded for this legislature yet.");
    expect(unlinkedNumbers(id)).toEqual([]);
    await expect(dashboard("zz")).rejects.toThrow(/NEXT_HTTP_ERROR_FALLBACK;404|NEXT_NOT_FOUND/);
  });

  it("a state's summary links every figure and marks a source past its target", async () => {
    const or = sections(await dashboard("or")).get("summary")!;
    expect(or).toContain('data-not-current=""');
    // The behind source by name, with its own last read (UI test F-26, N-09, decision 0114).
    expect(or.replace(/<[^>]+>/g, "")).toContain("Not current: Open States, last read Nov 9, 2026, 10:30 PM PST.");
    expect(or).not.toContain("Out of date");
    expect(or).toContain(">20%</a>");
    const wa = sections(await dashboard("wa")).get("summary")!;
    expect(wa).not.toContain("Not current");
  });

  it("the table under the map covers every figure in every mode", async () => {
    for (const mode of ["bills", "enacted", "recent", "pace", "velocity", "bipartisan", "topics", "legislators", "representation"]) {
      const page = await index({ mode });
      expect(unlinkedNumbers(page), mode).toEqual([]);
      // With no tiles set up the map says the table carries every figure, and draws nothing.
      expect(page).toContain('data-map-fallback="notiles"');
      // Every summary and seat figure is in the table as a link, whatever the mode.
      for (const f of figures.filter((x) => x.panel === "summary" || x.panel === "makeup")) {
        if (f.panel === "makeup" && f.grp === "*") continue; // the all-members row
        expect(linksTo(page, f.id), `${mode} ${f.scope} ${f.measure}`).toBe(true);
      }
      expect(page).toMatch(/<tr data-abbr="id">.*?Not loaded yet/);
      expect(page.replace(/<(?!tr )[^>]+>/g, "")).toMatch(
        /<tr data-abbr="or">.*?Not current: Open States, last read Nov 9, 2026, 10:30 PM PST\./,
      );
      expect(page).toMatch(/<p class="source" data-source="">/);
      expect(page).toContain('data-representation=""');
    }
  });

  it("reads the national table from the job's stored row, the same as a live read (K-188)", async () => {
    const stored = await db.query<{ n: number }>(`select count(*)::int as n from ml.dashboard_national`);
    expect(stored.rows[0]!.n).toBe(1);
    // A client that finds no stored row, as on a database the job has not run on yet.
    const unstored = new Proxy(db, {
      get(target, prop, receiver) {
        if (prop !== "query") return Reflect.get(target, prop, receiver);
        return (sql: string, ...rest: unknown[]) =>
          sql.includes("ml.dashboard_national") ? Promise.resolve({ rows: [] }) : (target.query as (...a: unknown[]) => unknown)(sql, ...rest);
      },
    });
    const live = await legislatures(unstored);
    const fromRow = await legislatures(db);
    expect(fromRow).toEqual(live);
    expect(fromRow.states.map((l) => l.abbr)).toEqual(expect.arrayContaining(["wa", "or", "id"]));
    expect(fromRow.congress?.abbr).toBe("us");
    expect(fromRow.states.find((l) => l.abbr === "wa")!.computedAt).toBeInstanceOf(Date);
  });

  it("shades each state by the mode, from live states only", async () => {
    const { states } = await legislatures(db);
    // The count scale (K-163 made a rate the default; these cases are about counts).
    const key = (mode: Mode, abbr: string) => shadeStates(states, mode, "lower", "count").shades.find((x) => x.abbr === abbr)?.key ?? null;
    // Oregon's 25 bills shade the bills view though Oregon is not current; Idaho stays unshaded.
    expect(key("bills", "or")).toMatch(/^s\d$/);
    expect(key("bills", "id")).toBeNull();
    // Oregon's 3 bills acted on are fewer than 20, so it stays unshaded.
    expect(key("recent", "or")).toBeNull();
    // The bins span live states only: Oregon's value does not set the top of the scale.
    const or = states.find((l) => l.abbr === "or")!;
    expect(or.notCurrent.length).toBeGreaterThan(0);
    const live = states.filter((l) => l.notCurrent.length === 0).map((l) => shadedValue(l, "bills", "count") ?? 0);
    expect(shadeStates(states, "bills", "lower", "count").bins.at(-1)?.hi ?? 0).toBe(Math.max(0, ...live));
    // Per seat, Oregon's 3 bills acted on are still fewer than 20; a share stands on the session's 25.
    expect(shadedValue(or, "recent", "rate")).toBeNull();
    expect(billsBehind(or, "recent", "rate")).toBe(3);
    expect(billsBehind(or, "enacted", "rate")).toBe(25);
    // Per seat waits for every chamber's roster.
    for (const l of states) {
      const seats = seatsFilled(l);
      const v = shadedValue(l, "bills", "rate");
      if (seats === null) expect(v).toBeNull();
      else if (v !== null) expect(v).toBeCloseTo(l.figures.introduced!.value / seats);
    }
    // Representation waits for population: nothing shades.
    expect(shadeStates(states, "representation").shades.every((x) => x.key === null)).toBe(true);
  });

  it("sorts the table by any column, Congress first and unloaded legislatures last", async () => {
    const order = (page: string) => [...page.matchAll(/<tr data-abbr="([a-z]+)"/g)].map((m) => m[1]);
    expect(order(await index())).toEqual(["us", "id", "mt", "or", "wa"]);
    expect(order(await index({ sort: "introduced", dir: "desc" }))).toEqual(["us", "mt", "wa", "or", "id"]);
    expect(order(await index({ sort: "enactment_rate", dir: "desc" }))).toEqual(["us", "or", "mt", "wa", "id"]);
    expect(order(await index({ sort: "enactment_rate", dir: "asc" }))).toEqual(["us", "wa", "mt", "or", "id"]);
  });

  it("bins, the twenty-bill rule, and sorting", () => {
    expect(modeBins(0, true)).toEqual([]);
    expect(modeBins(100, true).map((b) => [b.lo, b.hi])).toEqual([[0, 25], [26, 50], [51, 75], [76, 100]]);
    expect(modeBins(2, false).map((b) => b.hi)).toEqual([0.5, 1, 1.5, 2]);
    // Bill counts are skewed: one large state must not leave every other state in the lightest step.
    expect(quartileBins([])).toEqual([]);
    const skewed = quartileBins([300, 500, 800, 1200, 1500, 2000, 2600, 3700, 12857]);
    expect(skewed.map((b) => [b.lo, b.hi, b.cls])).toEqual([[0, 800, "s1"], [801, 1500, "s2"], [1501, 2600, "s3"], [2601, 12857, "s4"]]);
    expect(quartileBins([50, 50, 50]).map((b) => b.cls)).toEqual(["s4"]);
    const fig = (measure: string, value: number, bills: number) =>
      ({ id: measure, chamberId: null, grp: "*", label: measure, measure, value, kind: "bills", ord: 1, bills }) as never;
    const l = (abbr: string, introduced: number, rate: number, enacted: number): Legislature => ({
      abbr,
      reasons: {},
      name: abbr,
      title: abbr,
      kind: "state",
      sessionName: null,
      computedAt: null,
      sources: [],
      timeZone: "America/Los_Angeles",
      notCurrent: [],
      chambers: [],
      makeup: null,
      representation: {},
      senators: [],
      figures: { introduced: fig("introduced", introduced, introduced), enactment_rate: fig("enactment_rate", rate, enacted) },
    });
    // A rate counts the session's bills for the rule, not only the bills enacted.
    expect(billsBehind(l("a", 40, 5, 2), "enacted")).toBe(40);
    expect(shadedValue(l("a", 40, 5, 2), "enacted")).toBe(5);
    // A state with fewer than 20 bills is still shaded; the rule reads the whole map (K-449).
    expect(shadedValue(l("b", 19, 50, 9), "enacted")).toBe(50);
    expect(sortLegislatures([l("b", 1, 0, 0), l("a", 2, 0, 0)], "name", "asc").map((x) => x.abbr)).toEqual(["a", "b"]);
  });
});

describe("dashboards: U.S. Senate mode", () => {
  it("colors a state by its two senators and hatches a split delegation", async () => {
    expect(senateKey([])).toBeNull();
    expect(senateKey([{ party: "Democratic" }])).toBeNull();
    expect(senateKey([{ party: "Republican" }, { party: "Republican" }])).toBe("rep");
    expect(senateKey([{ party: "Independent" }, { party: "Democratic" }])).toBe("split");
    const { states } = await legislatures(db);
    const wa = states.find((l) => l.abbr === "wa")!;
    expect(wa.senators.map((x) => x.seat)).toEqual(["WA, Class 1", "WA, Class 3"]);
    expect(shadeStates(states, "senate").shades.find((x) => x.abbr === "wa")?.key).toBe("dem");
    expect(states.find((l) => l.abbr === "id")!.senators).toEqual([]);
  });
});

describe("dashboards: K-59 map modes and metrics", () => {
  it("shades the new modes, with the 20-bill rule read across the map", async () => {
    const { states } = await legislatures(db);
    const key = (mode: Mode, abbr: string) => shadeStates(states, mode).shades.find((x) => x.abbr === abbr)?.key ?? null;
    // Montana: 25 bills with two or more sponsors stand behind its 60% bipartisan share.
    expect(key("bipartisan", "mt")).toMatch(/^s\d$/);
    // The 20-bill rule reads the bills behind the whole map, not one state (K-449, decision 0505):
    // Montana's 14 passed bills join the other states' to shade Time to passage, while Housing's 10
    // bills are the only rising topic on the map, so that map stays blank and says why.
    expect(key("velocity", "mt")).toMatch(/^s\d$/);
    expect(key("topics", "mt")).toBeNull();
    expect(allUnderMinimum(states, "topics")).toBe(true);
    // The table names the rising topic and links the change.
    const top = await index({ mode: "topics" });
    expect(top).toMatch(/<tr data-abbr="mt">.*?Housing <a class="fig"[^>]*>\+25\.0 pts<\/a>/);
  });

  it("the Legislators mode colors by party only, and links every seat count to its members", async () => {
    const page = await index({ mode: "legislators" });
    expect(unlinkedNumbers(page)).toEqual([]);
    expect(page).toMatch(/<tr data-seats-abbr="mt">.*?House of Representatives: .*?Democrats.*?<a class="fig"/);
    const { states } = await legislatures(db);
    // Montana's House is split 2 to 2, so no party holds every chamber.
    expect(shadeStates(states, "legislators").shades.find((x) => x.abbr === "mt")?.key).toBe("none");
    // Party keys appear only in the party mode, never on a count-shaded state.
    for (const mode of ["bills", "enacted", "recent", "pace", "velocity", "bipartisan", "topics", "representation"] as Mode[]) {
      for (const x of shadeStates(states, mode).shades) expect(["dem", "rep", "ind", "split"], mode).not.toContain(x.key);
    }
  });

  it("a chamber with no roster leaves control unknown, and seats cite the roster's source", async () => {
    const seat = (party: string, n: number) =>
      ({ id: party + n, chamberId: "x", grp: party, label: party, measure: "seats", value: n, kind: "members", ord: 1 }) as never;
    const house = { id: "x-lower", name: "House", majority: "Democratic", seats: [seat("Democratic", 3), seat("Republican", 1)] };
    const senate = { id: "x-upper", name: "Senate", majority: null, seats: [] };
    expect(control([house, senate])).toEqual({ key: "none", words: "members not loaded for every chamber" });
    expect(control([house])!.key).toBe("dem");
    expect(control([{ ...house, seats: [] }, senate])).toBeNull();
    expect(control([house, { ...senate, majority: "Republican", seats: [seat("Republican", 2)] }])!.key).toBe("split");
    // Montana's sources in the Legislators table come from its makeup panel.
    const page = await index({ mode: "legislators" });
    const [{ sources }] = (
      await db.query<{ sources: { adapter: string }[] }>(`select sources from ml.dashboard_panels where scope = 'mt' and panel = 'makeup'`)
    ).rows as [{ sources: { adapter: string }[] }];
    expect(sources.length).toBeGreaterThan(0);
    expect(page).toMatch(/<tr data-seats-abbr="mt">.*?as of <time/);
  });

  it("sorting the table keeps the map's view and mode", async () => {
    const page = await index({ mode: "pace" });
    expect(page).toContain('href="/dashboards?view=states&amp;mode=pace&amp;sort=introduced&amp;dir=desc"');
    expect(initialState({ view: "districts", layer: "upper", overlay: "score", score: "missed_rate" })).toMatchObject({
      view: "districts",
      layer: "upper",
      overlay: "score",
      score: "missed_rate",
    });
    // An unknown value falls back to the default.
    expect(initialState({ mode: "nope", layer: "x" })).toMatchObject({ view: "states", mode: "bills", layer: "lower" });
  });

  it("the district maps table links each state to its maps", async () => {
    const page = await index();
    const table = page.match(/<table class="t" data-district-maps="">[\s\S]*?<\/table>/)![0];
    for (const key of ["wa-lower", "wa-upper", "us-lower-wa"]) expect(table).toContain(`href="/dashboards/districts/${key}"`);
  });

  it("the map loads tiles, glyphs, and fonts from the tiles host only", () => {
    const base = "https://tiles.example.org";
    const manifest = {
      basemap: { key: "basemap/20261122.pmtiles", build: "20261122", built_at: "x" },
      glyphs: "fonts/{fontstack}/{range}.pbf",
      shapes: {
        layers: { states: "shapes/a/states.pmtiles", congress: "shapes/a/congress.pmtiles", upper: "shapes/a/upper.pmtiles", lower: "shapes/a/lower.pmtiles" },
        hash: "a",
        built_at: "x",
      },
    };
    const colors = new Proxy({}, { get: () => "#123456" }) as MapColors;
    for (const shapes of ["states", "congress", "upper", "lower"] as const) {
      const style = buildStyle(base, manifest, colors, { shapes, split: [], stale: [] });
      const urls = styleUrls(style);
      // The basemap, the glyphs, the states, and the shown district layer (UI test F-22: the style drops
      // the shapes a view does not draw, so the count depends on the view).
      expect(urls.some((u) => u.includes("basemap/"))).toBe(true);
      expect(urls.some((u) => u.includes("{fontstack}"))).toBe(true);
      expect(urls.some((u) => u.includes("shapes/a/states.pmtiles"))).toBe(true);
      expect(urls.some((u) => u.includes(`shapes/a/${shapes}.pmtiles`))).toBe(true);
      for (const u of urls) expect(u.startsWith(`${base}/`), u).toBe(true);
      expect(style.sprite).toBeUndefined();
      expect(JSON.stringify(style)).toContain("© OpenStreetMap contributors");
    }
  });

  it("with no WebGL or no tiles the map gives way to the table", () => {
    const page = renderToStaticMarkup(<KestrelMap tilesUrl={null} initial={initialState({})} states={[]} />);
    expect(page).toContain("The table below lists every figure.");
    // No map is drawn; the empty frame keeps the map's height so the page does not move (K-409).
    expect(page).not.toContain("kmap-canvas");
    expect(page).toContain('data-map-fallback="notiles"');
  });

  it("Montana's panels chart 20 or more bills and table fewer", async () => {
    const mt = sections(await dashboard("mt"));
    // Stages: the House's 30 bills chart, the Senate's 10 do not.
    expect(mt.get("bottlenecks")!.match(/data-chart=""/g)).toHaveLength(1);
    expect(mt.get("bottlenecks")!.match(/data-committee-flow=""/g)).toHaveLength(2);
    expect(mt.get("bottlenecks")).toContain("Taxation");
    expect(mt.get("bottlenecks")).toContain("In committee");
    // Topics: 40 bills across the topics chart; the trend table links each topic to its bills.
    expect(mt.get("topics")).toContain('data-chart=""');
    // The topic links open this session's bills only.
    expect(mt.get("topics")).toContain('href="/bills?state=mt&amp;session=2025&amp;topic=housing"');
    expect(mt.get("topics")).toContain(">+25.0 pts</a>");
    expect(mt.get("passage_time")).toContain("Both chambers");
    expect(mt.get("sponsor_success")).toContain("data-topic-leaders");
    expect(mt.get("bipartisan")).toContain(">60%</a>");
    expect(mt.get("summary")).toContain("Rising topic: Housing");
    // A legislature with no sponsor matched to a member says so (Idaho has nothing loaded at all).
    const or = sections(await dashboard("or"));
    if (!figures.some((f) => f.scope === "or" && f.panel === "bipartisan")) {
      expect(or.get("bipartisan")).toContain("Sponsor records are not available for this session yet.");
    }
  });

  it("the figure page names a stage, not its code", async () => {
    const f = figures.find((x) => x.scope === "mt" && x.panel === "bottlenecks" && x.measure === "bills")!;
    const page = await html(FigurePage({ params: Promise.resolve({ id: f.id }), searchParams: Promise.resolve({}) }));
    expect(page).not.toMatch(/<h1[^>]*>[a-z_]+:/);
  });
});
