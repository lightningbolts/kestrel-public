// K-928 (decision 0830): the Next.js pin, the pnpm patch and the installed renderer agree.
// The patch (decision 0481) edits one minified file, so a Next.js bump that forgets it fails here
// instead of shipping an empty not-found document again.
import { existsSync, readFileSync } from "node:fs";
import { createRequire } from "node:module";
import { dirname, join } from "node:path";
import { describe, expect, it } from "vitest";

const root = join(__dirname, "..", "..", "..");
const rootPkg = JSON.parse(readFileSync(join(root, "package.json"), "utf8"));
const webPkg = JSON.parse(readFileSync(join(root, "apps/web/package.json"), "utf8"));
const nextDir = dirname(createRequire(import.meta.url).resolve("next/package.json"));
const RENDERER = "dist/compiled/next-server/app-page.runtime.prod.js";

describe("Next.js pin and patch", () => {
  it("pins one exact Next.js version, and the same eslint-config-next", () => {
    expect(webPkg.dependencies.next).toMatch(/^15\.\d+\.\d+$/);
    expect(webPkg.devDependencies["eslint-config-next"]).toBe(webPkg.dependencies.next);
  });

  it("runs the security release or newer (15.5.31 fixes the December 2026 advisories)", () => {
    const [major, minor, patch] = webPkg.dependencies.next.split(".").map(Number);
    expect(major * 1_000_000 + minor * 1_000 + patch).toBeGreaterThanOrEqual(15_005_031);
  });

  it("registers a patch keyed to that exact version, and the file exists", () => {
    const key = `next@${webPkg.dependencies.next}`;
    const file = rootPkg.pnpm.patchedDependencies[key];
    expect(Object.keys(rootPkg.pnpm.patchedDependencies).filter((k) => k.startsWith("next@"))).toEqual([key]);
    expect(file).toBe(`patches/${key}.patch`);
    expect(existsSync(join(root, file))).toBe(true);
  });

  it("has the installed Next.js at the pinned version, with the patch applied", () => {
    expect(JSON.parse(readFileSync(join(nextDir, "package.json"), "utf8")).version).toBe(webPkg.dependencies.next);
    const renderer = readFileSync(join(nextDir, RENDERER), "utf8");
    expect(renderer).toContain("__k423AccessFallback");
    // One insertion, in the catch of renderToStream, before the not-found tree is built.
    expect(renderer.split("__k423AccessFallback=").length - 1).toBe(1);
    expect(renderer).toContain('"/_not-found/page"');
  });

  it("carries React's lost wake-up fix in both browser builds (K-1217, decision 0984)", () => {
    for (const mode of ["production", "development"]) {
      const react = readFileSync(join(nextDir, `dist/compiled/react-dom/cjs/react-dom-client.${mode}.js`), "utf8");
      const ping = /function pingSuspendedRoot\([\s\S]*?ensureRootIsScheduled\(root\);/.exec(react)?.[0] ?? "";
      // Once when the root cannot start over, and once when it is being drawn: the fix.
      expect(ping.split("workInProgressRootPingedLanes |= pingedLanes").length - 1, mode).toBe(2);
    }
  });

  it("puts the hydration cursor back before React draws an element again (K-1234, decision 1002)", () => {
    for (const mode of ["production", "development"]) {
      const react = readFileSync(join(nextDir, `dist/compiled/react-dom/cjs/react-dom-client.${mode}.js`), "utf8");
      const replay = /function replaySuspendedUnitOfWork\([\s\S]*?function throwAndUnwindWorkLoop\(/.exec(react)?.[0] ?? "";
      expect(replay, mode).toContain("nextHydratableInstance = fiber.stateNode");
      expect(replay.indexOf("popToNextHostParent(fiber)"), mode).toBeLessThan(replay.indexOf("unwindInterruptedWork("));
    }
  });
});
