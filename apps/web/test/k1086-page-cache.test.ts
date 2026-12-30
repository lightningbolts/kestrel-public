// K-1086 (decision 0944): the Next.js data cache costs nothing to write. R2 billed $81 for it in
// one month.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { STALE_TAGGED, STALE_UNTAGGED } from "@/lib/cache";
import pageCache, { PAGE_CACHE_SECONDS } from "@/lib/pageCache";

const held = new Map<string, Response>();
beforeEach(() => {
  held.clear();
  vi.stubGlobal("caches", {
    open: async () => ({
      match: async (url: string) => held.get(url)?.clone(),
      put: async (url: string, res: Response) => void held.set(url, res),
      delete: async (url: string) => held.delete(url),
    }),
  });
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
  vi.restoreAllMocks();
});

const entry = { kind: "FETCH", data: { body: "é, \u0000date" }, revalidate: 300, tags: ["shared"] };

describe("the page cache", () => {
  it("gives back what was stored, with the time a purge is compared with", async () => {
    const before = Date.now();
    await pageCache.set("k", entry, "fetch");
    const got = await pageCache.get("k", "fetch");
    expect(got.value).toEqual(entry);
    expect(got.lastModified).toBeGreaterThanOrEqual(before);
  });

  it("keeps kinds, keys, and builds apart", async () => {
    vi.stubEnv("OPEN_NEXT_BUILD_ID", "one");
    await pageCache.set("a/../b", entry, "fetch");
    expect(await pageCache.get("a/../b", "cache")).toBeNull();
    expect(await pageCache.get("b", "fetch")).toBeNull();
    vi.stubEnv("OPEN_NEXT_BUILD_ID", "two");
    expect(await pageCache.get("a/../b", "fetch")).toBeNull();
  });

  it("holds an entry as long as lib/cache.ts may serve it", async () => {
    expect(PAGE_CACHE_SECONDS).toBe(Math.max(STALE_TAGGED, STALE_UNTAGGED));
    await pageCache.set("k", entry, "fetch");
    expect([...held.values()][0]!.headers.get("cache-control")).toBe(`max-age=${PAGE_CACHE_SECONDS}`);
  });

  it("deletes an entry", async () => {
    await pageCache.set("k", entry);
    await pageCache.delete("k");
    expect(await pageCache.get("k")).toBeNull();
  });

  it("is a miss, never an error, when the cache fails", async () => {
    vi.spyOn(console, "warn").mockImplementation(() => undefined);
    vi.stubGlobal("caches", { open: async () => Promise.reject(new Error("down")) });
    await expect(pageCache.set("k", entry)).resolves.toBeUndefined();
    await expect(pageCache.get("k")).resolves.toBeNull();
  });

  it("is the one OpenNext uses, and nothing puts the data cache back in R2 or KV", async () => {
    const { default: config } = await import("../open-next.config");
    const use = config.default.override!.incrementalCache as unknown as () => unknown;
    expect(use()).toBe(pageCache);
    expect(readFileSync(join(import.meta.dirname, "../open-next.config.ts"), "utf8")).not.toMatch(/(r2|kv)-incremental-cache/);
  });
});
