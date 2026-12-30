// K-175 Done when: every jurisdiction's pages render a value or a stated reason, never a blank,
// NaN, "undefined", or a seat total that disagrees with core.chambers.seats (decision 0265).
//
// The pages render from what the real dashboard job wrote for the all-jurisdiction fixture
// (test/k175-coverage-setup.ts): every state, D.C., Puerto Rico, and Congress in the seed. The test
// loops over the registries the pages draw from (the panel lists, PANEL_COMPONENTS, MODES,
// OVERLAYS, SCORES), not hand-written cases, so a new panel, mode, or score is covered the day it
// ships. services/ingest/tests/test_k175_coverage.py checks that the coverage job's lists match.
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { Client } from "pg";
import { PANEL_COMPONENTS } from "@/components/DashboardPanels";
import { CONGRESS_PANELS, STATE_PANELS, districtMap, legislatures, type Legislature } from "@/lib/data/dashboards";
import { MIN_BILLS, MODES, OVERLAYS, REP_CHAMBERS, SCORES, billsBehind, shadeStates, type Mode } from "@/lib/map/modes";
import { COVERAGE_DB } from "./k175-coverage-setup";

const host = process.env.KESTREL_DB_HOST ?? "localhost";
// The pages read the scratch database as kestrel_web. Each test file runs in its own process.
process.env.KESTREL_WEB_DATABASE_URL = `postgres://kestrel_web:kestrel_web@${host}:5432/${COVERAGE_DB}`;

const IndexPage = (await import("@/app/(public)/dashboards/(index)/page")).default;
const DashboardPage = (await import("@/app/(public)/dashboards/[scope]/page")).default;
const MapPage = (await import("@/app/(public)/dashboards/districts/[map]/page")).default;
const FigurePage = (await import("@/app/(public)/dashboards/figures/[id]/page")).default;

type Jur = { abbr: string; kind: string };
type Chamber = { id: string; abbr: string; seats: number | null };
type Fig = { id: string; scope: string; panel: string; measure: string; bills: number };

let db: Client;
let jurs: Jur[];
let chambers: Chamber[];
let maps: { key: string; chamber_id: string }[];
let figures: Fig[];
let states: Legislature[];
let congress: Legislature | null;

beforeAll(async () => {
  db = new Client({ connectionString: process.env.KESTREL_WEB_DATABASE_URL });
  await db.connect();
  jurs = (await db.query<Jur>("select abbr, kind from core.jurisdictions order by abbr")).rows;
  chambers = (
    await db.query<Chamber>(
      `select c.id, j.abbr, c.seats from core.chambers c join core.jurisdictions j on j.id = c.jurisdiction_id
        where c.kind <> 'joint' order by c.id`,
    )
  ).rows;
  maps = (await db.query<{ key: string; chamber_id: string }>("select map_key as key, chamber_id from ml.district_maps order by 1"))
    .rows;
  figures = (await db.query<Fig>("select id, scope, panel, measure, coalesce(cardinality(bill_ids), 0)::int as bills from ml.dashboard_figures")).rows;
  ({ states, congress } = await legislatures(db));
});

afterAll(async () => {
  await db.end();
});

async function html(node: Promise<ReactNode> | ReactNode): Promise<string> {
  return renderToStaticMarkup(await node);
}

/** The words a reader sees: tags, comments, and entities removed. */
function visible(markup: string): string {
  return markup
    .replace(/<script[\s\S]*?<\/script>/g, " ")
    .replace(/<style[\s\S]*?<\/style>/g, " ")
    .replace(/<!--[\s\S]*?-->/g, " ")
    .replace(/<[^>]+>/g, " ")
    .replace(/&[a-z#0-9]+;/gi, " ")
    .replace(/\s+/g, " ")
    .trim();
}

/** Text that only a broken value renders. Checked in the markup too: attributes reach the map. */
const BROKEN = /\bNaN\b|\bundefined\b|\bInfinity\b|\[object Object\]|>\s*null\s*</;

/**
 * The modes that draw ml.law_counts or the workspace's own panels, not a dashboard figure
 * (K-594, decision 0622). Mirrors LAW_MAP_MODES in
 * services/ingest/src/kestrel_ingest/coverage/measures.py. This fixture seeds neither, so no
 * state has data to shade in these modes.
 */
const LAW_MAP_MODES = new Set<Mode>(["orders", "hearings", "statutes", "workspace"]);

function expectClean(markup: string, where: string): void {
  expect(visible(markup).match(BROKEN)?.[0] ?? null, where).toBeNull();
  expect(markup.match(/\bNaN\b|="undefined"|\bundefined\b/)?.[0] ?? null, `${where} (markup)`).toBeNull();
}

function sections(page: string): Map<string, string> {
  const out = new Map<string, string>();
  for (const m of page.matchAll(/<section[^>]*data-panel="([a-z_]+)"[^>]*>([\s\S]*?)<\/section>/g)) out.set(m[1]!, m[2]!);
  return out;
}

/** A panel's words without its heading and its as-of and source line. */
function body(markup: string): string {
  return visible(markup.replace(/<h2[\s\S]*?<\/h2>/g, "").replace(/<p class="source"[\s\S]*?<\/p>/g, ""));
}

describe("every jurisdiction in the seed has a page for each registry entry", () => {
  it("the fixture covers every seeded legislature", () => {
    expect(jurs.length).toBe(53);
    expect(states.length + (congress ? 1 : 0)).toBe(53);
    // Every panel the pages can show has a component.
    for (const p of CONGRESS_PANELS) expect(Object.keys(PANEL_COMPONENTS)).toContain(p);
  });

  it("dashboards: each panel shows figures that link to their bills, or says why it has none", async () => {
    for (const { abbr } of jurs) {
      const page = await html(DashboardPage({ params: Promise.resolve({ scope: abbr }) }));
      expectClean(page, abbr);
      const found = sections(page);
      const expected: readonly string[] = abbr === "us" ? CONGRESS_PANELS : STATE_PANELS;
      for (const panel of expected) {
        const markup = found.get(panel);
        expect(markup, `${abbr} ${panel}`).toBeDefined();
        const mine = figures.filter((f) => f.scope === abbr && f.panel === panel);
        if (mine.length > 0) {
          expect(markup!.includes('href="/dashboards/figures/'), `${abbr} ${panel} links`).toBe(true);
        } else {
          // No figures: the panel must say why, in words.
          expect(body(markup!).length, `${abbr} ${panel} reason`).toBeGreaterThan(10);
        }
      }
      // A state with floor roll calls shows unity too (the job writes it only then).
      if (abbr !== "us" && figures.some((f) => f.scope === abbr && f.panel === "unity")) expect(found.has("unity"), abbr).toBe(true);
    }
  }, 600_000);

  it("seat totals agree with core.chambers.seats, on the dashboards and the district maps", async () => {
    const byId = new Map(chambers.map((c) => [c.id, c]));
    for (const l of [...states, ...(congress ? [congress] : [])]) {
      for (const c of l.chambers) {
        const seats = byId.get(c.id)?.seats;
        if (seats == null) continue; // Puerto Rico: no fixed count (an accepted gap with a reason)
        const sum = c.seats.reduce((n, f) => n + f.value, 0);
        expect(sum, `${c.id} makeup`).toBe(seats);
      }
    }
    const sums = new Map<string, number>();
    for (const { key, chamber_id } of maps) {
      const m = await districtMap(db, key);
      const n = (m?.panel?.figures ?? []).filter((f) => f.measure === "seats").reduce((a, f) => a + f.value, 0);
      sums.set(chamber_id, (sums.get(chamber_id) ?? 0) + n);
    }
    for (const [id, n] of sums) {
      const seats = byId.get(id)?.seats;
      if (seats != null) expect(n, `${id} district map`).toBe(seats);
    }
    // Every chamber with districts has a map (the Senate's seats are statewide).
    for (const c of chambers) if (c.id !== "us-upper") expect(sums.has(c.id), c.id).toBe(true);
  }, 600_000);

  it("district maps: every overlay and every score renders clean", async () => {
    const overlays = Object.keys(OVERLAYS).filter((o) => o !== "score");
    for (const { key } of maps) {
      const runs: Record<string, string>[] = [
        ...overlays.map((overlay) => ({ overlay })),
        ...Object.keys(SCORES).map((score) => ({ overlay: "score", score })),
      ];
      for (const sp of runs) {
        const page = await html(MapPage({ params: Promise.resolve({ map: key }), searchParams: Promise.resolve(sp) }));
        expectClean(page, `${key} ${JSON.stringify(sp)}`);
        expect(sections(page).has("district_map"), key).toBe(true);
      }
    }
    // Each score has figures on every chamber's maps: the chambers all have roll calls and
    // sponsors. (A district whose members sponsored nothing has no cosponsor rate, and its row
    // says so; the coverage grid counts the chamber, as here.)
    const chamberOf = new Map(maps.map((m) => [m.key, m.chamber_id]));
    for (const chamber of new Set(maps.map((m) => m.chamber_id))) {
      for (const score of Object.keys(SCORES)) {
        expect(
          figures.some((f) => chamberOf.get(f.scope) === chamber && f.panel === "district_map" && f.measure === score),
          `${chamber} ${score}`,
        ).toBe(true);
      }
    }
  }, 900_000);

  it("national map: every mode shades every legislature that has the data, with a finite value", async () => {
    for (const mode of Object.keys(MODES) as Mode[]) {
      for (const { value: chamber } of REP_CHAMBERS) {
        const { shades } = shadeStates(states, mode, chamber);
        expect(shades.length, mode).toBe(states.length);
        // Law and workspace modes have no figure in this fixture (LAW_MAP_MODES above); their
        // shading is covered by k594-law-layers.test.tsx.
        if (LAW_MAP_MODES.has(mode)) continue;
        for (const s of shades) {
          if (s.value !== null) expect(Number.isFinite(s.value), `${mode} ${s.abbr}`).toBe(true);
          const kind = jurs.find((j) => j.abbr === s.abbr)?.kind;
          // D.C. and Puerto Rico send no senators; the Senate mode leaves them unshaded.
          if (mode === "senate" && kind !== "state") continue;
          // Under the 20-bill rule a state is left unshaded, and the legend says why.
          const l = states.find((x) => x.abbr === s.abbr)!;
          if (MODES[mode].draw === "shade" && billsBehind(l, mode) < MIN_BILLS) continue;
          expect(s.key, `${mode} ${chamber} ${s.abbr}`).not.toBeNull();
        }
      }
      const page = await html(IndexPage({ searchParams: Promise.resolve({ mode }) }));
      expectClean(page, `index ${mode}`);
    }
  }, 600_000);

  it("figure pages: one of each panel and measure, and each jurisdiction's first figure", async () => {
    const pick = new Map<string, Fig>();
    for (const f of figures) {
      const a = `${f.panel}|${f.measure}`;
      const b = `scope|${f.scope}`;
      if (!pick.has(a)) pick.set(a, f);
      if (!pick.has(b)) pick.set(b, f);
    }
    for (const f of pick.values()) {
      const page = await html(FigurePage({ params: Promise.resolve({ id: f.id }), searchParams: Promise.resolve({}) }));
      expectClean(page, `${f.scope} ${f.panel} ${f.measure}`);
      // A figure of bills lists them; a figure of members (seats) lists no bills.
      if (f.bills > 0) expect(page, `${f.scope} ${f.panel} ${f.measure}`).toContain('class="bill-no"');
    }
  }, 600_000);
});
