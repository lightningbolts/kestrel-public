// K-1098 in a real browser: the bill's Connections panel at 768 px shows a long organization's name
// and who filed whole, and keeps its height when it loads.
import { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { STATES_DB } from "./k978-state-setup";
import { launch, type Browser } from "./k433-chrome";
import { startNext, type NextServer } from "./k433-next";

const host = process.env.KESTREL_DB_HOST ?? "localhost";
const url = (user: string) => `postgres://${user}:${user}@${host}:5432/${STATES_DB}`;
let server: NextServer | null = null;
let browser: Browser | null = null;
let path = "";

// The panel's answer waits until the test lets it through, so the skeleton can be measured.
const HOLD = `(() => {
  const real = window.fetch;
  const gate = new Promise((open) => { window.__openPanel = open; });
  window.fetch = async (...args) => {
    if (String(args[0]).includes("only=lobbying-rules")) await gate;
    return real(...args);
  };
})();`;

beforeAll(async () => {
  const db = new Client({ connectionString: url("kestrel") });
  await db.connect();
  const { rows } = await db.query<{ path: string }>(
    `select '/bills/co/' || s.identifier || '/' || lower(b.bill_type) || '-' || b.base_number as path
       from core.lobby_bill_summaries l join core.bills b on b.id = l.bill_id join core.sessions s on s.id = b.session_id
      where l.jurisdiction_id = 'ocd-jurisdiction/country:us/state:co/government' and l.orgs > 50 limit 1`,
  );
  path = rows[0]!.path;
  await db.end();
  server = await startNext(url("kestrel_web"), url("kestrel_billing"));
  browser = await launch();
  await browser.send("Page.addScriptToEvaluateOnNewDocument", { source: HOLD });
}, 900_000);

afterAll(() => {
  browser?.close();
  server?.stop();
});

describe("the bill's Connections panel", () => {
  it.each([641, 768, 1440])("fits a long name and filer, and keeps its height, at %i px", async (width) => {
    const b = browser!;
    await b.open(`${server!.base}${path}`, { width });
    await b.until("document.querySelector('.blr-sk [data-blr=lobbied] tbody tr')", 60_000);
    const height = "document.querySelector('[data-blr=lobbied] table').getBoundingClientRect().height";
    const before = await b.evaluate<number>(height);
    expect(await b.evaluate("getComputedStyle(document.querySelector('.blr-sk .blr-line')).color")).toBe("rgba(0, 0, 0, 0)");
    await b.evaluate("window.__openPanel()");
    await b.until("document.querySelector('[data-blr=lobbied] tbody b') && !document.querySelector('.blr-sk')", 60_000);
    // Which five of the sixty show varies, so in a narrow panel, where rows hold two lines, a long
    // position is put in the first row.
    if (width < 900) {
      await b.evaluate(`(() => { const b = document.querySelector("[data-blr=lobbied] tbody b"); if (b) b.textContent = "Monitoring, earlier opposing"; })()`);
    }
    expect(Math.abs((await b.evaluate<number>(height)) - before)).toBeLessThanOrEqual(1);
    const cut = await b.evaluate<string[]>(`(() => {
      const row = document.querySelector("[data-blr=lobbied] tbody tr");
      const cells = [[row.querySelector("td:first-child a"), "Colorado Hospital Association"], [row.querySelector('td[data-label="Filed by"] a'), "Lobbying reports, Colorado"]];
      return cells.filter(([a, words]) => {
        a.textContent = words;
        const one = a.closest(".blr-one");
        return one.scrollWidth > one.clientWidth + 1 || one.scrollHeight > one.clientHeight + 1;
      }).map(([, words]) => words);
    })()`);
    expect(cut).toEqual([]);
  }, 300_000);
});
