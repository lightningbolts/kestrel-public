import { existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { basename, dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { afterAll, expect, it } from "vitest";
import { RUN_PREFIX, runDir, setup, STALE_RUN_MS, sweepRuns } from "./tmp-setup";

const mine = process.env.KESTREL_TEST_RUN_DIR;
const base = mkdtempSync(join(runDir(), "k1054-"));
afterAll(() => {
  process.env.KESTREL_TEST_RUN_DIR = mine;
});

it("gives every test file the run's folder, and leaves the shared temporary folder where it was", () => {
  expect(basename(runDir()).startsWith(RUN_PREFIX)).toBe(true);
  expect(dirname(runDir())).toBe(tmpdir());
});

it("removes the folder, and what tests left in it, when the run ends", () => {
  const end = setup();
  const run = runDir();
  expect(run).not.toBe(mine);
  mkdirSync(join(run, "k1030-abc123"));
  end();
  expect(existsSync(run)).toBe(false);
});

it("removes a killed run's folder once it is old, and nothing else", () => {
  const [run, other] = [join(base, `${RUN_PREFIX}old`), join(base, "someone-elses")];
  mkdirSync(run);
  mkdirSync(other);
  sweepRuns(base);
  expect(existsSync(run)).toBe(true);
  sweepRuns(base, Date.now() + STALE_RUN_MS + 60_000);
  expect(existsSync(run)).toBe(false);
  expect(existsSync(other)).toBe(true);
});

it("has no test that makes a folder in the shared temporary folder and leaves it", () => {
  const here = fileURLToPath(new URL(".", import.meta.url));
  const left = readdirSync(here)
    .filter((f) => /\.tsx?$/.test(f) && f !== "tmp-setup.ts" && f !== basename(fileURLToPath(import.meta.url)))
    .filter((f) => {
      const text = readFileSync(join(here, f), "utf8");
      return /mkdtemp(Sync)?\([^;]*tmpdir\(\)/.test(text) && !/rmSync\(/.test(text);
    });
  expect(left, "use runDir() from tmp-setup.ts").toEqual([]);
});
