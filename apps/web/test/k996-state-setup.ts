// Vitest global setup for the K-996 pages: a copy of k972's scratch database with New York's recorded
// reports through the real loader and rollup (services/ingest/tests/k996_state_seed.py). It is made
// here, not in a test, because a database cannot be copied while other test files read it.
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { Client } from "pg";
import { LOBBY_DB } from "./k972-lobby-setup";

const host = process.env.KESTREL_DB_HOST ?? "localhost";
export const NY_DB = `${process.env.KESTREL_DB_NAME ?? "kestrel"}_k996web`;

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
  await admin(`drop database if exists "${NY_DB}" with (force)`);
  await admin(`create database "${NY_DB}" template "${LOBBY_DB}"`);
  execFileSync("uv", ["run", "--frozen", "python", "tests/k996_state_seed.py"], {
    cwd: fileURLToPath(new URL("../../../services/ingest", import.meta.url)),
    env: { ...process.env, KESTREL_NORMALIZER_DATABASE_URL: `postgres://kestrel_normalizer:kestrel_normalizer@${host}:5432/${NY_DB}` },
    stdio: ["ignore", "ignore", "inherit"],
    timeout: 120_000,
  });
}

export async function teardown(): Promise<void> {
  await admin(`drop database if exists "${NY_DB}" with (force)`);
}
