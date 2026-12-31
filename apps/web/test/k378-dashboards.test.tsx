// K-378 (decision 0449): the dashboards on the approved State board. The pages render from what the
// real dashboard job wrote for the seed (test/dashboards-setup.ts). Checked: every panel in today's
// order with its heading, its note in the section head, and its source line last; the head's
// Legislature menu and lede; This session's figures; the panels side by side by chamber; the
// MapLibre map still on the index and district pages; the other pages in the area on the same
// styles; and the board's words (Neon), exactly.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { WORKSPACE_ENABLED } from "@/lib/workspace-slots/server";
import { describe, expect, it } from "vitest";
import { DashboardLede, DASHBOARD_COPY } from "@/components/DashboardPanels";
import { PANEL_TITLES } from "@/components/Dashboard";
import type { Chamber, Figure, Panel } from "@/lib/data/dashboards";
import { DASHBOARD_DB } from "./dashboards-setup";

const host = process.env.KESTREL_DB_HOST ?? "localhost";
process.env.KESTREL_WEB_DATABASE_URL = `postgres://kestrel_web:kestrel_web@${host}:5432/${DASHBOARD_DB}`;

const IndexPage = (await import("@/app/(public)/dashboards/(index)/page")).default;
const DashboardPage = (await import("@/app/(public)/dashboards/[scope]/page")).default;

const html = async (node: Promise<ReactNode> | ReactNode) => renderToStaticMarkup(await node);
const dashboard = (scope: string) => html(DashboardPage({ params: Promise.resolve({ scope }) }));
const text = (s: string) => s.replace(/<[^>]+>/g, "").replace(/&#x27;/g, "'").replace(/&amp;/g, "&");
const APP = join(__dirname, "..", "app");
const read = (p: string) => readFileSync(join(__dirname, "..", p), "utf8");

function fig(over: Partial<Figure>): Figure {
  return {
    id: over.id ?? `00000000-0000-0000-0000-${String(Math.random()).slice(2, 14).padEnd(12, "0")}`,
    scope: "oh",
    panel: "summary",
    chamberId: null,
    grp: "*",
    measure: "introduced",
    value: 0,
    label: "",
    ord: 1,
    ...over,
  } as Figure;
}

function panel(name: string, figures: Figure[], facts: Record<string, unknown> = {}): Panel {
  return {
    panel: name,
    scope: "oh",
    jurisdictionId: "j-oh",
    sessionId: "s-136",
    figures,
    facts,
    sources: [],
    computedAt: new Date("2026-12-02T11:10:00Z"),
    timeZone: "America/New_York",
    sessionName: "136th Legislature (2025-2026)",
    sessionIdentifier: "136",
  } as unknown as Panel;
}

const CHAMBERS = [
  { id: "oh-lower", name: "House of Representatives", kind: "lower" },
  { id: "oh-upper", name: "Senate", kind: "upper" },
] as unknown as Chamber[];

describe("K-378 dashboard lede (State board)", () => {
  const summary = panel("summary", [fig({ measure: "introduced", value: 2692 }), fig({ measure: "enacted", value: 102 })]);
  const both = panel("makeup", [], { control: { "oh-lower": { majority: "Republican" }, "oh-upper": { majority: "Republican" } } });

  it("keeps the board's words", () => {
    expect(DASHBOARD_COPY).toEqual({ billsAndResolutions: "bills and resolutions", enacted: "enacted", holdBoth: "hold both chambers" });
    const lede = renderToStaticMarkup(<DashboardLede summary={summary} makeup={both} chambers={CHAMBERS} />);
    expect(text(lede)).toBe("2,692 bills and resolutions, 102 enacted; Republicans hold both chambers.");
    // Every number links to the bills behind it.
    expect(lede.match(/<a [^>]*href="\/dashboards\/figures\/[^"]+"[^>]*>[\d,]+<\/a>/g)).toHaveLength(2);
  });

  it("says who holds both chambers only when one party holds both", () => {
    const split = panel("makeup", [], { control: { "oh-lower": { majority: "Republican" }, "oh-upper": { majority: "Democratic" } } });
    expect(text(renderToStaticMarkup(<DashboardLede summary={summary} makeup={split} chambers={CHAMBERS} />))).toBe(
      "2,692 bills and resolutions, 102 enacted.",
    );
    const one = [CHAMBERS[0]!];
    expect(text(renderToStaticMarkup(<DashboardLede summary={summary} makeup={both} chambers={one} />))).toBe(
      "2,692 bills and resolutions, 102 enacted.",
    );
  });

  it("draws nothing without the session's bills", () => {
    expect(renderToStaticMarkup(<DashboardLede summary={null} makeup={both} chambers={CHAMBERS} />)).toBe("");
  });
});

describe("K-378 legislature dashboard (State board)", () => {
  it("keeps every panel in today's order, each with its note in the head and its source line last", async () => {
    for (const scope of ["wa", "us"]) {
      const page = await dashboard(scope);
      const panels = [...page.matchAll(/<section[^>]*data-panel="([a-z_]+)"[^>]*>([\s\S]*?)<\/section>/g)];
      const names = panels.map((m) => m[1]!);
      expect(names[0], scope).toBe("summary");
      expect(names.slice(1, 3), scope).toEqual(["makeup", "pace"]);
      for (const [, name = "", body = ""] of panels) {
        const title = PANEL_TITLES[name as keyof typeof PANEL_TITLES];
        expect(body, `${scope} ${name}`).toMatch(new RegExp(`^<div class="section-head k-head"><h2[^>]*>${title}</h2>`));
        // The source line closes the panel, with the list of its other sources when it has several (K-426).
        expect(body.trimEnd(), `${scope} ${name}`).toMatch(
          /<p class="source"[^>]*>(?:(?!<p)[\s\S])*<\/p>(?:<div class="source source-list">(?:(?!<p|<div)[\s\S])*<\/div>)?$/,
        );
      }
      // The board's section heads after the panels. Ask AI is the last band (K-728), after the two
      // existing ones, so neither of their alternating colours changes.
      const h2 = [...page.matchAll(/<h2[^>]*>([\s\S]*?)<\/h2>/g)].map((m) => text(m[1]!));
      expect(h2.slice(WORKSPACE_ENABLED ? -3 : -2), scope).toEqual(
        WORKSPACE_ENABLED ? ["District maps", "Executive orders", "Ask AI"] : ["District maps", "Executive orders"],
      );
    }
  });

  it("puts the panels on alternating bands, in the dashboard wrapper", async () => {
    const page = await dashboard("wa");
    expect(page).toMatch(/<div class="dash dash-bands" data-dashboard="">/);
    const css = read("app/styles/dashboards.css");
    expect(css).toMatch(/\.dash-bands > section:nth-of-type\(even\)\s*\{[^}]*background: var\(--raised\)/);
  });

  it("keeps the Legislature menu in the head and the lede under the title", async () => {
    const page = await dashboard("wa");
    const head = /<div class="head">([\s\S]*?)<\/div><div class="dash/.exec(page)![1]!;
    expect(head).toMatch(/data-legislature-switch=""[\s\S]*>Legislature</);
    expect(head).toMatch(/<select[^>]*name="state"/);
    expect(head).toMatch(/<p class="k-lede"[^>]*>[\s\S]*bills? and resolutions, /);
  });

  it("shows This session's first figures as the board's three stats, every number a link", async () => {
    const page = await dashboard("wa");
    const summary = /<section[^>]*data-panel="summary"[^>]*>([\s\S]*?)<\/section>/.exec(page)![1]!;
    const stats = [...summary.matchAll(/<div class="k-stat"><b>([\s\S]*?)<\/b> <span>([\s\S]*?)<\/span><\/div>/g)];
    expect(stats.map((m) => text(m[2]!).replace(/\([^)]*\)/, "(%)"))).toEqual([
      "bills this session",
      "enacted (%)",
      "acted on in the last seven days",
    ]);
    for (const m of stats) expect(m[1]).toMatch(/^<a class="fig" href="\/dashboards\/figures\//);
  });

  it("sets each chamber's charts and tables side by side", async () => {
    const page = await dashboard("wa");
    for (const name of ["makeup", "bottlenecks", "sponsors", "committees", "sponsor_success"]) {
      const body = new RegExp(`<section[^>]*data-panel="${name}"[^>]*>([\\s\\S]*?)</section>`).exec(page)![1]!;
      expect(body, name).toMatch(/<div class="(?:makeup )?dash-cols">/);
    }
    expect(read("app/styles/dashboards.css")).toMatch(/\.dash-cols\s*\{[^}]*display: grid/);
  });

  it("lists the district maps as links and keeps the executive orders line", async () => {
    const page = await dashboard("wa");
    expect(page).toMatch(/<ul class="link-list k-links">(<li><a [^>]*class="k-quiet"[^>]*href="\/dashboards\/districts\/[^"]+">[^<]+<\/a><\/li>)+<\/ul>/);
  });
});

describe("K-378 the rest of the area", () => {
  it("still renders the MapLibre map on the dashboards index and the district maps", async () => {
    const page = await html(IndexPage({ searchParams: Promise.resolve({}) }));
    // Without tiles (as here) KestrelMap draws its fallback note; in the browser, the MapLibre frame.
    expect(page).toContain("data-map-fallback");
    expect(read("app/(public)/dashboards/(index)/page.tsx")).toMatch(/<KestrelMap tilesUrl=\{tilesUrl\(\)\}/);
    expect(page).toMatch(/<div class="dash"/);
    const district = read("app/(public)/dashboards/districts/[map]/page.tsx");
    expect(district).toContain('import { KestrelMap } from "@/components/map/KestrelMap";');
    expect(district).toMatch(/<KestrelMap\s/);
    expect(read("package.json")).toMatch(/"maplibre-gl": "/);
  });

  it("brings every page in the area to the dashboard styles", () => {
    for (const p of [
      "app/(public)/dashboards/(index)/page.tsx",
      "app/(public)/dashboards/[scope]/page.tsx",
      "app/(public)/dashboards/districts/[map]/page.tsx",
      "app/(public)/dashboards/figures/[id]/page.tsx",
      "app/(public)/executive-orders/page.tsx",
      "app/(public)/executive-orders/[state]/[number]/page.tsx",
    ]) {
      expect(read(p), p).toMatch(/<div className="dash[ "]/);
    }
  });

  it("styles the area with tokens only", () => {
    for (const f of ["styles/dashboards.css", "../components/map/map.css"]) {
      const css = readFileSync(join(APP, f), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
      expect(css, f).not.toMatch(/#[0-9a-f]{3,8}\b|rgba?\(|hsla?\(/i);
    }
  });
});
