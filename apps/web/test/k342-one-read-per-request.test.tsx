// K-342: a list page's tab title and body share one read of each shared cache entry per request
// (decision 0414). Outside a Worker request `perRequest` never memoizes, so this file stands in a
// request context and counts every sharedRead by its key. The reads themselves run against the local test database.
import { beforeEach, describe, expect, it, vi } from "vitest";

const reads = vi.hoisted(() => new Map<string, number>());
// One request: lib/requestCache memoizes by the Worker's ExecutionContext (K-925), so each request here
// has its own context object, as each does on the Worker.
const worker = vi.hoisted(() => ({ ctx: {} as object }));

vi.mock("@opennextjs/cloudflare", async (orig) => ({
  ...(await orig<object>()),
  getCloudflareContext: () => ({ env: {}, cf: {}, ctx: worker.ctx }),
}));

vi.mock("@/lib/cache", async (orig) => {
  const real = await orig<typeof import("@/lib/cache")>();
  return {
    ...real,
    sharedRead: ((key, read, opts) => {
      const k = real.sharedKey(key);
      reads.set(k, (reads.get(k) ?? 0) + 1);
      return real.sharedRead(key, read, opts);
    }) as typeof real.sharedRead,
  };
});

vi.mock("@/lib/auth", async (orig) => ({
  ...(await orig<typeof import("@/lib/auth")>()),
  currentUserId: async () => null,
}));

// No district cookie in this request: the people page then charts Congress (K-598).
vi.mock("@/lib/data/reps", async (orig) => ({ ...(await orig<object>()), readDistrictCookie: async () => null }));

// No district map is loaded in the test database; the page then answers not found after its read.
vi.mock("@/lib/data/dashboards", async (orig) => ({
  ...(await orig<typeof import("@/lib/data/dashboards")>()),
  districtMap: async () => null,
}));

type Search = Record<string, string | string[] | undefined>;
type Page = (props: { params?: Promise<unknown>; searchParams: Promise<Search> }) => Promise<unknown>;
type Meta = (props: { params?: Promise<unknown>; searchParams: Promise<Search> }) => Promise<unknown>;

/** Run the title and the body as Next.js does for one request: each awaits its own copy of the props. */
async function request(mod: { default: unknown; generateMetadata: unknown }, sp: Search, params?: unknown) {
  const props = () => ({ searchParams: Promise.resolve({ ...sp }), params: Promise.resolve(params) });
  await (mod.generateMetadata as Meta)(props());
  await (mod.default as Page)(props());
}

function readOnce(...prefixes: string[]) {
  expect(reads.size).toBeGreaterThan(0);
  for (const prefix of prefixes) {
    const keys = [...reads.keys()].filter((k) => k.startsWith(JSON.stringify(["shared", prefix]).slice(0, -1)));
    expect(keys, prefix).not.toHaveLength(0);
    for (const k of keys) expect(reads.get(k), k).toBe(1);
  }
  for (const [k, n] of reads) expect(n, k).toBe(1);
}

beforeEach(() => {
  reads.clear();
  worker.ctx = {};
});

describe("one shared read per request (K-342)", () => {
  it("people: the legislature list and the directory page are each read once", async () => {
    await request(await import("@/app/(public)/people/(index)/page"), { leg: "wa", sort: "name" });
    readOnce("directory-legislatures", "legislators");
  });

  it("district map: the map's entry is read once", async () => {
    const mod = await import("@/app/(public)/dashboards/districts/[map]/page");
    // The test database has no maps, so the body ends in notFound() after its read.
    await expect(request(mod, {}, { map: "wa-house" })).rejects.toThrow(/NEXT_HTTP_ERROR_FALLBACK;404|NEXT_NOT_FOUND/);
    readOnce("district-map");
  });

  it("executive orders: the orders entry is read once", async () => {
    await request(await import("@/app/(public)/executive-orders/page"), { j: ["wa", "us"], status: "active" });
    readOnce("executive-orders");
  });

  it("bills: the legislature list is read once", async () => {
    await request(await import("@/app/(public)/bills/(index)/page"), { state: "wa" });
    readOnce("bill-legislatures");
  });

  it("a second request reads again", async () => {
    const mod = await import("@/app/(public)/executive-orders/page");
    await request(mod, {});
    worker.ctx = {};
    await request(mod, {});
    // K-413 adds the legislature list, also read once per request.
    expect([...reads.values()].every((n) => n === 2)).toBe(true);
    expect(reads.size).toBeGreaterThan(0);
  });
});
