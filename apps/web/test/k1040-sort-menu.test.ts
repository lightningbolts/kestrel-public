// K-1040 (decision 0910): choosing Best match shows the order the server really used once the
// navigation settles, both when a broad search falls back to latest action and when it ranks.
// The menu keeps focus and the hidden form value matches the shown choice.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { admin, tag } from "./fixtures";
import { launch, type Browser } from "./k433-chrome";
import { startNext, type NextServer } from "./k433-next";

const t = tag();
const AB = "km";
const JID = `ocd-jurisdiction/test:k1040-sort-${t}/government`;
let c: Client;
let server: NextServer | null = null;
let browser: Browser | null = null;
let base = "";

const b = () => browser!;

beforeAll(async () => {
  c = await admin();
  await c.query(
    `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
     values ($1, 'territory', $2, $3, 'America/Chicago', 'Test Legislature')`,
    [JID, `K-1040 sort ${t}`, AB],
  );
  await c.query(
    `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats)
     values ($1, $2, 'lower', 'House', 'Representative', 99)`,
    [`k1040-sort-${t}-lower`, JID],
  );
  const session = (
    await c.query<{ id: string }>(
      `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
       values ($1, '2025-2026', '2025-2026 Legislature', 'biennium', true, '2025-01-06') returning id`,
      [JID],
    )
  ).rows[0]!.id;
  await c.query(
    `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier,
                             title, stage, introduced_on, last_action_on, content_hash, changed_at)
     select $1, $2, $3, 'HB', g, 'HB ' || g, 'Concerning commonword measure ' || g,
            'in_committee', '2025-03-01', date '2025-03-01' + (g % 30), '\\x00', now()
       from generate_series(1, 2001) g`,
    [JID, session, `k1040-sort-${t}-lower`],
  );
  await c.query(
    `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier,
                             title, stage, introduced_on, last_action_on, content_hash, changed_at)
     values ($1, $2, $3, 'SB', 5000, 'SB 5000', 'Concerning rarew measure', 'in_committee',
             '2025-03-01', '2025-04-01', '\\x00', now())`,
    [JID, session, `k1040-sort-${t}-lower`],
  );
  server = await startNext(process.env.KESTREL_WEB_DATABASE_URL!, process.env.KESTREL_BILLING_DATABASE_URL!);
  base = server.base;
  browser = await launch();
}, 900_000);

afterAll(async () => {
  try {
    browser?.close();
    server?.stop();
  } finally {
    await c.query("delete from core.bills where jurisdiction_id = $1", [JID]);
    await c.query("delete from core.sessions where jurisdiction_id = $1", [JID]);
    await c.query("delete from core.chambers where jurisdiction_id = $1", [JID]);
    await c.query("delete from core.jurisdictions where id = $1", [JID]);
    await c.end();
  }
});

async function openSearch(q: string) {
  await b().open(`${base}/bills?state=${AB}&q=${encodeURIComponent(q)}`);
  await b().until("!!document.querySelector('.bill-browse .menu-form .sel:not(.sel-static) > button')");
}

async function chooseSort(label: string) {
  const btn = "document.querySelector('.bill-browse .menu-form .sel > button')";
  await b().evaluate(`${btn}.click()`);
  await b().until(`${btn}.getAttribute('aria-expanded') === 'true'`);
  const list = "document.getElementById(document.querySelector('.bill-browse .menu-form .sel > button').getAttribute('aria-controls'))";
  await b().until(list);
  await b().evaluate(`(() => {
    const opt = [...${list}.querySelectorAll('[role=option]')].find((o) => o.textContent.trim() === ${JSON.stringify(label)});
    opt.click();
  })()`);
}

const sortState = () =>
  b().evaluate<{ label: string; input: string; focus: boolean; busy: boolean; note: string }>(`(() => {
    const btn = document.querySelector('.bill-browse .menu-form .sel > button');
    return {
      label: btn.getAttribute('aria-label'),
      input: document.querySelector('.bill-browse .menu-form input[name=sort]').value,
      focus: document.activeElement === btn,
      busy: document.querySelector('.list-panel').getAttribute('aria-busy') === 'true',
      note: [...document.querySelectorAll('.list-panel .note')].map((p) => p.textContent).join(' '),
    };
  })()`);

describe("Sort by shows the order really used", () => {
  it("shows Latest action after choosing Best match when the server falls back", async () => {
    await openSearch("commonword");
    await chooseSort("Best match");
    await b().until("location.search.includes('sort=best')");
    await b().until("[...document.querySelectorAll('.list-panel .note')].some((p) => p.textContent.includes('Too many bills match'))");
    await b().until("document.querySelector('.list-panel').getAttribute('aria-busy') !== 'true'");
    await b().until("document.querySelector('.bill-browse .menu-form .sel > button')?.getAttribute('aria-label') === 'Sort by: Latest action'");
    const state = await sortState();
    expect(state.label).toBe("Sort by: Latest action");
    expect(state.input).toBe("latest");
    expect(state.focus).toBe(true);
    expect(state.busy).toBe(false);
    expect(state.note).toContain("Too many bills match to rank by best match");
  }, 90_000);

  it("shows Best match after choosing it when the server ranks the search", async () => {
    await openSearch("rarew");
    await chooseSort("Best match");
    await b().until("location.search.includes('sort=best')");
    await b().until("document.querySelector('.bill-browse .menu-form .sel > button')?.getAttribute('aria-label') === 'Sort by: Best match'");
    await b().until("document.querySelector('.list-panel').getAttribute('aria-busy') !== 'true'");
    const state = await sortState();
    expect(state.label).toBe("Sort by: Best match");
    expect(state.input).toBe("best");
    expect(state.focus).toBe(true);
    expect(state.busy).toBe(false);
    expect(state.note).not.toContain("Too many bills match");
  }, 90_000);
});
