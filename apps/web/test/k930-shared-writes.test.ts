// K-930 (decision 0831): R2 refused writes to one key (code 10058) on /law, because every request
// that met a stale entry asked the data cache to refresh it, and each refresh wrote the same key.
// On a Worker, sharedRead now keeps the text it just got in the isolate for ten seconds, so a burst
// of requests reaches the data cache once. Outside a Worker request nothing changes.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const store = new Map<string, string>();
let lookups = 0;
let inWorker = true;
/** Held by every lookup before it answers; a test sets it to make the lookup slow, or never end. */
let gate: (() => Promise<void>) | null = null;
const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));
/** The timers a waiter polls on (WAIT_STEP_MS in lib/cache.ts). Counted, not timed: a clock measures how busy the machine is. */
const pollTimers = (spy: { mock: { calls: unknown[][] } }) => spy.mock.calls.filter((c) => c[1] === 20).length;

beforeEach(() => {
  store.clear();
  lookups = 0;
  inWorker = true;
  gate = null;
  vi.resetModules();
  vi.doMock("next/cache", () => ({
    unstable_cache: (fill: () => Promise<string>, parts: string[]) => async () => {
      lookups += 1;
      if (gate) await gate();
      const k = parts.join(",");
      if (!store.has(k)) store.set(k, await fill());
      return store.get(k)!;
    },
  }));
  vi.doMock("@/lib/requestCache", () => ({ requestContext: () => (inWorker ? {} : null) }));
});
afterEach(() => {
  vi.doUnmock("next/cache");
  vi.doUnmock("@/lib/requestCache");
});

describe("decode", () => {
  it("gives the same value with or without the Date marker, and skips the reviver without it", async () => {
    const { decode, encode } = await import("@/lib/cache");
    const plain = { a: [1, { b: "x" }], c: null, d: "date" };
    // A value that spells the marker only takes the slow path; it still comes back as it went in.
    expect(decode(encode({ d: "\\u0000date" }))).toEqual({ d: "\\u0000date" });
    const spy = vi.spyOn(JSON, "parse");
    const text = encode(plain);
    spy.mockClear();
    const out = decode(text);
    const calls = [...spy.mock.calls];
    expect(out).toEqual(plain);
    expect(calls).toHaveLength(1);
    expect(calls[0]).toHaveLength(1); // no reviver
    const dated = { at: new Date("2027-01-30T07:30:00.000Z"), rows: [{ at: new Date("2027-02-01T00:00:00.000Z") }] };
    const back = decode<typeof dated>(encode(dated));
    expect(back).toEqual(dated);
    expect(back.rows[0]!.at).toBeInstanceOf(Date);
    spy.mockRestore();
  });
});

describe("sharedRead on a Worker", () => {
  it("asks the data cache once for a burst of reads of one key, within ten seconds", async () => {
    const { sharedRead } = await import("@/lib/cache");
    let clock = 1_000_000;
    const get = () => sharedRead(["law", "hub"], async () => "hub", { now: () => clock });
    expect(await Promise.all([get(), get(), get()])).toEqual(["hub", "hub", "hub"]);
    clock += 5_000;
    expect(await get()).toBe("hub");
    // One request owned the lookup; the others waited on their own timers for its answer.
    expect(lookups).toBe(1);
    clock += 6_000;
    await get();
    expect(lookups).toBe(2);
  });

  it("serves the remembered text, a little past ten seconds, while another request owns the lookup", async () => {
    const { sharedRead } = await import("@/lib/cache");
    let clock = 1_000_000;
    const get = () => sharedRead(["law", "hub"], async () => "hub", { now: () => clock });
    await get();
    expect(lookups).toBe(1);
    clock += 11_000; // past ten seconds: the next request owns a refresh
    let release!: () => void;
    gate = () => new Promise<void>((resolve) => (release = resolve));
    const owner = get();
    const timers = vi.spyOn(globalThis, "setTimeout");
    expect(await Promise.all([get(), get(), get()])).toEqual(["hub", "hub", "hub"]);
    expect(pollTimers(timers)).toBe(0); // no waiting: the remembered text answered
    timers.mockRestore();
    expect(lookups).toBe(2);
    release();
    expect(await owner).toBe("hub");
  });

  it("with nothing remembered, a waiter polls its own timer and reads for itself when the owner never answers", async () => {
    const { sharedRead } = await import("@/lib/cache");
    const clock = 1_000_000;
    // The owner's lookup never settles, as a cancelled request's I/O never does.
    gate = () => new Promise<void>(() => undefined);
    void sharedRead(["law", "hub"], async () => "from-owner", { now: () => clock });
    gate = null;
    const timers = vi.spyOn(globalThis, "setTimeout");
    const started = Date.now();
    expect(await sharedRead(["law", "hub"], async () => "from-waiter", { now: () => clock })).toBe("from-waiter");
    const waited = Date.now() - started;
    expect(pollTimers(timers)).toBeGreaterThan(0);
    timers.mockRestore();
    expect(waited).toBeGreaterThanOrEqual(250); // it waited the 300 ms for the owner
    expect(waited).toBeLessThan(1_500); // and then did not hang
    expect(lookups).toBe(2);
  });

  it("a cancelled owner costs only its lease: after it runs out, the next request owns the lookup", async () => {
    const { sharedRead } = await import("@/lib/cache");
    let clock = 1_000_000;
    gate = () => new Promise<void>(() => undefined);
    void sharedRead(["law", "hub"], async () => "from-owner", { now: () => clock });
    gate = null;
    clock += 3_001;
    const timers = vi.spyOn(globalThis, "setTimeout");
    expect(await sharedRead(["law", "hub"], async () => "next", { now: () => clock })).toBe("next");
    expect(pollTimers(timers)).toBe(0); // took the lease itself, no waiting
    timers.mockRestore();
    // and the answer is remembered for the requests after it
    expect(await sharedRead(["law", "hub"], async () => "again", { now: () => clock })).toBe("next");
    expect(lookups).toBe(2);
  });

  it("a failed owner lets a waiter go at once, not after the full wait", async () => {
    const { sharedRead } = await import("@/lib/cache");
    const clock = 1_000_000;
    gate = async () => {
      await sleep(40);
      throw new Error("lookup failed");
    };
    const owner = sharedRead(["law", "hub"], async () => "x", { now: () => clock }).catch((e: Error) => e.message);
    gate = null;
    const started = Date.now();
    expect(await sharedRead(["law", "hub"], async () => "from-waiter", { now: () => clock })).toBe("from-waiter");
    expect(Date.now() - started).toBeLessThan(250);
    expect(await owner).toBe("lookup failed");
  });

  it("hands a shared read a public connection with no user, so no private data reaches the memory", async () => {
    const { sharedRead } = await import("@/lib/cache");
    const who = await sharedRead(["k930-who"], async (client) => {
      const user = await client.query<{ u: string | null }>("select current_setting('app.user_id', true) as u");
      const ro = await client.query<{ transaction_read_only: string }>("show transaction_read_only");
      return { user: user.rows[0]!.u, readOnly: ro.rows[0]!.transaction_read_only };
    });
    expect(who).toEqual({ user: "", readOnly: "on" });
  });

  it("keeps keys apart", async () => {
    const { sharedRead } = await import("@/lib/cache");
    expect(await sharedRead(["a"], async () => "A")).toBe("A");
    expect(await sharedRead(["b"], async () => "B")).toBe("B");
    expect(await sharedRead(["a"], async () => "other")).toBe("A");
  });

  it("never keeps a miss, so a record published at once shows", async () => {
    const { sharedRead } = await import("@/lib/cache");
    let stored: string | null = null;
    const get = () => sharedRead(["m"], async () => stored);
    expect(await get()).toBeNull();
    stored = "now";
    expect(await get()).toBe("now");
  });

  it("is bounded: an answer too large to keep is not kept, and old ones leave", async () => {
    const { sharedRead, RECENT_MAX_ENTRIES } = await import("@/lib/cache");
    const big = "x".repeat(2_000_000);
    await sharedRead(["big"], async () => big);
    await sharedRead(["big"], async () => big);
    expect(lookups).toBe(2);
    for (let i = 0; i < RECENT_MAX_ENTRIES + 5; i++) await sharedRead(["small", i], async () => `v${i}`);
    const before = lookups;
    await sharedRead(["small", 0], async () => "v0");
    expect(lookups).toBe(before + 1);
  });

  it("does nothing outside a Worker request", async () => {
    inWorker = false;
    const { sharedRead } = await import("@/lib/cache");
    await sharedRead(["law", "hub"], async () => "hub");
    await sharedRead(["law", "hub"], async () => "hub");
    expect(lookups).toBe(2);
  });
});
