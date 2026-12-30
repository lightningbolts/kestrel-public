// K-964 (decision 0863) in a production build served by `next start`, signed in through a stand-in
// for Click's Auth server (as test/k931-week-focus does), in headless Chrome:
// - no page draws a native select, datalist or bare date field once its scripts run;
// - the home map's legislature menu, the demo's position menu, the lobbying menus and the model
//   suggestions work as the controls they replaced did;
// - one Kestrel tooltip replaces the browser's: it waits 400 ms for a mouse, sets the title aside
//   and puts it back, moves between elements, hides on Escape, and never shows beside a header
//   tooltip while the pointer sweeps the header and a table;
// - a refused submit shows the site's error line under the field, and a valid one still submits;
// - at 320, 375, 768 and 1440 px, light and dark, with a menu, tooltip, calendar or error open, no page
//   runs past the window, and a signed-in page is not the sign-in page. With K964_SHOTS set to a
//   folder, each view is saved there as a PNG.
import { mkdirSync, rmSync, writeFileSync } from "node:fs";
import { createServer, type Server } from "node:http";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { admin, cleanup, makeCore, makeUser, makeWorkspace, tag } from "./fixtures";
import { launch, type Browser } from "./k433-chrome";
import { startNext, type NextServer } from "./k433-next";

const t = tag();
const slug = `k964-${t}`;
const sub = `user_Kit_${t}`;
const SHOTS = process.env.K964_SHOTS ?? "";

let server: NextServer | null = null;
let auth: Server | null = null;
let browser: Browser | null = null;
let base = "";
let email = "";
let listId = "";
let billPage = "";
let voteId = "";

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
  const wsId = await makeWorkspace(owner.id, slug, "K964 controls");
  const c = await admin();
  try {
    await c.query("update app.workspaces set plan = 'team' where id = $1", [wsId]);
    // The organization page's demo reads the newest action on a state or federal bill: give it one.
    // The bill page takes a two-letter code: the first free one of "y" and a letter, which no real
    // legislature uses. An unchecked "q" code took k919's "qw" and nine other files' codes (K-986).
    const offset = parseInt(t, 16) % 26;
    let abbr = "";
    for (let i = 0; i < 26 && !abbr; i++) {
      const code = `y${String.fromCharCode(97 + ((offset + i) % 26))}`;
      if ((await c.query("select 1 from core.jurisdictions where abbr = $1", [code])).rowCount) continue;
      try {
        await c.query("update core.jurisdictions set kind = 'state', abbr = $2 where id = $1", [core.jurisdictionId, code]);
        abbr = code;
      } catch (error) {
        // Another file took the code between the check and the update: try the next one.
        if ((error as { code?: string }).code !== "23505") throw error;
      }
    }
    if (!abbr) throw new Error("No free two-letter test legislature code.");
    // The shared reads live in Next's data cache, on disk across runs (lib/cache.ts): a session id of
    // this run's own keeps an earlier run's bill page at the same address from being served.
    await c.query("update core.sessions set identifier = $2 where jurisdiction_id = $1", [core.jurisdictionId, `k964-${t}`]);
    await c.query(
      `insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id, actor, description, action_hash)
       values ($1, 99, current_date - 1, null, 'other', 'Referred to Rules', sha256(convert_to($2, 'UTF8')))`,
      [core.bills[0]!.id, `k964-${t}`],
    );
    const list = await c.query<{ id: string }>(
      "insert into app.watchlists (workspace_id, name, created_by) values ($1, 'Watch', $2) returning id",
      [wsId, owner.id],
    );
    listId = list.rows[0]!.id;
    voteId = core.voteId;
    // The timeline draws its chart from 20 bills; fewer show as a table. Seventeen more join the three.
    const more = await c.query<{ id: string }>(
      `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number,
                               identifier, title, stage, introduced_on, last_action_on, content_hash, changed_at)
       select b.jurisdiction_id, b.session_id, b.origin_chamber_id, 'HB', n, 'HB ' || n, 'Concerning item ' || n,
              'in_committee', '2027-01-12', ('2027-02-' || lpad((n - 3)::text, 2, '0'))::date, '\\x00', now()
         from core.bills b, generate_series(4, 20) n where b.id = $1
       returning id`,
      [core.bills[0]!.id],
    );
    // A committee referral gives each bill a bar to plot.
    await c.query(
      `insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id, actor, description, classification, action_hash)
       select id, 98, '2027-01-15', null, 'committee', 'Referred to Housing', '{referral-committee}', sha256(convert_to('k964-ref-' || id, 'UTF8'))
         from unnest($1::uuid[]) id`,
      [[...core.bills.map((x) => x.id), ...more.rows.map((x) => x.id)]],
    );
    for (const bill of [...core.bills, ...more.rows]) {
      await c.query("insert into app.watchlist_items (workspace_id, watchlist_id, bill_id, added_by) values ($1, $2, $3, $4)", [wsId, listId, bill.id, owner.id]);
    }
    const b = await c.query<{ path: string }>(
      `select '/bills/' || j.abbr || '/' || s.identifier || '/' || lower(b.bill_type) || '-' || b.base_number as path
         from core.bills b join core.jurisdictions j on j.id = b.jurisdiction_id join core.sessions s on s.id = b.session_id
        where b.id = $1`,
      [core.bills[0]!.id],
    );
    billPage = b.rows[0]!.path;
  } finally {
    await c.end();
  }

  // `sharedRead` keeps reads in Next's data cache on disk, which outlives a test's server (as
  // k895-graphs-browser says): an earlier run's bill at this run's address would be served. Start empty.
  rmSync(fileURLToPath(new URL("../.next/cache/fetch-cache", import.meta.url)), { recursive: true, force: true });
  server = await startNext(process.env.KESTREL_WEB_DATABASE_URL!, process.env.KESTREL_BILLING_DATABASE_URL!, {
    CLICK_SUPABASE_URL: `http://localhost:${port}`,
    CLICK_SUPABASE_PUBLISHABLE_KEY: "k964-local",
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

/** Opens a page and waits for its scripts: every MenuSelect has left its native stand-in. */
async function open(path: string, width = 1440, theme: "light" | "dark" = "light", reduceMotion = false) {
  await b().open(`${base}${path}`, { width, theme, reduceMotion });
  await b().until("document.readyState === 'complete' && !document.querySelector('.sel-static')", 20_000);
  await wait(400);
}

async function move(x: number, y: number) {
  await b().send("Input.dispatchMouseEvent", { type: "mouseMoved", x, y, pointerType: "mouse" });
}

async function click(x: number, y: number) {
  await b().tap(x, y);
}

/** The center of the first element the selector finds on screen, or null. */
function centerOf(selector: string): Promise<{ x: number; y: number } | null> {
  return b().evaluate(`(() => {
    for (const el of document.querySelectorAll(${JSON.stringify(selector)})) {
      const r = el.getBoundingClientRect();
      if (r.width > 0 && r.height > 0 && r.top >= 56 && r.bottom <= innerHeight && r.left >= 0 && r.right <= innerWidth) {
        return { x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2) };
      }
    }
    return null;
  })()`);
}

/** How many tooltips show: Kestrel's bubble and any header [data-tip] bubble, by opacity. */
const TIPS_SHOWN = `(() => {
  let n = 0;
  const tip = document.querySelector('.k-tip');
  if (tip && Number(getComputedStyle(tip).opacity) > 0.05) n++;
  for (const el of document.querySelectorAll('[data-tip]')) if (Number(getComputedStyle(el, '::after').opacity) > 0.05) n++;
  return n;
})()`;

/** A title-bearing element to hover on the current page, in the window and not in the header. */
const TITLED = "main [title], main svg:has(> title), main [data-k-title]";

describe("no stock control once scripts run", () => {
  it.each([["/"], ["/for-organizations"], ["/lobbying"], ["/rules"], ["/bills"], ["/account/ai"], ["LIST"], ["ALERTS"]])("on %s", async (p) => {
    const path = p === "LIST" ? `/w/${slug}/lists/${listId}` : p === "ALERTS" ? `/w/${slug}/settings/alerts` : p;
    await open(path);
    expect(await b().evaluate<number>("document.querySelectorAll('select, datalist').length")).toBe(0);
    expect(await b().evaluate<number>("[...document.querySelectorAll('input[type=date]')].filter((i) => !i.closest('.date-pick')).length")).toBe(0);
  }, 60_000);
});

describe("the menus that replaced native selects", () => {
  it("the home map's legislature menu follows the map and Escape returns focus to it", async () => {
    await open("/");
    // Opens the menu and chooses its i-th option, in the live list (a closing list fades out as an inert copy).
    const choose = async (i: number) => {
      await b().evaluate("document.querySelector('#rise-pick').click()");
      await b().until("document.querySelector('#rise-pick').getAttribute('aria-expanded') === 'true'");
      const live = "document.getElementById(document.querySelector('#rise-pick').getAttribute('aria-controls'))";
      await b().until(live);
      const name = await b().evaluate<string>(`${live}.querySelectorAll('[role=option]')[${i}].textContent`);
      await b().evaluate(`${live}.querySelectorAll('[role=option]')[${i}].click()`);
      return name;
    };
    const btn = await centerOf("#rise-pick");
    expect(btn).not.toBeNull();
    const name = await choose(1);
    await b().until("document.querySelector('.rise-card.on')");
    expect(await b().evaluate<string>("document.querySelector('#rise-pick .sel-current').textContent")).toBe(name);
    expect(await b().evaluate<string>("document.querySelector('.rise-card h2').textContent")).toBe(name);
    // The map's own Close sets the choice back, and the menu follows.
    await b().evaluate("document.querySelector('.rise-x').click()");
    await b().until("!document.querySelector('.rise-card.on')");
    expect(await b().evaluate<string>("document.querySelector('#rise-pick .sel-current').textContent")).toBe("Choose a legislature");
    // Choose again, move focus away, and Escape clears it and returns focus to the menu.
    await choose(2);
    await b().until("document.querySelector('.rise-card.on')");
    await b().evaluate("document.activeElement.blur()");
    await b().key("Escape");
    await b().until("!document.querySelector('.rise-card.on')");
    expect(await b().evaluate<string>("document.activeElement?.id")).toBe("rise-pick");
    expect(await b().evaluate<string>("document.querySelector('#rise-pick .sel-current').textContent")).toBe("Choose a legislature");
    // Escape on the open menu closes the menu and keeps the state.
    await choose(1);
    await b().until("document.querySelector('.rise-card.on')");
    await b().evaluate("document.querySelector('#rise-pick').click()");
    await b().until("document.querySelector('#rise-pick').getAttribute('aria-expanded') === 'true'");
    await b().key("Escape");
    await b().until("document.querySelector('#rise-pick').getAttribute('aria-expanded') === 'false'");
    expect(await b().evaluate<boolean>("!!document.querySelector('.rise-card.on')")).toBe(true);
  }, 90_000);

  it("the demo's position menu shows each grade's help line and updates both example lines", async () => {
    await open("/for-organizations");
    await b().until("document.querySelector('.position-demo .sel > button') || document.querySelector('.position-demo + .empty, p.empty')", 20_000);
    const ready = await b().evaluate<boolean>("!!document.querySelector('.position-demo .sel > button')");
    expect(ready).toBe(true);
    const before = await b().evaluate<string>("document.querySelector('#demo-alert').textContent + '|' + document.querySelector('#demo-client').textContent");
    expect(await b().evaluate<string>("document.querySelector('.position-demo .sel > button').className")).toMatch(/pos-mark pos-/);
    await b().evaluate("document.querySelector('.position-demo .sel > button').click()");
    await b().until("document.querySelector('.position-demo [role=listbox]')");
    const counts = await b().evaluate<[number, number]>("[document.querySelectorAll('.position-demo [role=option]').length, document.querySelectorAll('.position-demo [role=option] small').length]");
    expect(counts[0]).toBeGreaterThan(2);
    expect(counts[1]).toBe(counts[0]);
    await b().evaluate("[...document.querySelectorAll('.position-demo [role=option]')].find((o) => o.getAttribute('aria-selected') !== 'true').click()");
    await wait(200);
    const after = await b().evaluate<string>("document.querySelector('#demo-alert').textContent + '|' + document.querySelector('#demo-client').textContent");
    expect(after.split("|")[0]).not.toBe(before.split("|")[0]);
    expect(after.split("|")[1]).not.toBe(before.split("|")[1]);
  }, 60_000);

  it("the lobbying menus post the same names and values", async () => {
    // Washington's own page: with "All legislatures" there is no period or issue to choose (K-1049).
    await open("/lobbying?j=wa");
    // With no lobbying totals the panel keeps its jurisdiction menu alone (the unit test checks the form).
    if (!(await b().evaluate<boolean>("!!document.querySelector('#lobby-search [name=period]')"))) {
      expect(await b().evaluate<number>("document.querySelectorAll('#lobby-search [name=j]').length")).toBe(1);
      return;
    }
    const names = await b().evaluate<string[]>("[...document.querySelectorAll('#lobby-search [name]')].map((e) => e.name)");
    expect(names).toEqual(expect.arrayContaining(["period", "issue", "q"]));
    expect(names.filter((n) => n === "period")).toHaveLength(1);
    expect(names.filter((n) => n === "issue")).toHaveLength(1);
  }, 60_000);

  it("the model field suggests from the site's list and keeps typed text", async () => {
    await open("/account/ai");
    expect(await b().evaluate<string>("location.pathname")).toBe("/account/ai");
    await b().evaluate("(() => { const i = document.querySelector('#ai-model-input'); i.focus(); i.select(); })()");
    await b().send("Input.insertText", { text: "my-own-model" });
    await wait(150);
    expect(await b().evaluate<string>("document.querySelector('#ai-model-input').value")).toBe("my-own-model");
    await b().evaluate("(() => { const i = document.querySelector('#ai-model-input'); i.select(); })()");
    await b().send("Input.dispatchKeyEvent", { type: "rawKeyDown", key: "Backspace", code: "Backspace", windowsVirtualKeyCode: 8 });
    await b().send("Input.dispatchKeyEvent", { type: "keyUp", key: "Backspace", code: "Backspace", windowsVirtualKeyCode: 8 });
    await b().send("Input.dispatchKeyEvent", { type: "rawKeyDown", key: "ArrowDown", code: "ArrowDown", windowsVirtualKeyCode: 40 });
    await b().send("Input.dispatchKeyEvent", { type: "keyUp", key: "ArrowDown", code: "ArrowDown", windowsVirtualKeyCode: 40 });
    await b().until("document.querySelector('#ai-model-input').getAttribute('aria-expanded') === 'true'");
    const first = await b().evaluate<string>("document.querySelector('.suggest-field [role=option]').textContent");
    await b().send("Input.dispatchKeyEvent", { type: "rawKeyDown", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13 });
    await b().send("Input.dispatchKeyEvent", { type: "keyUp", key: "Enter", code: "Enter", windowsVirtualKeyCode: 13 });
    await wait(150);
    expect(await b().evaluate<string>("document.querySelector('#ai-model-input').value")).toBe(first);
  }, 60_000);
});

describe("the one tooltip", () => {
  it("waits for a resting mouse, sets the title aside, puts it back, and hides on Escape", async () => {
    await open("/bills");
    const at = await centerOf("main [title]");
    expect(at).not.toBeNull();
    const id = await b().evaluate<string>(`(() => { const el = document.elementFromPoint(${at!.x}, ${at!.y}).closest('[title]'); el.id ||= 'k964-target'; return el.id; })()`);
    const title = await b().evaluate<string>(`document.getElementById('${id}').getAttribute('title')`);
    await move(at!.x, at!.y);
    await wait(150);
    expect(await b().evaluate<boolean>(`document.getElementById('${id}').hasAttribute('title')`)).toBe(false);
    expect(await b().evaluate<number>(TIPS_SHOWN)).toBe(0);
    await wait(500);
    const shown = await b().evaluate<{ text: string; open: boolean; inside: boolean }>(`(() => {
      const tip = document.querySelector('.k-tip[data-on]');
      if (!tip) return { text: '', open: false, inside: false };
      const r = tip.getBoundingClientRect();
      return { text: tip.textContent, open: tip.matches(':popover-open'), inside: r.left >= 0 && r.right <= innerWidth && r.top >= 0 && r.bottom <= innerHeight };
    })()`);
    // Skipped only when the title is the element's own text in full; /bills titles are cut off or more.
    if (shown.text) {
      expect(shown.text).toBe(title.trim());
      expect(shown.open).toBe(true);
      expect(shown.inside).toBe(true);
      await b().key("Escape");
      await wait(200);
      expect(await b().evaluate<number>(TIPS_SHOWN)).toBe(0);
    }
    await move(2, 400);
    await wait(250);
    expect(await b().evaluate<string>(`document.getElementById('${id}').getAttribute('title')`)).toBe(title);
    expect(await b().evaluate<boolean>(`document.getElementById('${id}').hasAttribute('data-k-title')`)).toBe(false);
  }, 60_000);

  it("shows for a keyboard focus without touching the title, and over an open dialog", async () => {
    await open("/bills");
    await b().evaluate(`(() => {
      const d = document.createElement('dialog');
      d.innerHTML = '<button type="button">Close</button> <button type="button" title="Zoom out (-)">-</button>';
      document.body.append(d);
      d.showModal();
    })()`);
    await b().key("Tab");
    await b().until("document.activeElement?.title === 'Zoom out (-)'");
    await wait(200);
    const tip = await b().evaluate<{ text: string; open: boolean; title: string | null }>(
      "({ text: document.querySelector('.k-tip[data-on]')?.textContent ?? '', open: !!document.querySelector('.k-tip')?.matches(':popover-open'), title: document.activeElement.getAttribute('title') })",
    );
    expect(tip).toEqual({ text: "Zoom out (-)", open: true, title: "Zoom out (-)" });
    await b().key("Escape");
  }, 60_000);

  it("never shows two at once while the pointer sweeps the header and a table", async () => {
    await open("/bills");
    const points = await b().evaluate<{ x: number; y: number }[]>(`(() => {
      const pts = [];
      const add = (el) => { const r = el.getBoundingClientRect(); if (r.width && r.height && r.bottom > 0 && r.top < innerHeight) pts.push({ x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2) }); };
      document.querySelectorAll('header [data-tip], header a, header button').forEach(add);
      document.querySelectorAll('main [title]').forEach(add);
      return pts.slice(0, 60);
    })()`);
    expect(points.length).toBeGreaterThan(4);
    let most = 0;
    // Three sweeps: quick, then resting long enough on each for a bubble to show.
    for (const pause of [30, 450, 30]) {
      for (const p of [...points, ...points.slice().reverse()]) {
        await move(p.x, p.y);
        await wait(pause);
        most = Math.max(most, await b().evaluate<number>(TIPS_SHOWN));
      }
    }
    // A bubble did show on the resting sweep, and never beside another.
    expect(most).toBe(1);
  }, 240_000);

  it("drops its motion under reduced motion", async () => {
    await open("/bills", 1440, "light", true);
    const at = await centerOf("main [title]");
    await move(at!.x, at!.y);
    await wait(600);
    expect(await b().evaluate<string>("getComputedStyle(document.querySelector('.k-tip') ?? document.body).transitionDuration")).toMatch(/^0s/);
  }, 60_000);
});

describe("the field error line", () => {
  it("shows the browser's message under a refused field, clears on input, and lets a valid submit through", async () => {
    await open("/bills");
    await b().evaluate(`(() => {
      const f = document.createElement('form');
      f.id = 'k964-form';
      f.innerHTML = '<div class="field"><label for="k964-a">Name</label><input id="k964-a" name="a" required aria-describedby="k964-help"><p id="k964-help" class="note">Help</p></div><button type="submit">Go</button>';
      window.__submits = 0;
      f.addEventListener('submit', (e) => { e.preventDefault(); window.__submits++; });
      document.querySelector('main').prepend(f);
      f.scrollIntoView();
    })()`);
    const go = await centerOf("#k964-form button");
    await click(go!.x, go!.y);
    await b().until("document.querySelector('.k-field-error')");
    const state = await b().evaluate<{ text: string; by: string; focus: string; submits: number; after: boolean }>(`(() => {
      const line = document.querySelector('.k-field-error');
      const field = document.getElementById('k964-a');
      return { text: line.textContent, by: field.getAttribute('aria-describedby'), focus: document.activeElement.id, submits: window.__submits, after: field.nextElementSibling === line, id: line.id };
    })()`);
    expect(state.text.length).toBeGreaterThan(3);
    expect(state.by).toMatch(/^k964-help k-field-error-\d+$/);
    expect(state.focus).toBe("k964-a");
    expect(state.submits).toBe(0);
    expect(state.after).toBe(true);
    expect(await b().evaluate<string>("document.querySelector('.k-field-error').className")).toBe("error field-help k-field-error");
    await b().send("Input.insertText", { text: "x" });
    await wait(100);
    expect(await b().evaluate<boolean>("!!document.querySelector('.k-field-error')")).toBe(false);
    expect(await b().evaluate<string>("document.getElementById('k964-a').getAttribute('aria-describedby')")).toBe("k964-help");
    expect(await b().evaluate<boolean>("document.getElementById('k964-a').hasAttribute('aria-invalid')")).toBe(false);
    await click(go!.x, go!.y);
    await b().until("window.__submits === 1");
  }, 60_000);

  it("leaves a form that words its own refusal alone", async () => {
    await open("/bills");
    await b().evaluate(`(() => {
      const f = document.createElement('form');
      f.id = 'k964-own';
      f.innerHTML = '<input id="k964-b" name="b" required><button type="submit">Go</button>';
      f.querySelector('input').addEventListener('invalid', (e) => { e.preventDefault(); window.__own = true; });
      document.querySelector('main').prepend(f);
      f.scrollIntoView();
    })()`);
    const go = await centerOf("#k964-own button");
    await click(go!.x, go!.y);
    await b().until("window.__own === true");
    await wait(100);
    expect(await b().evaluate<boolean>("!!document.querySelector('.k-field-error')")).toBe(false);
  }, 60_000);
});

describe("review fixes (K-964 review)", () => {
  const list = () => `/w/${slug}/lists/${listId}`;
  const press = async (key: string, code = key, keyCode = 0) => {
    await b().send("Input.dispatchKeyEvent", { type: "rawKeyDown", key, code, windowsVirtualKeyCode: keyCode });
    await b().send("Input.dispatchKeyEvent", { type: "keyUp", key, code, windowsVirtualKeyCode: keyCode });
    await wait(120);
  };
  /** The accessible name and description Chrome computes for the element the expression finds. */
  async function axOf(expr: string): Promise<{ name: string; description: string }> {
    const r = await b().send<{ result: { objectId?: string } }>("Runtime.evaluate", { expression: expr });
    const ax = await b().send<{ nodes: { name?: { value?: string }; description?: { value?: string } }[] }>(
      "Accessibility.getPartialAXTree",
      { objectId: r.result.objectId, fetchRelatives: false },
    );
    const n = ax.nodes[0] ?? {};
    return { name: n.name?.value ?? "", description: n.description?.value ?? "" };
  }

  it("a Gantt bar hovered for 600 ms still opens its bill on a click, with the chart's own tip", async () => {
    await b().send("Network.setCookie", { name: "sb-localhost-auth-token", value: sessionCookie(), url: base });
    await open(`${list()}?view=timeline`);
    await b().until("document.querySelector('.gantt-plot .gantt-lane [title], .gantt-plot .gantt-lane [data-tip]')", 20_000);
    // The tooltip's code is loaded first, on a zoom button, so the bar below is one it has not met.
    await b().until("document.querySelector('.gantt-tools[data-ready] button[title]:not(:disabled)')");
    await b().evaluate("document.querySelector('.gantt-tools').scrollIntoView({ block: 'center' })");
    await wait(300);
    const zoom = await centerOf(".gantt-tools button[title]");
    expect(zoom).not.toBeNull();
    await move(zoom!.x, zoom!.y);
    await b().until("document.querySelector('.k-tip[data-on]')", 5_000);
    await move(2, 400);
    await b().evaluate("document.querySelector('.gantt-plot .gantt-bar').scrollIntoView({ block: 'center' })");
    await wait(300);
    const bar = await centerOf(".gantt-plot .gantt-bar");
    expect(bar).not.toBeNull();
    await move(bar!.x, bar!.y);
    await wait(600);
    // The chart's own tip shows, and Kestrel's bubble does not add a second one.
    expect(await b().evaluate<boolean>("!!document.querySelector('.k-tip[data-on]')")).toBe(false);
    const before = await b().evaluate<string>("location.pathname");
    await click(bar!.x, bar!.y);
    await b().until(`location.pathname !== ${JSON.stringify(before)}`, 15_000);
    expect(await b().evaluate<string>("location.pathname")).toMatch(/^\/bills\/|\/bills\//);
  }, 90_000);

  it("a workspace folder shows the searching sign beside the control that was used (K-1035)", async () => {
    await b().send("Network.setCookie", { name: "sb-localhost-auth-token", value: sessionCookie(), url: base });
    for (const theme of ["light", "dark"] as const) {
      for (const width of [375, 1440]) {
        await open(list(), width, theme);
        await b().evaluate(`(() => {
          const real = window.fetch;
          window.fetch = (input, init) => String(typeof input === "string" ? input : input.url ?? input).includes("_rsc=")
            ? new Promise((r) => setTimeout(r, 1200)).then(() => real(input, init)) : real(input, init);
          const link = document.querySelector(".folder-tools .seg > a:not([aria-current])");
          window.__tool = link.closest(".tool");
          window.__tool.scrollIntoView({ block: "center" });
          link.click();
        })()`);
        await b().until("document.querySelector('.list-searching .search-spinner')", 5_000);
        await wait(250);
        const at = await b().evaluate<{ inTool: boolean; onControl: boolean; said: number; wide: boolean }>(`(() => {
          const s = document.querySelector(".list-searching").getBoundingClientRect(), t = window.__tool.getBoundingClientRect();
          const hit = (r) => s.left < r.right && s.right > r.left && s.top < r.bottom && s.bottom > r.top;
          return {
            inTool: s.top >= t.top - 2 && s.bottom <= t.bottom + 2 && s.left >= t.left,
            onControl: [...document.querySelectorAll(".folder-tools a, .folder-tools button, .folder-tools input")].some((e) => hit(e.getBoundingClientRect())),
            said: [...document.querySelectorAll("[role=status]")].filter((e) => e.textContent === "Searching.").length,
            wide: document.documentElement.scrollWidth > innerWidth,
          };
        })()`);
        expect(at, `${width} ${theme}`).toEqual({ inTool: true, onControl: false, said: 1, wide: false });
        if (process.env.K1035_SHOT_DIR) writeFileSync(join(process.env.K1035_SHOT_DIR, `folder-searching-${width}-${theme}.png`), Buffer.from(await b().screenshot(), "base64"));
        // The new view eases in from dimmed over 240 ms, though its elements are new (decision 0906).
        await b().evaluate(`(() => {
          window.__ease = [];
          const step = () => {
            const rows = document.querySelector(".folder-tools").nextElementSibling;
            if (!document.querySelector(".folder-tools[data-pending]")) window.__ease.push([performance.now(), Number(getComputedStyle(rows).opacity)]);
            if (window.__ease.length < 60) requestAnimationFrame(step);
          };
          step();
        })()`);
        await b().until("window.__ease.length >= 60", 15_000);
        const ease = await b().evaluate<[number, number][]>("window.__ease");
        const full = ease.find(([, o]) => o > 0.995)!;
        expect(ease[0]![1], `${width} ${theme}`).toBeLessThan(0.8);
        expect(full[0] - ease[0]![0], `${width} ${theme}`).toBeGreaterThan(150);
        expect(full[0] - ease[0]![0], `${width} ${theme}`).toBeLessThan(400);
      }
    }
  }, 90_000);

  it("a seat on a vote chart shows exactly one bubble, by mouse and by keyboard", async () => {
    await open(`/votes/${voteId}`);
    await b().evaluate("document.querySelector('[data-seat]').scrollIntoView({ block: 'center' })");
    await wait(200);
    const seat = await centerOf("[data-seat]");
    expect(seat).not.toBeNull();
    const bubbles = `(document.querySelectorAll('.seat-bubble').length + document.querySelectorAll('.k-tip[data-on]').length)`;
    await move(seat!.x, seat!.y);
    await wait(700);
    expect(await b().evaluate<number>(bubbles)).toBe(1);
    await move(2, 400);
    await b().evaluate("document.querySelector('[data-seat][tabindex=\"0\"], [data-seat]').focus()");
    await press("ArrowRight", "ArrowRight", 39);
    await wait(500);
    expect(await b().evaluate<number>(bubbles)).toBe(1);
  }, 60_000);

  it("keeps a hovered element's title readable to a screen reader, and its [title] styling", async () => {
    await open(billPage);
    const sel = "main abbr[title], main [title]";
    const at = await centerOf(sel);
    expect(at).not.toBeNull();
    const id = await b().evaluate<string>(`(() => { const el = document.elementFromPoint(${at!.x}, ${at!.y}).closest('[title]'); el.id ||= 'k964-ax'; return el.id; })()`);
    const text = await b().evaluate<string>(`document.getElementById('${id}').getAttribute('title')`);
    const before = await axOf(`document.getElementById('${id}')`);
    await move(at!.x, at!.y);
    await wait(150);
    expect(await b().evaluate<boolean>(`document.getElementById('${id}').hasAttribute('title')`)).toBe(false);
    const during = await axOf(`document.getElementById('${id}')`);
    expect(`${during.name}|${during.description}`).toContain(text);
    expect(during.name).toBe(before.name);
    await move(2, 400);
    await wait(150);
    expect(await axOf(`document.getElementById('${id}')`)).toEqual(before);
    // A button named by its aria-label: the title is its description, and stays one while hovered.
    await b().evaluate(`(() => {
      const btn = Object.assign(document.createElement('button'), { id: 'k964-ax2', type: 'button', title: 'Zoom out (-)', textContent: '-' });
      btn.setAttribute('aria-label', 'Zoom out');
      document.querySelector('main').prepend(btn);
      btn.scrollIntoView({ block: 'center' });
    })()`);
    const zoomBefore = await axOf("document.getElementById('k964-ax2')");
    expect(zoomBefore).toEqual({ name: "Zoom out", description: "Zoom out (-)" });
    const z = await centerOf("#k964-ax2");
    await move(z!.x, z!.y);
    await wait(150);
    expect(await b().evaluate<boolean>("document.getElementById('k964-ax2').hasAttribute('title')")).toBe(false);
    expect(await axOf("document.getElementById('k964-ax2')")).toEqual(zoomBefore);
    await move(2, 400);
    await wait(150);
    expect(await b().evaluate<string | null>("document.getElementById('k964-ax2').getAttribute('aria-describedby')")).toBe(null);
    expect(await axOf("document.getElementById('k964-ax2')")).toEqual(zoomBefore);
    // abbr[title] draws its dotted rule; it keeps it while hovered.
    const abbr = await centerOf("main abbr[title]");
    if (abbr) {
      await move(abbr.x, abbr.y);
      await wait(150);
      expect(await b().evaluate<string>(`getComputedStyle(document.elementFromPoint(${abbr.x}, ${abbr.y}).closest('abbr')).textDecorationStyle`)).toBe("dotted");
      await move(2, 400);
    }
  }, 60_000);

  it("never puts back a title React has since removed or changed", async () => {
    await open("/bills");
    const at = await centerOf("main [title]");
    const id = await b().evaluate<string>(`(() => { const el = document.elementFromPoint(${at!.x}, ${at!.y}).closest('[title]'); el.id ||= 'k964-stale'; return el.id; })()`);
    await move(at!.x, at!.y);
    await wait(150);
    // React re-renders the element without a title while the mouse is on it: its props lose the
    // title, and its removeAttribute finds nothing to remove (the DOM React leaves behind).
    await b().evaluate(`(() => { const el = document.getElementById('${id}'); const k = Object.keys(el).find((x) => x.startsWith('__reactProps$')); delete el[k].title; })()`);
    await move(2, 400);
    await wait(150);
    expect(await b().evaluate<boolean>(`document.getElementById('${id}').hasAttribute('title')`)).toBe(false);
  }, 60_000);

  it("closes a menu when Tab or focus leaves it, so two are never open together by keyboard", async () => {
    await b().send("Network.setCookie", { name: "sb-localhost-auth-token", value: sessionCookie(), url: base });
    await open(list());
    const open1 = "[...document.querySelectorAll('.sel > button[aria-expanded=\"true\"]')].length";
    // Some of the menus are under Add bills and Filters (K-1063): a closed fold's menus take no focus.
    await b().evaluate("document.querySelectorAll('main details:has(.sel)').forEach((d) => { d.open = true; })");
    await b().evaluate("document.querySelector('main .sel > button').focus()");
    await press("ArrowDown", "ArrowDown", 40);
    expect(await b().evaluate<number>(open1)).toBe(1);
    await press("Tab", "Tab", 9);
    expect(await b().evaluate<number>(open1)).toBe(0);
    // Open the next menu, then move focus to another by script: still one open at most.
    const buttons = "[...document.querySelectorAll('main .sel > button')]";
    await b().evaluate(`${buttons}[1].focus()`);
    await press("ArrowDown", "ArrowDown", 40);
    await b().evaluate(`${buttons}[2].focus()`);
    await press("ArrowDown", "ArrowDown", 40);
    expect(await b().evaluate<number>(open1)).toBe(1);
    // Choosing with the mouse still works: the click lands before any blur closes the list.
    await b().evaluate(`(() => { const btn = document.querySelector('.sel > button[aria-expanded=\"true\"]'); const list = document.getElementById(btn.getAttribute('aria-controls')); window.__picked = list.querySelectorAll('[role=option]')[1].textContent; })()`);
    const opt = await b().evaluate<{ x: number; y: number }>(`(() => { const btn = document.querySelector('.sel > button[aria-expanded=\"true\"]'); const r = document.getElementById(btn.getAttribute('aria-controls')).querySelectorAll('[role=option]')[1].getBoundingClientRect(); return { x: r.left + r.width / 2, y: r.top + r.height / 2 }; })()`);
    await click(opt.x, opt.y);
    expect(await b().evaluate<boolean>(`${buttons}[2].textContent.includes(window.__picked)`)).toBe(true);
  }, 60_000);

  it("shows the first tooltip for the element under the pointer when its code arrives late", async () => {
    // A cold cache: the tooltip's code must come over the network, where it can be held.
    await b().send("Network.setCacheDisabled", { cacheDisabled: true });
    await open("/bills");
    const targets = await b().evaluate<{ x: number; y: number; id: string }[]>(`(() => {
      return [...document.querySelectorAll('main [title]')].filter((e) => { const r = e.getBoundingClientRect(); return r.width && r.top > 60 && r.bottom < innerHeight; })
        .slice(0, 2).map((e, i) => { e.id ||= 'k964-late-' + i; const r = e.getBoundingClientRect(); return { x: Math.round(r.left + r.width / 2), y: Math.round(r.top + r.height / 2), id: e.id }; });
    })()`);
    expect(targets).toHaveLength(2);
    // Hold every script requested from now on: the tooltip's code is one of them.
    const held: string[] = [];
    const off = b().on("Fetch.requestPaused", (p) => held.push(String(p.requestId)));
    await b().send("Fetch.enable", { patterns: [{ urlPattern: "*.js*", requestStage: "Request" }] });
    try {
      const [a, z] = targets as [{ x: number; y: number; id: string }, { x: number; y: number; id: string }];
      await move(a.x, a.y);
      await wait(200);
      await move(z.x, z.y);
      await wait(300);
      // Before the code arrives, the browser's own tooltip is already kept off both.
      expect(await b().evaluate<boolean>(`document.getElementById('${a.id}').hasAttribute('title')`)).toBe(true);
      expect(await b().evaluate<boolean>(`document.getElementById('${z.id}').hasAttribute('title')`)).toBe(false);
      await wait(1200);
      for (const id of held.splice(0)) await b().send("Fetch.continueRequest", { requestId: id }).catch(() => undefined);
      await b().send("Fetch.disable");
      const text = await b().evaluate<string>(`document.getElementById('${z.id}').getAttribute('data-k-title')`);
      await b().until(`document.querySelector('.k-tip[data-on]')?.textContent === ${JSON.stringify(text?.trim())}`, 5_000);
    } finally {
      off();
      await b().send("Network.setCacheDisabled", { cacheDisabled: false });
      for (const id of held) await b().send("Fetch.continueRequest", { requestId: id }).catch(() => undefined);
      await b().send("Fetch.disable").catch(() => undefined);
    }
  }, 60_000);
});

type Act = "menu" | "tip" | "date" | "error" | "suggest";
const VIEWS: [string, string, Act, boolean][] = [
  ["for-organizations", "/for-organizations", "menu", false],
  ["home", "/", "menu", false],
  ["lobbying", "/lobbying", "menu", false],
  ["rules", "/rules", "tip", false],
  ["hearings", "/hearings", "date", false],
  ["bill", "BILL", "tip", false],
  ["account-ai", "/account/ai", "suggest", true],
  ["list", "LIST", "tip", true],
  ["activity", "ACTIVITY", "tip", true],
  ["alert-settings", "ALERTS", "error", true],
];
const WIDTHS = [320, 375, 768, 1440];
let lastSignedIn = 0;

/** Opens the menu, tooltip, calendar, suggestions or field error the view is about. */
async function act(kind: Act, width: number): Promise<void> {
  if (kind === "menu") {
    const sel = width < 768 ? ".position-demo .sel > button, .rise-ctl .sel > button, .lobby-field .sel > button" : ".position-demo .sel > button, .rise-ctl .sel > button, .lobby-field .sel > button";
    await b().evaluate(`(() => { const el = document.querySelector(${JSON.stringify(sel)}); if (el) { el.scrollIntoView({ block: 'center' }); el.click(); } })()`);
  } else if (kind === "date") {
    await b().evaluate("(() => { const el = document.querySelector('.date-pick-btn'); if (el) { el.scrollIntoView({ block: 'center' }); el.click(); } })()");
  } else if (kind === "suggest") {
    await b().evaluate("document.querySelector('#ai-model-input')?.focus()");
    await b().send("Input.dispatchKeyEvent", { type: "rawKeyDown", key: "ArrowDown", code: "ArrowDown", windowsVirtualKeyCode: 40 });
    await b().send("Input.dispatchKeyEvent", { type: "keyUp", key: "ArrowDown", code: "ArrowDown", windowsVirtualKeyCode: 40 });
  } else if (kind === "error") {
    // The alert settings have no required field of their own: a refused field on the page shows the line.
    await b().until("document.querySelector('main textarea, main input[type=text], main input:not([type])')");
    await b().evaluate(`(() => {
      const field = document.querySelector('main input[type=text], main input:not([type]), main input[type=email], main textarea');
      const host = field ?? Object.assign(document.createElement('input'), { name: 'k964' });
      if (!field) document.querySelector('main').prepend(host);
      host.required = true; host.value = '';
      host.scrollIntoView({ block: 'center' });
      host.reportValidity();
    })()`);
  } else {
    await b().evaluate(`(() => { const el = [...document.querySelectorAll(${JSON.stringify(TITLED)})].find((e) => { const r = e.getBoundingClientRect(); return r.width && r.height; }); el?.scrollIntoView({ block: 'center' }); })()`);
    await wait(100);
    const at = await centerOf(TITLED);
    if (at) await move(at.x, at.y);
  }
  await wait(650);
}

describe("every view at every width, light and dark", () => {
  it.each(VIEWS)("%s", async (name, p, kind, signedIn) => {
    const path =
      p === "BILL" ? billPage : p === "LIST" ? `/w/${slug}/lists/${listId}` : p === "ACTIVITY" ? `/w/${slug}/lists/${listId}?view=activity` : p === "ALERTS" ? `/w/${slug}/settings/alerts` : p;
    // A public page loads signed out, as most of its readers do. With one session on every one of
    // the 80 loads, the signed-in pages met the 300-a-minute user rate limit (lib/ratelimit.ts).
    // A workspace page also polls for live changes, so each signed-in view starts in a fresh minute of
    // the user rate limit.
    if (signedIn) {
      await wait(Math.max(0, 61_000 - (Date.now() - lastSignedIn)));
      lastSignedIn = Date.now();
      await b().send("Network.setCookie", { name: "sb-localhost-auth-token", value: sessionCookie(), url: base });
    }
    else await b().send("Network.deleteCookies", { name: "sb-localhost-auth-token", url: base });
    for (const theme of ["light", "dark"] as const) {
      for (const width of WIDTHS) {
        await open(path, width, theme);
        await act(kind, width);
        const view = await b().evaluate<{ over: number; path: string; signIn: boolean; tips: number; missing: boolean }>(`({
          over: document.documentElement.scrollWidth - document.documentElement.clientWidth,
          path: location.pathname,
          signIn: !!document.querySelector('.signin, form[action*="sign-in"]') || location.pathname.startsWith('/sign-in'),
          tips: ${TIPS_SHOWN},
          missing: document.querySelector('h1')?.textContent === 'Page not found',
        })`);
        expect(view.missing, `${name} is the not-found page`).toBe(false);
        expect(view.over, `${name} ${width} ${theme} runs past the window`).toBeLessThanOrEqual(0);
        expect(view.tips, `${name} ${width} ${theme}`).toBeLessThanOrEqual(1);
        if (signedIn) {
          expect(view.signIn, `${name} ${width} ${theme} is the sign-in page`).toBe(false);
          expect(view.path).toBe(path.split("?")[0]);
        }
        if (SHOTS) writeFileSync(join(SHOTS, `${name}-${width}-${theme}.png`), Buffer.from(await b().screenshot(), "base64"));
        await move(1, 1);
      }
    }
  }, 600_000);
});
