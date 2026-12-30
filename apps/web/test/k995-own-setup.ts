// Vitest global setup for k995-own-filer.test.tsx: a copy of k972's scratch database with one
// organization that filed only for itself in California, through the real rollup. It is made here, not
// in the test, because a database cannot be copied while other test files read it.
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { Client } from "pg";
import { LOBBY_DB } from "./k972-lobby-setup";

const host = process.env.KESTREL_DB_HOST ?? "localhost";
export const OWN_DB = `${process.env.KESTREL_DB_NAME ?? "kestrel"}_k995own`;
const CA = "ocd-jurisdiction/country:us/state:ca/government";

async function admin(sql: string): Promise<void> {
  const c = new Client({ connectionString: `postgres://kestrel:kestrel@${host}:5432/postgres` });
  await c.connect();
  try {
    await c.query(sql);
  } finally {
    await c.end();
  }
}

export async function setup(): Promise<void> {
  await admin(`drop database if exists "${OWN_DB}" with (force)`);
  await admin(`create database "${OWN_DB}" template "${LOBBY_DB}"`);
  const db = new Client({ connectionString: `postgres://kestrel:kestrel@${host}:5432/${OWN_DB}` });
  await db.connect();
  await db.query("insert into core.jurisdictions (id, name, abbr, kind, timezone, legislature_name) values ($1, 'California', 'ca', 'state', 'America/Los_Angeles', 'California State Legislature') on conflict do nothing", [CA]);
  const org = (await db.query("insert into core.orgs (name, normalized_name) values ('Own Filer League', 'own filer league') returning id")).rows[0].id;
  const run = (await db.query("insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version, finished_at) values ('ca-sos-lobby', $1, 'backfill', 'succeeded', 't', now()) returning id", [CA])).rows[0].id;
  await db.query(
    `insert into core.lobby_reports (jurisdiction_id, source_key, org_id, client_name_raw, lobbyist_name, period_start, period_end, compensation, expenses,
       filer_state_id, client_state_id, filer_key, own_funds, source_url, last_run_id, content_hash, changed_at)
     values ($1, 'ca:2025q1:C1:own', $2, 'Own Filer League', 'Own Filer League', '2025-01-01', '2025-03-31', 900, 100, 'C1', 'C1', 'ca-C1', false, 'https://x.example', $3, 'x', now())`,
    [CA, org, run],
  );
  await db.end();
  const code = `from kestrel_ingest.backfill.db import connect
from kestrel_ingest.lobbying import rollups
rollups.refresh_quietly(source=("${CA}", "ca-sos-lobby"))`;
  execFileSync("uv", ["run", "--frozen", "python", "-c", code], {
    cwd: fileURLToPath(new URL("../../../services/ingest", import.meta.url)),
    env: { ...process.env, KESTREL_NORMALIZER_DATABASE_URL: `postgres://kestrel_normalizer:kestrel_normalizer@${host}:5432/${OWN_DB}` },
    timeout: 60_000,
  });
}

export async function teardown(): Promise<void> {
  await admin(`drop database if exists "${OWN_DB}" with (force)`);
}
