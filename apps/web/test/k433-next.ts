// A production build of the web app served by `next start`, for tests that read pages the way a
// browser gets them (K-423, K-433; decision 0491). Every such test file shares one build per test
// run: the first file to get here builds into .next while holding a lock, and the others wait for it,
// because two `next build` runs into one folder at once break each other. A run that was killed
// leaves its lock behind, with the id of the process that held it.
import { spawn, type ChildProcess } from "node:child_process";
import { createHash, randomUUID } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { vi } from "vitest";

// The first request to a fresh server loads the page's code: 2 to 3 seconds alone, over 5 while the
// whole suite runs beside it. vitest's 5-second default is not something these files check, so each
// file that imports this one gets 30 seconds a test. A test that names its own limit keeps it.
vi.setConfig({ testTimeout: 30_000 });

const APP_DIR = fileURLToPath(new URL("..", import.meta.url));
const NEXT_BIN = fileURLToPath(new URL("../node_modules/next/dist/bin/next", import.meta.url));
const LOCK = join(tmpdir(), `kestrel-next-build-${createHash("sha256").update(APP_DIR).digest("hex").slice(0, 12)}`);
// Test files run in worker processes forked from one Vitest process, so its id names this run.
const MARKER = join(APP_DIR, ".next", `test-build-${process.ppid}`);
const STALE_MS = 20 * 60_000;

// Servers beside their browsers use about 1 GB each. Seventeen at once, for two test runs on one host,
// filled its memory and timed out tests with nothing wrong, so this many run on a host at a time.
const SERVERS = 6;
const TURN_MS = 8 * 60_000;

/** Whether a folder's holder is gone. Without a readable holder, once the longest a build takes has passed. */
function abandoned(path: string, held: { mtimeMs: number }): boolean {
  try {
    process.kill(Number(readFileSync(join(path, "pid"), "utf8")), 0);
    return false;
  } catch (e) {
    return (e as NodeJS.ErrnoException).code === "ESRCH" || Date.now() - held.mtimeMs > STALE_MS;
  }
}

/** Takes a folder as a lock if no running process holds it. */
function take(path: string): boolean {
  try {
    mkdirSync(path);
    writeFileSync(join(path, "pid"), String(process.pid));
    return true;
  } catch {
    const held = statSync(path, { throwIfNoEntry: false });
    if (held && abandoned(path, held)) {
      // Every waiting file sees an abandoned lock at once. Only the one that makes this folder removes
      // it: a second removal would take the lock the first had just made, and both would hold it.
      try {
        mkdirSync(`${path}-left-${held.ino}-${Math.trunc(held.mtimeMs)}`);
        rmSync(path, { recursive: true, force: true });
      } catch {
        // Another file is removing it.
      }
    }
    return false;
  }
}

/** Waits for one of the host's server places and returns its release. A file never waits so long that
 *  its own time runs out: after eight minutes it goes ahead without a place. */
async function turn(): Promise<() => void> {
  const until = Date.now() + TURN_MS;
  while (Date.now() < until) {
    for (let i = 0; i < SERVERS; i++) {
      const place = join(tmpdir(), `kestrel-next-server-${i}`);
      if (take(place)) return () => rmSync(place, { recursive: true, force: true });
    }
    await wait(500);
  }
  return () => {};
}

const wait = (ms: number) => new Promise((r) => setTimeout(r, ms));

function run(args: string[], env: NodeJS.ProcessEnv): Promise<string> {
  return new Promise((resolve, reject) => {
    const child = spawn(process.execPath, [NEXT_BIN, ...args], { cwd: APP_DIR, env, stdio: ["ignore", "pipe", "pipe"] });
    let out = "";
    child.stdout.on("data", (d) => (out += d));
    child.stderr.on("data", (d) => (out += d));
    child.on("error", reject);
    child.on("close", (code) => (code === 0 ? resolve(out) : reject(new Error(`next ${args[0]} failed:\n${out}`))));
  });
}

/** Builds the app once for this test run (`next build`, as `npm run build` does). */
export async function buildOnce(): Promise<void> {
  while (!take(LOCK)) await wait(1000);
  try {
    if (existsSync(MARKER)) return;
    // Local only: KESTREL_REUSE_BUILD=1 serves the build already in .next, for a run that changed
    // only test files (K-1046). CI never sets it.
    if (process.env.KESTREL_REUSE_BUILD === "1" && existsSync(join(APP_DIR, ".next", "BUILD_ID"))) return;
    await run(["build"], { ...process.env, NODE_ENV: "production", NEXT_TELEMETRY_DISABLED: "1" });
    writeFileSync(MARKER, "");
  } finally {
    rmSync(LOCK, { recursive: true, force: true });
  }
}

function freePort(): Promise<number> {
  return new Promise((resolve, reject) => {
    const s = createServer();
    s.once("error", reject);
    s.listen(0, "127.0.0.1", () => {
      const addr = s.address();
      const port = typeof addr === "object" && addr ? addr.port : 0;
      s.close(() => resolve(port));
    });
  });
}

export type NextServer = { base: string; stop: () => void };

/**
 * Serves the build with `next start`, reading the given web and billing database URLs. `next start`
 * takes its Hyperdrive bindings from wrangler.jsonc, which names the `kestrel` database, so the
 * bindings point at the test's database instead. `env` adds run-time settings, such as a local
 * stand-in for Click's Auth server (K-441).
 */
export async function startNext(web: string, billing: string, env: Record<string, string> = {}): Promise<NextServer> {
  await buildOnce();
  const release = await turn();
  const port = await freePort();
  const base = `http://127.0.0.1:${port}`;
  const server: ChildProcess = spawn(process.execPath, [NEXT_BIN, "start", "-p", String(port), "-H", "127.0.0.1"], {
    cwd: APP_DIR,
    env: {
      ...process.env,
      NODE_ENV: "production",
      NEXT_TELEMETRY_DISABLED: "1",
      KESTREL_WEB_DATABASE_URL: web,
      KESTREL_BILLING_DATABASE_URL: billing,
      // Every server serves one build, so they share .next/cache. One reading another database would
      // otherwise answer with this one's rows, such as a list of legislatures missing this test's.
      KESTREL_CACHE_SCOPE: randomUUID(),
      CLOUDFLARE_HYPERDRIVE_LOCAL_CONNECTION_STRING_HYPERDRIVE_WEB: web,
      CLOUDFLARE_HYPERDRIVE_LOCAL_CONNECTION_STRING_HYPERDRIVE_BILLING: billing,
      ...env,
    },
    stdio: "ignore",
  });
  const deadline = Date.now() + 60_000;
  for (;;) {
    try {
      await fetch(`${base}/bot`, { redirect: "manual" });
      break;
    } catch {
      if (Date.now() > deadline) {
        server.kill();
        release();
        throw new Error(`next start did not answer at ${base}`);
      }
      await wait(250);
    }
  }
  return {
    base,
    stop: () => {
      server.kill();
      release();
    },
  };
}
