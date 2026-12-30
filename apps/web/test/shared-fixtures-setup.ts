// Vitest global setup for the rows several test files share (K-43). Runs after
// dashboards-setup.ts has copied the database, so the dashboard seed never meets these rows.
//
// search, paging, and public-site tests all need the Washington jurisdiction (Washington bill
// labels apply only there), and search also needs the wa-upper chamber. Each file used to create
// them when missing and delete them in its own afterAll, while other files running at the same
// time still had sessions and bills under them. Now this setup creates them once, before any test
// file runs, and the teardown removes only what the setup created, after every file has finished.
// Test files never create or delete these rows.
//
// The federal jurisdiction is here for the same reason: the lobbying, rules, and connections
// tests each created and deleted it, and one file's delete hit the others' rows (K-957).
import { Client } from "pg";

const db = process.env.KESTREL_DB_NAME ?? "kestrel";
const host = process.env.KESTREL_DB_HOST ?? "localhost";
const ADMIN_URL = `postgres://kestrel:kestrel@${host}:5432/${db}`;

export const WA_ID = "ocd-jurisdiction/country:us/state:wa/government";

export const US_ID = "ocd-jurisdiction/country:us/government";

let createdWa = false;
let createdUs = false;
let createdChamber = false;

async function withAdmin<T>(fn: (c: Client) => Promise<T>): Promise<T> {
  const c = new Client({ connectionString: ADMIN_URL });
  await c.connect();
  try {
    return await fn(c);
  } finally {
    await c.end();
  }
}

export async function setup(): Promise<void> {
  await withAdmin(async (c) => {
    const wa = await c.query(
      `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
       select $1, 'state', 'Washington', 'wa', 'America/Los_Angeles', 'Washington State Legislature'
        where not exists (select 1 from core.jurisdictions where abbr = 'wa' and kind = 'state')`,
      [WA_ID],
    );
    createdWa = wa.rowCount === 1;
    const chamber = await c.query(
      `insert into core.chambers (id, jurisdiction_id, kind, name, member_title, seats)
       select 'wa-upper', id, 'upper', 'Senate', 'Senator', 49
         from core.jurisdictions where abbr = 'wa' and kind = 'state'
       on conflict (id) do nothing`,
    );
    createdChamber = chamber.rowCount === 1;
    const us = await c.query(
      `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
       select $1, 'federal', 'United States', 'us', 'America/New_York', 'United States Congress'
        where not exists (select 1 from core.jurisdictions where id = $1)`,
      [US_ID],
    );
    createdUs = us.rowCount === 1;
  });
}

export async function teardown(): Promise<void> {
  await withAdmin(async (c) => {
    if (createdChamber) await c.query("delete from core.chambers where id = 'wa-upper'");
    if (createdUs) await c.query("delete from core.jurisdictions where id = $1", [US_ID]);
    if (createdWa) await c.query("delete from core.jurisdictions where id = $1", [WA_ID]);
  });
}
