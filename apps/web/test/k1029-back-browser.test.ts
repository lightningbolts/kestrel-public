// K-1029 (decision 0900), the owner's report in a real browser: "clicking on lobby links and going
// back doesn't go back to the previous position on the page, and it's sudden loading going back".
// Each case scrolls a bill page to a lobbying link, follows it, comes back, and watches every frame
// from the moment the bill page is on screen again: the first painted frame is within 2 px of where
// the reader was, nothing moves after, and a page still in memory shows no skeleton and no blank
// section, and asks the server for nothing still fresh. The second part checks the bill page's
// lobbying table at phone and desktop widths with real-shaped data.
// K1029_SHOTS=<label> saves screenshots to ~/kestrel-runs/k1029-shots/<label>-*.png.
import { createServer, type Server } from "node:http";
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { admin, cleanup, makeUser, makeWorkspace, tag } from "./fixtures";
import { removeShapedBill, seedShapedBill, type ShapedBill } from "./k1029-seed";
import { launch, type Browser } from "./k433-chrome";
import { startNext, type NextServer } from "./k433-next";

const t = tag();
const SHOTS = process.env.K1029_SHOTS;
const SHOT_DIR = join(process.env.HOME ?? "/tmp", "kestrel-runs", "k1029-shots");
let root: Client;
let bill: ShapedBill | null = null;
/** A bill with a little lobbying (two organizations, one sign-in) and one with none (K-1029 review). */
let little: ShapedBill | null = null;
let none: ShapedBill | null = null;
let auth: Server | null = null;
let server: NextServer | null = null;
let browser: Browser | null = null;
let slug = "";
let cookie = "";
const b = () => browser!;
const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));

beforeAll(async () => {
  root = await admin();
  bill = await seedShapedBill(root, t);
  little = await seedShapedBill(root, t, { number: 1030, orgs: 2, signed: 1 });
  none = await seedShapedBill(root, t, { number: 1031, orgs: 0, signed: 0 });
  const user = await makeUser(t, "Rowan");
  slug = `k1029-${t}`;
  await makeWorkspace(user.id, slug, "K-1029 workspace");
  const subject = `user_Rowan_${t}`;
  auth = createServer((req, res) => {
    let sub = "";
    try {
      sub = JSON.parse(Buffer.from((req.headers.authorization ?? "").split(".")[1] ?? "", "base64url").toString()).sub ?? "";
    } catch {
      sub = "";
    }
    res.setHeader("content-type", "application/json");
    if (req.url?.startsWith("/auth/v1/user") && sub === subject) {
      res.end(JSON.stringify({ id: sub, aud: "authenticated", role: "authenticated", email: user.email, email_confirmed_at: "2026-01-01T00:00:00Z", user_metadata: {}, app_metadata: {} }));
      return;
    }
    res.statusCode = 401;
    res.end(JSON.stringify({ error: "unknown session" }));
  });
  await new Promise<void>((r) => auth!.listen(0, r));
  const b64 = (o: object) => Buffer.from(JSON.stringify(o)).toString("base64url");
  const exp = Math.floor(Date.now() / 1000) + 3600;
  const token = `${b64({ alg: "HS256", typ: "JWT" })}.${b64({ sub: subject, email: user.email, exp, aud: "authenticated", role: "authenticated" })}.c2ln`;
  cookie = `base64-${b64({ access_token: token, refresh_token: "r", expires_at: exp, expires_in: 3600, token_type: "bearer", user: { id: subject, email: user.email } })}`;
  server = await startNext(process.env.KESTREL_WEB_DATABASE_URL!, process.env.KESTREL_BILLING_DATABASE_URL!, {
    CLICK_SUPABASE_URL: `http://localhost:${(auth.address() as { port: number }).port}`,
    CLICK_SUPABASE_PUBLISHABLE_KEY: "k1029-local",
  });
  browser = await launch();
  // Every frame of every document: where the window is, how tall the page is, and what is on it.
  await b().send("Page.addScriptToEvaluateOnNewDocument", {
    source: `(() => {
      const log = [];
      window.__kf = log;
      addEventListener("popstate", () => log.push({ pop: true }));
      const step = () => {
        log.push({
          y: scrollY,
          h: document.documentElement.scrollHeight,
          at: location.pathname + location.search,
          bill: !!document.querySelector("#lobbying"),
          lob: !!document.querySelector("#lobbying"),
          conn: !!document.querySelector("[data-bill-lobby-rules] a[href^='/lobbying/orgs/']"),
          rows: document.querySelectorAll("#lobbying tbody tr").length,
          wait: !!document.querySelector("[data-skeleton]:not([aria-hidden=true][inert]), .lobby-wait"),
        });
        if (log.length > 6000) log.splice(0, 2000);
        requestAnimationFrame(step);
      };
      requestAnimationFrame(step);
    })()`,
  });
  // A record's link leaves the site; it is answered here, as the source would.
  await b().send("Fetch.enable", { patterns: [{ urlPattern: "https://reports.example/*" }] });
  b().on("Fetch.requestPaused", (p) => {
    const url = (p.request as { url: string }).url;
    if (url.startsWith("https://reports.example/")) {
      void b()
        .send("Fetch.fulfillRequest", {
          requestId: p.requestId,
          responseCode: 200,
          responseHeaders: [{ name: "content-type", value: "text/html" }],
          body: Buffer.from("<!doctype html><title>PDC report</title><p>Report").toString("base64"),
        })
        .catch(() => undefined);
    }
  });
}, 900_000);

afterAll(async () => {
  browser?.close();
  server?.stop();
  auth?.close();
  if (root) {
    await removeShapedBill(root, t, little);
    await removeShapedBill(root, t, none);
    await removeShapedBill(root, t, bill);
    await root.end();
  }
  await cleanup(t);
});

const READY = `document.querySelectorAll("[data-bill-lobby-rules] a[href^='/lobbying/orgs/']").length > 0 && document.querySelectorAll("#lobbying tbody tr").length > 0 && document.querySelector("#lobbying")?.getAttribute("aria-busy") === "false"`;

async function openBill(path: string, width: number): Promise<void> {
  if (path.startsWith("/w/")) await b().send("Network.setCookie", { name: "sb-localhost-auth-token", value: cookie, url: server!.base });
  else await b().send("Network.clearBrowserCookies");
  await b().open(server!.base + path, { width });
  await b().until(path.startsWith("/w/") ? `document.querySelectorAll("#lobbying tbody tr").length > 0` : READY, 30_000);
  await wait(400);
}

/** Scrolls the link into the middle of the window and returns the scroll position the reader is at. */
async function scrollTo(selector: string): Promise<number> {
  await b().evaluate(`document.querySelector(${JSON.stringify(selector)}).scrollIntoView({ block: "center" })`);
  await wait(400);
  return b().evaluate<number>("scrollY");
}

async function click(selector: string): Promise<void> {
  const box = await b().evaluate<{ x: number; y: number }>(
    // The first line's box: a link that wraps has a gap between its lines.
    `(() => { const r = document.querySelector(${JSON.stringify(selector)}).getClientRects()[0]; return { x: r.left + Math.min(r.width / 2, 20), y: r.top + r.height / 2 }; })()`,
  );
  await b().tap(box.x, box.y);
}

/** The browser's own Back button: the previous history entry. */
async function browserBack(): Promise<void> {
  const h = await b().send<{ currentIndex: number; entries: { id: number }[] }>("Page.getNavigationHistory");
  await b().send("Page.navigateToHistoryEntry", { entryId: h.entries[h.currentIndex - 1]!.id });
}

type Frame = { pop?: true; y: number; h: number; at: string; bill: boolean; lob: boolean; conn: boolean; rows: number; wait: boolean };

/** The frames since the bill page came back: after the last popstate, or the whole new document. */
async function framesBack(path: string): Promise<Frame[]> {
  const log = await b().evaluate<Frame[]>("window.__kf");
  const pop = log.map((f) => !!f.pop).lastIndexOf(true);
  return log.slice(pop + 1).filter((f) => !f.pop && f.at === path && f.bill);
}

async function shot(name: string): Promise<void> {
  if (!SHOTS) return;
  mkdirSync(SHOT_DIR, { recursive: true });
  writeFileSync(join(SHOT_DIR, `${SHOTS}-${name}.png`), Buffer.from(await b().screenshot(), "base64"));
}

/** Requests the bill page's after-load sections make, while `fn` runs. */
async function counting(fn: () => Promise<void>): Promise<string[]> {
  const urls: string[] = [];
  const off = b().on("Network.requestWillBeSent", (p) => {
    const url = (p.request as { url: string }).url;
    if (/\/api\/connections\?|\/lobbying\/bills\/|\/rules\/api\/bill\//.test(url)) urls.push(url);
  });
  try {
    await fn();
  } finally {
    off();
  }
  return urls;
}

async function returnCase(opts: {
  path: string;
  width: number;
  from: string;
  arrive: string;
  back: "link" | "browser";
  linger?: number;
  slow?: boolean;
  full?: boolean;
  memory: boolean;
  shot?: string;
}): Promise<void> {
  await openBill(opts.path, opts.width);
  const y = await scrollTo(opts.from);
  expect(y).toBeGreaterThan(300);
  if (opts.full) {
    const href = await b().evaluate<string>(`document.querySelector(${JSON.stringify(opts.from)}).href`);
    await b().evaluate(`location.assign(${JSON.stringify(href)})`);
  } else {
    await click(opts.from);
  }
  await b().until(opts.arrive, 20_000);
  await wait(opts.linger ?? 500);
  if (opts.slow) {
    await b().send("Fetch.enable", {
      patterns: [{ urlPattern: "*only=lobbying-rules*" }, { urlPattern: "*/lobbying/bills/*" }, { urlPattern: "*/rules/api/bill/*" }, { urlPattern: "https://reports.example/*" }],
    });
  }
  const held = opts.slow
    ? b().on("Fetch.requestPaused", (p) => {
        const url = (p.request as { url: string }).url;
        if (url.startsWith("https://reports.example/")) return;
        setTimeout(() => void b().send("Fetch.continueRequest", { requestId: p.requestId }).catch(() => undefined), 1500);
      })
    : null;
  const asked = await counting(async () => {
    if (opts.back === "link") await click("a.back");
    else await browserBack();
    await b().until(`location.pathname + location.search === ${JSON.stringify(opts.path)} && !!document.querySelector("#lobbying")`, 20_000);
    await wait(opts.slow ? 2500 : 1500);
  });
  held?.();
  if (opts.slow) await b().send("Fetch.enable", { patterns: [{ urlPattern: "https://reports.example/*" }] });
  if (opts.shot) await shot(opts.shot);
  const frames = await framesBack(opts.path);
  // The changes from frame to frame, for the record of which cases fail and how.
  const trace = frames.filter((f, i) => i === 0 || JSON.stringify({ ...f, at: 0 }) !== JSON.stringify({ ...frames[i - 1], at: 0 }));
  console.log(`K1029 ${expect.getState().currentTestName} reader=${y} asked=${asked.length}`, trace.map((f) => `y${f.y} h${f.h} c${+f.conn} r${f.rows} w${+f.wait}`).join(" | "));
  expect(frames.length).toBeGreaterThan(10);
  // The first painted frame is where the reader was, and nothing moves after.
  expect(Math.abs(frames[0]!.y - y), `first frame at ${frames[0]!.y}, reader was at ${y}`).toBeLessThanOrEqual(2);
  // In memory the page never moves at all. After a full load the browser itself restores the place,
  // and once settled from 7095 to 7096 with the page's height unchanged (K-1054), so there every
  // frame, the first included, is held to one pixel of where the reader was.
  const [place, slack] = opts.memory ? [frames[0]!.y, 0.5] : [y, 1];
  const moved = frames.filter((f) => Math.abs(f.y - place) > slack);
  expect(moved.map((f) => f.y), "the window moved after the first frame").toEqual([]);
  if (opts.memory) {
    // Already in memory: whole from the first frame, no skeleton, and nothing asked again.
    expect(frames.filter((f) => f.wait || f.rows === 0 || !f.conn).length, "a frame without the lobbying").toBe(0);
    expect(new Set(frames.map((f) => f.h)).size, "the page's height changed").toBe(1);
    // Past FRESH_MS (60 s) the sections ask again behind the page they already drew; before it, never.
    if ((opts.linger ?? 0) < 60_000) expect(asked).toEqual([]);
  }
}

const CONN_LINK = "[data-bill-lobby-rules] a[href^='/lobbying/orgs/']";
const LOBBY_LINK = "#lobbying tbody tr:last-child a[href^='/lobbying/orgs/']";
const ON_ORG = `location.pathname.startsWith("/lobbying/orgs/") && !!document.querySelector("a.back")`;

describe("going back to a bill page from a lobbying link", () => {
  const path = () => bill!.path;
  it("the Back link, from the connections panel's organization", async () => {
    await returnCase({ path: path(), width: 1440, from: CONN_LINK, arrive: ON_ORG, back: "link", memory: true });
  }, 90_000);

  it("the browser's Back, from the connections panel's organization", async () => {
    await returnCase({ path: path(), width: 1440, from: CONN_LINK, arrive: ON_ORG, back: "browser", memory: true, shot: "back-desktop" });
  }, 90_000);

  it("the browser's Back, from an organization low in the Lobbying section", async () => {
    await returnCase({ path: path(), width: 1440, from: LOBBY_LINK, arrive: ON_ORG, back: "browser", memory: true });
  }, 90_000);

  it("after more than 60 seconds on the organization", async () => {
    await returnCase({ path: path(), width: 1440, from: LOBBY_LINK, arrive: ON_ORG, back: "browser", linger: 62_000, memory: true });
  }, 150_000);

  it("with slow answers from the server", async () => {
    await returnCase({ path: path(), width: 1440, from: LOBBY_LINK, arrive: ON_ORG, back: "browser", slow: true, memory: true });
  }, 90_000);

  it("after a full load of the organization page", async () => {
    await returnCase({ path: path(), width: 1440, from: LOBBY_LINK, arrive: ON_ORG, back: "browser", full: true, memory: false });
  }, 90_000);

  it("from the record's link, a page off the site", async () => {
    await returnCase({
      path: path(),
      width: 1440,
      from: "#lobbying tbody tr:last-child a[href^='https://reports.example/']",
      arrive: `location.host === "reports.example"`,
      back: "browser",
      memory: false,
    });
  }, 90_000);

  it("from the connections explorer", async () => {
    await returnCase({
      path: path(),
      width: 1440,
      from: "#connections a[href^='/connections?']",
      arrive: `location.pathname === "/connections"`,
      back: "browser",
      memory: true,
    });
  }, 90_000);

  it("at phone width", async () => {
    await returnCase({ path: path(), width: 375, from: LOBBY_LINK, arrive: ON_ORG, back: "browser", memory: true, shot: "back-phone" });
  }, 90_000);

  it("on the workspace bill page", async () => {
    const ws = `/w/${slug}/bills/${bill!.id}`;
    await openBill(ws, 1440);
    await b().until(`document.querySelectorAll("#lobbying tbody tr").length > 0`, 20_000);
    const y = await scrollTo(LOBBY_LINK);
    await click(LOBBY_LINK);
    await b().until(`location.pathname.startsWith("/lobbying/orgs/")`, 20_000);
    await wait(500);
    const asked = await counting(async () => {
      await browserBack();
      await b().until(`location.pathname === ${JSON.stringify(ws)}`, 20_000);
      await wait(1500);
    });
    const log = await b().evaluate<Frame[]>("window.__kf");
    const pop = log.map((f) => !!f.pop).lastIndexOf(true);
    const after = log.slice(pop + 1).filter((f) => !f.pop && f.at === ws && f.lob);
    expect(Math.abs(after[0]!.y - y)).toBeLessThanOrEqual(2);
    expect(after.filter((f) => Math.abs(f.y - after[0]!.y) > 0.5).map((f) => f.y)).toEqual([]);
    expect(after.filter((f) => f.rows === 0).length).toBe(0);
    expect(asked).toEqual([]);
  }, 90_000);
});

describe("the bill page's lobbying panel, with real-shaped data", () => {
  const PANEL = "[data-bill-lobby-rules]";
  for (const width of [320, 375, 768, 1440]) {
    for (const theme of ["light", "dark"] as const) {
      it(`reads as tables at ${width} px, ${theme}`, async () => {
        await b().send("Network.clearBrowserCookies");
        await b().open(server!.base + bill!.path, { width, theme });
        await b().until(READY, 30_000);
        await b().evaluate(`document.querySelector(${JSON.stringify(PANEL)}).scrollIntoView({ block: "start" })`);
        await wait(300);
        await shot(`panel-${width}-${theme}`);
        const r = await b().evaluate<{
          heads: string[];
          rows: number;
          signed: number;
          filers: string[];
          all: { text: string; href: string }[];
          stacked: boolean;
          wide: boolean;
          lines: string[];
          support: string;
          navy: string;
          oppose: string;
          amber: string;
          sources: number;
        }>(`(() => {
          const p = document.querySelector(${JSON.stringify(PANEL)});
          const probe = (v) => { const s = document.createElement("span"); s.style.color = "var(" + v + ")"; p.append(s); const c = getComputedStyle(s).color; s.remove(); return c; };
          return {
            heads: [...p.querySelectorAll(".blr-head")].map((h) => [...h.children].map((c) => c.textContent.trim()).join(" ")),
            rows: p.querySelectorAll("[data-blr=lobbied] tbody tr").length,
            signed: p.querySelectorAll("[data-blr=signed] tbody tr").length,
            filers: [...p.querySelectorAll("[data-blr=lobbied] td[data-label='Filed by'] a")].map((a) => a.textContent),
            all: [...p.querySelectorAll(".blr-all")].map((a) => ({ text: a.textContent, href: a.getAttribute("href") })),
            stacked: getComputedStyle(p.querySelector("[data-blr=lobbied] tbody tr")).display === "block",
            wide: document.documentElement.scrollWidth > innerWidth,
            lines: [...p.querySelectorAll(".blr-line")].map((l) => l.textContent),
            support: getComputedStyle(p.querySelector(".pos-support")).color,
            navy: probe("--navy"),
            oppose: getComputedStyle(p.querySelector(".pos-oppose")).color,
            amber: probe("--amber-ink"),
            sources: p.querySelectorAll(".source, .k-src").length,
          };
        })()`);
        expect(r.heads).toEqual([
          // Lobbying's total is the stored count; the sign-ins' would need a count with no bound.
          "Organizations that lobbied on it 5 of 45 See all 45 in Lobbying",
          "Organizations that signed in See all in Who signed in",
        ]);
        expect(r.rows).toBe(5);
        expect(r.signed).toBe(5);
        expect(r.filers.length).toBe(5);
        for (const f of r.filers) expect(f).not.toMatch(/\*$/);
        expect(r.filers).toContain("GORDON THOMAS HONEYWELL GOV AFFAIRS");
        expect(r.all.map((a) => a.href)).toEqual(["#lobbying", "#who-signed-in"]);
        expect(r.stacked).toBe(width <= 640);
        expect(r.wide).toBe(false);
        expect(r.lines).toContain("Lobbying reports list the bill, not support or oppose positions.");
        expect(r.lines).toContain("People who signed in for each organization, by position.");
        // The Lobbying section drops PDC's mark too.
        expect(await b().evaluate<string[]>(`[...document.querySelectorAll("#lobbying td[data-label=Filings] a")].map((a) => a.textContent).filter((t) => /\\*\\s*$/.test(t))`)).toEqual([]);
        expect(r.support).toBe(r.navy);
        expect(r.oppose).toBe(r.amber);
        expect(r.sources).toBeGreaterThan(0);
      }, 60_000);
    }
  }

  for (const width of [1440, 375]) {
  it(`holds its exact space with the skeleton while a first visit loads, at ${width} px`, async () => {
    await b().send("Network.clearBrowserCookies");
    await b().send("Fetch.enable", { patterns: [{ urlPattern: "*only=lobbying-rules*" }, { urlPattern: "https://reports.example/*" }] });
    const off = b().on("Fetch.requestPaused", (p) => {
      if ((p.request as { url: string }).url.includes("only=lobbying-rules")) {
        setTimeout(() => void b().send("Fetch.continueRequest", { requestId: p.requestId }).catch(() => undefined), 2500);
      }
    });
    try {
      await b().open(server!.base + bill!.path, { width });
      // Whether the rows that replace the skeleton fade in (the shared reveal, lib/reveal.ts).
      await b().evaluate(`(() => {
        window.__k1029faded = false;
        new MutationObserver(() => {
          if (document.querySelector("[data-bill-lobby-rules] > .k-reveal-in")) window.__k1029faded = true;
        }).observe(document.body, { subtree: true, childList: true, attributes: true, attributeFilter: ["class"] });
        return true;
      })()`);
      const before = await b().evaluate<{ sk: boolean; below: number }>(
        `({ sk: !!document.querySelector("#connections [data-skeleton]"), below: document.querySelector("#lobbying").getBoundingClientRect().top + scrollY })`,
      );
      await shot(`skeleton-${width}`);
      await b().until(READY, 30_000);
      await wait(400);
      const after = await b().evaluate<number>(`document.querySelector("#lobbying").getBoundingClientRect().top + scrollY`);
      expect(before.sk).toBe(true);
      if (SHOTS) writeFileSync(join(SHOT_DIR, `${SHOTS}-skeleton-shift-${width}.txt`), `At ${width} px the Lobbying section moved ${after - before.below} px when the panel replaced its skeleton.\n`);
      // The skeleton is the panel with placeholder rows, so nothing below it moves (K-1029: was 48 px).
      expect(Math.abs(after - before.below)).toBeLessThanOrEqual(2);
      expect(await b().evaluate<boolean>("window.__k1029faded")).toBe(true);
    } finally {
      off();
      await b().send("Fetch.enable", { patterns: [{ urlPattern: "https://reports.example/*" }] });
    }
  }, 60_000);
  }
});

describe("the review's return cases", () => {
  const path = () => bill!.path;
  const y = () => b().evaluate<number>("scrollY");

  it("keeps each visit's place when one address is in history twice at two depths", async () => {
    const PAGER = (name: string) => `[...document.querySelectorAll("#lobbying .pager-links a")].find((a) => a.textContent.trim() === ${JSON.stringify(name)})`;
    const range = (from: string) => `document.querySelector("#lobbying [data-range]")?.textContent.startsWith("Organizations ${from}") && document.querySelector("#lobbying").getAttribute("aria-busy") === "false"`;
    await openBill(path(), 1440);
    await b().send("Page.resetNavigationHistory");
    // Entry 1: the bill, at the pager. Entry 2: page 2. Entry 3: page 1 again, the same address.
    await b().evaluate(`${PAGER("Next")}.scrollIntoView({ block: "center" })`);
    await wait(400);
    const first = await y();
    await b().evaluate(`${PAGER("Next")}.click()`);
    await b().until(range("26 to 45"), 20_000);
    await b().evaluate(`${PAGER("Previous")}.click()`);
    await b().until(`location.search === "" && ${range("1 to 25")}`, 20_000);
    const second = await scrollTo(CONN_LINK);
    expect(Math.abs(second - first)).toBeGreaterThan(300);
    await click(CONN_LINK);
    await b().until(ON_ORG, 20_000);
    await browserBack();
    await b().until(`location.pathname === ${JSON.stringify(path())} && location.search === ""`, 20_000);
    await wait(800);
    expect(Math.abs((await y()) - second)).toBeLessThanOrEqual(2);
    await browserBack();
    await b().until(range("26 to 45"), 20_000);
    await browserBack();
    await b().until(`location.search === "" && ${range("1 to 25")}`, 20_000);
    await wait(800);
    expect(Math.abs((await y()) - first)).toBeLessThanOrEqual(2);
  }, 120_000);

  it("keeps noting the place after a Back that changed only the fragment", async () => {
    await openBill(path(), 1440);
    await scrollTo("[data-bill-lobby-rules] .blr-all[href='#lobbying']");
    await click("[data-bill-lobby-rules] .blr-all[href='#lobbying']");
    await b().until(`location.hash === "#lobbying"`, 10_000);
    await wait(400);
    await browserBack();
    await b().until(`location.hash === ""`, 10_000);
    await wait(400);
    // Scrolled by the page, not by the reader's input: only the scroll event can note it.
    await b().evaluate(`document.querySelector(${JSON.stringify(LOBBY_LINK)}).scrollIntoView({ block: "center" })`);
    await wait(400);
    const at = await y();
    await click(LOBBY_LINK);
    await b().until(ON_ORG, 20_000);
    await browserBack();
    await b().until(`location.pathname === ${JSON.stringify(path())}`, 20_000);
    await wait(800);
    expect(Math.abs((await y()) - at)).toBeLessThanOrEqual(2);
  }, 90_000);

  it("returns to opened filings and a short last page's held height", async () => {
    await openBill(path(), 1440);
    // Page 2 of the organizations: 20 rows under the first page's held height.
    await b().evaluate(`[...document.querySelectorAll("#lobbying .pager-links a")].find((a) => a.textContent.trim() === "Next").click()`);
    await b().until(`document.querySelector("#lobbying [data-range]")?.textContent.startsWith("Organizations 26 to 45") && document.querySelector("#lobbying").getAttribute("aria-busy") === "false"`, 20_000);
    await b().evaluate(`(() => { const d = [...document.querySelectorAll("#lobbying details")].at(-2); d.open = true; return true; })()`);
    const held = await b().evaluate<string>(`document.querySelector("#lobbying table").parentElement.parentElement.style.minHeight`);
    expect(held).not.toBe("");
    const at = await scrollTo(LOBBY_LINK);
    const keyThere = await b().evaluate<string>(`navigation.currentEntry.key + " " + navigation.currentEntry.url + " " + history.length`);
    await click(LOBBY_LINK);
    await b().until(ON_ORG, 20_000);
    const keyOrg = await b().evaluate<string>(`navigation.currentEntry.key + " " + navigation.currentEntry.url`);
    await browserBack();
    await b().until(`location.pathname === ${JSON.stringify(path())} && !!document.querySelector("#lobbying table")`, 20_000);
    const keyBack = await b().evaluate<string>(`navigation.currentEntry.key + " " + navigation.currentEntry.url + " " + history.length + " " + navigation.entries().map((e) => e.key).join(",")`);
    await wait(800);
    const frames = await framesBack(path() + "?lobbying=2");
    const log = await b().evaluate<Frame[]>("window.__kf");
    const trace = log.slice(-120).filter((f, i, all) => i === 0 || JSON.stringify(f) !== JSON.stringify(all[i - 1])).map((f) => (f.pop ? "POP" : `${f.at.slice(-14)} y${f.y} h${f.h} r${f.rows}`)).join(" | ");
    expect(Math.abs(frames[0]!.y - at), `reader ${at}: there ${keyThere} org ${keyOrg} back ${keyBack} :: ${trace}`).toBeLessThanOrEqual(2);
    expect(frames.filter((f) => Math.abs(f.y - frames[0]!.y) > 0.5).map((f) => f.y)).toEqual([]);
    expect(await b().evaluate<string>(`document.querySelector("#lobbying table").parentElement.parentElement.style.minHeight`)).toBe(held);
    expect(await b().evaluate<boolean>(`[...document.querySelectorAll("#lobbying details")].at(-2).open`)).toBe(true);
  }, 90_000);

  it("says the list changed when a page drawn from a stale memory comes back newer", async () => {
    await openBill(path(), 1440);
    await b().evaluate(`[...document.querySelectorAll("#lobbying .pager-links a")].find((a) => a.textContent.trim() === "Next").click()`);
    await b().until(`document.querySelector("#lobbying [data-range]")?.textContent.startsWith("Organizations 26 to 45") && document.querySelector("#lobbying").getAttribute("aria-busy") === "false"`, 20_000);
    await scrollTo(LOBBY_LINK);
    await click(LOBBY_LINK);
    await b().until(ON_ORG, 20_000);
    // Past the 60 s the memory holds an answer fresh; the server now answers from a newer list.
    await wait(62_000);
    await b().send("Fetch.enable", { patterns: [{ urlPattern: "*/lobbying/bills/*" }, { urlPattern: "https://reports.example/*" }] });
    const off = b().on("Fetch.requestPaused", (p) => {
      const url = (p.request as { url: string }).url;
      if (!url.includes("/lobbying/bills/")) return;
      void (async () => {
        const answer = { ...(await (await fetch(url)).json()), version: "newer" };
        await b().send("Fetch.fulfillRequest", {
          requestId: p.requestId,
          responseCode: 200,
          responseHeaders: [{ name: "content-type", value: "application/json" }],
          body: Buffer.from(JSON.stringify(answer)).toString("base64"),
        });
      })();
    });
    try {
      await browserBack();
      await b().until(`location.search === "?lobbying=2" && !!document.querySelector("#lobbying table")`, 20_000);
      await b().until(`(document.querySelector("#lobbying [role=status]")?.textContent ?? "").includes("changed while you were reading")`, 20_000);
    } finally {
      off();
      await b().send("Fetch.enable", { patterns: [{ urlPattern: "https://reports.example/*" }] });
    }
  }, 150_000);
});

describe("much, little and no lobbying, at every width", () => {
  const WIDE = `document.documentElement.scrollWidth - document.documentElement.clientWidth`;
  const bills = () =>
    [
      ["much", bill!],
      ["little", little!],
      ["none", none!],
    ] as const;
  for (const width of [320, 375, 768, 1440]) {
    it(`never scrolls sideways at ${width} px, loading, loaded and expanded`, async () => {
      for (const [label, shaped] of bills()) {
        await b().send("Network.clearBrowserCookies");
        // Loading: the panel's answer held back, so its skeleton is on screen.
        await b().send("Fetch.enable", { patterns: [{ urlPattern: "*only=lobbying-rules*" }, { urlPattern: "https://reports.example/*" }] });
        const off = b().on("Fetch.requestPaused", (p) => {
          if ((p.request as { url: string }).url.includes("only=lobbying-rules")) {
            setTimeout(() => void b().send("Fetch.continueRequest", { requestId: p.requestId }).catch(() => undefined), 2500);
          }
        });
        try {
          await b().open(server!.base + shaped.path, { width });
          expect(await b().evaluate<number>(WIDE), `${label} loading`).toBeLessThanOrEqual(0);
          if (label === "none") {
            // Nothing to show adds no box: no Connections section and no empty held place.
            expect(await b().evaluate<number>(`document.querySelectorAll("#connections, [data-held]:empty").length`)).toBe(0);
          } else {
            expect(await b().evaluate<boolean>(`!!document.querySelector("#connections [data-skeleton]")`), `${label} skeleton`).toBe(true);
            await b().evaluate(`document.querySelector("#connections").scrollIntoView({ block: "start" })`);
            await shot(`${label}-${width}-loading`);
          }
          await b().until(label === "none" ? `document.querySelector("#lobbying")?.getAttribute("aria-busy") === "false"` : READY, 30_000);
          await wait(400);
        } finally {
          off();
          await b().send("Fetch.enable", { patterns: [{ urlPattern: "https://reports.example/*" }] });
        }
        expect(await b().evaluate<number>(WIDE), `${label} loaded`).toBeLessThanOrEqual(0);
        if (label === "little") {
          expect(await b().evaluate<string>(`[...document.querySelector("[data-blr=lobbied] .blr-head").children].map((c) => c.textContent).join(" ")`)).toBe(
            "Organizations that lobbied on it 2 of 2",
          );
        }
        if (label === "none") expect(await b().evaluate<number>(`document.querySelectorAll("#connections, [data-held]:empty").length`)).toBe(0);
        await b().evaluate(`document.querySelector(${JSON.stringify(label === "none" ? "#lobbying" : "#connections")}).scrollIntoView({ block: "start" })`);
        await wait(200);
        await shot(`${label}-${width}-loaded`);
        // Expanded: every folded list on the page open.
        await b().evaluate(`(document.querySelectorAll("details").forEach((d) => { d.open = true; }), true)`);
        await wait(200);
        expect(await b().evaluate<number>(WIDE), `${label} expanded`).toBeLessThanOrEqual(0);
        if (label !== "none") {
          await b().evaluate(`document.querySelector("#lobbying").scrollIntoView({ block: "start" })`);
          await shot(`${label}-${width}-expanded`);
        }
      }
    }, 180_000);
  }
});
