// Vitest global setup for the K-978 state lobbying tests. After k972-lobby-setup.ts it copies that
// scratch database (Washington, Congress and Oregon through the real rollup) and adds Colorado,
// Illinois and Texas from K-959's recorded fixtures through the real loader and the real rollup
// (services/ingest/tests/k978_state_seed.py). Teardown drops the copy.
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { Client } from "pg";
import { LOBBY_DB } from "./k972-lobby-setup";

const host = process.env.KESTREL_DB_HOST ?? "localhost";
export const STATES_DB = `${process.env.KESTREL_DB_NAME ?? "kestrel"}_statesweb`;
/** The same rows again, for the test that steps a rollup through its commits. */
export const STEPS_DB = `${STATES_DB}_steps`;

async function admin(text: string): Promise<void> {
  const c = new Client({ connectionString: `postgres://kestrel:kestrel@${host}:5432/postgres` });
  await c.connect();
  try {
    await c.query(text);
  } finally {
    await c.end();
  }
}

export async function setup(): Promise<void> {
  await admin(`drop database if exists "${STATES_DB}" with (force)`);
  await admin(`create database "${STATES_DB}" template "${LOBBY_DB}"`);
  execFileSync("uv", ["run", "--frozen", "python", "tests/k978_state_seed.py"], {
    cwd: fileURLToPath(new URL("../../../services/ingest", import.meta.url)),
    env: {
      ...process.env,
      KESTREL_NORMALIZER_DATABASE_URL: `postgres://kestrel_normalizer:kestrel_normalizer@${host}:5432/${STATES_DB}`,
    },
    stdio: ["ignore", "ignore", "inherit"],
    timeout: 120_000,
  });
  await admin(`drop database if exists "${STEPS_DB}" with (force)`);
  await admin(`create database "${STEPS_DB}" template "${STATES_DB}"`);
}

export async function teardown(): Promise<void> {
  await admin(`drop database if exists "${STEPS_DB}" with (force)`);
  await admin(`drop database if exists "${STATES_DB}" with (force)`);
}
