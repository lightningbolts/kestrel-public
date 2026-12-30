// K-976 (decision 0873), the owner's rule in a real browser: ten fast clicks on Next, then on
// Previous, on the public and the workspace bill page. Every frame between the first click and the
// last answer has the pager, its buttons, the section's heading, and the table's columns exactly
// where they were, and the window never scrolls. The answers come back out of order, and only the
// page the reader ended on is shown. The page is in the address, so a link opens it and Back works.
// K976_SHOTS=1 also saves the section at 320, 375, 768 and 1440 px to ~/kestrel-runs/shots/k976/.
import { createServer, type Server } from "node:http";
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { admin, cleanup, makeUser, makeWorkspace, tag } from "./fixtures";
import { removeBusyBill, seedBusyBill, type BusyBill } from "./k976-seed";
import { launch, type Browser } from "./k433-chrome";
import { startNext, type NextServer } from "./k433-next";

const t = tag();
const ORGS = 2714;
const PAGES = 109;
const SHOT_DIR = join(process.env.HOME ?? "/tmp", "kestrel-runs", "shots", "k976");
let root: Client;
let bill: BusyBill | null = null;
let auth: Server | null = null;
let server: NextServer | null = null;
let browser: Browser | null = null;
let slug = "";
let cookie = "";
const b = () => browser!;
const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));

beforeAll(async () => {
  root = await admin();
  bill = await seedBusyBill(root, t, ORGS);
  const user = await makeUser(t, "Paula");
  slug = `k976-${t}`;
  await makeWorkspace(user.id, slug, "K-976 workspace");
  const subject = `user_Paula_${t}`;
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
    CLICK_SUPABASE_PUBLISHABLE_KEY: "k976-local",
  });
  browser = await launch();
}, 900_000);

afterAll(async () => {
  browser?.close();
  server?.stop();
  auth?.close();
  if (root) {
    await removeBusyBill(root, t, bill);
    await root.end();
  }
  await cleanup(t);
});

const ROWS = `document.querySelectorAll("#lobbying tbody tr").length`;
const SUMMARY = `(document.querySelector("#lobbying [data-range]")?.textContent ?? "none")`;
const LINK = (name: string) =>
  `[...document.querySelectorAll("#lobbying .pager-links > :is(a, span.btn)")].find((e) => e.textContent.trim() === ${JSON.stringify(name)})`;
const IDLE = `document.querySelector("#lobbying")?.getAttribute("aria-busy") === "false"`;
const FIRST_ORG = `document.querySelector("#lobbying tbody a").getAttribute("href")`;

async function open(path: string, width: number): Promise<void> {
  const signedIn = path.startsWith("/w/");
  if (signedIn) await b().send("Network.setCookie", { name: "sb-localhost-auth-token", value: cookie, url: server!.base });
  else await b().send("Network.clearBrowserCookies");
  await b().open(server!.base + path, { width });
  await b().until(`${ROWS} > 0 && ${IDLE}`);
}

/** Watches every frame: where everything that must hold still is, and how far the window scrolled. */
const WATCH = `(() => {
  const seen = new Set();
  window.__k976 = { seen, on: true };
  const at = (e) => { const r = e.getBoundingClientRect(); return [r.left, r.top, r.width, r.height].map((n) => Math.round(n * 100) / 100).join(" "); };
  const step = () => {
    const parts = { scrollY: scrollY, h2: at(document.querySelector("#lobbying h2")), links: at(document.querySelector("#lobbying .pager-links")) };
    document.querySelectorAll("#lobbying .pager-links > :is(a, span.btn, ol, .pager-count)").forEach((e, i) => { parts["control " + i] = at(e); });
    parts.table = at(document.querySelector("#lobbying table")).split(" ").slice(0, 3).join(" ");
    document.querySelectorAll("#lobbying thead th").forEach((e, i) => { parts["column " + i] = at(e); });
    parts.under = document.querySelector("#lobbying table").parentElement.parentElement.offsetHeight >= window.__k976Tall;
    seen.add(JSON.stringify(parts));
    if (window.__k976.on) requestAnimationFrame(step);
  };
  window.__k976Tall = document.querySelector("#lobbying table").parentElement.parentElement.offsetHeight;
  step();
})()`;

async function tenClicks(name: "Next" | "Previous"): Promise<void> {
  const box = await b().evaluate<{ x: number; y: number }>(
    `(() => { const r = ${LINK(name)}.getBoundingClientRect(); return { x: r.left + r.width / 2, y: r.top + r.height / 2 }; })()`,
  );
  for (let i = 0; i < 10; i++) {
    for (const type of ["mousePressed", "mouseReleased"]) {
      await b().send("Input.dispatchMouseEvent", { type, ...box, button: "left", clickCount: 1, pointerType: "mouse" });
    }
    await wait(i % 3 === 0 ? 70 : 15);
  }
}

describe("fast clicks on the organizations' pager", () => {
  for (const [where, path] of [["public", () => bill!.path], ["workspace", () => `/w/${slug}/bills/${bill!.id}`]] as const) {
    for (const width of [1440, 375]) {
      it(`moves nothing on the ${where} bill page at ${width} px`, async () => {
        await open(`${path()}?lobbying=95`, width);
        expect(await b().evaluate(SUMMARY)).toBe("Organizations 2,351 to 2,375 of 2,714.");
        await b().evaluate(`${LINK("Next")}.scrollIntoView({ block: "center" })`);
        await wait(300);
        // The first request is held for longer than all the others take.
        let asked = 0;
        const pages: string[] = [];
        const off = b().on("Fetch.requestPaused", (p) => {
          const url = (p.request as { url: string }).url;
          pages.push(url);
          asked += 1;
          setTimeout(() => void b().send("Fetch.continueRequest", { requestId: p.requestId }).catch(() => undefined), asked === 1 ? 1200 : 60);
        });
        await b().send("Fetch.enable", { patterns: [{ urlPattern: "*/lobbying/bills/*" }, { urlPattern: "*_rsc*" }] });
        await b().evaluate(WATCH);
        await tenClicks("Next");
        await b().until(`${SUMMARY} === "Organizations 2,601 to 2,625 of 2,714." && ${IDLE}`);
        await wait(1400);
        expect(await b().evaluate(SUMMARY)).toBe("Organizations 2,601 to 2,625 of 2,714.");
        const shown = await b().evaluate<string>(FIRST_ORG);
        const want = await root.query<{ id: string }>(
          "select org_id as id from core.lobby_org_bills where bill_id = $1 order by last_period desc, org_id limit 1 offset 2600",
          [bill!.id],
        );
        expect(shown).toBe(`/lobbying/orgs/${want.rows[0]!.id}`);
        // On to the short last page, where Next goes grey in its place, and ten back.
        await tenClicks("Next");
        await b().until(`${SUMMARY} === "Organizations 2,701 to 2,714 of 2,714." && ${IDLE}`);
        expect(await b().evaluate(ROWS)).toBe(14);
        expect(await b().evaluate(`${LINK("Next")}.getAttribute("aria-disabled")`)).toBe("true");
        await tenClicks("Previous");
        await b().until(`${SUMMARY} === "Organizations 2,451 to 2,475 of 2,714." && ${IDLE}`);
        const frames = await b().evaluate<string[]>(`(window.__k976.on = false, [...window.__k976.seen])`);
        await b().send("Fetch.disable");
        off();
        for (const f of frames) expect(JSON.parse(f)).toEqual(JSON.parse(frames[0]!));
        expect(JSON.parse(frames[0]!).under).toBe(true);
        // Quick clicks ask only for a few pages, and never for the bill page itself.
        expect(pages.filter((u) => u.includes("_rsc") && u.includes("lobbying="))).toEqual([]);
        expect(pages.filter((u) => u.includes("/lobbying/bills/")).length).toBeLessThan(16);
      }, 90_000);
    }
  }

  it("keeps the page in the address: a link opens it, and Back and Forward walk the pages", async () => {
    await open(bill!.path, 1440);
    // Chrome keeps 50 entries and drops the oldest; the tests above made more.
    await b().send("Page.resetNavigationHistory");
    expect(await b().evaluate(SUMMARY)).toBe("Organizations 1 to 25 of 2,714.");
    expect(await b().evaluate(`${LINK("Previous")}.getAttribute("aria-disabled")`)).toBe("true");
    for (const [page, summary] of [[2, "Organizations 26 to 50 of 2,714."], [3, "Organizations 51 to 75 of 2,714."]] as const) {
      await b().evaluate(`${LINK("Next")}.click()`);
      await b().until(`${SUMMARY} === ${JSON.stringify(summary)} && ${IDLE}`);
      expect(await b().evaluate("location.search")).toBe(`?lobbying=${page}`);
    }
    // Neither loads the page again: the mark on the window stays.
    await b().evaluate("window.__same = true");
    await b().evaluate("history.back()");
    await b().until(`${SUMMARY} === "Organizations 26 to 50 of 2,714." && ${IDLE}`);
    await b().evaluate("history.back()");
    await b().until(`${SUMMARY} === "Organizations 1 to 25 of 2,714." && ${IDLE}`);
    expect(await b().evaluate("location.search")).toBe("");
    await b().evaluate("history.forward()");
    await b().until(`${SUMMARY} === "Organizations 26 to 50 of 2,714." && ${IDLE}`);
    expect(await b().evaluate("window.__same === true")).toBe(true);
    // A page past the end is the last one.
    await open(`${bill!.path}?lobbying=5000`, 1440);
    expect(await b().evaluate(SUMMARY)).toBe("Organizations 2,701 to 2,714 of 2,714.");
    expect(await b().evaluate(`document.querySelector("#lobbying [aria-current=page]").textContent`)).toBe(String(PAGES));
  }, 60_000);

  it("starts its kept pages again, says so, and moves nothing when the list changes between two pages", async () => {
    await open(bill!.path, 1440);
    const NOTICE = `(document.querySelector("#lobbying [role=status]")?.textContent ?? "")`;
    await b().evaluate(`${LINK("Next")}.click()`);
    await b().until(`${SUMMARY} === "Organizations 26 to 50 of 2,714." && ${IDLE}`);
    expect(await b().evaluate(NOTICE)).toBe("");
    // From here the server answers from a list the rollup has written since.
    const asked: string[] = [];
    const off = b().on("Fetch.requestPaused", (p) => {
      const url = (p.request as { url: string }).url;
      asked.push(new URL(url).searchParams.get("page") ?? "1");
      void (async () => {
        const answer = { ...(await (await fetch(url)).json()), version: "newer" };
        const body = Buffer.from(JSON.stringify(answer)).toString("base64");
        await b().send("Fetch.fulfillRequest", { requestId: p.requestId, responseCode: 200, responseHeaders: [{ name: "content-type", value: "application/json" }], body });
      })();
    });
    await b().send("Fetch.enable", { patterns: [{ urlPattern: "*/lobbying/bills/*" }] });
    try {
      await b().evaluate(WATCH);
      await b().evaluate(`${LINK("Next")}.click()`);
      await b().until(`${SUMMARY} === "Organizations 51 to 75 of 2,714." && ${IDLE}`);
      expect(await b().evaluate(NOTICE)).toContain("changed while you were reading");
      // Pages 1 and 2 were of the old list, so both are asked for again; page 3 is kept.
      for (const [name, summary] of [["Previous", "26 to 50"], ["Previous", "1 to 25"], ["Next", "26 to 50"], ["Next", "51 to 75"]] as const) {
        await b().evaluate(`${LINK(name)}.click()`);
        await b().until(`${SUMMARY} === "Organizations ${summary} of 2,714." && ${IDLE}`);
      }
      expect(asked).toEqual(["3", "2", "1"]);
      // Read from page 1 on, the list is whole again.
      expect(await b().evaluate(NOTICE)).toBe("");
      const frames = await b().evaluate<string[]>(`(window.__k976.on = false, [...window.__k976.seen])`);
      const still = (f: string) => ({ ...JSON.parse(f), under: true });
      for (const f of frames) expect(still(f)).toEqual(still(frames[0]!));
    } finally {
      await b().send("Fetch.disable");
      off();
    }
  }, 60_000);

  it("asks the server again when opened from an alert, whatever copy the browser holds (K-1041)", async () => {
    const SENT = `performance.getEntriesByType("resource").filter((e) => e.name.includes("/lobbying/bills/")).map((e) => e.transferSize)`;
    await open(bill!.path, 1440);
    await b().evaluate("sessionStorage.clear()");
    // The browser's own copy answers an ordinary visit, so an alert's filing could be missing from it.
    await open(bill!.path, 1440);
    for (const size of await b().evaluate<number[]>(SENT)) expect(size).toBe(0);
    await open(`${bill!.path}?event=1`, 1440);
    const sent = await b().evaluate<number[]>(SENT);
    expect(sent.length).toBeGreaterThan(0);
    for (const size of sent) expect(size).toBeGreaterThan(0);
  }, 60_000);

  it.skipIf(process.env.K976_SHOTS !== "1")("saves the section at four widths", async () => {
    mkdirSync(SHOT_DIR, { recursive: true });
    for (const [where, path] of [["public", bill!.path], ["workspace", `/w/${slug}/bills/${bill!.id}`]] as const) {
      for (const width of [320, 375, 768, 1440]) {
        await open(`${path}?lobbying=2`, width);
        const wide = await b().evaluate<number>("document.documentElement.scrollWidth");
        expect(wide, `${where} ${width}`).toBeLessThanOrEqual(width);
        const y = await b().evaluate<number>(`Math.max(0, document.querySelector("#lobbying").getBoundingClientRect().top + scrollY - 24)`);
        const r = await b().send<{ data: string }>("Page.captureScreenshot", {
          format: "png", captureBeyondViewport: true, clip: { x: 0, y, width, height: 1000, scale: 1 },
        });
        writeFileSync(join(SHOT_DIR, `${where}-${width}.png`), Buffer.from(r.data, "base64"));
      }
    }
  }, 120_000);
});
