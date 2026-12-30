// Shared reads (decisions 0035 and 0062): cached values survive the JSON round trip, and values JSON would
// change silently are refused.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { decode, encode, sharedRead } from "@/lib/cache";

describe("shared read encoding", () => {
  it("keeps Dates as Dates and leaves legislative dates as strings", () => {
    const value = { at: new Date("2027-01-30T07:30:00.000Z"), on: "2027-01-30", rows: [{ n: 1, none: null }] };
    const back = decode<typeof value>(encode(value));
    expect(back).toEqual(value);
    expect(back.at).toBeInstanceOf(Date);
  });

  it("keeps an invalid Date invalid", () => {
    const back = decode<{ at: Date }>(encode({ at: new Date(Number.NaN) }));
    expect(back.at).toBeInstanceOf(Date);
    expect(Number.isNaN(back.at.getTime())).toBe(true);
  });

  it("keeps null, the result of a miss", () => {
    expect(decode(encode(null))).toBeNull();
  });

  it("refuses a Map, a Set, or a bigint", () => {
    expect(() => encode({ m: new Map() })).toThrow(TypeError);
    expect(() => encode({ s: new Set() })).toThrow(TypeError);
    expect(() => encode({ b: 1n })).toThrow(TypeError);
  });
});

describe("sharedRead outside a Next.js request", () => {
  it("reads directly through the same encoding", async () => {
    const row = await sharedRead(["test", "now"], async (client) => {
      const r = await client.query<{ at: Date; on: string }>("select now() as at, date '2027-01-30' as on");
      return r.rows[0];
    });
    expect(row?.at).toBeInstanceOf(Date);
    expect(row?.on).toBe("2027-01-30");
  });
});

describe("sharedRead in a Next.js request", () => {
  // A stand-in for unstable_cache that behaves like Next.js 15: once an entry exists it is returned,
  // stale or not, and only refreshed in the background.
  const store = new Map<string, string>();
  const keys: string[][] = [];

  beforeEach(() => {
    store.clear();
    keys.length = 0;
    vi.resetModules();
    vi.doMock("next/cache", () => ({
      unstable_cache: (fill: () => Promise<string>, parts: string[]) => async () => {
        keys.push(parts);
        const k = parts.join(",");
        if (!store.has(k)) store.set(k, await fill());
        return store.get(k)!;
      },
    }));
  });

  afterEach(() => {
    vi.doUnmock("next/cache");
  });

  it("never stores a miss, so a junk address makes no entry and a new record shows at once (K-413)", async () => {
    const { sharedRead: read } = await import("@/lib/cache");
    let stored: string | null = null;
    const get = () => read(["bill-id", "wa", "2025-26", "1000"], async () => stored);

    expect(await get()).toBeNull();
    expect(store.size).toBe(0); // the miss made no entry
    stored = "42"; // the bill is published
    expect(await get()).toBe("42"); // read at once, not a cached miss
    expect(store.size).toBe(1);
  });

  it("shows an answer that may not be kept, and never stores it (K-1005)", async () => {
    const { sharedRead: read } = await import("@/lib/cache");
    let total: number | null = null; // a place whose first load is still running
    const get = () => read(["overview", "co"], async () => ({ total }), { keep: (v) => v.total !== null });

    expect(await get()).toEqual({ total: null });
    expect(store.size).toBe(0);
    total = 7; // the load has finished
    expect(await get()).toEqual({ total: 7 }); // at once, not the answer from before
    expect(store.size).toBe(1);
    total = 8;
    expect(await get()).toEqual({ total: 7 }); // an answer with totals is kept as before
  });

  it("reads again an old stored miss written before K-413", async () => {
    const { sharedRead: read, sharedKey } = await import("@/lib/cache");
    store.set(sharedKey(["old-miss"]), JSON.stringify({ at: Date.now(), value: null }));
    expect(await read(["old-miss"], async () => "found")).toBe("found");
  });

  it("serves a stale entry while it refreshes, up to its stale limit, then reads directly", async () => {
    const { sharedRead: read, STALE_UNTAGGED } = await import("@/lib/cache");
    let clock = 1_000_000;
    let stored = "first";
    let reads = 0;
    const get = () =>
      read(["home"], async () => {
        reads += 1;
        return stored;
      }, { now: () => clock });

    expect(await get()).toBe("first");
    stored = "second";
    clock += 10 * 60_000; // past the ttl: served at once, Next.js refreshes in the background
    expect(await get()).toBe("first");
    expect(reads).toBe(1);
    clock += STALE_UNTAGGED * 1000; // past the stale limit: read directly, never older than it
    expect(await get()).toBe("second");
    expect(reads).toBe(2);
  });

  it("serves an entry past its stale limit when the direct read fails, never a failed miss", async () => {
    const { sharedRead: read, STALE_UNTAGGED } = await import("@/lib/cache");
    let clock = 1_000_000;
    let down = false;
    const get = () =>
      read(["home-down"], async () => {
        if (down) throw new Error("canceling statement due to statement timeout");
        return "first";
      }, { now: () => clock });

    expect(await get()).toBe("first");
    down = true;
    clock += (STALE_UNTAGGED + 60) * 1000; // past the stale limit, and the database cannot answer
    expect(await get()).toBe("first");

    const miss = () =>
      read(["miss-down"], async () => {
        if (down) throw new Error("connection timeout");
        return null;
      }, { now: () => clock });
    down = false;
    expect(await miss()).toBeNull();
    down = true;
    clock += 10 * 60_000; // a stale miss has nothing to show, so the error stands
    await expect(miss()).rejects.toThrow("connection timeout");
  });

  it("lets a tagged read, which event purges keep current, stay stale longer", async () => {
    const { sharedRead: read, STALE_TAGGED, STALE_UNTAGGED } = await import("@/lib/cache");
    expect(STALE_TAGGED).toBeGreaterThan(STALE_UNTAGGED);
    let clock = 1_000_000;
    let stored = "first";
    const get = () => read(["bill", "b1"], async () => stored, { tags: ["bill:b1"], now: () => clock });
    expect(await get()).toBe("first");
    stored = "second";
    clock += (STALE_UNTAGGED + 60) * 1000;
    expect(await get()).toBe("first");
    clock += STALE_TAGGED * 1000;
    expect(await get()).toBe("second");
  });

  it("gives each key one unambiguous part, so commas cannot make two keys collide", async () => {
    const { sharedRead: read } = await import("@/lib/cache");
    expect(await read(["k", "a,b", "c"], async () => "first")).toBe("first");
    expect(await read(["k", "a", "b,c"], async () => "second")).toBe("second");
    expect(keys.every((parts) => parts.length === 1)).toBe(true);
  });
});
