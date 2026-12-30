// K-931 in a production build served by `next start` (as k441-pages does), signed in through a
// stand-in for Click's Auth server, in headless Chrome:
// - past 60 weekly items, the dashboard's "Show all" is a link, and following it from the keyboard
//   lands focus on the first newly revealed row;
// - without scripts, a partly refused paste on the empty home page keeps the refused number.
import { createServer, type Server } from "node:http";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { admin,cleanup, makeCore, makeUser, makeWorkspace, tag } from "./fixtures";
import { launch, type Browser } from "./k433-chrome";
import { startNext, type NextServer } from "./k433-next";

const t = tag();
const slug = `k931w-${t}`;
const sub = `user_Wen_${t}`;
const ITEMS = 65;
const pasteSlug = `k931p-${t}`;
let jurisdictionId = "";

let server: NextServer | null = null;
let auth: Server | null = null;
let browser: Browser | null = null;
let base = "";
let email = "";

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
  const owner = await makeUser(t, "Wen");
  email = owner.email;
  const wsId = await makeWorkspace(owner.id, slug, "K931 week");
  await makeWorkspace(owner.id, pasteSlug, "K931 paste");
  jurisdictionId = core.jurisdictionId;
  const at = new Date(Date.now() + 86_400_000).toISOString();
  const rows = Array.from({ length: ITEMS }, (_, i) => ({
    kind: "hearing",
    bill_id: core.bills[0]!.id,
    identifier: `HB ${i + 1}`,
    title: "A bill",
    position: "support",
    legislature: "Test",
    abbr: "wa",
    committee: `Committee ${String(i + 1).padStart(2, "0")}`,
    at,
    status: "scheduled",
  }));
  const c = await admin();
  try {
    // The paste form offers states and territories, not a test city.
    await c.query("update core.jurisdictions set kind = 'territory' where id = $1", [core.jurisdictionId]);
    await c.query("update app.workspaces set plan = 'team' where id = $1", [wsId]);
    const list = await c.query<{ id: string }>(
      "insert into app.watchlists (workspace_id, name, created_by) values ($1, 'Watch', $2) returning id",
      [wsId, owner.id],
    );
    await c.query("insert into app.watchlist_items (workspace_id, watchlist_id, bill_id, added_by) values ($1, $2, $3, $4)", [
      wsId,
      list.rows[0]!.id,
      core.bills[0]!.id,
      owner.id,
    ]);
    await c.query(
      `insert into app.ws_panels (workspace_id, client_id, panel, rows, sources, computed_at)
       values ($1, null, 'this_week', $2::jsonb, '[]'::jsonb, now())`,
      [wsId, JSON.stringify(rows)],
    );
  } finally {
    await c.end();
  }

  server = await startNext(process.env.KESTREL_WEB_DATABASE_URL!, process.env.KESTREL_BILLING_DATABASE_URL!, {
    CLICK_SUPABASE_URL: `http://localhost:${port}`,
    CLICK_SUPABASE_PUBLISHABLE_KEY: "k931-local",
  });
  base = server.base;
  browser = await launch();
  await browser.send("Network.setCookie", { name: "sb-localhost-auth-token", value: sessionCookie(), url: base });
}, 900_000);

afterAll(async () => {
  browser?.close();
  server?.stop();
  auth?.close();
  await cleanup(t);
});

const b = () => browser!;
const ROWS = "[...document.querySelectorAll('[data-day] tbody tr')]";
const shown = () => b().evaluate<number>(`${ROWS}.filter((r) => r.getClientRects().length > 0).length`);
/** Which row holds the focus, from 1; 0 when none does. */
const focusedRow = () => b().evaluate<number>(`${ROWS}.findIndex((r) => r.contains(document.activeElement)) + 1`);
const settle = () => new Promise((r) => setTimeout(r, 1000));
const link = "document.querySelector('[data-week-more] a')";

async function open(path: string, width: number) {
  await b().open(`${base}${path}`, { width });
  // Hydrated: React has put its props on the list.
  await b().until(`(() => { const el = document.querySelector('[data-day]'); return el && Object.keys(el).some((k) => k.startsWith('__reactProps')) })()`);
}

async function followShowAll() {
  await b().evaluate(`${link}.focus()`);
  const key = { key: "Enter", code: "Enter", windowsVirtualKeyCode: 13 };
  await b().send("Input.dispatchKeyEvent", { type: "keyDown", text: "\r", ...key });
  await b().send("Input.dispatchKeyEvent", { type: "keyUp", ...key });
  await b().until(`location.search.includes('week=all') && ${ROWS}.length === ${ITEMS}`);
  await settle();
}

describe("pasting on the empty home page without scripts", () => {
  it("posts the rendered form and keeps the refused number in the box", async () => {
    await b().send("Emulation.setScriptExecutionDisabled", { value: true });
    try {
      await b().open(`${base}/w/${pasteSlug}`, { width: 1280 });
      // The page as sent: fill in the box and press the form's own button. The action, method and
      // hidden fields are the ones the server rendered.
      await b().evaluate(`(() => {
        const box = document.querySelector('textarea[name="bills"]');
        box.value = "HB 1, HB 999999";
        const pick = box.form.querySelector('select[name="jurisdiction"]');
        if (pick) pick.value = ${JSON.stringify(jurisdictionId)};
        window.__before = true;
        box.form.querySelector('button[type="submit"]').click();
      })()`);
      // The message a reader sees: the folder's toolbar above it has a hidden status of its own (K-1035).
      await b().until(`!window.__before && document.querySelector('[role="status"]:not(.sr-only)')?.textContent.includes("Added 1 bill")`);
      expect(await b().evaluate<string>(`document.querySelector('textarea[name="bills"]').value`)).toBe("HB 999999");
      // One bill was added, so the page no longer says there are none.
      expect(await b().evaluate<string>("document.body.textContent")).not.toContain("No tracked bills yet");
    } finally {
      await b().send("Emulation.setScriptExecutionDisabled", { value: false });
    }
  }, 90_000);
});

describe("the week's Show all link, past 60 items", () => {
  it.each([
    [375, 3, 4],
    [1280, 60, 61],
  ])("at %i px lands on the first newly revealed row", async (width, before, first) => {
    await open(`/w/${slug}/insights`, width);
    expect(await shown()).toBe(before);
    await followShowAll();
    expect(await shown()).toBe(ITEMS);
    expect(await focusedRow()).toBe(first);
    expect(
      await b().evaluate<boolean>("(() => { const r = document.activeElement.getBoundingClientRect(); return r.top >= 0 && r.bottom <= innerHeight })()"),
    ).toBe(true);
  }, 90_000);

  it("leaves the focus where the reader moved it before the rows arrived", async () => {
    await open(`/w/${slug}/insights`, 375);
    // The first control on the page, which sits in the shell the navigation keeps.
    await b().evaluate(`(() => {
      window.kept = [...document.querySelectorAll('a[href], button')].find((e) => e.getClientRects().length > 0);
      ${link}.focus();
      ${link}.click();
      window.kept.focus();
    })()`);
    await b().until(`location.search.includes('week=all') && ${ROWS}.length === ${ITEMS}`);
    await settle();
    expect(await focusedRow()).toBe(0);
    expect(await b().evaluate<boolean>("document.activeElement === window.kept")).toBe(true);
  }, 90_000);

  it("leaves the focus alone on an ordinary load and on Back and Forward", async () => {
    await open(`/w/${slug}/insights?week=all`, 375);
    await settle();
    expect(await focusedRow()).toBe(0);
    await open(`/w/${slug}/insights`, 375);
    await followShowAll();
    await b().evaluate("document.activeElement.blur(); history.back()");
    await b().until(`!location.search.includes('week=all') && ${ROWS}.length === 60`);
    await settle();
    expect(await focusedRow()).toBe(0);
    await b().evaluate("history.forward()");
    await b().until(`location.search.includes('week=all') && ${ROWS}.length === ${ITEMS}`);
    await settle();
    expect(await focusedRow()).toBe(0);
  }, 90_000);

  it("is a plain link without scripts", async () => {
    await b().send("Emulation.setScriptExecutionDisabled", { value: true });
    try {
      await b().open(`${base}/w/${slug}/insights`, { width: 375 });
      await b().evaluate(`${link}.click()`);
      await b().until(`location.search.includes('week=all') && ${ROWS}.length === ${ITEMS}`);
      expect(await shown()).toBe(ITEMS);
    } finally {
      await b().send("Emulation.setScriptExecutionDisabled", { value: false });
    }
  }, 90_000);
});
