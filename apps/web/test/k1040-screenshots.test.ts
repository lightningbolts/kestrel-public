// K-1040 screenshots in a production build served by next start: /bills for "rent stabilization"
// and "housing" at 320, 375, 768 and 1440 px, light and dark. It also prints the measured title
// column widths and visible two-line character counts used for TITLE_VISIBLE_CHARS. It starts a
// server and a browser, so it runs only when asked: K1040_SHOTS=1.
import { mkdirSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { admin, tag } from "./fixtures";
import { launch, type Browser } from "./k433-chrome";
import { startNext, type NextServer } from "./k433-next";

const SHOT_DIR = join(process.env.HOME ?? "/tmp", "kestrel-runs", "prs", "K-1040-screenshots");
const SHOTS = process.env.K1040_SHOTS === "1";
const t = tag();
const AB = "kk";
const JID = `ocd-jurisdiction/test:k1040-shots-${t}/government`;
let c: Client;
let server: NextServer | null = null;
let browser: Browser | null = null;
let base = "";

const b = () => browser!;

beforeAll(async () => {
  if (!SHOTS) return;
  c = await admin();
  await c.query(
    `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
     values ($1, 'territory', $2, $3, 'America/New_York', 'Test Legislature')`,
    [JID, `K-1040 shots ${t}`, AB],
  );
  await c.query(
    `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats)
     values ($1, $2, 'lower', 'Assembly', 'Assemblymember', 150)`,
    [`k1040-shots-${t}-lower`, JID],
  );
  const session = (
    await c.query<{ id: string }>(
      `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
       values ($1, '2025-2026', '2025-2026 Legislature', 'biennium', true, '2025-01-08') returning id`,
      [JID],
    )
  ).rows[0]!.id;
  const add = async (
    n: number,
    title: string,
    subjects: string[] = [],
    lastAction = "2025-04-09",
  ) => {
    await c.query(
      `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier,
                               title, subjects, classification, stage, introduced_on, last_action_on,
                               content_hash, changed_at)
       values ($1, $2, $3, 'A', $4::int, 'A ' || $4::int, $5, $6, array['bill'], 'in_committee',
               '2025-03-25', $7, '\\x00', now())`,
      [JID, session, `k1040-shots-${t}-lower`, n, title, subjects, lastAction],
    );
  };
  await add(
    729,
    "An act to amend the real property law, in relation to establishing a statewide program for rent stabilization and tenant protection, and repealing certain provisions relating thereto",
    ["Housing", "Landlord and tenant"],
    "2025-05-01",
  );
  await add(730, "Rent stabilization and tenant protections for residential tenants", [], "2025-04-20");
  await add(731, "Rent stabilization act", [], "2025-04-10");
  await add(732, "Housing assistance and affordability program", ["Housing"], "2025-04-25");
  await add(
    733,
    "An act relating to local land use, zoning, permitting, inspections, and housing development across the state",
    ["Housing"],
    "2025-04-15",
  );
  await add(734, "Concerning municipal tax policy", ["Housing affordability", "SPEAKER OF THE HOUSE"], "2025-04-05");
  await add(735, "Speaker of the House on housing assistance", [], "2025-03-30");
  await add(736, "Speaker of the House", ["SPEAKER OF THE HOUSE"], "2025-03-28");
  server = await startNext(process.env.KESTREL_WEB_DATABASE_URL!, process.env.KESTREL_BILLING_DATABASE_URL!);
  base = server.base;
  browser = await launch();
  rmSync(SHOT_DIR, { recursive: true, force: true });
  mkdirSync(SHOT_DIR, { recursive: true });
}, 900_000);

afterAll(async () => {
  if (!SHOTS) return;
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

const MEASURE = `(() => {
  const rows = [...document.querySelectorAll(".t.bill-list tbody tr")];
  return rows.map((tr) => {
    const td = tr.querySelector(".col-title");
    const span = td && td.querySelector(".clamp-2");
    if (!td || !span) return null;
    const sr = span.getBoundingClientRect();
    const walker = document.createTreeWalker(span, NodeFilter.SHOW_TEXT);
    const range = document.createRange();
    let total = 0;
    let visible = 0;
    let node;
    while ((node = walker.nextNode())) {
      for (let i = 0; i < node.length; i++) {
        range.setStart(node, i);
        range.setEnd(node, i + 1);
        const r = range.getBoundingClientRect();
        if (r.width > 0 && r.height > 0 && r.bottom <= sr.bottom + 0.5 && r.top >= sr.top - 0.5) {
          visible = total + i + 1;
        }
      }
      total += node.length;
    }
    return {
      td: Math.round(td.getBoundingClientRect().width * 10) / 10,
      span: Math.round(sr.width * 10) / 10,
      visible,
      total,
      title: tr.querySelector(".col-title .clamp-2")?.textContent?.slice(0, 50),
    };
  }).filter(Boolean);
})()`;

describe.skipIf(!SHOTS)("K-1040 screenshots and title measurements", () => {
  it("captures both searches at every width and theme, and prints title measurements", async () => {
    const measures: Record<string, unknown> = {};
    for (const q of ["rent stabilization", "housing"]) {
      for (const width of [320, 375, 768, 1440]) {
        await b().open(`${base}/bills?q=${encodeURIComponent(q)}`, { width, theme: "light", reduceMotion: true });
        await b().until("document.querySelectorAll('.t.bill-list tbody tr').length > 0", 20_000);
        if (q === "rent stabilization") measures[String(width)] = await b().evaluate(MEASURE);
        for (const theme of ["light", "dark"] as const) {
          await b().open(`${base}/bills?q=${encodeURIComponent(q)}`, { width, theme, reduceMotion: true });
          await b().until("document.querySelectorAll('.t.bill-list tbody tr').length > 0", 20_000);
          const overflow = await b().evaluate<number>("document.documentElement.scrollWidth - document.documentElement.clientWidth");
          expect(overflow, `${q} ${width} ${theme} overflow`).toBeLessThanOrEqual(0);
          const data = await b().screenshot();
          const name = `${q === "rent stabilization" ? "rent-stabilization" : "housing"}-${width}-${theme}.png`;
          writeFileSync(join(SHOT_DIR, name), Buffer.from(data, "base64"));
        }
      }
    }
    console.log("K1040_TITLE_MEASURE", JSON.stringify(measures, null, 2));
  }, 600_000);
});
