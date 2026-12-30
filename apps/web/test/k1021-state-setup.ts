// Vitest global setup for the K-1021 pages: a copy of k972's scratch database with Nebraska, South
// Dakota and Tennessee from their recorded fixtures, through the real loaders and rollup (k1021_state_seed.py). It is
// made here because a database cannot be copied while other test files read it.
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { Client } from "pg";
import { LOBBY_DB } from "./k972-lobby-setup";

const host = process.env.KESTREL_DB_HOST ?? "localhost";
export const K1021_DB = `${process.env.KESTREL_DB_NAME ?? "kestrel"}_k1021web`;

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
  await admin(`drop database if exists "${K1021_DB}" with (force)`);
  await admin(`create database "${K1021_DB}" template "${LOBBY_DB}"`);
  execFileSync("uv", ["run", "--frozen", "python", "tests/k1021_state_seed.py"], {
    cwd: fileURLToPath(new URL("../../../services/ingest", import.meta.url)),
    env: { ...process.env, KESTREL_NORMALIZER_DATABASE_URL: `postgres://kestrel_normalizer:kestrel_normalizer@${host}:5432/${K1021_DB}` },
    stdio: ["ignore", "ignore", "inherit"],
    timeout: 120_000,
  });
}

export async function teardown(): Promise<void> {
  await admin(`drop database if exists "${K1021_DB}" with (force)`);
}
