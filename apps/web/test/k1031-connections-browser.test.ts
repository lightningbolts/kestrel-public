// K-1031 (decision 0902) in a real browser, from a production build: H.R. 1's party breaks from both
// chambers on the map, a crowded bill at its quota, and the record picker: one highlight for the mouse
// and the arrow keys, the spinner, old rows kept while a newer search runs, and nothing on the page
// moving. The picker's answers are canned, so each arrives when the test says.
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { DASHBOARD_DB } from "./dashboards-setup";
import { launch, type Browser } from "./k433-chrome";
import { startNext, type NextServer } from "./k433-next";

const host = process.env.KESTREL_DB_HOST ?? "localhost";
const url = (role: string) => `postgres://${role}:${role}@${host}:5432/${DASHBOARD_DB}`;
const SHOT_DIR = join(process.env.HOME ?? "/tmp", "kestrel-runs", "k1031-shots");

const J = "ocd-jurisdiction/test:k1031/government";
let server: NextServer;
let browser: Browser;
let hr1 = "";
let crowded = "";

async function seed(c: Client) {
  const one = async (sql: string, params: unknown[]) => (await c.query<{ id: string }>(sql, params)).rows[0]!.id;
  await c.query("insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name) values ($1, 'city', 'Union', 'zu', 'America/New_York', 'Union Congress')", [J]);
  await c.query(
    `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats) values
      ('k1031-lower', $1, 'lower', 'House of Representatives', 'Representative', 435), ('k1031-upper', $1, 'upper', 'Senate', 'Senator', 100)`,
    [J],
  );
  const session = await one(
    "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date) values ($1, '119', '119th Congress', 'biennium', true, '2025-01-03') returning id",
    [J],
  );
  const bill = (n: number, title: string) => one(
    `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title, stage, introduced_on, last_action_on, content_hash, changed_at)
     values ($1, $2, 'k1031-lower', 'HB', $3, 'HB ' || $3::int, $4, 'enacted', '2025-05-20', '2025-07-04', '\\x00', now()) returning id`,
    [J, session, n, title],
  );
  hr1 = await bill(1, "One Big Beautiful Bill Act");
  crowded = await bill(2, "Making appropriations for the fiscal year");
  const people = new Map<string, string>();
  const vote = async (b: string, chamber: string, on: string, kind: string, breakers: [string, string, string][], loyal = 30) => {
    const v = await one(
      `insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion, motion_kind, threshold, record_kind, result, reported_counts, counts_match, source_key)
       values ($1, $2, $3, $4, $5, $5, 'majority_voting', 'roll_call', 'pass', '{"aye": 50, "nay": 50}', true, 'k1031-' || gen_random_uuid()) returning id`,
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
  const R = "Republican", D = "Democratic";
  await vote(hr1, "k1031-lower", "2025-05-22", "passage", [["Thomas Massie", R, "KY-4"], ["Warren Davidson", R, "OH-8"]]);
  await vote(hr1, "k1031-upper", "2025-07-01", "passage", [["Susan Collins", R, "ME"], ["Rand Paul", R, "KY"], ["Thom Tillis", R, "NC"]]);
  await vote(hr1, "k1031-lower", "2025-07-03", "concurrence", [["Thomas Massie", R, "KY-4"], ["Brian Fitzpatrick", R, "PA-1"]]);
  for (let i = 0; i < 44; i++) await vote(hr1, "k1031-upper", "2025-06-30", i < 13 ? "amendment" : "procedural", [], 0);
  const names = (side: string, n: number, party: string): [string, string, string][] =>
    Array.from({ length: n }, (_, i) => [`${side} ${["Abernathy", "Bergstrom", "Castellanos", "Donovan", "Eastwood", "Fitzgerald", "Galloway", "Hutchinson", "Ingram", "Jefferson"][i]!}`, party, String(i + 1)]);
  await vote(crowded, "k1031-lower", "2025-03-04", "passage", [...names("Dana", 10, R), ...names("Marcus", 10, D)]);
  await vote(crowded, "k1031-upper", "2025-03-09", "passage", [...names("Helen", 4, R), ...names("Owen", 9, D)]);
}

// The picker's two answers, canned. `window.__wait` is how long each takes, in milliseconds.
const CANNED = `(() => {
  const real = window.fetch;
  window.__asked = [];
  window.__wait = { search: 60, rules: 30 };
  const id = (n) => "00000000-0000-4000-8000-" + String(n).padStart(12, "0");
  const items = (q) => q.startsWith("zzz") ? [] : [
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

const open = async (address: string, width: number, theme: "light" | "dark" = "light", reduceMotion = false) => {
  await browser.open(`${server.base}${address}`, { width, theme, reduceMotion });
  await browser.send("Emulation.setDeviceMetricsOverride", { width, height: 900, deviceScaleFactor: 1, mobile: false });
  await browser.until("document.querySelector('.conn-explorer')");
};
const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));
const shoot = async (name: string) => writeFileSync(join(SHOT_DIR, `${name}.png`), Buffer.from(await browser.screenshot(), "base64"));
const press = async (key: string) => {
  await browser.send("Input.dispatchKeyEvent", { type: "rawKeyDown", key, code: key });
  await browser.send("Input.dispatchKeyEvent", { type: "keyUp", key, code: key });
};
const type = async (text: string) => {
  for (const ch of text) await browser.send("Input.insertText", { text: ch });
};
const hover = (x: number, y: number) => browser.send("Input.dispatchMouseEvent", { type: "mouseMoved", x, y });
type Row = { top: number; left: number; height: number; name: number; text: string; on: boolean };
const rows = () => browser.evaluate<Row[]>(`[...document.querySelectorAll(".conn-suggest:not([data-closing]) .conn-opt")].map((r) => {
  const b = r.getBoundingClientRect();
  return { top: b.top, left: b.left, height: b.height, name: r.querySelector(".conn-opt-label").getBoundingClientRect().left, text: r.querySelector(".conn-opt-label").firstChild.textContent, on: r.getAttribute("aria-selected") === "true" };
})`);
/** Where the highlight is drawn now, in the window, and how much of it shows. */
const shade = () => browser.evaluate<{ top: number; height: number; opacity: number }>(`(() => {
  const l = document.querySelector(".conn-suggest-list"); const s = getComputedStyle(l, "::before");
  return { top: l.getBoundingClientRect().top + new DOMMatrix(s.transform).m42, height: parseFloat(s.height), opacity: Number(s.opacity) };
})()`);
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
}, 900_000);

afterAll(() => {
  browser?.close();
  server?.stop();
});

describe("K-1031 party breaks on the map", () => {
  it("shows both chambers for H.R. 1, and lists everyone on a crowded bill in the table", async () => {
    await open(`/connections?kind=bill&id=${hr1}&ask=crossed&view=web`, 1440, "light", true);
    const text = await browser.evaluate<string>("document.querySelector('.conn-explorer').innerText");
    for (const name of ["Susan Collins", "Rand Paul", "Thom Tillis", "Thomas Massie", "Brian Fitzpatrick", "Warren Davidson"]) expect(text).toContain(name);
    expect(text).toContain("Nay on Senate passage");
    expect(text).toContain("Not on the map: 13 amendment votes and 31 procedural votes. See every vote on this bill");
    await open(`/connections?kind=bill&id=${crowded}&ask=crossed&view=table`, 1440, "light", true);
    expect(await browser.evaluate<string>("document.querySelector('.conn-table-count').textContent")).toBe("33 connections");
    expect(await browser.evaluate<string>("document.querySelector('.conn-under').innerText")).toContain("21 more legislators broke with their party. All are listed in the table.");
    for (const [name, id] of [["hr1", hr1], ["crowded", crowded]] as const) {
      for (const theme of ["light", "dark"] as const) {
        for (const width of [320, 375, 768, 1440]) {
          await open(`/connections?kind=bill&id=${id}&ask=crossed&view=web`, width, theme, true);
          await wait(250);
          expect(await browser.evaluate("document.documentElement.scrollWidth <= innerWidth"), `${name} ${width}`).toBe(true);
          await shoot(`after-map-${name}-${width}-${theme}`);
        }
      }
    }
  }, 120_000);
});

describe("K-1031 the record picker", () => {
  const boxes = () => browser.evaluate<number[]>("['#conn-to', '.conn-ask-row', '.conn-under'].map((s) => document.querySelector(s).getBoundingClientRect().top)");

  for (const width of [1440, 375]) {
    it(`slides one highlight by mouse and by keys, and moves nothing on the page, at ${width} px`, async () => {
      await open(`/connections?kind=bill&id=${hr1}`, width);
      const before = await boxes();
      await focusTo();
      await type("sol");
      await browser.until("document.querySelectorAll('.conn-opt').length === 5");
      await wait(250);
      const list = await rows();
      expect(new Set(list.map((r) => r.name)).size, "names start at one place").toBe(1);
      if (width === 375) for (const r of list) expect(r.height).toBeGreaterThanOrEqual(44);
      expect(await browser.evaluate("[...document.querySelectorAll('.conn-opt .hit')].map((e) => e.textContent).slice(0, 2)")).toEqual(["Sol", "Sol"]);
      await hover(list[0]!.left + 40, list[0]!.top + 10);
      await wait(300);
      expect(Math.abs((await shade()).top - list[0]!.top)).toBeLessThan(1);
      // On its way to a far row the highlight is between the two.
      await hover(list[4]!.left + 40, list[4]!.top + 10);
      await wait(70);
      const midway = await shade();
      expect(midway.opacity).toBe(1);
      expect(midway.top).toBeGreaterThan(list[0]!.top + 1);
      await wait(300);
      const there = await shade();
      expect(Math.abs(there.top - list[4]!.top)).toBeLessThan(1);
      expect(Math.abs(there.height - list[4]!.height)).toBeLessThan(1);
      await press("ArrowUp");
      await wait(300);
      expect((await rows()).findIndex((r) => r.on)).toBe(3);
      expect(Math.abs((await shade()).top - list[3]!.top)).toBeLessThan(1);
      expect(await boxes()).toEqual(before);
      expect(await browser.evaluate("document.documentElement.scrollWidth <= innerWidth")).toBe(true);
    });
  }

  it("asks both at once, shows a spinner and shimmer rows, then keeps the old rows for a newer search", async () => {
    await open(`/connections?kind=bill&id=${hr1}`, 1440);
    await browser.evaluate("window.__wait = { search: 500, rules: 900 }");
    await focusTo();
    await type("sol");
    await browser.until("document.querySelector('.search-shimmer') && document.querySelector('.conn-field-end .search-spinner')");
    await browser.until("document.querySelectorAll('.conn-opt').length === 4");
    const asked = await browser.evaluate<[string, string, number][]>("window.__asked");
    expect(asked.slice(-2).map((a) => a[0]).sort()).toEqual(["rules", "search"]);
    expect(Math.abs(asked.at(-1)![2] - asked.at(-2)![2])).toBeLessThan(20);
    // The pointer is on a row when the second answer comes: nothing it covers moves.
    const first = await rows();
    await hover(first[1]!.left + 40, first[1]!.top + 10);
    await browser.until("document.querySelectorAll('.conn-opt').length === 5");
    const second = await rows();
    expect(second.slice(0, 4).map((r) => [r.text, r.top])).toEqual(first.map((r) => [r.text, r.top]));
    expect(second[1]!.on).toBe(true);
    await browser.until("!document.querySelector('.conn-field-end .search-spinner')");
    // A newer search: at no frame is the list empty, and it is dimmed while it waits.
    await browser.evaluate(`window.__few = 99; window.__dim = false; window.__look = setInterval(() => {
      window.__few = Math.min(window.__few, document.querySelectorAll('.conn-opt').length);
      window.__dim ||= document.querySelector('.conn-suggest-list')?.getAttribute('aria-busy') === 'true';
    }, 10)`);
    await type("ar");
    await browser.until("window.__asked.at(-1)[1] === 'solar'");
    await browser.until("!document.querySelector('.conn-field-end .search-spinner')");
    expect(await browser.evaluate("(clearInterval(window.__look), [window.__few >= 4, window.__dim])")).toEqual([true, true]);
  });

  it("lets nobody choose a row of the older words, by mouse or by keys", async () => {
    await open(`/connections?kind=bill&id=${hr1}`, 1440);
    await focusTo();
    await type("sol");
    await browser.until("document.querySelectorAll('.conn-opt').length === 5 && !document.querySelector('.conn-field-end .search-spinner')");
    await press("ArrowDown");
    await browser.evaluate("window.__wait = { search: 1500, rules: 1500 }");
    await type("ar");
    await browser.until("window.__asked.at(-1)[1] === 'solar'");
    const old = await rows();
    expect(old).toHaveLength(5);
    expect(await browser.evaluate("document.querySelectorAll('.conn-opt[aria-disabled=true]').length")).toBe(5);
    await hover(old[1]!.left + 40, old[1]!.top + 10);
    await browser.evaluate("document.querySelectorAll('.conn-opt')[1].click()");
    await press("ArrowDown");
    await press("Enter");
    expect(await browser.evaluate("[document.querySelector('#conn-to').value, document.querySelectorAll('.conn-opt').length, document.querySelectorAll('.conn-opt[aria-selected=true]').length]")).toEqual(["solar", 5, 0]);
    // The answer to the typed words can be chosen, and Enter alone chooses none of it.
    await browser.until("!document.querySelector('.conn-field-end .search-spinner')");
    expect(await browser.evaluate("document.querySelectorAll('.conn-opt[aria-disabled]').length")).toBe(0);
    await press("Enter");
    expect(await browser.evaluate("document.querySelector('#conn-to').value")).toBe("solar");
    await press("ArrowDown");
    await press("Enter");
    expect(await browser.evaluate("document.querySelector('#conn-to').value")).toContain("WA HB 1001");
  });

  it("keeps the row an arrow key marks as it opens the list again", async () => {
    await open(`/connections?kind=bill&id=${hr1}`, 1440);
    for (const [key, at] of [["ArrowDown", 0], ["ArrowUp", 4]] as const) {
      await focusTo();
      if (at === 0) await type("sol");
      else await press("Escape");
      if (at === 0) await browser.until("document.querySelectorAll('.conn-opt').length === 5 && !document.querySelector('.conn-field-end .search-spinner')");
      await press("Escape");
      await browser.until("!document.querySelector('.conn-suggest')");
      await press(key);
      await wait(250);
      expect((await rows()).map((r) => r.on).indexOf(true), key).toBe(at);
    }
    await press("Enter");
    expect(await browser.evaluate("document.querySelector('#conn-to').value")).toBe("Solar siting rules sol");
  });

  it("keeps every row still when a list that opens upward gets its second answer", async () => {
    await open(`/connections?kind=bill&id=${hr1}`, 1440);
    await browser.send("Emulation.setDeviceMetricsOverride", { width: 1440, height: 420, deviceScaleFactor: 1, mobile: false });
    await browser.evaluate("window.__wait = { search: 1200, rules: 100 }");
    await focusTo();
    await type("sol");
    await browser.until("document.querySelectorAll('.conn-opt').length === 1");
    expect(await browser.evaluate("document.querySelector('.conn-suggest').hasAttribute('data-up')")).toBe(true);
    await wait(250);
    const [first] = await rows();
    // The header that stays on screen covers none of it.
    expect(await browser.evaluate("document.querySelector('.conn-suggest').getBoundingClientRect().top >= document.querySelector('.pub-nav').getBoundingClientRect().bottom")).toBe(true);
    await hover(first!.left + 40, first!.top + 10);
    await browser.evaluate(`window.__tops = new Set(); window.__look = setInterval(() => window.__tops.add(document.querySelector('.conn-opt').getBoundingClientRect().top), 10)`);
    await browser.until("document.querySelectorAll('.conn-opt').length === 5");
    await wait(300);
    // Within half a pixel: the browser lays rows out in 64ths of one, so a row that nobody sees move can
    // read 68 and then 68.015625, as it did in CI (K-1049).
    const tops = (await browser.evaluate("(clearInterval(window.__look), [...window.__tops])")) as number[];
    expect(tops.length).toBeGreaterThan(0);
    expect(tops.filter((top) => Math.abs(top - first!.top) > 0.5)).toEqual([]);
    expect((await rows())[0]!.on).toBe(true);
  });

  it("says so when nothing matches or the search fails, clears with its own button, and fades out", async () => {
    await open(`/connections?kind=bill&id=${hr1}`, 1440);
    await focusTo();
    await type("zzz");
    await browser.until("document.querySelector('.conn-suggest-note')?.textContent === 'No matches for “zzz”'");
    await browser.evaluate("document.querySelector('.conn-picker:nth-child(2) .field-clear').click()");
    expect(await browser.evaluate("[document.querySelector('#conn-to').value, document.activeElement.id]")).toEqual(["", "conn-to"]);
    await browser.evaluate("window.__fail = 'search'");
    await type("zzzz");
    await browser.until("document.querySelector('.conn-suggest-note')?.textContent === 'Search failed. Try again.'");
    await press("Escape");
    expect(await browser.evaluate("!!document.querySelector('.conn-suggest[data-closing][inert]')")).toBe(true);
    await browser.until("!document.querySelector('.conn-suggest')");
  });

  it("moves nothing under reduced motion", async () => {
    await open(`/connections?kind=bill&id=${hr1}`, 1440, "light", true);
    await focusTo();
    await type("sol");
    await browser.until("document.querySelectorAll('.conn-opt').length === 5");
    const list = await rows();
    await hover(list[0]!.left + 40, list[0]!.top + 10);
    await hover(list[3]!.left + 40, list[3]!.top + 10);
    expect(Math.abs((await shade()).top - list[3]!.top)).toBeLessThan(1);
    await press("Escape");
    expect(await browser.evaluate("document.querySelector('.conn-suggest')")).toBeNull();
  });

  it("captures the picker in light and dark", async () => {
    for (const theme of ["light", "dark"] as const) {
      for (const width of [320, 375, 768, 1440]) {
        await open(`/connections?kind=bill&id=${hr1}`, width, theme);
        await focusTo();
        await wait(300);
        await shoot(`after-picker-open-${width}-${theme}`);
        await browser.evaluate("window.__wait = { search: 700, rules: 700 }");
        await type("solar");
        await browser.until("document.querySelector('.search-shimmer')");
        await wait(250);
        await shoot(`after-picker-searching-${width}-${theme}`);
        await browser.until("document.querySelectorAll('.conn-opt').length === 5");
        const [, second] = await rows();
        await hover(second!.left + 40, second!.top + 10);
        await wait(350);
        await shoot(`after-picker-results-${width}-${theme}`);
      }
    }
  }, 90_000);
});
