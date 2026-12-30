// Vitest global setup for test/dashboards.test.tsx (K-11). Runs once, before any test file
// connects, because Postgres copies a template database only while nobody is connected to it.
//
// 1. Copies the migrated database (KESTREL_DB_NAME) to a scratch one, so the dashboard seed's
//    Washington and Congress rows never meet the other test files' rows.
// 2. Loads services/ml/tests/fixtures/dashboards_seed.sql and national_seed.sql as the superuser, standing in for the
//    normalizer (AGENTS.md rule 2).
// 3. Runs the real dashboard job (python -m kestrel_ml.dashboards) as kestrel_ml, as of a fixed day.
// Teardown drops the scratch database. Local passwords: docs/decisions/0001-k01-local-database.md
import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { Client } from "pg";

const db = process.env.KESTREL_DB_NAME ?? "kestrel";
const host = process.env.KESTREL_DB_HOST ?? "localhost";
export const DASHBOARD_DB = `${db}_dashweb`;
export const DASHBOARD_TODAY = "2026-11-20";

const ROOT = fileURLToPath(new URL("../../../", import.meta.url));
// K-11's Washington and Congress, then K-51's Oregon (loaded, not current) and Idaho (empty), then
// K-59's Montana (sponsors matched, a prior session for topic trends).
const SEEDS = ["dashboards_seed.sql", "national_seed.sql", "metrics_seed.sql"].map((f) =>
  fileURLToPath(new URL(`../../../services/ml/tests/fixtures/${f}`, import.meta.url)),
);

async function sql(database: string, text: string): Promise<void> {
  const c = new Client({ connectionString: `postgres://kestrel:kestrel@${host}:5432/${database}` });
  await c.connect();
  try {
    await c.query(text);
  } finally {
    await c.end();
  }
}

export async function setup(): Promise<void> {
  await sql("postgres", `drop database if exists "${DASHBOARD_DB}" with (force)`);
  await sql("postgres", `create database "${DASHBOARD_DB}" template "${db}"`);
  for (const seed of SEEDS) await sql(DASHBOARD_DB, readFileSync(seed, "utf8"));
  execFileSync("uv", ["run", "--frozen", "python", "-m", "kestrel_ml.dashboards", "--today", DASHBOARD_TODAY], {
    cwd: ROOT,
    env: {
      ...process.env,
      KESTREL_ML_DATABASE_URL: `postgres://kestrel_ml:kestrel_ml@${host}:5432/${DASHBOARD_DB}`,
    },
    stdio: ["ignore", "ignore", "inherit"],
  });
}

export async function teardown(): Promise<void> {
  await sql("postgres", `drop database if exists "${DASHBOARD_DB}" with (force)`);
}
