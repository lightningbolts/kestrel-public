// Fails the build when the Worker script Cloudflare would upload passes a gzip budget (K-950,
// decisions 0850 and 0867). Cloudflare fetches and compiles the script before a new copy can answer, so its
// gzip size is the cold-start cost that a local run from disk cannot show.
//
// Run after the OpenNext build (the package scripts do):
//   node scripts/check-worker-size.mjs
// It runs `wrangler deploy --dry-run --outdir <temp>` and measures the bundle there. A path may be
// passed instead, which is what the tests use:
//   node scripts/check-worker-size.mjs worker.js [--budget-kib 2976]
import { spawnSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync, statSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { gzipSync } from "node:zlib";

const root = join(dirname(fileURLToPath(import.meta.url)), "..");

// Measured 2026-12-22 after K-970 (decision 0867): 10,385,327 bytes raw, 2,705.30 KiB gzip.
// The budget is about 10% above that.
export const NEW_GZIP_KIB = 2705.3;
export const MAX_GZIP_KIB = 2976;
export const MAX_GZIP_BYTES = MAX_GZIP_KIB * 1024;

/** Gzip size in bytes of the script at `file`; throws when the file is missing. */
export function gzipBytesOf(file) {
  try {
    return { rawBytes: statSync(file).size, gzipBytes: gzipSync(readFileSync(file)).length };
  } catch (error) {
    if (error && typeof error === "object" && "code" in error && error.code === "ENOENT") {
      throw new Error(`worker script not found: ${file}`);
    }
    throw error;
  }
}

/** Checks `file` against `maxGzipKib`; returns the sizes and whether it passed. */
export function checkWorkerSize(file, maxGzipKib = MAX_GZIP_KIB) {
  const { rawBytes, gzipBytes } = gzipBytesOf(file);
  const budgetBytes = Math.floor(maxGzipKib * 1024);
  return {
    file,
    rawBytes,
    gzipBytes,
    gzipKib: gzipBytes / 1024,
    maxGzipKib,
    ok: gzipBytes <= budgetBytes,
  };
}

export function formatResult(result) {
  return (
    `worker script: ${result.rawBytes.toLocaleString("en-US")} bytes raw, ` +
    `${result.gzipKib.toFixed(2)} KiB gzip (budget ${result.maxGzipKib} KiB)`
  );
}

function dryRunBundle() {
  const dir = mkdtempSync(join(tmpdir(), "kestrel-worker-size-"));
  try {
    const wrangler = join(root, "node_modules", ".bin", "wrangler");
    const run = spawnSync(wrangler, ["deploy", "--dry-run", "--outdir", dir], {
      cwd: root,
      encoding: "utf8",
      timeout: 300_000,
      maxBuffer: 16 * 1024 * 1024,
    });
    if (run.error) throw run.error;
    if (run.status !== 0) {
      const detail = `${run.stderr ?? ""}\n${run.stdout ?? ""}`.trim().slice(-2000);
      throw new Error(`wrangler deploy --dry-run failed (${run.status}): ${detail}`);
    }
    return join(dir, "worker.js");
  } catch (error) {
    rmSync(dir, { recursive: true, force: true });
    throw error;
  }
}

function main(args) {
  let file = "";
  let budget = MAX_GZIP_KIB;
  for (let i = 0; i < args.length; i++) {
    if (args[i] === "--budget-kib") {
      budget = Number(args[++i]);
      if (!Number.isFinite(budget) || budget <= 0) throw new Error("--budget-kib needs a positive number");
    } else if (args[i].startsWith("--")) {
      throw new Error(`unknown option: ${args[i]}`);
    } else if (!file) {
      file = args[i];
    } else {
      throw new Error(`unexpected argument: ${args[i]}`);
    }
  }
  if (file) {
    const result = checkWorkerSize(resolve(file), budget);
    console.log(formatResult(result));
    if (!result.ok) {
      console.error(`check-worker-size: ${result.gzipKib.toFixed(2)} KiB gzip is over the ${budget} KiB budget`);
      return 1;
    }
    return 0;
  }
  const temp = dryRunBundle();
  try {
    const result = checkWorkerSize(temp, budget);
    console.log(formatResult(result));
    if (!result.ok) {
      console.error(`check-worker-size: ${result.gzipKib.toFixed(2)} KiB gzip is over the ${budget} KiB budget`);
      return 1;
    }
    return 0;
  } finally {
    rmSync(dirname(temp), { recursive: true, force: true });
  }
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  try {
    process.exitCode = main(process.argv.slice(2));
  } catch (error) {
    console.error(`check-worker-size: ${error instanceof Error ? error.message : String(error)}`);
    process.exitCode = 1;
  }
}
