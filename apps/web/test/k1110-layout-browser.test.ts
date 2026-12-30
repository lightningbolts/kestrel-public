// K-1110 in a real browser: on a phone every card of a stacked table looks the same, the last one too,
// and in the explorer's side panel a full stop stays with its sentence.
import { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { STATES_DB } from "./k978-state-setup";
import { launch, type Browser } from "./k433-chrome";
import { startNext, type NextServer } from "./k433-next";

const host = process.env.KESTREL_DB_HOST ?? "localhost";
const url = (user: string) => `postgres://${user}:${user}@${host}:5432/${STATES_DB}`;
let server: NextServer | null = null;
let browser: Browser | null = null;
let bill = "";
let path = "";
const b = () => browser!;

beforeAll(async () => {
  const db = new Client({ connectionString: url("kestrel") });
  await db.connect();
  const { rows } = await db.query<{ id: string; path: string }>(
    `select b.id::text as id, '/bills/co/' || s.identifier || '/' || lower(b.bill_type) || '-' || b.base_number as path
       from core.lobby_bill_summaries l join core.bills b on b.id = l.bill_id join core.sessions s on s.id = b.session_id
      where l.jurisdiction_id = 'ocd-jurisdiction/country:us/state:co/government' and l.orgs > 50 limit 1`,
  );
  bill = rows[0]!.id;
  path = rows[0]!.path;
  await db.end();
  server = await startNext(url("kestrel_web"), url("kestrel_billing"));
  browser = await launch();
}, 900_000);

afterAll(() => {
  browser?.close();
  server?.stop();
});

/** Each wrapper and kind of card table the public pages have, and the rules each row's cells draw there. */
const TABLES = [
  ["", "stack"], ["", "log"], ["home", "stack"], ["home", "log"], ["dash", "stack"], ["dash", "log"], ["bill-area", "stack"], ["bill-area", "log"],
  ["pp-flat", "stack"], ["vote-page", "stack"], ["floor-votes-page", "log"], ["hearings-page", "log"],
];
const LINES = `(() => {
  const out = {};
  for (const [wrapper, kind] of ${JSON.stringify(TABLES)}) {
    const box = document.createElement("div");
    box.className = wrapper;
    box.innerHTML = '<table class="t ' + kind + '"><tbody>' + '<tr><td>A</td><td data-label="B">b</td><td data-label="C">c</td></tr>'.repeat(3) + "</tbody></table>";
    document.querySelector("main").append(box);
    out[wrapper + " " + kind] = [...box.querySelectorAll("tr")].map((tr) => [...tr.children].map((td) => {
      const s = getComputedStyle(td);
      return parseFloat(s.borderTopWidth) + parseFloat(s.borderBottomWidth);
    }));
    box.remove();
  }
  return out;
})()`;

describe("card tables", () => {
  it.each([320, 375])("draw no line between one card's own rows at %i px, the last card included", async (width) => {
    await b().open(`${server!.base}/lobbying`, { width });
    await b().until("document.querySelector('main')");
    const lines = await b().evaluate<Record<string, number[][]>>(LINES);
    expect(Object.keys(lines)).toHaveLength(TABLES.length);
    for (const [table, rows] of Object.entries(lines)) expect(rows, table).toEqual([[0, 0, 0], [0, 0, 0], [0, 0, 0]]);
  }, 300_000);
});

describe("the bill's Connections panel", () => {
  it.each([375, 768, 1440])("shows each position whole at %i px", async (width) => {
    await b().open(`${server!.base}${path}`, { width });
    await b().until("document.querySelector('[data-blr=lobbied] tbody b')", 60_000);
    // Which five of the sixty show varies, so the longest wording is put in the first row.
    const cells = await b().evaluate<{ text: string; cut: boolean; weight: string }[]>(`[...document.querySelectorAll("[data-blr=lobbied] tbody b")].map((e, i) => {
      const words = e.textContent;
      if (i === 0) e.textContent = "Supporting and opposing, earlier monitoring";
      const one = e.closest(".blr-one"), s = getComputedStyle(one);
      return { text: words, cut: s.overflowX !== "visible" || one.scrollWidth > one.clientWidth + 1, weight: getComputedStyle(e).fontWeight };
    })`);
    expect(cells.length).toBeGreaterThan(0);
    for (const c of cells) {
      expect(c.text).toMatch(/^[A-Z]/);
      expect(c.cut, c.text).toBe(false);
      expect(Number(c.weight), c.text).toBeGreaterThanOrEqual(600);
    }
  }, 300_000);
});

describe("the explorer's side panel", () => {
  it("keeps the full stop on its sentence's line", async () => {
    await b().open(`${server!.base}/connections?kind=bill&id=${bill}`, { width: 1440 });
    await b().until("document.querySelector('.conn-inspector-edges .conn-proof')", 60_000);
    const rows = await b().evaluate<{ text: string; stop: number; before: number }[]>(`[...document.querySelectorAll(".conn-inspector-edges .conn-proof")].map((proof) => {
      const box = (node, from, to) => { const r = document.createRange(); r.setStart(node, from); r.setEnd(node, to); return r.getBoundingClientRect().top; };
      const words = [...proof.parentElement.childNodes].filter((n) => n.nodeType === 3 && n.data.trim() && n.compareDocumentPosition(proof) & 4).at(-1);
      return {
        text: proof.parentElement.textContent,
        stop: box(proof.firstChild, 0, 1),
        before: words ? box(words, words.data.length - 1, words.data.length) : -1,
      };
    })`);
    expect(rows.length).toBeGreaterThan(3);
    for (const r of rows) {
      expect(r.text).toMatch(/\S\. Record: /);
      expect(r.stop, r.text).toBe(r.before);
    }
  }, 300_000);
});
