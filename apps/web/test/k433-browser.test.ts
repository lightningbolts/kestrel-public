// K-433 (decision 0491): the phone layout of the public site, read from a real browser. A
// production build (`next build`, shared with the other build tests through k433-next.ts) is served
// by `next start` over the dashboard tests' seeded database (Washington, Congress, Oregon, Idaho,
// Montana; dashboards-setup.ts), and headless Chrome opens each page at 375 px.
//
// - The Menu opens as an opaque card over a scrim, takes focus, keeps Tab inside, locks the page's
//   scroll, and closes on Esc or a tap on the scrim, with focus back on the Menu button.
// - The search field is one rim inside the dialog, with no rule under it, and the dialog takes the
//   phone's full width at the top; results show at 375 px, and a slow search says "Searching.".
// - The signed-out page has the site's fonts and colors in light and dark.
// - No public page scrolls sideways at 375 px, and every page's column starts at one gutter.
import { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { DASHBOARD_DB } from "./dashboards-setup";
import { WORKSPACE_ENABLED } from "@/lib/workspace-slots/server";
import { launch, type Browser } from "./k433-chrome";
import { startNext, type NextServer } from "./k433-next";

const host = process.env.KESTREL_DB_HOST ?? "localhost";
const WEB = `postgres://kestrel_web:kestrel_web@${host}:5432/${DASHBOARD_DB}`;
const BILLING = `postgres://kestrel_billing:kestrel_billing@${host}:5432/${DASHBOARD_DB}`;
const GUTTER = 16; // --gutter at 900 px and below (design spec section 4)

let server: NextServer | null = null;
let browser: Browser | null = null;
let base = "";
const paths: Record<string, string> = {};

/** The alpha of a computed color: rgb() is opaque, rgba() and color() carry their own. */
function alpha(color: string): number {
  const m = /rgba?\(([^)]+)\)/.exec(color);
  if (!m) return color === "transparent" ? 0 : 1;
  const parts = m[1]!.split(/[\s,/]+/).filter(Boolean);
  return parts.length === 4 ? Number(parts[3]) : 1;
}

beforeAll(async () => {
  const c = new Client({ connectionString: `postgres://kestrel:kestrel@${host}:5432/${DASHBOARD_DB}` });
  await c.connect();
  try {
    const bill = await c.query<{ path: string }>(
      `select '/bills/' || j.abbr || '/' || s.identifier || '/' || lower(replace(b.identifier, ' ', '-')) as path
         from core.bills b join core.jurisdictions j on j.id = b.jurisdiction_id join core.sessions s on s.id = b.session_id
        where j.abbr = 'wa' order by b.identifier limit 1`,
    );
    const vote = await c.query<{ id: string }>("select id from core.votes order by voted_on desc limit 1");
    const person = await c.query<{ id: string }>(
      "select p.id from core.people p join core.person_roles r on r.person_id = p.id order by p.sort_name limit 1",
    );
    paths.bill = bill.rows[0]!.path;
    paths.rollcall = `/votes/${vote.rows[0]!.id}`;
    paths.person = `/people/${person.rows[0]!.id}`;
  } finally {
    await c.end();
  }
  server = await startNext(WEB, BILLING);
  base = server.base;
  browser = await launch();
}, 900_000);

afterAll(() => {
  browser?.close();
  server?.stop();
});

const b = () => browser!;

describe("the site menu at 375 px", () => {
  it("opens as an opaque card over a scrim, with focus inside and 44 px rows", async () => {
    await b().open(`${base}/bills`);
    await b().evaluate(`document.querySelector(".pub-menu > summary").click()`);
    await b().until(`document.querySelector(".pub-menu").open && document.activeElement?.closest("#pub-menu-panel")`);
    // Measure the card at rest: mid-way through its 120 ms opening fade, a sub-pixel lift rounds a 44 px row to 43.99999.
    await b().until(`document.getAnimations().every((a) => a.playState !== "running")`);
    const m = await b().evaluate<{
      bg: string;
      filters: string[];
      scrim: { bg: string; top: number; width: number; bottom: number; display: string };
      overflow: string;
      rows: number[];
      current: string[];
      W: number;
      H: number;
    }>(`(() => {
      const panel = document.getElementById("pub-menu-panel");
      const filters = [];
      for (let el = panel.parentElement; el; el = el.parentElement) {
        const f = getComputedStyle(el).backdropFilter;
        if (f && f !== "none") filters.push(el.tagName);
      }
      const s = document.querySelector(".pub-menu-scrim"), sr = s.getBoundingClientRect();
      return {
        bg: getComputedStyle(panel).backgroundColor,
        filters,
        scrim: { bg: getComputedStyle(s).backgroundColor, top: sr.top, width: sr.width, bottom: sr.bottom, display: getComputedStyle(s).display },
        overflow: getComputedStyle(document.documentElement).overflowY,
        rows: [...panel.querySelectorAll("a, button")].map((a) => a.getBoundingClientRect().height),
        current: [...panel.querySelectorAll('[aria-current="page"]')].map((a) => a.textContent),
        W: document.documentElement.clientWidth,
        H: innerHeight,
      };
    })()`);
    expect(alpha(m.bg)).toBe(1);
    // No ancestor blurs its backdrop: Safari drew a card inside such a header as see-through.
    expect(m.filters).toEqual([]);
    expect(m.scrim.display).not.toBe("none");
    expect(alpha(m.scrim.bg)).toBeGreaterThan(0);
    expect(m.scrim.width).toBe(m.W);
    expect(m.scrim.bottom).toBe(m.H);
    expect(m.overflow).toBe("hidden");
    expect(Math.min(...m.rows)).toBeGreaterThanOrEqual(44);
    expect(m.current).toEqual(["Bills"]);
  });

  it("keeps Tab inside the card", async () => {
    await b().evaluate(`[...document.querySelectorAll("#pub-menu-panel a, #pub-menu-panel button")].at(-1).focus()`);
    await b().key("Tab");
    expect(await b().evaluate<string>(`document.activeElement.textContent`)).toBe("Home");
    await b().key("Tab", { shift: true });
    expect(await b().evaluate<string>(`document.activeElement.textContent`)).toBe("Close");
  });

  it("closes on Esc and puts focus back on the Menu button", async () => {
    await b().key("Escape");
    expect(await b().evaluate<boolean>(`document.querySelector(".pub-menu").open`)).toBe(false);
    expect(await b().evaluate<string>(`document.activeElement.className`)).toContain("pub-menu-btn");
    expect(await b().evaluate<string>(`getComputedStyle(document.documentElement).overflowY`)).not.toBe("hidden");
  });

  it("closes on a tap on the scrim", async () => {
    await b().evaluate(`document.querySelector(".pub-menu > summary").click()`);
    await b().until(`document.querySelector(".pub-menu").open`);
    // K-888 groups the Menu under headings, so its tall panel covers the bottom of a 375 px screen;
    // tap the scrim in the gutter beside the panel instead of below it.
    await b().tap(8, 400);
    expect(await b().evaluate<boolean>(`document.querySelector(".pub-menu").open`)).toBe(false);
  });
});

describe("the search dialog at 375 px", () => {
  it("draws the focused field with one rim and no rule under it, across the phone's full width", async () => {
    await b().open(`${base}/`);
    await b().evaluate(`document.querySelector(".search-btn").click()`);
    await b().until(`document.activeElement?.matches('dialog.search input[type="search"]')`);
    // Animations tied to the scroll (decision 0857) never finish, and a finished one that
    // keeps its end state is still listed; wait for the timed ones to stop.
    await b().until(`document.getAnimations().every((a) => a.timeline !== document.timeline || a.playState !== "running")`);
    const s = await b().evaluate<{
      input: { border: string; outline: string; shadow: string };
      field: { outline: string; sides: string[] };
      next: string;
      dialog: { left: number; top: number; width: number };
      W: number;
    }>(`(() => {
      const d = document.querySelector("dialog.search"), f = d.querySelector(".search-field"), i = f.querySelector("input");
      const ci = getComputedStyle(i), cf = getComputedStyle(f), r = d.getBoundingClientRect();
      const side = (s) => cf["border" + s + "Width"] + " " + cf["border" + s + "Style"] + " " + cf["border" + s + "Color"];
      let next = f.nextElementSibling;
      while (next && getComputedStyle(next).display === "none") next = next.nextElementSibling;
      while (next && next.classList.contains("sr-only")) next = next.nextElementSibling;
      return {
        input: { border: ci.borderTopStyle + " " + ci.borderTopWidth, outline: ci.outlineStyle, shadow: ci.boxShadow },
        field: { outline: cf.outlineStyle, sides: ["Top", "Right", "Bottom", "Left"].map(side) },
        next: next ? getComputedStyle(next).borderTopWidth : "0px",
        dialog: { left: r.left, top: r.top, width: r.width },
        W: document.documentElement.clientWidth,
      };
    })()`);
    // The field's own rim is the only line around it: the input draws none, and nothing draws an outline.
    expect(s.input.border).toMatch(/^none|0px$/);
    expect(s.input.outline).toBe("none");
    expect(s.input.shadow).toBe("none");
    expect(s.field.outline).toBe("none");
    expect(new Set(s.field.sides).size).toBe(1);
    expect(s.field.sides[0]).toMatch(/^1px solid /);
    expect(s.next).toBe("0px");
    expect(s.dialog).toEqual({ left: 0, top: 0, width: s.W });
  });

  it("shows results inside the screen", async () => {
    await b().send("Input.insertText", { text: "concerning" });
    await b().until(`document.querySelectorAll("dialog.search .search-option").length > 0`);
    const r = await b().evaluate<{ count: number; right: number; heights: number[]; W: number }>(`(() => {
      const opts = [...document.querySelectorAll("dialog.search .search-option")];
      return {
        count: opts.length,
        right: Math.max(...opts.map((o) => o.getBoundingClientRect().right)),
        heights: opts.map((o) => o.getBoundingClientRect().height),
        W: document.documentElement.clientWidth,
      };
    })()`);
    expect(r.count).toBeGreaterThan(0);
    expect(r.right).toBeLessThanOrEqual(r.W);
    expect(Math.min(...r.heights)).toBeGreaterThan(0);
  });

  it("says Searching. on screen while a first search is under way", async () => {
    await b().open(`${base}/`);
    await b().send("Network.emulateNetworkConditions", { offline: false, latency: 3000, downloadThroughput: -1, uploadThroughput: -1 });
    try {
      await b().evaluate(`document.querySelector(".search-btn").click()`);
      await b().until(`document.activeElement?.matches('dialog.search input[type="search"]')`);
      await b().send("Input.insertText", { text: "water" });
      await b().until(`[...document.querySelectorAll("dialog.search .search-note")].some((p) => p.textContent === "Searching." && p.getBoundingClientRect().height > 0)`, 2500);
    } finally {
      await b().send("Network.emulateNetworkConditions", { offline: false, latency: 0, downloadThroughput: -1, uploadThroughput: -1 });
    }
  });
});

describe.skipIf(!WORKSPACE_ENABLED)("the signed-out page", () => {
  it.each(["light", "dark"] as const)("sends a private page to sign-in with the site's fonts and %s colors", async (theme) => {
    const res = await fetch(`${base}/account`, { redirect: "manual", headers: { "x-forwarded-for": `10.44.0.${theme === "light" ? 1 : 2}` } });
    expect(res.status).toBe(302);
    const to = new URL(res.headers.get("location")!, base);
    expect(to.pathname).toBe("/sign-in");
    expect(to.searchParams.get("redirect_url")).toBe("/account");
    await b().open(`${base}/account`, { theme });
    const p = await b().evaluate<{ bg: string; ink: string; body: string; h1: string; brand: string | null; text: string }>(`(() => ({
      bg: getComputedStyle(document.documentElement).backgroundColor,
      ink: getComputedStyle(document.body).color,
      body: getComputedStyle(document.body).fontFamily,
      h1: getComputedStyle(document.querySelector("h1")).fontFamily,
      brand: document.querySelector('header a[href="/"]')?.textContent ?? null,
      text: document.querySelector("main").textContent,
    }))()`);
    // --bg and --ink of each theme (design spec section 3).
    expect(p.bg).toBe(theme === "light" ? "rgb(244, 242, 238)" : "rgb(20, 24, 30)");
    expect(p.ink).toBe(theme === "light" ? "rgb(26, 35, 50)" : "rgb(231, 234, 239)");
    expect(p.body).toMatch(/^"DM Sans"/);
    expect(p.h1).toMatch(/^"Source Serif 4"/);
    expect(p.brand).toBe("Kestrel");
    expect(p.text).toContain("Use your Click account to sign in with Google, Apple, or email and password.");
    expect(p.text).not.toContain("Sign in to continue");
  });
});

describe("public pages at 375 px", () => {
  const PAGES: [string, () => string][] = [
    ["home", () => "/"],
    ["bills", () => "/bills"],
    ["a bill", () => paths.bill!],
    ["people", () => "/people"],
    ["a person", () => paths.person!],
    ["votes", () => "/votes"],
    ["a roll call", () => paths.rollcall!],
    ["hearings", () => "/hearings"],
    ["dashboards", () => "/dashboards"],
    ["a state dashboard", () => "/dashboards/wa"],
    ["legislators", () => "/legislators"],
    ["sign in", () => "/sign-in"],
    ["sign up", () => "/sign-up"],
    ["not found", () => "/bills/zz/9999/hb-1"],
  ];

  it.each(PAGES)("%s does not scroll sideways and starts its column at the gutter", async (_name, path) => {
    await b().open(`${base}${path()}`);
    const m = await b().evaluate<{ scroll: number; client: number; over: string[]; start: number; nav: number | null }>(`(() => {
      const de = document.documentElement, W = de.clientWidth;
      // Anything past either edge that no scrolling or clipping box holds in.
      const over = [];
      for (const el of document.querySelectorAll("body *")) {
        const r = el.getBoundingClientRect();
        if (!r.width || (r.right <= W + 0.5 && r.left >= -0.5)) continue;
        if (getComputedStyle(el).position === "fixed") continue;
        let held = false;
        for (let p = el.parentElement; p && p !== document.body; p = p.parentElement) {
          const o = getComputedStyle(p).overflowX;
          if (o !== "visible") { const pr = p.getBoundingClientRect(); if (pr.right <= W + 0.5 && pr.left >= -0.5) { held = true; break; } }
        }
        if (!held && !el.closest(".sr-only, [hidden], .skip")) over.push(el.tagName.toLowerCase() + "." + String(el.className).trim().replace(/\\s+/g, "."));
      }
      // Where the page's column starts: the left edge of its leftmost text, or a card page's card.
      const main = document.querySelector("main");
      let start = main.getBoundingClientRect().left;
      if (!main.classList.contains("invite-card")) {
        start = Infinity;
        for (const el of main.querySelectorAll("*")) {
          if (![...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim())) continue;
          if (el.closest(".sr-only, [hidden], details:not([open]) > :not(summary)")) continue;
          const r = el.getBoundingClientRect();
          if (r.width && r.height) start = Math.min(start, r.left);
        }
      }
      const brand = document.querySelector(".pub-nav .brand");
      return { scroll: de.scrollWidth, client: W, over: over.slice(0, 5), start, nav: brand ? brand.getBoundingClientRect().left : null };
    })()`);
    expect(m.scroll).toBeLessThanOrEqual(m.client);
    expect(m.over).toEqual([]);
    expect(m.start).toBe(GUTTER);
    if (m.nav !== null) expect(m.nav).toBe(GUTTER);
  });
});

describe("phone padding fixes (decision 0491)", () => {
  it("lines a stacked roll call row up with the page's gutter", async () => {
    await b().open(`${base}${paths.rollcall}`);
    const lefts = await b().evaluate<number[]>(
      `[...document.querySelectorAll(".t.stack tr:not(.broke) td:first-child")].filter((td) => td.offsetParent).map((td) => td.getBoundingClientRect().left)`,
    );
    expect(lefts.length).toBeGreaterThan(0);
    expect(new Set(lefts)).toEqual(new Set([GUTTER]));
  });

  it("puts Use my location on its own line as a 44 px target", async () => {
    await b().open(`${base}/`);
    const r = await b().evaluate<{ left: number; height: number }>(`(() => {
      const btn = [...document.querySelectorAll(".finder .note .btn.link")].find((x) => x.textContent === "Use my location");
      const r = btn.getBoundingClientRect();
      return { left: r.left, height: r.height };
    })()`);
    expect(r).toEqual({ left: GUTTER, height: 44 });
  });
});
