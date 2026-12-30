// K-1040 (decision 0910): a bill-number search in Best match ranks its number matches newest
// action first, before any text match, and paging by two repeats and skips none.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { listBillsInOrder } from "@/lib/data/public";
import { admin, cleanup, makeCore, tag, type Core } from "./fixtures";

const t = tag();
let c: Client;
let core: Core;
const hb1217: Record<string, string> = {};
let rival = "";

async function session(identifier: string): Promise<string> {
  return (
    await c.query<{ id: string }>(
      `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
       values ($1, $2, $2 || ' session', 'biennium', true, $3::date) returning id`,
      [core.jurisdictionId, identifier, `${identifier.slice(0, 4)}-01-13`],
    )
  ).rows[0]!.id;
}

async function bill(sessionId: string, n: number, identifier: string, title: string, lastAction: string): Promise<string> {
  return (
    await c.query<{ id: string }>(
      `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier,
                               title, stage, last_action_on, content_hash, changed_at)
       values ($1, $2, $3, 'HB', $4, $5, $6, 'in_committee', $7, '\\x00', now()) returning id`,
      [core.jurisdictionId, sessionId, core.lower, n, identifier, title, lastAction],
    )
  ).rows[0]!.id;
}

beforeAll(async () => {
  c = await admin();
  core = await makeCore(t);
  // A listed legislature is one of the kinds the list queries read (makeCore's kind is 'city').
  await c.query("update core.jurisdictions set kind = 'territory' where id = $1", [core.jurisdictionId]);
  // Insert out of year order: the query must order by last action, not insertion or id.
  const s2023 = await session("2023-2024");
  const s2019 = await session("2019-2020");
  const s2025 = await session("2025-2026");
  const s2021 = await session("2021-2022");
  hb1217["2023"] = await bill(s2023, 1217, "HB 1217", "Concerning tenant protections", "2023-05-01");
  hb1217["2019"] = await bill(s2019, 1217, "HB 1217", "Concerning water rights", "2019-05-01");
  hb1217["2025"] = await bill(s2025, 1217, "HB 1217", "Concerning school levies", "2025-05-01");
  hb1217["2021"] = await bill(s2021, 1217, "HB 1217", "Concerning housing", "2021-05-01");
  // A text match for the same words, newer than every number match, still comes after them.
  rival = await bill(s2025, 200, "HB 200", "Concerning HB 1217 reports", "2030-01-01");
}, 60_000);

afterAll(async () => {
  await c.end();
  await cleanup(t);
});

describe("Best match bill numbers rank newest action first", () => {
  it("puts the HB 1217s newest action first, before a text match", async () => {
    const all = await listBillsInOrder(c, { abbrs: [core.abbr], q: "HB 1217", sort: "best", limit: 100 });
    expect(all.order).toBe("best");
    expect(all.rows.map((r) => r.id)).toEqual([
      hb1217["2025"],
      hb1217["2023"],
      hb1217["2021"],
      hb1217["2019"],
      rival,
    ]);
  });

  it("pages by two without repeating or skipping a bill", async () => {
    const all = await listBillsInOrder(c, { abbrs: [core.abbr], q: "HB 1217", sort: "best", limit: 100 });
    const seen: string[] = [];
    let after: string | null = null;
    for (let i = 0; i < 10; i++) {
      const page = await listBillsInOrder(c, { abbrs: [core.abbr], q: "HB 1217", sort: "best", after, limit: 2 });
      expect(page.order).toBe("best");
      seen.push(...page.rows.map((r) => r.id));
      if (page.rows.length < 2) break;
      after = page.rows[page.rows.length - 1]!.id;
    }
    expect(seen).toEqual(all.rows.map((r) => r.id));
    expect(new Set(seen).size).toBe(5);
  });
});
