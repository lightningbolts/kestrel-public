// K-950 (decision 0850): the Worker script stays under its gzip budget, and the deploy build runs
// the check after the OpenNext build. Browser-only libraries stay out of the server bundle.
import { spawnSync } from "node:child_process";
import { randomBytes } from "node:crypto";
import { mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, describe, expect, it } from "vitest";

const here = import.meta.dirname;
const root = join(here, "..");
const read = (p: string) => readFileSync(join(root, p), "utf8");
const scriptPath = join(root, "scripts/check-worker-size.mjs");
// The script is plain JavaScript, so it is loaded by path and not typed.
const script = (await import(/* @vite-ignore */ scriptPath)) as {
  NEW_GZIP_KIB: number;
  MAX_GZIP_KIB: number;
  gzipBytesOf(file: string): { rawBytes: number; gzipBytes: number };
  checkWorkerSize(
    file: string,
    maxGzipKib?: number,
  ): { file: string; rawBytes: number; gzipBytes: number; gzipKib: number; maxGzipKib: number; ok: boolean };
  formatResult(result: { rawBytes: number; gzipKib: number; maxGzipKib: number }): string;
};

const tempDirs: string[] = [];
function tempFile(name: string, content: string | Buffer): string {
  const dir = mkdtempSync(join(tmpdir(), "k950-"));
  tempDirs.push(dir);
  const file = join(dir, name);
  writeFileSync(file, content);
  return file;
}
afterEach(() => {
  for (const dir of tempDirs.splice(0)) rmSync(dir, { recursive: true, force: true });
});

describe("the Worker size budget", () => {
  it("is about 10% above the measured post-change size", () => {
    expect(script.NEW_GZIP_KIB).toBeCloseTo(2705.3, 1);
    expect(script.MAX_GZIP_KIB).toBeGreaterThan(script.NEW_GZIP_KIB * 1.05);
    expect(script.MAX_GZIP_KIB).toBeLessThan(script.NEW_GZIP_KIB * 1.15);
  });

  it("passes a script under the budget and prints its size", () => {
    const file = tempFile("worker.js", "const answer = 42;\n".repeat(200));
    const result = script.checkWorkerSize(file, 1);
    expect(result.ok).toBe(true);
    expect(result.rawBytes).toBe(3800);
    expect(result.gzipBytes).toBeGreaterThan(0);
    expect(script.formatResult(result)).toMatch(/3,800 bytes raw, \d+\.\d\d KiB gzip \(budget 1 KiB\)/);
    const cli = spawnSync(process.execPath, [scriptPath, file, "--budget-kib", "1"], { encoding: "utf8", timeout: 20_000 });
    expect(cli.status).toBe(0);
    expect(cli.stdout).toContain("3,800 bytes raw");
    expect(cli.stdout).toContain("gzip");
  });

  it("fails a script over the budget", () => {
    // Random bytes barely compress, so 8 KiB raw is over a 1 KiB budget.
    const file = tempFile("worker.js", randomBytes(8192));
    const result = script.checkWorkerSize(file, 1);
    expect(result.ok).toBe(false);
    expect(result.gzipKib).toBeGreaterThan(1);
    const cli = spawnSync(process.execPath, [scriptPath, file, "--budget-kib", "1"], { encoding: "utf8", timeout: 20_000 });
    expect(cli.status).toBe(1);
    expect(cli.stdout).toContain("bytes raw");
    expect(cli.stderr).toMatch(/over the 1 KiB budget/);
  });

  it("fails when the worker script file is missing", () => {
    const missing = join(root, "does-not-exist-k950-worker.js");
    expect(() => script.gzipBytesOf(missing)).toThrow(/not found/);
    expect(() => script.checkWorkerSize(missing, 1)).toThrow(/not found/);
    const cli = spawnSync(process.execPath, [scriptPath, missing], { encoding: "utf8", timeout: 20_000 });
    expect(cli.status).toBe(1);
    expect(cli.stderr).toMatch(/not found/);
  });
});

describe("the deploy build checks the size and keeps the script small", () => {
  it("runs the check after the OpenNext build and preload limit in every build that ships or previews", () => {
    const scripts = (JSON.parse(read("package.json")) as { scripts: Record<string, string> }).scripts;
    for (const name of ["deploy", "preview", "build:worker"]) {
      expect(scripts[name], name).toMatch(
        /KESTREL_PRELOAD=hot opennextjs-cloudflare build && node scripts\/preload-hot-routes\.mjs && node scripts\/dedupe-manifests\.mjs && node scripts\/check-worker-size\.mjs/,
      );
    }
  });

  it("minifies the uploaded script, keeps stack traces readable, and drops function names", () => {
    const source = read("wrangler.jsonc")
      .replace(/^\s*\/\/.*$/gm, "")
      .replace(/,\s*([}\]])/g, "$1");
    const config = JSON.parse(source) as { minify?: boolean; keep_names?: boolean; upload_source_maps?: boolean };
    expect(config.minify).toBe(true);
    expect(config.keep_names).toBe(false);
    expect(config.upload_source_maps).toBe(true);
  });

  it("aliases browser-only libraries to nothing on the server build only", async () => {
    const { default: config } = await import("../next.config");
    const webpack = function () {} as unknown as { NormalModuleReplacementPlugin: new (...args: unknown[]) => unknown };
    webpack.NormalModuleReplacementPlugin = class {};
    const run = (isServer: boolean) => {
      type FakeConfig = { resolve: { alias?: Record<string, unknown> }; plugins: unknown[] };
      const input: FakeConfig = { resolve: {}, plugins: [] };
      const out = (config.webpack as unknown as (c: FakeConfig, ctx: { isServer: boolean; webpack: unknown }) => FakeConfig)(
        input,
        { isServer, webpack },
      );
      return out.resolve.alias ?? {};
    };
    const server = run(true);
    for (const name of ["maplibre-gl$", "pmtiles$", "pdfjs-dist$"]) expect(server[name], name).toBe(false);
    const client = run(false);
    for (const name of ["maplibre-gl$", "pmtiles$", "pdfjs-dist$"]) expect(client[name], name).toBeUndefined();
  });
});
