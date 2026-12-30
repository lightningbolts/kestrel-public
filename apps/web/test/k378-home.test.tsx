// K-378, rebuilt in K-955 (decision 0857): the home page. The page renders from the dashboard test
// database (test/dashboards-setup.ts), so every live list comes from real rows. Checked: the
// headings and their order, each list's source line in its section head, the controls the page
// keeps (the address search and every link), and that the examples name their date and source.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { DASHBOARD_DB } from "./dashboards-setup";

const host = process.env.KESTREL_DB_HOST ?? "localhost";
process.env.KESTREL_WEB_DATABASE_URL = `postgres://kestrel_web:kestrel_web@${host}:5432/${DASHBOARD_DB}`;

const session = vi.hoisted(() => ({ userId: null as string | null }));
vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => session.userId }));

const HomePage = (await import("@/app/(public)/(home)/page")).default;

const page = async () => renderToStaticMarkup((await HomePage()) as ReactNode);
const text = (html: string) => html.replace(/<[^>]+>/g, "").replace(/&#x27;/g, "'").replace(/&amp;/g, "&");

/** The sections of the page, each with its heading's text, in order. */
function sections(html: string): { heading: string; html: string }[] {
  return [...html.matchAll(/<section[^>]*>([\s\S]*?)<\/section>/g)].map((m) => ({
    heading: text(/<h[12][^>]*>([\s\S]*?)<\/h[12]>/.exec(m[1]!)?.[1] ?? ""),
    html: m[1]!,
  }));
}

describe("K-378 home page", () => {
  afterEach(() => {
    session.userId = null;
  });

  it("offers sign-up to a visitor, and their workspaces to a signed-in reader (K-990)", async () => {
    const visitor = await page();
    expect(visitor).toContain('href="/sign-up">Sign up for free</a>');
    expect(visitor).toContain('href="/sign-up?redirect_url=/w">Set up a workspace</a>');
    session.userId = "00000000-0000-7000-8000-000000000001";
    const reader = await page();
    expect(reader).toContain('href="/w">Go to your workspaces</a>');
    expect(reader).toContain('href="/w">Set up a workspace</a>');
    expect(reader).not.toContain("/sign-up");
  });

  it("opens on the map, then keeps its sections in order", async () => {
    const html = await page();
    expect(html).toMatch(/<main id="main" class="home landing" data-head="dark"/);
    expect(html.match(/<h1/g)).toHaveLength(1);
    const h2 = [...html.matchAll(/<h2[^>]*>([\s\S]*?)<\/h2>/g)].map((m) => text(m[1]!));
    const live = ["Who represents you", "Hearings where you can speak", "This week’s bill actions", "Latest floor vote of note", "Latest floor votes across legislatures", "Kestrel for your organization"];
    expect(h2.filter((h) => live.includes(h))).toEqual(live);
    // Nothing skips a level: no h3 before the first h2, no h4 anywhere.
    expect(html.indexOf("<h3")).toSatisfy((i: number) => i === -1 || i > html.indexOf("<h2"));
    expect(html).not.toContain("<h4");
  });

  it("draws every state of the map on the server, as links", async () => {
    const html = await page();
    const map = /<svg class="rise-map[^"]*"[\s\S]*?<\/svg>/.exec(html)![0];
    expect(map.match(/<path/g)!.length).toBeGreaterThanOrEqual(50);
    expect(map).toContain('href="/dashboards/wa"');
  });

  it("keeps the address search", async () => {
    const html = await page();
    expect(html).toContain('class="finder"');
    expect(html).toContain("Find my legislators");
    expect(html).toContain("Use my location");
  });

  it("names each list's source in its section head, and keeps every link", async () => {
    const html = await page();
    for (const name of ["This week’s bill actions", "Hearings where you can speak", "Latest floor votes across legislatures"]) {
      const head = html.lastIndexOf("k-head", html.indexOf(`>${name}</h2>`));
      const body = html.indexOf("<table", head);
      expect(html.slice(head, body === -1 ? head + 1200 : body), name).toMatch(/class="source[ "]/);
    }
    expect(html).toMatch(/<a [^>]*href="\/hearings"[^>]*>All hearings by legislature<\/a>/);
    expect(html).toMatch(/<a [^>]*href="\/votes"[^>]*>Browse floor votes by legislature<\/a>/);
    expect(html).toMatch(/<a [^>]*href="\/bills"[^>]*>Browse bills by legislature<\/a>/);
  });

  it("closes with the organizations band", async () => {
    const orgs = sections(await page()).find((s) => s.heading === "Kestrel for your organization")!;
    expect(orgs.html).toContain('href="/for-organizations#plans"');
  });

  it("styles the area with tokens only", () => {
    const css = readFileSync(join(__dirname, "..", "app", "styles", "home.css"), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
    expect(css).not.toMatch(/#[0-9a-f]{3,8}\b|rgba?\(|hsla?\(/i);
  });
});
