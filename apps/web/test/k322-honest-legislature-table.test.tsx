// The Every legislature table says what each empty or odd figure means (K-322, decision 0395).
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { formatValue, partyPlural } from "@/components/Dashboard";
import { controlNote, MakeupPanel, SummaryPanel } from "@/components/DashboardPanels";
import { legendFormat } from "@/components/map/KestrelMap";
import { LegislatureTable } from "@/components/NationalMap";
import type { Figure, Legislature } from "@/lib/data/dashboards";
import { coverageLine } from "@/lib/coverageLine";
import { idleNote, type Bin } from "@/lib/map/modes";
import { DASHBOARD_DB } from "./dashboards-setup";

const host = process.env.KESTREL_DB_HOST ?? "localhost";
process.env.KESTREL_WEB_DATABASE_URL = `postgres://kestrel_web:kestrel_web@${host}:5432/${DASHBOARD_DB}`;
const DashboardPage = (await import("@/app/(public)/dashboards/[scope]/page")).default;
const FigurePage = (await import("@/app/(public)/dashboards/figures/[id]/page")).default;

const text = (html: string) => html.replace(/<[^>]+>/g, "").replace(/&quot;/g, '"').replace(/&#x27;/g, "'");

let seq = 0;
const fig = (measure: string, value: number, extra: Partial<Figure> = {}): Figure & { bills: number } =>
  ({ id: `00000000-0000-0000-0000-${String(++seq).padStart(12, "0")}`, chamberId: null, grp: "", label: "", measure, value, kind: "bills", ord: 0, bills: value, ...extra }) as never;

const row = (abbr: string, over: Partial<Legislature> = {}): Legislature => ({
  abbr,
  name: `State ${abbr}`,
  title: "Legislature",
  kind: "state",
  sessionName: "2027 session",
  computedAt: new Date("2026-11-30T15:00:00Z"),
  sources: [],
  timeZone: "America/Chicago",
  notCurrent: [],
  reasons: {},
  figures: { introduced: fig("introduced", 400), enacted: fig("enacted", 40), enactment_rate: fig("enactment_rate", 10) },
  chambers: [],
  makeup: null,
  representation: {},
  senators: [],
  ...over,
});

/** The visible words of a row's cells, by column. */
function cells(l: Legislature): string[] {
  const html = renderToStaticMarkup(<LegislatureTable rows={[l]} sort="name" dir="asc" />);
  const tr = html.match(new RegExp(`<tr data-abbr="${l.abbr}">([\\s\\S]*?)</tr>`))![1]!;
  return [...tr.matchAll(/<td[^>]*>([\s\S]*?)<\/td>/g)].map((m) => text(m[1]!));
}
// Columns: Legislature, Bills, Enacted, Enactment rate, Acted on, Actions a week, Median days,
// Bipartisan share, Rising topic, Residents per seat, Session, Source.
const BIPARTISAN = 7;
const PACE = 5;
const RESIDENTS = 9;

describe("the Every legislature table (K-322)", () => {
  it("shows the bills, not a percentage, with fewer than 20 behind the bipartisan share", () => {
    const one = cells(row("id", { figures: { ...row("x").figures, bipartisan_share: fig("bipartisan_share", 100), multi_sponsor: fig("multi_sponsor", 1) } }));
    expect(one[BIPARTISAN]).toBe("1 bill");
    expect(one[BIPARTISAN]).not.toContain("%");
    const html = renderToStaticMarkup(
      <LegislatureTable rows={[row("id", { figures: { ...row("x").figures, bipartisan_share: fig("bipartisan_share", 100), multi_sponsor: fig("multi_sponsor", 1) } })]} sort="name" dir="asc" />,
    );
    expect(html).toMatch(/<a class="fig"[^>]*>1 bill<\/a>/);
    const twenty = cells(row("dc", { figures: { ...row("x").figures, bipartisan_share: fig("bipartisan_share", 45), multi_sponsor: fig("multi_sponsor", 20) } }));
    expect(twenty[BIPARTISAN]).toBe("45% of 20");
  });

  it("says why the bipartisan share is empty, never None", () => {
    const why = (l: Legislature) => cells(l)[BIPARTISAN];
    expect(why(row("az", { reasons: { bipartisan_share: "sponsors_unlinked" } }))).toBe("Sponsors not yet matched");
    expect(why(row("al", { reasons: { bipartisan_share: "prime_only" } }))).toBe("Prime sponsors only");
    const seats = [fig("seats", 49, { grp: "Nonpartisan" })];
    const ne = row("ne", { reasons: { bipartisan_share: "prime_only" }, chambers: [{ id: "ne-unicameral", name: "Legislature", majority: null, seats }] });
    expect(why(ne)).toBe("Nonpartisan legislature");
    const blank = row("ne", { chambers: [{ id: "ne-unicameral", name: "Legislature", majority: null, seats: [fig("seats", 49, { grp: null as never })] }] });
    expect(why(blank)).toBe("Nonpartisan legislature");
    expect(why(row("mt", { reasons: { bipartisan_share: "no_cosponsored_bills" } }))).toBe("0 bills");
    expect(why(row("tn"))).toBe("Not loaded yet");
    for (const c of cells(row("tn"))) expect(c).not.toBe("None");
  });

  it("says Congress counts residents only in state districts", () => {
    expect(cells(row("us", { kind: "federal", name: "Congress" }))[RESIDENTS]).toBe("State districts only");
    expect(cells(row("tx"))[RESIDENTS]).toBe("Not loaded yet");
  });

  it("writes actions a week whole at 10 and above, one decimal below", () => {
    expect(formatValue({ measure: "actions_per_week", value: 553.8 })).toBe("554");
    expect(formatValue({ measure: "actions_per_week", value: 10.5 })).toBe("11");
    expect(formatValue({ measure: "actions_per_week", value: 0.3 })).toBe("0.3");
    expect(cells(row("tx", { figures: { ...row("x").figures, actions_per_week: fig("actions_per_week", 553.8) } }))[PACE]).toBe("554");
  });

  it("writes every edge of a legend to one precision", () => {
    const places = (labels: string[]) => new Set(labels.map((x) => x.split(".")[1]?.length ?? 0));
    const perSeat: Bin[] = [
      { lo: 1.2, hi: 9.6, cls: "s3" },
      { lo: 9.6, hi: 20.8, cls: "s4" },
    ];
    const f = legendFormat("states", "bills", null, "rate", 0, perSeat);
    expect(f(20.8)).toBe("20.80");
    expect(places(perSeat.flatMap((b) => [f(b.lo), f(b.hi)])).size).toBe(1);
    const pace: Bin[] = [
      { lo: 0, hi: 2.5, cls: "s1" },
      { lo: 2.5, hi: 5, cls: "s2" },
      { lo: 5, hi: 7.5, cls: "s3" },
      { lo: 7.5, hi: 553.8, cls: "s4" },
    ];
    const g = legendFormat("states", "pace", null, "count", 0, pace);
    expect(places(pace.flatMap((b) => [g(b.lo), g(b.hi)]))).toEqual(new Set([1]));
    const wide: Bin[] = [
      { lo: 0, hi: 138.45, cls: "s1" },
      { lo: 138.45, hi: 553.8, cls: "s2" },
    ];
    const h = legendFormat("states", "pace", null, "count", 0, wide);
    expect(wide.flatMap((b) => [h(b.lo), h(b.hi)])).toEqual(["0", "138", "138", "554"]);
  });

  it("captions the table with which figures count every session", () => {
    const html = renderToStaticMarkup(<LegislatureTable rows={[row("tx")]} sort="name" dir="asc" />);
    expect(text(html)).toContain(
      'Every legislature, with figures for the listed session except "Acted on, last 7 days" and "Actions a week", which count every session; select a heading to sort.',
    );
  });
});

describe("words on the dashboards (K-322)", () => {
  it("capitalizes Independent and Independents in the majority note", () => {
    expect(text(renderToStaticMarkup(<>{controlNote("Independent", undefined)}</>))).toContain("Independents hold a majority.");
    expect(partyPlural("Independent", 1)).toBe("Independent");
  });

  it("keeps a count of one singular", () => {
    const l = row("tx", { figures: { acted_7d: fig("acted_7d", 0) } });
    expect(idleNote([l], "recent", "count")).toMatch(/^1 unshaded state recorded/);
    expect(idleNote([l, row("ok", { figures: { acted_7d: fig("acted_7d", 0) } })], "recent", "count")).toMatch(/^2 unshaded states recorded/);
  });

  it("writes the summary's words for the value as shown", () => {
    const panel = {
      scope: "tx", panel: "summary", jurisdictionId: "x", sessionId: null, sessionName: null, sessionIdentifier: null,
      computedAt: new Date("2026-11-30T15:00:00Z"), sources: [], facts: {}, timeZone: "America/Chicago",
      figures: [fig("introduced", 1), fig("actions_per_week", 0.96)],
    } as never;
    const words = text(renderToStaticMarkup(<SummaryPanel panel={panel} chambers={[]} />));
    expect(words).toContain("1 bill this session");
    expect(words).toContain("1 action a week");
  });

  it("leaves out the trifecta line for Congress, D.C., and a state", () => {
    const note = (scope: string) => text(renderToStaticMarkup(<MakeupPanel panel={null} chambers={[]} scope={scope} />));
    expect(note("us")).not.toContain("Trifecta");
    expect(note("dc")).not.toContain("Unified control");
    expect(note("wa")).not.toContain("Trifecta");
  });

  it("counts D.C. and Puerto Rico as legislatures, not states, on the home page", () => {
    const states = Array.from({ length: 50 }, (_, i) => ({ abbr: `s${i}`, kind: "state" }));
    const all = [...states, { abbr: "dc", kind: "district" }, { abbr: "pr", kind: "territory" }, { abbr: "us", kind: "federal" }];
    expect(coverageLine(all)).toBe("53 legislatures (50 states, D.C., Puerto Rico, and Congress)");
    expect(coverageLine(all.filter((l) => l.abbr !== "us"))).toBe("52 state legislatures");
    expect(coverageLine([{ abbr: "wa", kind: "state" }, { abbr: "us", kind: "federal" }])).toBe("1 state legislature and Congress");
  });

  it("reads no stage label outside stageLabel", () => {
    const root = fileURLToPath(new URL("..", import.meta.url));
    const hits: string[] = [];
    const walk = (dir: string) => {
      for (const name of readdirSync(dir)) {
        if (name === "node_modules" || name === ".next" || name === "test" || name.startsWith(".")) continue;
        const p = join(dir, name);
        if (statSync(p).isDirectory()) walk(p);
        else if (/\.tsx?$/.test(name) && !p.endsWith(join("lib", "stages.ts")) && readFileSync(p, "utf8").includes("STAGE_LABELS[")) hits.push(p);
      }
    };
    walk(root);
    expect(hits).toEqual([]);
  });
});

describe("the dashboard page (K-322)", () => {
  let db: Client;
  beforeAll(async () => {
    db = new Client({ connectionString: process.env.KESTREL_WEB_DATABASE_URL });
    await db.connect();
  });
  afterAll(async () => {
    await db.end();
  });
  const page = async (scope: string) => renderToStaticMarkup((await DashboardPage({ params: Promise.resolve({ scope }) })) as ReactNode);

  it("leaves the trifecta line out of Congress's makeup panel", async () => {
    expect(text(await page("us"))).not.toContain("Trifecta status is not shown");
  });

  it("draws each bill's stage as a stage bar, in Congress's words, on a figure's page", async () => {
    const { rows } = await db.query<{ id: string }>(
      `select f.id from ml.dashboard_figures f
        where f.scope = 'us' and f.panel = 'summary' and f.measure = 'introduced' and cardinality(f.bill_ids) > 0 limit 1`,
    );
    const html = renderToStaticMarkup(
      (await FigurePage({ params: Promise.resolve({ id: rows[0]!.id }), searchParams: Promise.resolve({}) })) as ReactNode,
    );
    expect(html).toContain('<span class="stage" aria-label="Stage: ');
    expect(html).not.toContain("To the governor");
  });

  it("links executive orders only where they are loaded", async () => {
    const { rows } = await db.query<{ n: number }>(
      `select count(*)::int as n from core.executive_orders o join core.jurisdictions j on j.id = o.jurisdiction_id where j.abbr = 'id'`,
    );
    expect(rows[0]!.n).toBe(0);
    const id = await page("id");
    expect(text(id)).toContain("Kestrel does not load executive orders for Idaho yet.");
    expect(id).not.toContain("/executive-orders?j=id");
  });
});
