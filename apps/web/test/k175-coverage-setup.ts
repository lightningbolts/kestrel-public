// Vitest global setup for test/k175-coverage.test.tsx (K-175, decision 0265). Runs before any test
// file connects, because Postgres copies a template database only while nobody is connected to it.
//
// 1. Copies the migrated database (KESTREL_DB_NAME) to a scratch one and empties core and the
//    dashboard tables, so only the fixture is there.
// 2. Loads the all-jurisdiction fixture (services/ingest/tests/fixtures/k175/all_jurisdictions.py:
//    every state, D.C., Puerto Rico, and Congress in the seed) as the superuser, standing in for the
//    normalizer (AGENTS.md rule 2).
// 3. Runs the real dashboard job as kestrel_ml, as of the dashboard tests' day.
// Teardown drops the scratch database. Local passwords: docs/decisions/0001-k01-local-database.md
import { execFileSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { Client } from "pg";
import { DASHBOARD_TODAY } from "./dashboards-setup";

const db = process.env.KESTREL_DB_NAME ?? "kestrel";
const host = process.env.KESTREL_DB_HOST ?? "localhost";
export const COVERAGE_DB = `${db}_k175web`;

const ROOT = fileURLToPath(new URL("../../../", import.meta.url));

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
  await sql("postgres", `drop database if exists "${COVERAGE_DB}" with (force)`);
  await sql("postgres", `create database "${COVERAGE_DB}" template "${db}"`);
  await sql(
    COVERAGE_DB,
    "truncate core.jurisdictions, ml.dashboard_panels, ml.dashboard_figures, ml.district_maps cascade",
  );
  const fixture = execFileSync(
    "uv",
    ["run", "--frozen", "python", "services/ingest/tests/fixtures/k175/all_jurisdictions.py"],
    { cwd: ROOT, encoding: "utf8", maxBuffer: 64 * 1024 * 1024 },
  );
  await sql(COVERAGE_DB, fixture);
  execFileSync(
    "uv",
    ["run", "--frozen", "python", "-m", "kestrel_ml.dashboards", "--all", "--maps", "--today", DASHBOARD_TODAY],
    {
      cwd: ROOT,
      env: { ...process.env, KESTREL_ML_DATABASE_URL: `postgres://kestrel_ml:kestrel_ml@${host}:5432/${COVERAGE_DB}` },
      stdio: ["ignore", "ignore", "inherit"],
    },
  );
}

export async function teardown(): Promise<void> {
  await sql("postgres", `drop database if exists "${COVERAGE_DB}" with (force)`);
}
