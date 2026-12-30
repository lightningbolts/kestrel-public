// Measures a new Worker copy's first request against its later ones (K-937, decision 0838).
// Run `pnpm build:worker` first (plain `opennextjs-cloudflare build` preloads every route).
// Each trial starts a fresh `wrangler dev --local` (so a fresh workerd), sends the same requests one at a time, and records wall time and the CPU time
// workerd's threads used between request start and end (from /proc, so Linux only).
//
//   node scripts/k937-cold-start.mjs [--trials 7] [--paths /bills,/people] [--profile out.cpuprofile]
//
// Every wait has a timeout, and every child process is killed at the end.
import { spawn } from "node:child_process";
import { readdirSync, readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";

// Wrangler's own copy of ws: Node's built-in WebSocket fails the inspector proxy's handshake.
const WS = createRequire(createRequire(import.meta.url).resolve("wrangler/package.json"))("ws");

const args = process.argv.slice(2);
const opt = (name, fallback) => {
  const i = args.indexOf(`--${name}`);
  return i >= 0 ? args[i + 1] : fallback;
};
const trials = Number(opt("trials", "7"));
const paths = opt("paths", "/bills").split(",");
const profileOut = opt("profile", "");
const db = process.env.KESTREL_DB_NAME ?? "kestrel";
const basePort = Number(opt("port", "8937"));
// A district cookie keeps these requests out of the edge cache, so each one reaches the app.
const headers = { cookie: "kestrel_districts=x" };

function descendants(pid) {
  const out = [pid];
  for (const task of safe(() => readdirSync(`/proc/${pid}/task`), [])) {
    for (const child of safe(() => readFileSync(`/proc/${pid}/task/${task}/children`, "utf8").trim().split(/\s+/).filter(Boolean), [])) {
      out.push(...descendants(Number(child)));
    }
  }
  return out;
}
function safe(fn, fallback) {
  try {
    return fn();
  } catch {
    return fallback;
  }
}
/** Nanoseconds of CPU used so far by every workerd in the tree under `root`. */
function cpuNs(root) {
  let total = 0;
  for (const pid of descendants(root)) {
    const comm = safe(() => readFileSync(`/proc/${pid}/comm`, "utf8").trim(), "");
    if (!comm.includes("workerd")) continue;
    for (const task of safe(() => readdirSync(`/proc/${pid}/task`), [])) {
      const s = safe(() => readFileSync(`/proc/${pid}/task/${task}/schedstat`, "utf8").split(" "), null);
      if (s) total += Number(s[0]);
    }
  }
  return total;
}
async function waitFor(fn, ms, what) {
  const end = Date.now() + ms;
  while (Date.now() < end) {
    if (await fn()) return;
    await new Promise((r) => setTimeout(r, 100));
  }
  throw new Error(`timed out waiting for ${what}`);
}

async function profileSession(inspectorPort) {
  // Wrangler's inspector proxy speaks the Chrome DevTools protocol over a WebSocket.
  const list = await (await fetch(`http://127.0.0.1:${inspectorPort}/json`)).json();
  const ws = new WS(list.find((t) => t.webSocketDebuggerUrl).webSocketDebuggerUrl);
  await new Promise((resolve, reject) => {
    ws.on("open", resolve);
    ws.on("error", reject);
    setTimeout(() => reject(new Error("inspector connect timed out")), 10000);
  });
  let id = 0;
  const pending = new Map();
  ws.on("message", (m) => {
    const msg = JSON.parse(String(m));
    if (msg.id && pending.has(msg.id)) pending.get(msg.id)(msg);
  });
  const send = (method, params = {}) =>
    new Promise((resolve, reject) => {
      const n = ++id;
      pending.set(n, resolve);
      ws.send(JSON.stringify({ id: n, method, params }));
      setTimeout(() => reject(new Error(`${method} timed out`)), 60000);
    });
  await send("Profiler.enable");
  await send("Profiler.setSamplingInterval", { interval: 200 });
  return {
    start: () => send("Profiler.start"),
    stop: async () => (await send("Profiler.stop")).result.profile,
    close: () => ws.close(),
  };
}

async function trial(n) {
  const port = basePort + n;
  const inspector = basePort + 100 + n;
  const env = {
    ...process.env,
    CLOUDFLARE_HYPERDRIVE_LOCAL_CONNECTION_STRING_HYPERDRIVE_WEB: `postgres://kestrel_web:kestrel_web@localhost:5432/${db}`,
    CLOUDFLARE_HYPERDRIVE_LOCAL_CONNECTION_STRING_HYPERDRIVE_BILLING: `postgres://kestrel_billing:kestrel_billing@localhost:5432/${db}`,
  };
  const child = spawn("npx", ["wrangler", "dev", "--local", "--port", String(port), "--inspector-port", String(inspector)], {
    env,
    stdio: ["ignore", "pipe", "pipe"],
    detached: true,
  });
  let log = "";
  child.stdout.on("data", (d) => (log += d));
  child.stderr.on("data", (d) => (log += d));
  const kill = () => safe(() => process.kill(-child.pid, "SIGKILL"));
  try {
    await waitFor(() => log.includes("Ready on"), 120000, "wrangler ready");
    // Workers refuse I/O, timers and random values at the top level; workerd says so in its log.
    if (/Disallowed operation|Uncaught/.test(log)) throw new Error(`startup was refused:\n${log.slice(-2000)}`);
    // Let startup settle, so its CPU does not count against the first request.
    await new Promise((r) => setTimeout(r, 3000));
    const startupCpuMs = Math.round(cpuNs(child.pid) / 1e6);
    const rssMb = Math.round(descendants(child.pid).reduce((n, pid) => n + (safe(() => Number(readFileSync(`/proc/${pid}/statm`, "utf8").split(" ")[1]), 0) * 4) / 1024, 0));
    const prof = profileOut && n === 0 ? await profileSession(inspector) : null;
    const rows = [];
    for (let i = 0; i < 4; i++) {
      for (const p of paths) {
        if (prof && i === 0) await prof.start();
        const cpu0 = cpuNs(child.pid);
        const t0 = performance.now();
        const res = await fetch(`http://localhost:${port}${p}`, { headers, signal: AbortSignal.timeout(60000) });
        await res.arrayBuffer();
        const wall = performance.now() - t0;
        const cpu = (cpuNs(child.pid) - cpu0) / 1e6;
        if (prof && i === 0) writeFileSync(profileOut.replace(/\.cpuprofile$/, "") + `-${p.replace(/\W+/g, "_")}.cpuprofile`, JSON.stringify(await prof.stop()));
        rows.push({ startupCpuMs, rssMb, nth: i + 1, path: p, status: res.status, wallMs: Math.round(wall), cpuMs: Math.round(cpu) });
      }
    }
    prof?.close();
    return rows;
  } finally {
    kill();
  }
}

const all = [];
for (let n = 0; n < trials; n++) all.push(await trial(n));
const median = (xs) => [...xs].sort((a, b) => a - b)[Math.floor(xs.length / 2)];
const result = { trials, paths, startupCpuMs: median(all.map((r) => r[0].startupCpuMs)), rssMb: median(all.map((r) => r[0].rssMb)), first: {}, later: {}, raw: all };
for (const p of paths) {
  const pick = (nth) => all.flatMap((rows) => rows.filter((r) => r.path === p && (nth === 1 ? r.nth === 1 : r.nth > 1)));
  for (const [key, rows] of [["first", pick(1)], ["later", pick(2)]]) {
    (result[key][p] = { wallMs: median(rows.map((r) => r.wallMs)), cpuMs: median(rows.map((r) => r.cpuMs)), statuses: [...new Set(rows.map((r) => r.status))] });
  }
}
console.log(JSON.stringify(result, null, 1));
