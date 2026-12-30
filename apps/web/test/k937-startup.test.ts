// K-937 (decision 0838): the Worker loads the Next server and its busiest pages at startup, so no
// visitor waits on them. Workers refuse I/O, timers and random values at the top level (and the
// deploy fails past 1 s of startup CPU), so what runs there must do none of them.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";

const here = import.meta.dirname;
const root = join(here, "..");
const read = (p: string) => readFileSync(join(root, p), "utf8");
// The script is plain JavaScript, so it is loaded by path and not typed.
const script = (await import(/* @vite-ignore */ join(root, "scripts/preload-hot-routes.mjs"))) as {
  HOT_PAGES: string[];
  limitPreload(source: string, pages?: string[]): string;
};

describe("module scope does no I/O", () => {
  afterEach(() => vi.restoreAllMocks());

  it("lib/isolate.ts reads no network, sets no timer, draws no random value when it loads", async () => {
    const calls: string[] = [];
    const spy = (name: string, target: object, key: string) =>
      vi.spyOn(target as Record<string, (...a: unknown[]) => unknown>, key).mockImplementation(() => {
        calls.push(name);
        return undefined as never;
      });
    spy("fetch", globalThis, "fetch");
    spy("setTimeout", globalThis, "setTimeout");
    spy("setInterval", globalThis, "setInterval");
    spy("getRandomValues", globalThis.crypto, "getRandomValues");
    spy("randomUUID", globalThis.crypto, "randomUUID");
    vi.resetModules();
    await import("@/lib/isolate");
    expect(calls).toEqual([]);
  });

  it("the top level of worker.ts and lib/isolate.ts has no call that needs a request", () => {
    // Top level = lines with no indentation. A call that waits on I/O may sit inside fetch() only.
    for (const file of ["worker.ts", "lib/isolate.ts"]) {
      const top = read(file)
        .split("\n")
        .filter((l) => /^\S/.test(l) && !l.startsWith("//") && !l.startsWith("import ") && !l.startsWith("type ") && !l.startsWith("export {"));
      expect(top.join("\n"), file).not.toMatch(/\b(fetch|setTimeout|setInterval|queueMicrotask|getRandomValues|randomUUID|Math\.random)\s*\(|\bawait\b|\bcaches\b/);
    }
  });

  it("worker.ts imports the Next server handler statically, so it runs at startup", () => {
    expect(read("worker.ts")).toMatch(/^import "\.\/\.open-next\/server-functions\/default\/handler\.mjs";$/m);
  });
});

describe("the hot pages are preloaded and nothing else", () => {
  it("open-next.config.ts preloads at start only when a package script asks, so a plain build still deploys", async () => {
    const behavior = async (value: string | undefined) => {
      vi.stubEnv("KESTREL_PRELOAD", value);
      vi.resetModules();
      const { default: config } = await import("../open-next.config");
      vi.unstubAllEnvs();
      return config.default.routePreloadingBehavior;
    };
    expect(await behavior("hot")).toBe("onStart");
    expect(await behavior(undefined)).toBe("none");
  });

  it("every build that ships or previews the Worker limits the preload first", () => {
    const scripts = (JSON.parse(read("package.json")) as { scripts: Record<string, string> }).scripts;
    for (const name of ["deploy", "preview", "build:worker"]) {
      expect(scripts[name], name).toMatch(/KESTREL_PRELOAD=hot opennextjs-cloudflare build && node scripts\/preload-hot-routes\.mjs/);
    }
  });

  it("names pages that exist, and only a few", () => {
    expect(script.HOT_PAGES.length).toBeLessThanOrEqual(5);
    for (const page of script.HOT_PAGES) {
      const file = join(root, "app", page.replace(/^\//, "").replace(/\/page$/, ""), "page.tsx");
      expect(() => readFileSync(file), page).not.toThrow();
    }
  });

  const loop = "for(let page of Object.keys(appPathsManifest||{}))";
  const handler = `a;await this.prepare();${loop}await load(page).then(x);b`;

  it("limits the app-page loop to the hot pages", () => {
    const out = script.limitPreload(handler, ["/a/page", "/b/page"]);
    expect(out).toContain('.filter((p)=>["/a/page","/b/page"].includes(p))');
    expect(out.startsWith("a;await this.prepare();")).toBe(true);
    expect(out.endsWith("await load(page).then(x);b")).toBe(true);
  });

  it("fails the build when the loop is missing or appears twice, instead of dropping the warm-up", () => {
    expect(() => script.limitPreload("nothing here")).toThrow(/not found/);
    expect(() => script.limitPreload(handler + handler)).toThrow(/twice/);
  });

  it("is safe to run twice", () => {
    const once = script.limitPreload(handler, ["/a/page"]);
    expect(script.limitPreload(once, ["/a/page"])).toBe(once);
  });

  it("finds the loop in the built handler when one has been built", () => {
    let built: string;
    try {
      built = read(".open-next/server-functions/default/apps/web/handler.mjs");
    } catch {
      return; // not built here: CI builds the Worker only on deploy
    }
    expect(() => script.limitPreload(built)).not.toThrow();
  });
});
