// Runs once before the journeys: a scratch copy of the migrated database with the dashboard tests'
// seed (Washington, Congress, Oregon, Idaho, Montana), a stand-in for Click's Auth server, and the
// production build served by `next start`. The function it returns stops the servers and drops the
// database.
import { execFileSync, spawn } from "node:child_process";
import { randomUUID } from "node:crypto";
import { existsSync, readFileSync } from "node:fs";
import { createServer, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { fileURLToPath } from "node:url";
import { Client } from "pg";
import { readToken } from "./account";

const at = (path: string) => fileURLToPath(new URL(path, import.meta.url));
const ROOT = at("../../");
const WEB = at("../web/");
const NEXT = at("../web/node_modules/next/dist/bin/next");
const TODAY = "2026-11-20"; // the day the seed is counted as of
const SEEDS = ["dashboards_seed.sql", "national_seed.sql", "metrics_seed.sql"];

const host = process.env.KESTREL_DB_HOST ?? "localhost";
const from = process.env.KESTREL_DB_NAME ?? "kestrel";
// CI drops every database whose name starts with the run's own, so a killed run leaves nothing.
const db = `${from}_e2e`;
const url = (role: string, name = db) => `postgres://${role}:${role}@${host}:5432/${name}`;

async function sql(name: string, text: string): Promise<void> {
  const c = new Client({ connectionString: url("kestrel", name) });
  await c.connect();
  try {
    await c.query(text);
  } finally {
    await c.end();
  }
}

const drop = () => sql("postgres", `drop database if exists "${db}" with (force)`);

async function makeDatabase(): Promise<void> {
  await drop();
  await sql("postgres", `create database "${db}" template "${from}"`);
  for (const seed of SEEDS) await sql(db, readFileSync(`${ROOT}services/ml/tests/fixtures/${seed}`, "utf8"));
  execFileSync("uv", ["run", "--frozen", "python", "-m", "kestrel_ml.dashboards", "--today", TODAY], {
    cwd: ROOT,
    env: { ...process.env, KESTREL_ML_DATABASE_URL: url("kestrel_ml") },
    stdio: ["ignore", "ignore", "inherit"],
  });
}

const listen = (server: Server, address?: string) =>
  new Promise<number>((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, address, () => resolve((server.address() as AddressInfo).port));
  });

/** Click's Auth server, as far as the app asks it anything: who holds this token? */
function authServer(): Server {
  return createServer((req, res) => {
    const account = readToken((req.headers.authorization ?? "").replace(/^Bearer /, ""));
    res.setHeader("content-type", "application/json");
    if (!req.url?.startsWith("/auth/v1/user") || !account) {
      res.statusCode = 401;
      res.end(JSON.stringify({ error: "unknown session" }));
      return;
    }
    res.end(
      JSON.stringify({
        id: account.sub,
        aud: "authenticated",
        role: "authenticated",
        email: account.email,
        email_confirmed_at: "2026-01-01T00:00:00Z",
        user_metadata: {},
        app_metadata: {},
      }),
    );
  });
}

async function freePort(): Promise<number> {
  const s = createServer();
  const port = await listen(s, "127.0.0.1");
  await new Promise((r) => s.close(r));
  return port;
}

export default async function setup(): Promise<() => Promise<void>> {
  // `make test-web` runs these after Vitest and sets E2E_REUSE_BUILD, because Vitest has just built
  // the same code. Any other run builds, so it never tests an old build by accident.
  if (process.env.E2E_REUSE_BUILD !== "1" || !existsSync(`${WEB}.next/BUILD_ID`)) {
    execFileSync(process.execPath, [NEXT, "build"], {
      cwd: WEB,
      env: { ...process.env, NODE_ENV: "production", NEXT_TELEMETRY_DISABLED: "1" },
      stdio: ["ignore", "ignore", "inherit"],
    });
  }
  await makeDatabase();

  const auth = authServer();
  const authPort = await listen(auth);
  const port = await freePort();
  const base = `http://127.0.0.1:${port}`;
  const app = spawn(process.execPath, [NEXT, "start", "-p", String(port), "-H", "127.0.0.1"], {
    cwd: WEB,
    env: {
      ...process.env,
      NODE_ENV: "production",
      NEXT_TELEMETRY_DISABLED: "1",
      KESTREL_CACHE_SCOPE: randomUUID(),
      KESTREL_WEB_DATABASE_URL: url("kestrel_web"),
      KESTREL_BILLING_DATABASE_URL: url("kestrel_billing"),
      CLOUDFLARE_HYPERDRIVE_LOCAL_CONNECTION_STRING_HYPERDRIVE_WEB: url("kestrel_web"),
      CLOUDFLARE_HYPERDRIVE_LOCAL_CONNECTION_STRING_HYPERDRIVE_BILLING: url("kestrel_billing"),
      EMAIL_DRIVER: "outbox", // never real email, whatever the shell has set
      CLICK_SUPABASE_URL: `http://localhost:${authPort}`,
      CLICK_SUPABASE_PUBLISHABLE_KEY: "e2e-local",
    },
    stdio: ["ignore", "ignore", process.env.E2E_SERVER_LOG === "1" ? "inherit" : "ignore"],
  });
  const stop = async () => {
    app.kill();
    auth.close();
    await drop();
  };

  const deadline = Date.now() + 60_000;
  while (!(await fetch(`${base}/bot`).then((r) => r.ok, () => false))) {
    if (Date.now() > deadline || app.exitCode !== null) {
      await stop();
      throw new Error(`next start did not answer at ${base}; E2E_SERVER_LOG=1 shows why`);
    }
    await new Promise((r) => setTimeout(r, 250));
  }
  // The test workers start after this and inherit it.
  process.env.E2E_BASE_URL = base;
  process.env.E2E_ADMIN_URL = url("kestrel");
  return stop;
}
