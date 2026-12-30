// Vitest global setup for the K-1022 pages: a copy of the migrated database with Oregon and Louisiana
// from their recorded fixtures, through the real loaders and rollup (k1022_state_seed.py). It is not a copy
// of k972's scratch database, whose invented Oregon reports the real loader refuses to replace. It is made
// here because a database cannot be copied while other test files read it.
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { Client } from "pg";

const host = process.env.KESTREL_DB_HOST ?? "localhost";
const base = process.env.KESTREL_DB_NAME ?? "kestrel";
export const K1022_DB = `${base}_k1022web`;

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
  await admin(`drop database if exists "${K1022_DB}" with (force)`);
  await admin(`create database "${K1022_DB}" template "${base}"`);
  execFileSync("uv", ["run", "--frozen", "python", "tests/k1022_state_seed.py"], {
    cwd: fileURLToPath(new URL("../../../services/ingest", import.meta.url)),
    env: { ...process.env, KESTREL_NORMALIZER_DATABASE_URL: `postgres://kestrel_normalizer:kestrel_normalizer@${host}:5432/${K1022_DB}` },
    stdio: ["ignore", "ignore", "inherit"],
    timeout: 120_000,
  });
}

export async function teardown(): Promise<void> {
  await admin(`drop database if exists "${K1022_DB}" with (force)`);
}
