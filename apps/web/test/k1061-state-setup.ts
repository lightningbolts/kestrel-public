// Vitest global setup for the K-1061 pages: a copy of the migrated database with Idaho and Alabama from
// their recorded fixtures, through the real loaders and rollup (k1061_state_seed.py), as k1061's does.
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { Client } from "pg";

const host = process.env.KESTREL_DB_HOST ?? "localhost";
const base = process.env.KESTREL_DB_NAME ?? "kestrel";
export const K1061_DB = `${base}_k1061web`;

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
  await admin(`drop database if exists "${K1061_DB}" with (force)`);
  await admin(`create database "${K1061_DB}" template "${base}"`);
  execFileSync("uv", ["run", "--frozen", "python", "tests/k1061_state_seed.py"], {
    cwd: fileURLToPath(new URL("../../../services/ingest", import.meta.url)),
    env: { ...process.env, KESTREL_NORMALIZER_DATABASE_URL: `postgres://kestrel_normalizer:kestrel_normalizer@${host}:5432/${K1061_DB}` },
    stdio: ["ignore", "ignore", "inherit"],
    timeout: 120_000,
  });
}

export async function teardown(): Promise<void> {
  await admin(`drop database if exists "${K1061_DB}" with (force)`);
}
