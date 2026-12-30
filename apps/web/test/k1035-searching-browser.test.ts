// K-1035 (decision 0906) in a real browser, from a production build: every filter form shows the shared
// searching state, /connections opens on a full map, the side panel's rows, and a picker that opens
// upward sits against its field once it has settled.
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { DASHBOARD_DB } from "./dashboards-setup";
import { launch, type Browser } from "./k433-chrome";
import { startNext, type NextServer } from "./k433-next";

const host = process.env.KESTREL_DB_HOST ?? "localhost";
const url = (role: string) => `postgres://${role}:${role}@${host}:5432/${DASHBOARD_DB}`;
const SHOT_DIR = join(process.env.HOME ?? "/tmp", "kestrel-runs", "k1035-shots");

const J = "ocd-jurisdiction/test:k1035/government";
let server: NextServer;
let browser: Browser;
let hr1 = "";
let crowded = "";

async function seed(c: Client) {
  const one = async (sql: string, params: unknown[]) => (await c.query<{ id: string }>(sql, params)).rows[0]!.id;
  await c.query("insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name) values ($1, 'city', 'Union', 'zv', 'America/New_York', 'Union Congress')", [J]);
  await c.query(
    `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats) values
      ('k1035-lower', $1, 'lower', 'House of Representatives', 'Representative', 435), ('k1035-upper', $1, 'upper', 'Senate', 'Senator', 100)`,
    [J],
  );
  const session = await one(
    "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date) values ($1, '119', '119th Congress', 'biennium', true, '2025-01-03') returning id",
    [J],
  );
  const bill = (n: number, title: string) => one(
    `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title, stage, introduced_on, last_action_on, content_hash, changed_at)
     values ($1, $2, 'k1035-lower', 'HB', $3, 'HB ' || $3::int, $4, 'enacted', '2025-05-20', '2025-07-04', '\\x00', now()) returning id`,
    [J, session, n, title],
  );
  hr1 = await bill(1, "One Big Beautiful Bill Act");
  crowded = await bill(2, "Making appropriations for the fiscal year");
  const people = new Map<string, string>();
  const vote = async (b: string, chamber: string, on: string, kind: string, breakers: [string, string, string][], loyal = 30) => {
    const v = await one(
      `insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion, motion_kind, threshold, record_kind, result, reported_counts, counts_match, source_key)
       values ($1, $2, $3, $4, $5, $5, 'majority_voting', 'roll_call', 'pass', '{"aye": 50, "nay": 50}', true, 'k1035-' || gen_random_uuid()) returning id`,
      [session, chamber, b, on, kind],
    );
    const cast = async (name: string, party: string, position: string, district: string) => {
      const [given, family] = name.split(" ") as [string, string];
      const id = people.get(name) ?? await one("insert into core.people (full_name, sort_name) values ($1, $2) returning id", [name, `${family}, ${given}`]);
      people.set(name, id);
      await c.query("insert into core.vote_casts (vote_id, person_id, name_raw, position, party_at_vote, district_at_vote) values ($1, $2, $3, $4, $5, $6)", [v, id, name, position, party, district]);
    };
    for (let i = 0; i < loyal; i++) {
      await cast(`${chamber.slice(6)}R Loyal${i}`, "Republican", "aye", String(i));
      await cast(`${chamber.slice(6)}D Loyal${i}`, "Democratic", "nay", String(i));
    }
    for (const [name, party, district] of breakers) await cast(name, party, party === "Republican" ? "nay" : "aye", district);
  };
  // The bill /connections opens on: the newest is related to five bills, too faintly for the map; the
  // next has six the map draws.
  await c.query("set session_replication_role = replica");
  const near: string[] = [];
  for (let i = 0; i < 6; i++) near.push(await bill(20 + i, ["Water storage grants", "Drought relief fund", "River basin planning", "Well permit reform", "Irrigation upgrades", "Reservoir safety"][i]!));
  for (const [n, title, day, similarity] of [[10, "Faint matches only", "2999-02-02", 0.3], [11, "Statewide water supply act", "2999-02-01", 0.8]] as const) {
    const b = await bill(n, title);
    await c.query("update core.bills set last_action_on = $2 where id = $1", [b, day]);
    const who = await one("insert into core.people (full_name, sort_name) values ($1, $1) returning id", [`Sponsor ${n}`]);
    await c.query("insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal) values ($1, $2, 'x', 'primary', 1)", [b, who]);
    await c.query("insert into core.statute_bill_links (jurisdiction_id, cite, kind, bill_id, version_id, section_id) values ($1, 'Test 1', 'amends', $2, uuid_v7(), uuid_v7())", [J, b]);
    for (const [i, other] of near.entries()) {
      await c.query("insert into core.related_bills (bill_id, related_bill_id, same_jurisdiction, rank, similarity, version_id, related_version_id, method) values ($1, $2, true, $3, $4, uuid_v7(), uuid_v7(), 'k1035')", [b, other, i + 1, similarity]);
    }
  }
  await c.query("set session_replication_role = origin");
  // Statutes offers its legislatures once a code is loaded.
  await c.query(
    `insert into core.statute_codes (abbr, name, short, prefix, jurisdiction_id, source, time_zone, home_url, slug_prefix, section_count, loaded_at)
     values ('zv', 'Union Code', 'UC', 'UC', $1, 'k1035', 'America/New_York', 'https://example.gov', 'uc', 1, now())`,
    [J],
  );
  await c.query(
    `insert into core.rule_codes (code, jurisdiction_id, name, short, source, time_zone, home_url, section_count, loaded_at)
     values ('k1035', $1, 'Union Administrative Code', 'UAC', 'wa_wac', 'America/New_York', 'https://example.gov', 1, now())`,
    [J],
  );
  const R = "Republican", D = "Democratic";
  await vote(hr1, "k1035-lower", "2025-05-22", "passage", [["Thomas Massie", R, "KY-4"], ["Warren Davidson", R, "OH-8"]]);
  await vote(hr1, "k1035-upper", "2025-07-01", "passage", [["Susan Collins", R, "ME"], ["Rand Paul", R, "KY"], ["Thom Tillis", R, "NC"]]);
  await vote(hr1, "k1035-lower", "2025-07-03", "concurrence", [["Thomas Massie", R, "KY-4"], ["Brian Fitzpatrick", R, "PA-1"]]);
  for (let i = 0; i < 44; i++) await vote(hr1, "k1035-upper", "2025-06-30", i < 13 ? "amendment" : "procedural", [], 0);
  const names = (side: string, n: number, party: string): [string, string, string][] =>
    Array.from({ length: n }, (_, i) => [`${side} ${["Abernathy", "Bergstrom", "Castellanos", "Donovan", "Eastwood", "Fitzgerald", "Galloway", "Hutchinson", "Ingram", "Jefferson"][i]!}`, party, String(i + 1)]);
  await vote(crowded, "k1035-lower", "2025-03-04", "passage", [...names("Dana", 10, R), ...names("Marcus", 10, D)]);
  await vote(crowded, "k1035-upper", "2025-03-09", "passage", [...names("Helen", 4, R), ...names("Owen", 9, D)]);
}

// The picker's two answers, canned. `window.__wait` is how long each takes, in milliseconds.
const CANNED = `(() => {
  const real = window.fetch;
  window.__asked = [];
  window.__wait = { search: 60, rules: 30 };
  const id = (n) => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");
  const items = (q) => q.startsWith("zzz") || window.__few ? [] : [
    { kind: "bills", id: id(1), title: "Solar consumer protections", number: "WA HB 1001", context: "Washington, 2025-26", href: "/bills/x", exact: false },
    { kind: "legislators", id: id(2), title: "Solara Whitfield", context: "Representative, District 9", suffix: "(D-9)", href: "/people/x" },
    { kind: "statutes", id: id(3), title: "Solar energy systems", number: "19.95.010", context: "Revised Code of Washington", href: "/law/x" },
    { kind: "committees", id: id(4), title: "Solar and Energy", context: "Washington House", href: "/committees/x" },
  ];
  window.fetch = (input, init) => {
    const u = new URL(typeof input === "string" ? input : input.url, location.href);
    const q = u.searchParams.get("q");
    const kind = u.pathname === "/api/search" ? "search" : u.pathname === "/api/connections" && q ? "rules" : null;
    if (!kind) return real(input, init);
    window.__asked.push([kind, q, Math.round(performance.now())]);
    return new Promise((resolve, reject) => {
      const t = setTimeout(() => {
        const body = kind === "search" ? { q, groups: [{ kind: "bills", label: "Bills", items: items(q) }] }
          : { picks: q.startsWith("zzz") ? [] : [{ kind: "rule", id: id(9), label: "Solar siting rules " + q, context: "Department of Commerce" }] };
        resolve(new Response(JSON.stringify(body), { status: window.__fail === kind ? 500 : 200, headers: { "content-type": "application/json" } }));
      }, window.__wait[kind]);
      init?.signal?.addEventListener("abort", () => { clearTimeout(t); reject(new DOMException("aborted", "AbortError")); });
    });
  };
})();`;

// Page loads the router asks for, held back by `window.__slow` milliseconds. With `window.__quick` set, the
// server's answer is kept for the tab and given again 40 ms after the same page is next asked for.
const HELD = `(() => {
  const real = window.fetch;
  window.__slow = 0;
  window.fetch = (input, init) => {
    const u = String(typeof input === "string" ? input : input.url ?? input);
    if (!u.includes("_rsc=")) return real(input, init);
    if (window.__quick) {
      const key = "k1035:" + u;
      const kept = JSON.parse(sessionStorage.getItem(key) ?? "null");
      if (kept) {
        const again = new Response(kept.body, { status: 200, headers: kept.headers });
        Object.defineProperty(again, "url", { value: kept.url });
        return new Promise((r) => setTimeout(() => r(again), 40));
      }
      return real(input, init).then((res) => {
        const headers = [...res.headers].filter(([k]) => k !== "content-encoding" && k !== "content-length");
        if (res.ok && !res.redirected) res.clone().text().then((body) => sessionStorage.setItem(key, JSON.stringify({ body, headers, url: res.url })));
        return res;
      });
    }
    if (!window.__slow) return real(input, init);
    return new Promise((r) => setTimeout(r, window.__slow)).then(() => real(input, init));
  };
})();`;

const open = async (address: string, width: number, theme: "light" | "dark" = "light", reduceMotion = false) => {
  await browser.open(`${server.base}${address}`, { width, theme, reduceMotion });
  await browser.send("Emulation.setDeviceMetricsOverride", { width, height: 900, deviceScaleFactor: 1, mobile: false });
  await browser.until("document.querySelector('.conn-explorer')");
};
const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));
const shoot = async (name: string) => writeFileSync(join(SHOT_DIR, `${name}.png`), Buffer.from(await browser.screenshot(), "base64"));
const type = async (text: string) => {
  for (const ch of text) await browser.send("Input.insertText", { text: ch });
};
const hover = (x: number, y: number) => browser.send("Input.dispatchMouseEvent", { type: "mouseMoved", x, y });
type Row = { top: number; left: number; height: number; name: number; text: string; on: boolean };
const rows = () => browser.evaluate<Row[]>(`[...document.querySelectorAll(".conn-suggest:not([data-closing]) .conn-opt")].map((r) => {
  const b = r.getBoundingClientRect();
  return { top: b.top, left: b.left, height: b.height, name: r.querySelector(".conn-opt-label").getBoundingClientRect().left, text: r.querySelector(".conn-opt-label").firstChild.textContent, on: r.getAttribute("aria-selected") === "true" };
})`);
const focusTo = () => browser.evaluate("document.querySelector('#conn-to').focus()");

beforeAll(async () => {
  mkdirSync(SHOT_DIR, { recursive: true });
  const c = new Client({ connectionString: url("kestrel") });
  await c.connect();
  try {
    await seed(c);
  } finally {
    await c.end();
  }
  server = await startNext(url("kestrel_web"), url("kestrel_billing"));
  browser = await launch();
  await browser.send("Page.addScriptToEvaluateOnNewDocument", { source: CANNED });
  await browser.send("Page.addScriptToEvaluateOnNewDocument", { source: HELD });
}, 900_000);

afterAll(() => {
  browser?.close();
  server?.stop();
});

const PAGES: { name: string; path: string; q: string }[] = [
  { name: "lobbying", path: "/lobbying", q: "#lobby-q" },
  { name: "bills", path: "/bills", q: ".bill-search input[name=q]" },
  { name: "floor-votes", path: "/votes", q: ".bill-search input[name=q]" },
  { name: "hearings", path: "/hearings", q: ".bill-search input[name=q]" },
  { name: "people", path: "/people", q: "#q" },
  { name: "rules", path: "/rules?state=zv", q: "#rules-title" },
  { name: "statutes", path: "/statutes", q: "#statutes-q" },
  { name: "rules-all", path: "/rules", q: "#rules-title" },
  { name: "orders", path: "/executive-orders", q: ".bill-search input[name=q]" },
];

const openList = async (path: string, width: number, theme: "light" | "dark", reduceMotion = false) => {
  await browser.open(`${server.base}${path}`, { width, theme, reduceMotion });
  await browser.send("Emulation.setDeviceMetricsOverride", { width, height: 900, deviceScaleFactor: 1, mobile: false });
  await browser.until("document.querySelector('.list-panel') && document.querySelector('.sel:not(.sel-static) > button')");
};
/** Watches every frame: what is said, how long until something shows, and whether the form or the list moves. */
const WATCH = `(() => {
  const at = () => [".list-panel", ".list-head", "footer"].map((s) => { const e = document.querySelector(s); return e ? Math.round(e.getBoundingClientRect().top + scrollY) : 0; }).join();
  const w = window.__seen = { said: 0, busy: 0, since: 0, sign: null, dim: null, moved: false, fresh: false, from: performance.now(), at: at(), on: true };
  let was = "";
  const step = () => {
    if (!w.on) return;
    const now = performance.now() - w.from;
    const p = document.querySelector(".list-panel");
    const busy = p.getAttribute("aria-busy") === "true";
    if (busy) { w.since = w.since || now; w.busy = Math.max(w.busy, now - w.since, 1); } else w.since = 0;
    const words = [...document.querySelectorAll("[role=status]")].map((e) => e.textContent).filter((t) => t === "Searching.").join();
    if (words && words !== was) w.said += 1;
    was = words;
    if (w.sign === null && document.querySelector(".list-searching")) w.sign = now;
    if (w.dim === null && Number(getComputedStyle(p).opacity) < 0.99) w.dim = now;
    if (busy && at() !== w.at) w.moved = true;
    if (p.hasAttribute("data-fresh")) w.fresh = true;
    requestAnimationFrame(step);
  };
  requestAnimationFrame(step);
})()`;
type Seen = { said: number; busy: number; sign: number | null; dim: number | null; moved: boolean; fresh: boolean };
const SIGN_AT = "(() => { const r = document.querySelector('.list-searching').getBoundingClientRect(); return { x: r.left + r.width / 2, y: r.top + r.height / 2 }; })()";
const inside = async (selector: string) => {
  const p = await browser.evaluate<{ x: number; y: number }>(SIGN_AT);
  const r = await browser.evaluate<{ l: number; t: number; r: number; b: number }>(`(() => { const r = document.querySelector(${JSON.stringify(selector)}).getBoundingClientRect(); return { l: r.left, t: r.top, r: r.right, b: r.bottom }; })()`);
  return p.x > r.l && p.x < r.r && p.y > r.t && p.y < r.b;
};
const ask = async (q: string, words: string) => {
  await browser.evaluate(`document.querySelector(${JSON.stringify(q)}).focus()`);
  await type(words);
  await browser.evaluate(`document.querySelector(${JSON.stringify(q)}).form.requestSubmit()`);
};

describe("K-1035 the searching state of every list", () => {
  for (const { name, path, q } of PAGES) {
    it(`shows in the field on ${name}, moves nothing, and is said once`, async () => {
      for (const theme of ["light", "dark"] as const) {
        for (const width of [320, 375, 768, 1440]) {
          const at = `${name} ${width} ${theme}`;
          await openList(path, width, theme);
          await browser.evaluate("window.__slow = 700");
          await browser.evaluate(WATCH);
          await ask(q, "water");
          await browser.until("document.querySelector('.list-searching')");
          await wait(260);
          expect(await inside(q), at).toBe(true);
          expect(await browser.evaluate("Number(getComputedStyle(document.querySelector('.list-panel')).opacity)"), at).toBeCloseTo(0.55, 2);
          expect(await browser.evaluate("document.documentElement.scrollWidth <= innerWidth"), at).toBe(true);
          await shoot(`${name}-searching-${width}-${theme}`);
          await browser.until("!document.querySelector('.list-searching') && !document.querySelector('.list-panel[aria-busy]')");
          await wait(60);
          const seen = await browser.evaluate<Seen>("(window.__seen.on = false, window.__seen)");
          expect([seen.said, seen.moved, seen.fresh], at).toEqual([1, false, true]);
          expect(seen.sign!, at).toBeGreaterThanOrEqual(150);
          expect(seen.dim!, at).toBeGreaterThanOrEqual(140);
          if (width === 1440 || width === 375) {
            await wait(350);
            await shoot(`${name}-after-${width}-${theme}`);
          }
        }
      }
    }, 120_000);
  }

  it("shows beside the filter that was changed", async () => {
    for (const [path, pick, group] of [
      ["/bills", ".filter-fields .field .seg > a:not([aria-current])", ".field"],
      ["/people", ".filter-row .seg > a:not([aria-current])", ".filter-row"],
    ] as const) {
      await openList(path, 1440, "light");
      await browser.evaluate(`document.querySelector(${JSON.stringify(pick)}).scrollIntoView({ block: "center" })`);
      await browser.evaluate("window.__slow = 900");
      await browser.evaluate(`(window.__group = document.querySelector(${JSON.stringify(pick)}).closest(${JSON.stringify(group)}), document.querySelector(${JSON.stringify(pick)}).click())`);
      await browser.until("document.querySelector('.list-searching')");
      await wait(200);
      const near = await browser.evaluate<boolean>(`(() => {
        const s = document.querySelector('.list-searching').getBoundingClientRect(), g = window.__group.getBoundingClientRect();
        const over = [...window.__group.querySelectorAll('a, button')].some((e) => { const r = e.getBoundingClientRect(); return s.left < r.right && s.right > r.left && s.top < r.bottom && s.bottom > r.top; });
        return s.top >= g.top - 2 && s.bottom <= g.bottom + 2 && !over;
      })()`);
      await shoot(`filter-${path.slice(1)}-1440-light`);
      expect(near, path).toBe(true);
    }
  });

  /** The label of the filter the sign stands beside, or "field" inside the search field. */
  const beside = () => browser.evaluate<string>(`(() => {
    const s = document.querySelector('.list-searching')?.getBoundingClientRect();
    if (!s) return "none";
    const y = s.top + s.height / 2;
    const inside = (r) => s.left >= r.left && s.right <= r.right && y > r.top && y < r.bottom;
    if ([...document.querySelectorAll('.bill-search input, .filter-row input')].some((i) => inside(i.getBoundingClientRect()))) return "field";
    const g = [...document.querySelectorAll('.field')].find((f) => inside(f.getBoundingClientRect()));
    return g?.querySelector('.label, .label-inline')?.textContent ?? "elsewhere";
  })()`);
  const FIELD = (label: string) => `[...document.querySelectorAll('.field')].find((f) => f.querySelector('.label, .label-inline')?.textContent === ${JSON.stringify(label)})`;
  const press = async (expression: string) => {
    const p = await browser.evaluate<{ x: number; y: number }>(`(() => { const e = ${expression}; const at = e.getBoundingClientRect();
      if (at.top < 0 || at.bottom > innerHeight) e.scrollIntoView({ block: "center", behavior: "instant" });
      const r = e.getBoundingClientRect(); return { x: r.left + Math.min(30, r.width / 2), y: r.top + r.height / 2 }; })()`);
    await browser.send("Input.dispatchMouseEvent", { type: "mouseMoved", x: p.x, y: p.y });
    for (const kind of ["mousePressed", "mouseReleased"]) await browser.send("Input.dispatchMouseEvent", { type: kind, x: p.x, y: p.y, button: "left", clickCount: 1 });
  };
  const pick = async (label: string) => {
    await press(`${FIELD(label)}.querySelector('.sel > button')`);
    await browser.until(`${FIELD(label)}.querySelector('[role=option]')`);
    await wait(200);
    await press(`${FIELD(label)}.querySelectorAll('[role=option]')[1]`);
  };

  it("stays by a menu whose option was clicked, and follows the next filter, not a menu merely opened", async () => {
    await openList("/bills", 1440, "light");
    await browser.evaluate("window.__slow = 4000");
    // Stage takes several choices, so its list stays open, over its own label.
    await pick("Stage");
    await browser.until("document.querySelector('.list-searching')");
    await wait(200);
    expect(await beside()).toBe("field");
    await shoot("filter-menu-open-1440-light");
    await browser.send("Input.dispatchKeyEvent", { type: "keyDown", key: "Escape", code: "Escape", windowsVirtualKeyCode: 27 });
    await wait(300);
    await press(`${FIELD("Chamber")}.querySelector('.seg > a:not([aria-current])')`);
    await wait(200);
    expect(await beside()).toBe("Chamber");
    await shoot("filter-second-1440-light");
    // Opening a menu loads nothing, so the sign stays.
    await press(`${FIELD("Topic")}.querySelector('.sel > button')`);
    await wait(300);
    expect(await browser.evaluate(`!!${FIELD("Topic")}.querySelector('[role=option]')`)).toBe(true);
    expect(await browser.evaluate("!!document.querySelector('.list-searching')")).toBe(true);
    expect(await beside()).toBe("Chamber");
  }, 60_000);

  it("moves to the newest filter while the first is still loading", async () => {
    await openList("/hearings", 1440, "light");
    await browser.evaluate("window.__slow = 5000");
    await press(`${FIELD("Bills on the agenda")}.querySelector('.seg > a:not([aria-current])')`);
    await browser.until("document.querySelector('.list-searching')");
    await wait(150);
    expect(await beside()).toBe("Bills on the agenda");
    await press(`${FIELD("Chamber")}.querySelector('.seg > a:not([aria-current])')`);
    await wait(200);
    expect(await beside()).toBe("Chamber");
  }, 60_000);

  it("stays by a menu on every form that has one", async () => {
    for (const [path, label] of [["/votes", "Result"], ["/hearings", "Status"], ["/executive-orders", "Status"], ["/rules?state=zv", "Stage"]] as const) {
      await openList(path, 1440, "light");
      if (await browser.evaluate(`${FIELD(label)}.querySelectorAll('.sel').length`) === 0) throw new Error(`${path} has no ${label} menu`);
      await browser.evaluate("window.__slow = 1500");
      await pick(label);
      await browser.until("document.querySelector('.list-searching')");
      await wait(150);
      expect(await beside(), path).toBe(label);
    }
  }, 60_000);

  it("stays by a date that loads as the reader leaves it for another control", async () => {
    await openList("/executive-orders", 1440, "light");
    await browser.evaluate("window.__slow = 1500");
    await browser.evaluate(`(() => {
      const i = document.querySelector("#eo-from");
      i.focus();
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(i, "2025-03-04");
      i.dispatchEvent(new Event("input", { bubbles: true }));
    })()`);
    await press('document.querySelector("#eo-to")');
    await browser.until("document.querySelector('.list-searching')");
    await wait(150);
    expect(await beside()).toBe("Signed from");
  }, 60_000);

  it("never covers or moves the words in the field", async () => {
    type Node = { nodeName: string; backendNodeId: number; attributes?: string[]; children?: Node[]; shadowRoots?: Node[] };
    /** The box the browser lays the field's words out in: the innermost box of the input's own tree. */
    const words = async (q: string) => {
      const { root } = await browser.send<{ root: { nodeId: number } }>("DOM.getDocument", { depth: 0 });
      const { nodeId } = await browser.send<{ nodeId: number }>("DOM.querySelector", { nodeId: root.nodeId, selector: q });
      const { node } = await browser.send<{ node: Node }>("DOM.describeNode", { nodeId, depth: -1, pierce: true });
      const leaves = (n: Node): Node[] => {
        const divs = [...(n.children ?? []), ...(n.shadowRoots ?? [])].filter((k) => k.nodeName !== "#text");
        return divs.length ? divs.flatMap(leaves) : [n];
      };
      const editor = leaves(node).find((n) => !n.attributes?.some((a) => /clear|cancel|placeholder/.test(a)))!;
      const { model } = await browser.send<{ model: { content: number[] } }>("DOM.getBoxModel", { backendNodeId: editor.backendNodeId });
      return { left: Math.round(model.content[0]!), right: Math.round(model.content[2]!) };
    };
    for (const { name, path, q } of PAGES) {
      for (const width of [320, 1440]) {
        const at = `${name} ${width}`;
        await openList(path, width, "light");
        await browser.evaluate(`document.querySelector(${JSON.stringify(q)}).scrollIntoView({ block: "center" })`);
        const empty = await words(q);
        await browser.evaluate("window.__slow = 1200");
        await ask(q, "irrigation districts and the water rights of every farm");
        const typed = await words(q);
        await browser.until("document.querySelector('.list-searching')");
        await wait(150);
        const during = await words(q);
        const sign = await browser.evaluate<number>("document.querySelector('.list-searching').getBoundingClientRect().left");
        expect([typed, during], at).toEqual([empty, empty]);
        expect(during.right, at).toBeLessThanOrEqual(sign);
        if (width === 320) await shoot(`${name}-long-search-320-light`);
      }
    }
  }, 120_000);

  it("shows nothing for an answer inside the wait", async () => {
    for (const reduce of [false, true]) {
      let fast: Seen | null = null;
      const tries: number[] = [];
      // A busy server can take longer than the wait every time, so its answer is kept and given again quickly.
      for (let i = 0; i < 12 && !fast; i++) {
        await openList("/people", 1440, "light", reduce);
        await browser.evaluate("window.__quick = true");
        await browser.evaluate(WATCH);
        await ask("#q", "water");
        await browser.until("document.querySelector('#directory-summary').textContent.includes('water') && !document.querySelector('.list-panel[aria-busy]')");
        await wait(200);
        const seen = await browser.evaluate<Seen>("(window.__seen.on = false, window.__seen)");
        if (seen.busy > 0 && seen.busy < 120) fast = seen;
        tries.push(Math.round(seen.busy));
      }
      expect(fast, `an answer inside the wait, reduced motion ${reduce}, took ${tries} ms`).not.toBeNull();
      expect([fast!.said, fast!.sign, fast!.dim, fast!.fresh]).toEqual([0, null, null, false]);
    }
  }, 60_000);

  it("shows a still ring under reduced motion", async () => {
    await openList("/people", 1440, "light", true);
    await browser.evaluate("window.__slow = 900");
    await ask("#q", "wa");
    await browser.until("document.querySelector('.list-searching .search-spinner')");
    expect(await browser.evaluate("[getComputedStyle(document.querySelector('.list-searching')).animationName, getComputedStyle(document.querySelector('.list-searching .search-spinner')).animationName]")).toEqual(["none", "none"]);
    expect(await browser.evaluate("Number(getComputedStyle(document.querySelector('.list-panel')).opacity)")).toBeCloseTo(0.55, 2);
    await shoot("people-still-ring-1440-light");
  });
});

describe("K-1035 /connections with no record", () => {
  it("opens on a full map of similar bills", async () => {
    for (const theme of ["light", "dark"] as const) {
      for (const width of [320, 375, 768, 1440]) {
        await open("/connections", width, theme, true);
        expect(await browser.evaluate("document.querySelector('.conn-ask[aria-current]')?.textContent")).toBe("What is like it?");
        expect(await browser.evaluate<number>("document.querySelectorAll('.conn-table tbody tr:not(.conn-group-row)').length")).toBeGreaterThanOrEqual(5);
        await wait(250);
        await shoot(`connections-open-${width}-${theme}`);
      }
    }
  }, 60_000);

  it("ends the two fields where the row below ends, and lays the side panel out in rows", async () => {
    for (const theme of ["light", "dark"] as const) {
      for (const width of [320, 375, 768, 1440]) {
        await open(`/connections?kind=bill&id=${hr1}&ask=crossed&view=web`, width, theme, true);
        const right = (s: string) => browser.evaluate<number>(`Math.round(document.querySelector(${JSON.stringify(s)}).getBoundingClientRect().right)`);
        const edge = await right(".conn-stage-row");
        expect(await right("#conn-to"), `${width}`).toBe(edge);
        const items = await browser.evaluate<string[][]>("[...document.querySelectorAll('.conn-inspector .conn-edge-group > ul > li')].map((li) => [...li.children].map((c) => c.innerText.replace(/\\s+/g, ' ')))");
        expect(items.find((r) => r[0] === "Susan Collins")).toEqual(["Susan Collins", "Nay on Senate passage, July 1, 2025 Roll call"]);
        expect(items.find((r) => r[0] === "Thomas Massie")).toEqual(["Thomas Massie", "Nay on House concurrence, July 3, 2025 Roll call", "Nay on House passage, May 22, 2025 Roll call"]);
        await wait(200);
        if (width < 1000) await browser.evaluate("document.querySelector('.conn-inspector').scrollIntoView({ block: 'end' })");
        await shoot(`panel-rows-${width}-${theme}`);
      }
    }
  }, 60_000);
});

describe("K-1035 a picker that opens upward", () => {
  const gap = () => browser.evaluate<number>("document.querySelector('#conn-to').getBoundingClientRect().top - [...document.querySelectorAll('.conn-opt')].at(-1).getBoundingClientRect().bottom");
  const start = async (theme: "light" | "dark" = "light", width = 1440) => {
    await open(`/connections?kind=bill&id=${hr1}`, width, theme);
    await browser.send("Emulation.setDeviceMetricsOverride", { width, height: width < 700 ? 560 : 440, deviceScaleFactor: 1, mobile: false });
    await focusTo();
  };
  // The canned rules answer alone is one short row; the search finds nothing for "zz".
  const FEW = "window.__few = true; window.__wait = { search: 700, rules: 100 }";

  it("sits against the field once settled", async () => {
    for (const theme of ["light", "dark"] as const) {
      for (const width of [375, 1440]) {
        await start(theme, width);
        await browser.evaluate(FEW);
        await type("sol");
        await browser.until("document.querySelectorAll('.conn-opt').length === 1 && !document.querySelector('.conn-field-end .search-spinner')");
        await wait(300);
        expect(await browser.evaluate("document.querySelector('.conn-suggest').hasAttribute('data-up')")).toBe(true);
        expect(await gap()).toBeLessThan(18);
        await shoot(`picker-up-${width}-${theme}`);
      }
    }
  });

  it("holds the row the pointer is on, and closes the gap when it leaves", async () => {
    await start();
    await browser.evaluate(FEW);
    await type("sol");
    await browser.until("document.querySelectorAll('.conn-opt').length === 1");
    await wait(300);
    const [row] = await rows();
    await hover(row!.left + 40, row!.top + 10);
    await browser.until("!document.querySelector('.conn-field-end .search-spinner')");
    await wait(300);
    expect((await rows())[0]!.top).toBe(row!.top);
    expect((await rows())[0]!.on).toBe(true);
    await hover(5, 5);
    await wait(300);
    expect(await gap()).toBeLessThan(18);
  });
});
