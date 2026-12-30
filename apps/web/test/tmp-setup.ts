// Vitest global setup: one folder for what a run's browser tests write, removed when it ends (K-1054).
// Those tests write each page they open to a new folder, and none removed them. On 2026-12-24, 13,000
// such folders filled the test machine's shared /tmp quota, and 127 test files failed with "Unknown
// system error -122". TMPDIR itself stays as it is: the database lock (scripts/db/cluster-lock.sh)
// and the limit on Next.js servers (k433-next.ts) live there and must be shared by every run.
import { mkdtempSync, readdirSync, rmSync, statSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";

export const RUN_PREFIX = "kestrel-web-run-";
/** A run that was killed leaves its folder. No run lasts this long, so an older one is nobody's. */
export const STALE_RUN_MS = 6 * 60 * 60 * 1000;

/** Where a test makes its folders. Test files take their environment from the process that ran `setup`. */
export const runDir = (): string => process.env.KESTREL_TEST_RUN_DIR ?? tmpdir();

/** Removes this user's run folders that a killed run left behind. */
export function sweepRuns(base: string, now = Date.now()): void {
  for (const name of readdirSync(base)) {
    if (!name.startsWith(RUN_PREFIX)) continue;
    const path = join(base, name);
    try {
      const st = statSync(path);
      if (st.isDirectory() && st.uid === process.getuid?.() && now - st.birthtimeMs > STALE_RUN_MS) rmSync(path, { recursive: true, force: true });
    } catch {
      // Another run removed it first.
    }
  }
}

export function setup(): () => void {
  const base = tmpdir();
  sweepRuns(base);
  const run = mkdtempSync(join(base, RUN_PREFIX));
  process.env.KESTREL_TEST_RUN_DIR = run;
  return () => {
    delete process.env.KESTREL_TEST_RUN_DIR;
    try {
      rmSync(run, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
    } catch (error) {
      // A browser still closing may write once more; a later run's sweep removes what is left.
      console.warn(`test run folder left at ${run}`, error);
    }
  };
}
