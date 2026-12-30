// K-1027 (decision 0898) in a production build served by `next start`, signed in through a stand-in
// for Click's Auth server (as test/k964-browser does), in headless Chrome:
// - the sidebar's one shade slides between New chat, Search chats and the rows, never two at once;
// - Search chats becomes its field without any text moving more than 1 px, frame by frame, opening,
//   closing, and turned back halfway;
// - above 768 px the dialog is docked: no scrim, no scroll lock, no trap; the page scrolls, selects
//   and takes clicks without closing it; the header button toggles it and Escape inside closes it;
// - it stays open across client navigation from the public site into a workspace, with its draft,
//   and an answer still running goes on across that navigation; it comes back after a reload, and
//   not in a tab without this tab's token;
// - its page line follows the page, and a question keeps the page it was asked on;
// - it narrows to 360 px with the sidebar closed; it sits beside the bill side panel; the search
//   dialog, a true modal, goes above it, and the alert bell's panel too;
// - focus goes in on open and back on close, and Tab leaves it after the Ask button;
// - at 375 px the sheet minimizes to a bar that does not cover the footer and opens the chat again.
// With K1027_SHOTS set to a folder, the frame strips and views are saved there as PNGs.
import { mkdirSync, writeFileSync } from "node:fs";
import { createServer, type Server } from "node:http";
import { join } from "node:path";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { admin, cleanup, makeCore, makeUser, makeWorkspace, tag } from "./fixtures";
import { launch, type Browser } from "./k433-chrome";
import { startNext, type NextServer } from "./k433-next";

const t = tag();
const slug = `k1027-${t}`;
const sub = `user_Kit_${t}`;
const SHOTS = process.env.K1027_SHOTS ?? "";

let server: NextServer | null = null;
let auth: Server | null = null;
let browser: Browser | null = null;
let base = "";
let email = "";
let listId = "";
let billPage = "";

function sessionCookie(): string {
  const b64 = (o: object) => Buffer.from(JSON.stringify(o)).toString("base64url");
  const exp = Math.floor(Date.now() / 1000) + 3600;
  const token = `${b64({ alg: "HS256", typ: "JWT" })}.${b64({ sub, email, exp, aud: "authenticated", role: "authenticated" })}.c2ln`;
  const session = { access_token: token, refresh_token: "r", expires_at: exp, expires_in: 3600, token_type: "bearer", user: { id: sub, email } };
  return `base64-${Buffer.from(JSON.stringify(session)).toString("base64url")}`;
}

beforeAll(async () => {
  auth = createServer((req, res) => {
    res.setHeader("content-type", "application/json");
    if (req.url?.startsWith("/auth/v1/user")) {
      return res.end(JSON.stringify({ id: sub, aud: "authenticated", role: "authenticated", email, email_confirmed_at: "2026-01-01T00:00:00Z", user_metadata: {}, app_metadata: {} }));
    }
    res.statusCode = 401;
    res.end("{}");
  });
  await new Promise<void>((r) => auth!.listen(0, r));
  const port = (auth.address() as { port: number }).port;

  const core = await makeCore(t);
  const owner = await makeUser(t, "Kit");
  email = owner.email;
  const wsId = await makeWorkspace(owner.id, slug, "K1027 assistant");
  const c = await admin();
  try {
    await c.query("update app.workspaces set plan = 'team' where id = $1", [wsId]);
    // A bill page takes a two-letter code no real legislature uses (as k964 does).
    const offset = parseInt(t, 16) % 26;
    let abbr = "";
    for (let i = 0; i < 26 && !abbr; i++) {
      const code = `z${String.fromCharCode(97 + ((offset + i) % 26))}`;
      if (code === "zz") continue; // Other tests ask for "zz" as a legislature that does not exist.
      if ((await c.query("select 1 from core.jurisdictions where abbr = $1", [code])).rowCount) continue;
      try {
        await c.query("update core.jurisdictions set kind = 'state', abbr = $2 where id = $1", [core.jurisdictionId, code]);
        abbr = code;
      } catch (error) {
        if ((error as { code?: string }).code !== "23505") throw error;
      }
    }
    if (!abbr) throw new Error("No free two-letter test legislature code.");
    await c.query("update core.sessions set identifier = $2 where jurisdiction_id = $1", [core.jurisdictionId, `k1027-${t}`]);
    const list = await c.query<{ id: string }>(
      "insert into app.watchlists (workspace_id, name, created_by) values ($1, 'Watch', $2) returning id",
      [wsId, owner.id],
    );
    listId = list.rows[0]!.id;
    for (const bill of core.bills) {
      await c.query("insert into app.watchlist_items (workspace_id, watchlist_id, bill_id, added_by) values ($1, $2, $3, $4)", [wsId, listId, bill.id, owner.id]);
    }
    const b = await c.query<{ path: string }>(
      `select '/bills/' || j.abbr || '/' || s.identifier || '/' || lower(b.bill_type) || '-' || b.base_number as path
         from core.bills b join core.jurisdictions j on j.id = b.jurisdiction_id join core.sessions s on s.id = b.session_id
        where b.id = $1`,
      [core.bills[0]!.id],
    );
    billPage = b.rows[0]!.path;
    // Bills open in the side panel for this reader (K-164), so a list row opens the panel.
    await c.query("update app.users set bill_open = 'panel' where id = $1", [owner.id]);
    // Saved chats, so the sidebar has rows for the shade to move between.
    for (const title of ["Housing bills this week", "Water rights hearing", "School levy votes"]) {
      await c.query("insert into app.ai_threads (user_id, title) values ($1, $2)", [owner.id, title]);
    }
  } finally {
    await c.end();
  }

  server = await startNext(process.env.KESTREL_WEB_DATABASE_URL!, process.env.KESTREL_BILLING_DATABASE_URL!, {
    CLICK_SUPABASE_URL: `http://localhost:${port}`,
    CLICK_SUPABASE_PUBLISHABLE_KEY: "k1027-local",
  });
  base = server.base;
  browser = await launch();
  await browser.send("Network.setCookie", { name: "sb-localhost-auth-token", value: sessionCookie(), url: base });
  if (SHOTS) mkdirSync(SHOTS, { recursive: true });
}, 900_000);

afterAll(async () => {
  browser?.close();
  server?.stop();
  auth?.close();
  await cleanup(t);
});

const b = () => browser!;
const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));
const DOCK = ".ask-drawer[data-dock]";
const DIALOG = "#ask-kestrel-drawer";
const ASK = ".ask-capsule .ask-button";

/** A saved model key, so a question can be sent; the turn route itself is held by the test. */
const KEY = JSON.stringify({ provider: "anthropic", model: "claude-haiku-5-5", key: "sk-test" });

async function open(path: string, width = 1440, theme: "light" | "dark" = "light", reduceMotion = false) {
  await b().send("Animation.setPlaybackRate", { playbackRate: 1 }).catch(() => undefined);
  await b().open(`${base}${path}`, { width, theme, reduceMotion });
  await b().until("document.readyState === 'complete' && !!document.querySelector('.ask-capsule')", 20_000);
  await wait(300);
}

async function shot(name: string) {
  if (!SHOTS) return;
  writeFileSync(join(SHOTS, `${name}.png`), Buffer.from(await b().screenshot(), "base64"));
}

async function move(x: number, y: number) {
  await b().send("Input.dispatchMouseEvent", { type: "mouseMoved", x, y, pointerType: "mouse" });
}

function rectOf(selector: string): Promise<{ x: number; y: number; w: number; h: number; left: number; right: number; top: number; bottom: number } | null> {
  return b().evaluate(`(() => {
    const el = document.querySelector(${JSON.stringify(selector)});
    if (!el) return null;
    const r = el.getBoundingClientRect();
    return { x: r.left + r.width / 2, y: r.top + r.height / 2, w: r.width, h: r.height, left: r.left, right: r.right, top: r.top, bottom: r.bottom };
  })()`);
}

async function clickOn(selector: string) {
  const r = await rectOf(selector);
  if (!r) throw new Error(`nothing at ${selector}`);
  await b().tap(Math.round(r.x), Math.round(r.y));
}

/** Opens the dialog with the header button and waits for the loaded drawer. */
/** The saved-chats sidebar shown, whatever an earlier test left. */
async function showSide() {
  if (await b().evaluate<boolean>(`document.querySelector('${DIALOG} .ask-dialog')?.dataset.side === 'closed'`)) {
    await clickOn(`${DIALOG} .ask-side-toggle`);
    await wait(500);
  }
}

async function openAsk() {
  // A dialog this tab left open comes back by itself after a load (the reload test checks that).
  if (!(await b().evaluate<boolean>(`!!document.querySelector('${DIALOG}[open]')`))) await clickOn(ASK);
  await b().until(`document.querySelector('${DIALOG}[open]:not([aria-busy])')`, 15_000);
  await wait(400);
}

/** A client navigation by a Link's own click; the marker proves the page did not reload. */
async function follow(href: string) {
  await b().evaluate(`(() => { window.__k1027 = 1; const links = [...document.querySelectorAll('a[href]')]; const a = links.find((x) => x.getAttribute('href') === ${JSON.stringify(href)}) ?? links.find((x) => (x.getAttribute('href') ?? '').startsWith(${JSON.stringify(href)} + '/')); if (!a) throw new Error('no link ' + ${JSON.stringify(href)}); a.click(); return true; })()`);
}

async function typeQuestion(text: string) {
  await b().evaluate(`(() => { const q = document.getElementById('ask-kestrel-drawer-question'); q.focus(); q.select(); return true; })()`);
  await b().send("Input.insertText", { text });
  await wait(200);
}

/** The ink box (pixels darker than the background) of a screenshot of one region, measured in the page. */
async function inkBox(clip: { x: number; y: number; width: number; height: number }) {
  const { data } = await b().send<{ data: string }>("Page.captureScreenshot", { format: "png", clip: { ...clip, scale: 1 } });
  const box = await b().evaluate<{ minX: number; minY: number; maxX: number; maxY: number }>(`(async () => {
    const img = new Image();
    img.src = 'data:image/png;base64,${data}';
    await img.decode();
    const c = document.createElement('canvas');
    c.width = img.width; c.height = img.height;
    const g = c.getContext('2d');
    g.drawImage(img, 0, 0);
    const d = g.getImageData(0, 0, c.width, c.height).data;
    let minX = 1e9, minY = 1e9, maxX = -1, maxY = -1;
    for (let y = 0; y < c.height; y++) for (let x = 0; x < c.width; x++) {
      const i = (y * c.width + x) * 4;
      const lum = (0.299 * d[i] + 0.587 * d[i + 1] + 0.114 * d[i + 2]) / 255;
      if (lum < 0.6) { if (x < minX) minX = x; if (x > maxX) maxX = x; if (y < minY) minY = y; if (y > maxY) maxY = y; }
    }
    return { minX, minY, maxX, maxY };
  })()`);
  return { box, data };
}

describe("the docked dialog above 768 px", () => {
  it("opens without a scrim, scroll lock or trap, and the page scrolls, selects and takes clicks", async () => {
    await open(billPage);
    await b().evaluate(`localStorage.setItem('kestrel.ai.key.v1', ${JSON.stringify(KEY)}); localStorage.removeItem('kestrel.assistant.dock-size'); true`);
    await shot("before-1440-bill");
    await openAsk();
    await shot("after-1440-docked");
    expect(await b().evaluate<boolean>(`document.querySelector('${DIALOG}').matches('${DOCK}')`)).toBe(true);
    expect(await b().evaluate<boolean>(`document.querySelector('${DIALOG}').matches(':modal')`)).toBe(false);
    // Beside the page, not over it: about 400 px, sidebar closed, 16 px in from the right edge.
    const docked = (await rectOf(DIALOG))!;
    expect(Math.round(docked.w)).toBe(400);
    expect(Math.round(await b().evaluate<number>("(() => { const p = document.createElement('i'); p.style.cssText = 'position:fixed;right:0;top:0;width:1px;height:1px'; document.body.append(p); const r = p.getBoundingClientRect().right; p.remove(); return r; })()") - docked.right)).toBe(16);
    expect(await b().evaluate<string>(`document.querySelector('${DIALOG} .ask-dialog').dataset.side`)).toBe("closed");
    expect((await rectOf("main h1"))!.right).toBeLessThanOrEqual(docked.left);
    expect(await b().evaluate<string>("getComputedStyle(document.documentElement).overflow")).not.toBe("hidden");
    // Focus went in, to the question box.
    expect(await b().evaluate<boolean>(`document.querySelector('${DIALOG}').contains(document.activeElement)`)).toBe(true);
    // The header button is a toggle that says it is open; the dialog is a labelled dialog.
    expect(await b().evaluate<string | null>(`document.querySelector('${ASK}').getAttribute('aria-expanded')`)).toBe("true");
    expect(await b().evaluate<string>(`document.getElementById(document.querySelector('${DIALOG}').getAttribute('aria-labelledby')).textContent`)).toBe("Ask Kestrel");

    // The page scrolls with the wheel when it is longer than the window.
    const tall = await b().evaluate<boolean>("document.scrollingElement.scrollHeight > innerHeight + 40");
    if (tall) {
      await b().send("Input.dispatchMouseEvent", { type: "mouseWheel", x: 120, y: 500, deltaX: 0, deltaY: 300, pointerType: "mouse" });
      await b().until("scrollY > 0", 3000);
      await b().evaluate("scrollTo(0, 0)");
    }
    // A drag over the heading selects its text, and the click on the page leaves the dialog open.
    const h1 = (await rectOf("main h1"))!;
    await b().send("Input.dispatchMouseEvent", { type: "mousePressed", x: Math.round(h1.left + 2), y: Math.round(h1.y), button: "left", clickCount: 1 });
    await b().send("Input.dispatchMouseEvent", { type: "mouseMoved", x: Math.round(h1.left + 120), y: Math.round(h1.y), button: "left", buttons: 1 });
    await b().send("Input.dispatchMouseEvent", { type: "mouseReleased", x: Math.round(h1.left + 120), y: Math.round(h1.y), button: "left", clickCount: 1 });
    await wait(200);
    expect((await b().evaluate<string>("getSelection().toString()")).length).toBeGreaterThan(0);
    expect(await b().evaluate<boolean>(`!!document.querySelector('${DIALOG}[open]')`)).toBe(true);
    // Escape with focus on the page leaves it open.
    await b().key("Escape");
    expect(await b().evaluate<boolean>(`!!document.querySelector('${DIALOG}[open]')`)).toBe(true);
  }, 90_000);

  it("closes with the header button, with Escape from inside, and with Close, and focus comes back", async () => {
    await open(billPage);
    await openAsk();
    await clickOn(ASK);
    await b().until(`!document.querySelector('${DIALOG}')`, 3000);
    expect(await b().evaluate<string | null>(`document.querySelector('${ASK}').getAttribute('aria-expanded')`)).toBe("false");

    await openAsk();
    await b().key("Escape");
    await b().until(`!document.querySelector('${DIALOG}')`, 3000);
    await wait(100);
    expect(await b().evaluate<boolean>(`document.activeElement === document.querySelector('${ASK}')`)).toBe(true);

    await openAsk();
    await clickOn(`${DIALOG} .ask-close`);
    await b().until(`!document.querySelector('${DIALOG}')`, 3000);
    await wait(100);
    expect(await b().evaluate<boolean>(`document.activeElement === document.querySelector('${ASK}')`)).toBe(true);
  }, 60_000);

  it("is left with Tab after the Ask button, in reading order", async () => {
    await open(billPage);
    await openAsk();
    const order = await b().evaluate<{ last: boolean; next: string | null }>(`(() => {
      const d = document.querySelector('${DIALOG}');
      const sel = 'a[href], button:not([disabled]), input:not([disabled]), textarea:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])';
      const items = [...d.querySelectorAll(sel)].filter((el) => !el.closest('[inert]') && el.getClientRects().length > 0);
      items.at(-1).focus();
      const ask = document.querySelector('${ASK}');
      const after = [...document.querySelectorAll(sel)].find((el) => !d.contains(el) && !el.closest('[inert]') && el.getClientRects().length > 0 && (ask.compareDocumentPosition(el) & Node.DOCUMENT_POSITION_FOLLOWING) && !ask.contains(el));
      window.__after = after;
      return { last: document.activeElement === items.at(-1), next: after ? after.outerHTML.slice(0, 60) : null };
    })()`);
    expect(order.last).toBe(true);
    await b().key("Tab");
    // Focus left the dialog for a control after the Ask button in the page.
    const left = await b().evaluate<string>(`(() => { const a = document.activeElement; const ask = document.querySelector('${ASK}'); if (!a || a === document.body) return 'body'; if (document.querySelector('${DIALOG}').contains(a)) return 'inside'; return (ask.compareDocumentPosition(a) & Node.DOCUMENT_POSITION_FOLLOWING) ? 'after' : 'before: ' + a.outerHTML.slice(0, 80); })()`);
    expect(left, order.next ?? "").toBe("after");
    await b().key("Tab", { shift: true });
    expect(await b().evaluate<boolean>(`document.querySelector('${DIALOG}').contains(document.activeElement)`)).toBe(true);
  }, 60_000);

  it("stays open from the public site into a workspace, keeps its draft, and follows the page", async () => {
    await open(billPage);
    await openAsk();
    const billNo = await b().evaluate<string>("document.querySelector('.bill-no')?.textContent?.trim() ?? ''");
    const line = await b().evaluate<string>(`document.querySelector('${DIALOG} .ask-page-title')?.textContent ?? ''`);
    expect(line.startsWith("About ")).toBe(true);
    expect(billNo && line.includes(billNo.split(/\s+/).at(-1)!)).toBeTruthy();
    await typeQuestion("What changed this week?");
    // Public site to the workspace: the public header's Workspace link, then the workspace's own links.
    await follow("/w");
    await b().until("location.pathname.startsWith('/w')", 15_000);
    await b().until(`document.querySelector('.ask-capsule') && document.querySelector('${DIALOG}[open]')`, 10_000);
    expect(await b().evaluate<number>("window.__k1027")).toBe(1);
    expect(await b().evaluate<string>(`document.getElementById('ask-kestrel-drawer-question').value`)).toBe("What changed this week?");
    // The same place and size on a workspace page with no subject: it never jumps between pages.
    const there = (await rectOf(DIALOG))!;
    expect(Math.round(there.w)).toBe(400);
    expect(Math.round(await b().evaluate<number>("(() => { const p = document.createElement('i'); p.style.cssText = 'position:fixed;right:0;top:0;width:1px;height:1px'; document.body.append(p); const r = p.getBoundingClientRect().right; p.remove(); return r; })()") - there.right)).toBe(16);
    await shot("after-1440-workspace");
    const listHref = `/w/${slug}/lists/${listId}`;
    if (!(await b().evaluate<boolean>(`!!document.querySelector('a[href="${listHref}"]')`))) {
      await follow(`/w/${slug}`);
      await b().until(`!!document.querySelector('a[href="${listHref}"]')`, 15_000);
    }
    await follow(listHref);
    await b().until(`location.pathname === ${JSON.stringify(listHref)}`, 15_000);
    await b().until(`(document.querySelector('${DIALOG} .ask-page-title')?.textContent ?? '').includes('Watch')`, 10_000);
    expect(await b().evaluate<number>("window.__k1027")).toBe(1);
    // Leaving it off hides the line for this page.
    await clickOn(`${DIALOG} .ask-page-remove`);
    expect(await b().evaluate<boolean>(`document.querySelector('${DIALOG} .ask-page-context').hasAttribute('data-removed')`)).toBe(true);
  }, 90_000);

  it("keeps an answer running across a navigation, on the page it was asked on", async () => {
    await open(billPage);
    await b().evaluate(`localStorage.setItem('kestrel.ai.key.v1', ${JSON.stringify(KEY)}); true`);
    await open(billPage);
    await openAsk();
    await b().send("Fetch.enable", { patterns: [{ urlPattern: "*/api/assistant/turn*", requestStage: "Request" }] });
    const held: { id: string; body: string }[] = [];
    const stop = b().on("Fetch.requestPaused", (p) => {
      held.push({ id: String(p.requestId), body: String((p.request as { postData?: string }).postData ?? "") });
    });
    const requests: string[] = [];
    const stopLog = b().on("Network.requestWillBeSent", (p) => { requests.push(String((p.request as { url: string }).url)); });
    try {
      // A new chat, so the question is the chat's first.
      await clickOn(`${DIALOG} .ask-new`);
      await typeQuestion("Who sponsored it?");
      await clickOn(`${DIALOG} .ask-send`);
      await b().until(`document.querySelector('${DIALOG} .ask-working')`, 10_000);
      for (let i = 0; i < 50 && held.length === 0; i++) await wait(100);
      expect(held.length).toBe(1);
      const asked = JSON.parse(held[0]!.body) as { subject?: { title?: string } | null };
      const title = asked.subject?.title ?? "";
      expect(title.length).toBeGreaterThan(0);

      requests.length = 0;
      await follow("/w");
      await b().until("location.pathname.startsWith('/w')", 15_000);
      await b().until(`document.querySelector('${DIALOG}[open] .ask-working')`, 10_000);
      expect(await b().evaluate<number>("window.__k1027")).toBe(1);
      // Navigation reads no chat list and sends no turn of its own.
      expect(requests.filter((url) => url.includes("/api/assistant"))).toEqual([]);

      const sse = `event: text\ndata: {"text":"Sponsored by the committee."}\n\nevent: done\ndata: ${JSON.stringify({ answer: "Sponsored by the committee.", checks: { ok: true, nonEmpty: true, links: { checked: 0, unverified: [] }, numbers: { checked: 0, missing: [] }, voteWords: false } })}\n\n`;
      await b().send("Fetch.fulfillRequest", {
        requestId: held[0]!.id,
        responseCode: 200,
        responseHeaders: [{ name: "content-type", value: "text/event-stream" }],
        body: Buffer.from(sse).toString("base64"),
      });
      await b().until(`(document.querySelector('${DIALOG} .ask-turn:last-child')?.textContent ?? '').includes('Sponsored by the committee.')`, 10_000);
      // The question keeps its page, and the line by the composer says the page changed.
      const asks = await b().evaluate<string>(`document.querySelector('${DIALOG} .ask-turn-page')?.textContent ?? ''`);
      expect(asks).toBe(`Asked about ${title}`);
      await shot("after-1440-answer-across-navigation");
    } finally {
      stop();
      stopLog();
      await b().send("Fetch.disable");
    }
  }, 90_000);

  it("comes back after a reload in the same tab, without taking focus, and not in another tab", async () => {
    await open(billPage);
    await openAsk();
    await typeQuestion("Draft that survives");
    await wait(500);
    await b().send("Page.reload");
    await wait(1500);
    await b().until(`document.querySelector('${DIALOG}[open]:not([aria-busy])')`, 15_000);
    expect(await b().evaluate<string>(`document.getElementById('ask-kestrel-drawer-question').value`)).toContain("Draft that survives");
    expect(await b().evaluate<boolean>(`document.querySelector('${DIALOG}').contains(document.activeElement)`)).toBe(false);
    // A tab opened from this one starts with a copy of its session storage but not its window name.
    await b().evaluate("window.name = ''; true");
    await b().send("Page.reload");
    await wait(1500);
    await b().until("document.readyState === 'complete' && !!document.querySelector('.ask-capsule')", 15_000);
    await wait(800);
    expect(await b().evaluate<boolean>(`!!document.querySelector('${DIALOG}')`)).toBe(false);
  }, 90_000);

  it("narrows to 360 px with the sidebar closed, and the size is remembered", async () => {
    await open(billPage);
    await b().evaluate(`localStorage.setItem('kestrel.assistant.dock-size', JSON.stringify({ width: 360, height: 600 })); true`);
    await open(billPage);
    await openAsk();
    const r = (await rectOf(DIALOG))!;
    expect(Math.round(r.w)).toBe(360);
    expect(await b().evaluate<boolean>(`document.querySelector('${DIALOG}').hasAttribute('data-narrow')`)).toBe(true);
    expect(await b().evaluate<string>(`document.querySelector('${DIALOG} .ask-dialog').dataset.side`)).toBe("closed");
    await shot("after-1440-narrow");
    // The page beside it reads: its heading starts left of the dialog.
    expect((await rectOf("main h1"))!.left).toBeLessThan(r.left);
    await b().evaluate("localStorage.removeItem('kestrel.assistant.dock-size'); true");
  }, 60_000);
});

describe("layers with the dialog open", () => {
  it("sits beside the bill side panel at 1440 px, and both keep their controls", async () => {
    // Narrowed beside the page, as a reader working the list would have it.
    await open(`/w/${slug}/lists/${listId}`);
    await b().evaluate(`localStorage.setItem('kestrel.assistant.dock-size', JSON.stringify({ width: 420, height: 640 })); true`);
    await open(`/w/${slug}/lists/${listId}`);
    await openAsk();
    await b().evaluate("document.querySelector('tr[data-panel-row]').scrollIntoView({ block: 'center' }); true");
    await wait(300);
    // The bill's own link in the row, left of the dialog: a plain click opens the panel.
    const link = await b().evaluate<{ x: number; y: number } | null>(`(() => {
      const dock = document.querySelector('${DIALOG}').getBoundingClientRect();
      for (const a of document.querySelectorAll('tr[data-panel-row] a[href]')) {
        const r = a.getBoundingClientRect();
        if (r.width > 0 && r.right < dock.left) return { x: Math.round(r.left + Math.min(20, r.width / 2)), y: Math.round(r.top + r.height / 2) };
      }
      return null;
    })()`);
    await shot("debug-list-before-panel");
    expect(link).not.toBeNull();
    await b().tap(link!.x, link!.y);
    await b().until("document.querySelector('.side-panel')", 10_000);
    await wait(500);
    await shot("after-1440-side-panel");
    const panel = (await rectOf(".side-panel"))!;
    const dock = (await rectOf(DIALOG))!;
    expect(dock.right).toBeLessThanOrEqual(panel.left + 1);
    expect(dock.left).toBeGreaterThanOrEqual(0);
    for (const sel of [".panel-close", `${DIALOG} .ask-close`, `${DIALOG} textarea`]) {
      const ok = await b().evaluate<boolean>(`(() => { const el = document.querySelector(${JSON.stringify(sel)}); const r = el.getBoundingClientRect(); const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2); return el === hit || el.contains(hit); })()`);
      expect(ok, sel).toBe(true);
    }
    // Typing in the dialog keeps focus there; the panel does not take it back.
    await clickOn(`${DIALOG} textarea`);
    await wait(200);
    expect(await b().evaluate<boolean>(`document.querySelector('${DIALOG}').contains(document.activeElement)`)).toBe(true);
    await clickOn(".panel-close");
    await b().until("!document.querySelector('.side-panel')", 5000);
    await b().evaluate("localStorage.removeItem('kestrel.assistant.dock-size'); true");
  }, 60_000);

  it("puts the search dialog and the alert bell's panel above it", async () => {
    await open(billPage);
    await openAsk();
    await clickOn(".search-btn");
    await b().until("document.querySelector('dialog.modal.search[open]')", 10_000);
    const covered = await b().evaluate<boolean>(`(() => { const d = document.querySelector('${DIALOG}').getBoundingClientRect(); const hit = document.elementFromPoint(d.left + d.width / 2, d.top + 60); return !document.querySelector('${DIALOG}').contains(hit); })()`);
    expect(covered).toBe(true);
    expect(await b().evaluate<boolean>("document.querySelector('dialog.modal.search').matches(':modal')")).toBe(true);
    await b().key("Escape");
    await b().until("!document.querySelector('dialog.modal.search[open]')", 5000);
    expect(await b().evaluate<boolean>(`!!document.querySelector('${DIALOG}[open]')`)).toBe(true);

    await clickOn(".bell-button");
    await b().until("document.querySelector('.bell-panel')", 5000);
    const onTop = await b().evaluate<boolean>(`(() => { const p = document.querySelector('.bell-panel'); const r = p.getBoundingClientRect(); const hit = document.elementFromPoint(r.left + r.width / 2, r.top + Math.min(r.height / 2, 40)); return p.contains(hit); })()`);
    expect(onTop).toBe(true);
    await shot("after-1440-bell-over-dock");
  }, 60_000);
});

describe("the sidebar's motion", () => {
  it("moves one shade from New chat to Search chats to a row, never two at once", async () => {
    await open(billPage);
    await openAsk();
    await showSide();
    await b().until(`document.querySelectorAll('${DIALOG} .ask-chat-row').length >= 3`, 10_000);
    await b().send("Animation.enable");
    await b().send("Animation.setPlaybackRate", { playbackRate: 0.2 });
    const targets = [`${DIALOG} .ask-new`, `${DIALOG} .ask-chats-search`, `${DIALOG} .ask-chat-row`];
    const side = (await rectOf(`${DIALOG} .ask-side`))!;
    let frame = 0;
    for (const target of targets) {
      const r = (await rectOf(target))!;
      await move(Math.round(r.x), Math.round(r.y));
      for (let i = 0; i < 4; i++) {
        await wait(120);
        const shades = await b().evaluate<number>(`[...document.querySelectorAll('${DIALOG} :is(.ask-new, .ask-chats-search button, .ask-chat-row, .ask-chat-open)')].filter((el) => !el.matches('[aria-current]') && !el.querySelector('[aria-current]')).filter((el) => { const c = getComputedStyle(el).backgroundColor; return c !== 'rgba(0, 0, 0, 0)' && c !== 'transparent'; }).length`);
        expect(shades, target).toBe(0);
        if (SHOTS) {
          const { data } = await b().send<{ data: string }>("Page.captureScreenshot", { format: "png", clip: { x: side.left, y: side.top, width: side.w, height: 220, scale: 1 } });
          writeFileSync(join(SHOTS, `glide-${String(frame++).padStart(2, "0")}.png`), Buffer.from(data, "base64"));
        }
      }
      await wait(1100);
      const place = await b().evaluate<{ on: string | undefined; y: number; top: number; h: number; rh: number }>(`(() => {
        const host = document.querySelector('${DIALOG} .ask-chats');
        const row = document.querySelector(${JSON.stringify(target)});
        return { on: host.dataset.glide, y: parseFloat(host.style.getPropertyValue('--glide-y')), top: row.getBoundingClientRect().top - host.getBoundingClientRect().top, h: parseFloat(host.style.getPropertyValue('--glide-h')), rh: row.getBoundingClientRect().height };
      })()`);
      expect(place.on, target).toBe("on");
      expect(Math.abs(place.y - place.top), target).toBeLessThanOrEqual(1);
      expect(Math.abs(place.h - place.rh), target).toBeLessThanOrEqual(1);
    }
    await b().send("Animation.setPlaybackRate", { playbackRate: 1 });
  }, 90_000);

  it("lines Search chats up under New chat, in the panel and on the full-size page (K-1042)", async () => {
    // Where the icon, the label's words and the open field's words start, from the row's own left edge.
    const starts = (root: string) =>
      b().evaluate<Record<"newIcon" | "newText" | "icon" | "iconEnd" | "text" | "field", number>>(`(() => {
        const root = document.querySelector('${root}');
        const words = (el) => { const r = document.createRange(); r.selectNodeContents([...el.childNodes].find((n) => n.nodeType === 3) ?? el); return r.getBoundingClientRect(); };
        const at = (s) => root.querySelector(s);
        const input = at('.ask-chats-search input');
        const c = getComputedStyle(input);
        return {
          newIcon: at('.ask-new svg').getBoundingClientRect().left,
          newText: words(at('.ask-new')).left,
          icon: at('.ask-chats-search-icon svg').getBoundingClientRect().left,
          iconEnd: at('.ask-chats-search-icon svg').getBoundingClientRect().right,
          text: words(at('.ask-chats-search-label')).left,
          field: at('.ask-chats-search').getBoundingClientRect().left + parseFloat(c.borderLeftWidth) + parseFloat(c.paddingLeft),
        };
      })()`);
    const check = (s: Awaited<ReturnType<typeof starts>>, where: string) => {
      expect(s.text, `${where}: the words start after the icon`).toBeGreaterThan(s.iconEnd + 4);
      expect(Math.abs(s.icon - s.newIcon), `${where}: icons`).toBeLessThanOrEqual(1);
      expect(Math.abs(s.text - s.newText), `${where}: words`).toBeLessThanOrEqual(1);
      expect(Math.abs(s.field - s.text), `${where}: the field`).toBeLessThanOrEqual(1);
    };
    await open(billPage);
    await openAsk();
    await showSide();
    check(await starts(DIALOG), "panel");
    await open("/assistant");
    await b().until("!!document.querySelector('.ask-full .ask-chats-search-label')", 15_000);
    check(await starts(".ask-full"), "page");
    // One assistant at a time: the panel left open does not come back over the assistant's own page,
    // whose Ask button goes to its question box; the next page shows the panel again.
    await wait(1200);
    expect(await b().evaluate<boolean>(`!!document.querySelector('${DIALOG}')`)).toBe(false);
    await clickOn(ASK);
    await wait(400);
    expect(await b().evaluate<boolean>(`!!document.querySelector('${DIALOG}')`)).toBe(false);
    expect(await b().evaluate<boolean>("document.activeElement?.matches('.ask-full .ask-composer textarea') ?? false")).toBe(true);
    await shot("full-size-sidebar");
    await open(billPage);
    await b().until(`document.querySelector('${DIALOG}[open]')`, 15_000);
  }, 90_000);

  it("turns Search chats into its field with no text moving more than 1 px, both ways and halfway", async () => {
    await open(billPage);
    await openAsk();
    await showSide();
    await b().evaluate(`(() => { const s = document.createElement('style'); s.textContent = '${DIALOG} input { caret-color: transparent !important; }'; document.head.append(s); return true; })()`);
    const row = (await rectOf(`${DIALOG} .ask-chats-search`))!;
    expect(row.w).toBeGreaterThan(100);
    // The region covers the row, inset 3 px, so the rim's border is not counted as ink.
    const clip = { x: Math.round(row.left + 3), y: Math.round(row.top + 3), width: Math.round(row.w - 6), height: Math.round(row.h - 6) };
    await move(5, 700);
    await wait(400);
    const rest = (await inkBox(clip)).box;
    expect(rest.maxX).toBeGreaterThan(rest.minX);
    await b().send("Animation.enable");
    await b().send("Animation.setPlaybackRate", { playbackRate: 0.1 });
    const frames: { minX: number; minY: number; maxX: number; maxY: number }[] = [];
    let n = 0;
    const capture = async (label: string, count: number) => {
      for (let i = 0; i < count; i++) {
        const { box, data } = await inkBox(clip);
        frames.push(box);
        if (SHOTS) writeFileSync(join(SHOTS, `search-${String(n++).padStart(2, "0")}-${label}.png`), Buffer.from(data, "base64"));
        await wait(120);
      }
    };
    await clickOn(`${DIALOG} .ask-chats-search button`);
    await capture("open", 8);
    expect(await b().evaluate<boolean>(`document.activeElement === document.querySelector('${DIALOG} .ask-chats-search input')`)).toBe(true);
    await b().send("Input.dispatchKeyEvent", { type: "rawKeyDown", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27 });
    await b().send("Input.dispatchKeyEvent", { type: "keyUp", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27 });
    await capture("close", 8);
    // Interrupted: open, then Escape halfway through the rim's fade.
    await clickOn(`${DIALOG} .ask-chats-search button`);
    await wait(700);
    await b().key("Escape");
    await capture("halfway", 8);
    await b().send("Animation.setPlaybackRate", { playbackRate: 1 });
    for (const [i, f] of frames.entries()) {
      expect(Math.abs(f.minX - rest.minX), `frame ${i}`).toBeLessThanOrEqual(1);
      expect(Math.abs(f.maxX - rest.maxX), `frame ${i}`).toBeLessThanOrEqual(1);
      expect(Math.abs(f.minY - rest.minY)).toBeLessThanOrEqual(1);
      expect(Math.abs(f.maxY - rest.maxY)).toBeLessThanOrEqual(1);
    }
  }, 240_000);
});

/** Holds every turn request; each is answered by `answer`. */
async function holdTurns() {
  await b().send("Fetch.enable", { patterns: [{ urlPattern: "*/api/assistant/turn*", requestStage: "Request" }, { urlPattern: "*/messages/last*", requestStage: "Request" }] });
  const turns: { id: string; body: Record<string, unknown> }[] = [];
  const drops: string[] = [];
  const stop = b().on("Fetch.requestPaused", (p) => {
    const req = p.request as { url: string; postData?: string };
    if (req.url.includes("/messages/last")) drops.push(String(p.requestId));
    else turns.push({ id: String(p.requestId), body: JSON.parse(req.postData ?? "{}") as Record<string, unknown> });
  });
  return {
    turns,
    drops,
    async next(count: number) {
      for (let i = 0; i < 80 && turns.length < count; i++) await wait(100);
      expect(turns.length).toBe(count);
      return turns[count - 1]!.body as { page: string | null; subject: { title: string; type: string } | null; question?: string };
    },
    async answer(i: number, text = "Answered.") {
      const sse = `event: done\ndata: ${JSON.stringify({ answer: text, checks: { ok: true, nonEmpty: true, links: { checked: 0, unverified: [] }, numbers: { checked: 0, missing: [] }, voteWords: false } })}\n\n`;
      await b().send("Fetch.fulfillRequest", { requestId: turns[i]!.id, responseCode: 200, responseHeaders: [{ name: "content-type", value: "text/event-stream" }], body: Buffer.from(sse).toString("base64") });
    },
    async release(id: string) {
      await b().send("Fetch.continueRequest", { requestId: id });
    },
    async done() {
      stop();
      await b().send("Fetch.disable");
    },
  };
}

async function ask(text: string) {
  await typeQuestion(text);
  await clickOn(`${DIALOG} .ask-send`);
}

async function newChat() {
  await b().evaluate(`(() => { document.querySelector('${DIALOG} .ask-new').click(); return true; })()`);
  await wait(300);
}

describe("what a question carries about the page (the review's privacy rules)", () => {
  it("sends nothing from a workspace page that shows no About line, and never a workspace query", async () => {
    await open(billPage);
    await openAsk();
    const hold = await holdTurns();
    try {
      await follow("/w");
      await b().until("location.pathname.startsWith('/w')", 15_000);
      await b().until(`document.querySelector('${DIALOG}[open]')`, 10_000);
      await wait(600);
      expect(await b().evaluate<boolean>(`!!document.querySelector('${DIALOG} .ask-page-context')`)).toBe(false);
      await newChat();
      await ask("What is on my plate?");
      const sent = await hold.next(1);
      expect(sent.page).toBeNull();
      expect(sent.subject).toBeNull();
      await hold.answer(0);
      // A list page shows its line; the question names the list, without the address's query.
      await open(`/w/${slug}/lists/${listId}?q=client-secret`);
      await openAsk();
      await b().until(`(document.querySelector('${DIALOG} .ask-page-title')?.textContent ?? '').includes('Watch')`, 10_000);
      await newChat();
      await ask("Summarize this list");
      const listed = await hold.next(2);
      expect(listed.subject?.title).toBe("Watch");
      expect(listed.page).toBe(`/w/${slug}/lists/${listId}`);
      expect(JSON.stringify(listed)).not.toContain("client-secret");
      await hold.answer(1);
    } finally {
      await hold.done();
    }
  }, 90_000);

  it("sends no page while the address has moved on but the line and heading are the last page's", async () => {
    await open(billPage);
    await openAsk();
    await b().until(`document.querySelector('${DIALOG} .ask-page-title')`, 10_000);
    const hold = await holdTurns();
    try {
      await newChat();
      await typeQuestion("Who sponsored it?");
      // The address changes to a private page, its markup not yet; the question goes in the same task.
      await b().evaluate(`(() => { history.pushState(null, '', '/w/${slug}/lists/${listId}?q=client-secret'); document.querySelector('${DIALOG} .ask-send').click(); return true; })()`);
      const first = await hold.next(1);
      expect(first.page).toBeNull();
      expect(first.subject).toBeNull();
      await hold.answer(0);
      await b().until(`!document.querySelector('${DIALOG} .ask-working')`, 10_000);
      // Then the page changes again with the old heading still drawn: no line, and nothing sent.
      await b().evaluate(`(() => { history.pushState(null, '', '/w/${slug}/lists/${listId}'); document.body.append(document.createElement('i')); return true; })()`);
      await wait(400);
      expect(await b().evaluate<boolean>(`!!document.querySelector('${DIALOG} .ask-page-context:not([data-removed])')`)).toBe(false);
      await ask("And the vote?");
      const second = await hold.next(2);
      expect(second.page).toBeNull();
      expect(second.subject).toBeNull();
      await hold.answer(1);
    } finally {
      await hold.done();
    }
  }, 90_000);

  it("sends the page on screen, not the one a chat chosen from the sidebar was last used on", async () => {
    const hold = await holdTurns();
    try {
      await open(`/w/${slug}/lists/${listId}`);
      await openAsk();
      await b().until(`(document.querySelector('${DIALOG} .ask-page-title')?.textContent ?? '').includes('Watch')`, 10_000);
      await newChat();
      await ask("List chat question");
      const listed = await hold.next(1);
      expect(listed.subject?.title).toBe("Watch");
      await hold.answer(0, "About the list.");
      await b().until(`(document.querySelector('${DIALOG} .ask-turn:last-child')?.textContent ?? '').includes('About the list.')`, 10_000);
      await open(billPage);
      await openAsk();
      await newChat();
      // Open the list's chat again from the sidebar, on the public bill page.
      await showSide();
      await b().evaluate(`(() => { const row = [...document.querySelectorAll('${DIALOG} .ask-chat-open')].find((el) => el.textContent.includes('List chat question')); row.click(); return true; })()`);
      await b().until(`(document.querySelector('${DIALOG} .ask-transcript')?.textContent ?? '').includes('About the list.')`, 10_000);
      // A choice in the narrow dialog's overlay sidebar closes it (K-1027 review).
      expect(await b().evaluate<string>(`document.querySelector('${DIALOG} .ask-dialog').dataset.side`)).toBe("closed");
      await ask("And on this bill?");
      const sent = await hold.next(2);
      expect(sent.subject?.type).toBe("bill");
      expect(JSON.stringify(sent)).not.toContain("Watch");
      await hold.answer(1);
    } finally {
      await hold.done();
    }
  }, 120_000);

  it("regenerates with the question's own page, whatever page the reader moves to during the wait", async () => {
    const hold = await holdTurns();
    try {
      await open(billPage);
      await openAsk();
      await newChat();
      await ask("Who sponsored it?");
      const asked = await hold.next(1);
      expect(asked.subject?.type).toBe("bill");
      await hold.answer(0, "The committee.");
      // Let the chat save, so Regenerate drops the saved pair first (the wait in question).
      await wait(2500);
      await b().evaluate(`(() => { document.querySelector('${DIALOG} [aria-label="Regenerate"]').click(); return true; })()`);
      for (let i = 0; i < 50 && hold.drops.length === 0; i++) await wait(100);
      expect(hold.drops.length).toBe(1);
      await follow(`/w`);
      await b().until("location.pathname.startsWith('/w')", 15_000);
      await wait(500);
      await hold.release(hold.drops[0]!);
      const again = await hold.next(2);
      expect(again.subject).toEqual(asked.subject);
      expect(again.page).toBe(asked.page);
      await hold.answer(1);
    } finally {
      await hold.done();
    }
  }, 90_000);

  it("keeps the reader's on-device choice from the public site into a workspace", async () => {
    const { identifier } = await b().send<{ identifier: string }>("Page.addScriptToEvaluateOnNewDocument", {
      source: "globalThis.LanguageModel = { availability: async () => 'available' };",
    });
    try {
      await open(billPage);
      await openAsk();
      await b().until(`document.querySelector('${DIALOG} input[name=model]')`, 10_000);
      await clickOn(`${DIALOG} .ask-model-select [aria-haspopup="listbox"]`);
      await b().evaluate(`(() => { const o = [...document.querySelectorAll('[role=option]')].find((el) => el.textContent.includes("Chrome's built-in model")); o.click(); return true; })()`);
      await b().until(`document.querySelector('${DIALOG} input[name=model]').value === 'on_device'`, 5000);
      await follow("/w");
      await b().until("location.pathname.startsWith('/w')", 15_000);
      await b().until(`document.querySelector('${DIALOG} input[name=model]')`, 10_000);
      expect(await b().evaluate<string>(`document.querySelector('${DIALOG} input[name=model]').value`)).toBe("on_device");
      // Back to the key, so the tests after this one send through the held route.
      await clickOn(`${DIALOG} .ask-model-select [aria-haspopup="listbox"]`);
      await b().evaluate(`(() => { const o = [...document.querySelectorAll('[role=option]')].find((el) => el.textContent.includes('Your key')); o.click(); return true; })()`);
      await b().until(`document.querySelector('${DIALOG} input[name=model]').value === 'key'`, 5000);
    } finally {
      await b().send("Page.removeScriptToEvaluateOnNewDocument", { identifier });
    }
  }, 60_000);

  it("comes back on its own chat after a navigation, even when another answer finished meanwhile", async () => {
    const hold = await holdTurns();
    try {
      await open(billPage);
      await openAsk();
      await newChat();
      await ask("A slow question");
      await hold.next(1);
      await newChat();
      await typeQuestion("Kept in the new chat");
      await hold.answer(0, "Finished in the background.");
      await wait(800);
      await follow("/w");
      await b().until("location.pathname.startsWith('/w')", 15_000);
      await b().until(`document.querySelector('${DIALOG}[open]')`, 10_000);
      expect(await b().evaluate<number>(`document.querySelectorAll('${DIALOG} .ask-turn').length`)).toBe(0);
      expect(await b().evaluate<string>(`document.getElementById('ask-kestrel-drawer-question').value`)).toBe("Kept in the new chat");
    } finally {
      await hold.done();
    }
  }, 60_000);

  it("takes a page's Ask while it is already open", async () => {
    await open(billPage);
    await openAsk();
    await b().evaluate(`window.dispatchEvent(new CustomEvent('kestrel:ask', { detail: { question: 'From the page' } })); true`);
    await b().until(`document.getElementById('ask-kestrel-drawer-question').value === 'From the page'`, 5000);
    await b().evaluate(`window.dispatchEvent(new CustomEvent('kestrel:ask', { detail: { question: 'A fresh one', fresh: true } })); true`);
    await b().until(`document.getElementById('ask-kestrel-drawer-question').value === 'A fresh one'`, 5000);
    expect(await b().evaluate<number>(`document.querySelectorAll('${DIALOG} .ask-turn').length`)).toBe(0);
  }, 60_000);
});

describe("the bill side panel beside the dialog at other widths", () => {
  it("caps a widened dialog at 1024 px with its sidebar closed, and Tab goes round both", async () => {
    await open(`/w/${slug}/lists/${listId}`, 1024);
    await b().evaluate(`localStorage.setItem('kestrel.assistant.dock-size', JSON.stringify({ width: 900, height: 640 })); true`);
    await open(`/w/${slug}/lists/${listId}`, 1024);
    await openAsk();
    await showSide();
    await b().evaluate("document.querySelector('tr[data-panel-row] a[href]').click(); true");
    await b().until("document.querySelector('.side-panel')", 10_000);
    await wait(700);
    await shot("after-1024-side-panel");
    const dock = (await rectOf(DIALOG))!;
    const panel = (await rectOf(".side-panel"))!;
    expect(dock.right).toBeLessThanOrEqual(panel.left + 1);
    expect(dock.w).toBeLessThanOrEqual(497);
    expect(await b().evaluate<boolean>(`document.querySelector('${DIALOG}').hasAttribute('data-narrow')`)).toBe(true);
    expect(await b().evaluate<string>(`document.querySelector('${DIALOG} .ask-dialog').dataset.side`)).toBe("closed");
    // Not modal beside the dialog, and Tab goes from the dialog's last control into the panel.
    expect(await b().evaluate<string | null>("document.querySelector('.side-panel').getAttribute('aria-modal')")).toBeNull();
    await b().evaluate(`(() => { const sel = 'a[href], button:not([disabled]), input:not([disabled]):not([type="hidden"]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'; const items = [...document.querySelector('${DIALOG}').querySelectorAll(sel)].filter((el) => !el.closest('[hidden], [inert]') && el.getClientRects().length > 0); items.at(-1).focus(); return true; })()`);
    await b().key("Tab");
    expect(await b().evaluate<boolean>("document.querySelector('.side-panel').contains(document.activeElement)")).toBe(true);
    await b().key("Tab", { shift: true });
    expect(await b().evaluate<boolean>(`document.querySelector('${DIALOG}').contains(document.activeElement)`)).toBe(true);
    await clickOn(".panel-close");
    await b().until("!document.querySelector('.side-panel')", 5000);
  }, 60_000);

  it("is a true modal over the dialog at 800 px, where both cannot fit", async () => {
    await open(`/w/${slug}/lists/${listId}`, 800);
    await openAsk();
    await b().evaluate("document.querySelector('tr[data-panel-row] a[href]').click(); true");
    await b().until("document.querySelector('.side-panel')", 10_000);
    await wait(700);
    await shot("after-800-side-panel");
    expect(await b().evaluate<string | null>("document.querySelector('.side-panel').getAttribute('aria-modal')")).toBe("true");
    const covered = await b().evaluate<boolean>(`(() => { const d = document.querySelector('${DIALOG}').getBoundingClientRect(); const hit = document.elementFromPoint(d.left + d.width / 2, d.top + d.height / 2); return !document.querySelector('${DIALOG}').contains(hit); })()`);
    expect(covered).toBe(true);
    await clickOn(".panel-close");
    await b().until("!document.querySelector('.side-panel')", 5000);
    await b().evaluate("localStorage.removeItem('kestrel.assistant.dock-size'); true");
  }, 60_000);
});

describe("the docked dialog in dark", () => {
  it("opens beside the page at 1440 px in dark, as in light", async () => {
    await open(billPage, 1440, "dark");
    await openAsk();
    await shot("after-1440-dark-docked");
    expect(Math.round((await rectOf(DIALOG))!.w)).toBe(400);
    expect(await b().evaluate<boolean>("document.scrollingElement.scrollWidth <= innerWidth")).toBe(true);
  }, 60_000);
});

describe("at 768 px and below", () => {
  it("keeps the sheet, and minimizes it to a bar that opens the chat again and covers no footer", async () => {
    await open(billPage, 375);
    await shot("before-375-bill");
    await openAsk();
    expect(await b().evaluate<boolean>(`document.querySelector('${DIALOG}').matches(':modal')`)).toBe(true);
    await typeQuestion("Kept while minimized");
    await clickOn(`${DIALOG} .ask-minimize`);
    await b().until(`!document.querySelector('${DIALOG}') && document.querySelector('.ask-mini')`, 5000);
    await b().evaluate("scrollTo(0, document.scrollingElement.scrollHeight)");
    await wait(300);
    await shot("after-375-minimized");
    const bar = (await rectOf(".ask-mini"))!;
    const foot = await b().evaluate<number>("(() => { const f = document.querySelector('footer'); return f ? f.getBoundingClientRect().bottom : 0; })()");
    expect(foot).toBeLessThanOrEqual(bar.top);
    await clickOn(".ask-mini-open");
    await b().until(`document.querySelector('${DIALOG}[open]:not([aria-busy])')`, 10_000);
    expect(await b().evaluate<string>(`document.getElementById('ask-kestrel-drawer-question').value`)).toBe("Kept while minimized");
    await shot("after-375-reopened");
  }, 60_000);

  it.each([[320, "light"], [320, "dark"], [375, "dark"], [768, "light"], [768, "dark"]] as const)("opens and minimizes at %i px (%s)", async (width, theme) => {
    await open(billPage, width, theme);
    await openAsk();
    await shot(`after-${width}-${theme}-open`);
    expect(await b().evaluate<boolean>("document.scrollingElement.scrollWidth <= innerWidth")).toBe(true);
    await clickOn(`${DIALOG} .ask-minimize`);
    await b().until("document.querySelector('.ask-mini')", 5000);
    await shot(`after-${width}-${theme}-minimized`);
    const bar = (await rectOf(".ask-mini"))!;
    expect(bar.right).toBeLessThanOrEqual(width);
    await clickOn(".ask-mini-close");
    await b().until("!document.querySelector('.ask-mini')", 3000);
  }, 60_000);
});
