// K-930 fix round (decision 0831): (1) an owner whose lease ran out, or a waiter that read for
// itself, must not overwrite newer remembered text when it finishes late; (2) a page's shared
// connection is dropped when a read on it fails, so the next read opens a new one.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { admin } from "./fixtures";

const sleep = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms));
/** One entry per data-cache lookup, in the order they start: null answers at once. */
let holds: Array<(() => Promise<void>) | null> = [];

describe("a late finisher does not overwrite newer remembered text", () => {
  beforeEach(() => {
    holds = [];
    vi.resetModules();
    vi.doMock("next/cache", () => ({
      // Reads first, then waits for its hold: the text is stamped when it was read, and answers late.
      unstable_cache: (fill: () => Promise<string>) => async () => {
        const hold = holds.shift() ?? null;
        const text = await fill();
        if (hold) await hold();
        return text;
      },
    }));
    vi.doMock("@/lib/requestCache", () => ({ requestContext: () => ({}) }));
  });
  afterEach(() => {
    vi.doUnmock("next/cache");
    vi.doUnmock("@/lib/requestCache");
  });

  it("an owner that finishes after its lease ran out", async () => {
    const { sharedRead } = await import("@/lib/cache");
    let clock = 1_000_000;
    const now = () => clock;
    let release: (() => void) | undefined;
    holds.push(() => new Promise<void>((resolve) => (release = resolve)));
    const owner = sharedRead(["k"], async () => "old", { now });
    await vi.waitFor(() => expect(release).toBeDefined()); // the owner has read "old" (stamped 1_000_000) and waits to answer
    clock += 3_001; // its lease has run out
    holds.push(null);
    expect(await sharedRead(["k"], async () => "new", { now })).toBe("new");
    release!();
    expect(await owner).toBe("old"); // the owner still answers its own request
    // The memory holds the newer text, so the next request is not served the older one.
    expect(await sharedRead(["k"], async () => "third", { now })).toBe("new");
  });

  it("a waiter that read for itself, finishing after a newer read", async () => {
    const { sharedRead } = await import("@/lib/cache");
    let clock = 2_000_000;
    const now = () => clock;
    // The first owner never answers, so the waiter gives up after 300 ms and reads for itself.
    holds.push(() => new Promise<void>(() => undefined));
    void sharedRead(["w"], async () => "owner", { now });
    await sleep(30);
    let release: (() => void) | undefined;
    holds.push(() => new Promise<void>((resolve) => (release = resolve)));
    const waiter = sharedRead(["w"], async () => "waiter", { now });
    await vi.waitFor(() => expect(release).toBeDefined(), { timeout: 5_000 }); // 300 ms of waiting, then its own read, stamped 2_000_000
    clock += 3_001;
    holds.push(null);
    expect(await sharedRead(["w"], async () => "newer", { now })).toBe("newer");
    release!();
    expect(await waiter).toBe("waiter");
    expect(await sharedRead(["w"], async () => "third", { now })).toBe("newer");
  });

  it("a late owner, even after the newer text's ten seconds are over", async () => {
    const { sharedRead } = await import("@/lib/cache");
    let clock = 4_000_000;
    const now = () => clock;
    let release: (() => void) | undefined;
    holds.push(() => new Promise<void>((resolve) => (release = resolve)));
    const owner = sharedRead(["l"], async () => "old", { now });
    await vi.waitFor(() => expect(release).toBeDefined());
    clock += 3_001;
    holds.push(null);
    expect(await sharedRead(["l"], async () => "new", { now })).toBe("new");
    clock += 10_001; // the newer text has run out too
    release!();
    expect(await owner).toBe("old");
    // "old" got no fresh ten seconds: the next request reads again.
    expect(await sharedRead(["l"], async () => "third", { now })).toBe("third");
  });

  it("still keeps a read that is newer than the one remembered", async () => {
    const { sharedRead } = await import("@/lib/cache");
    let clock = 3_000_000;
    const now = () => clock;
    expect(await sharedRead(["n"], async () => "a", { now })).toBe("a");
    clock += 11_000; // the remembered text ran out
    expect(await sharedRead(["n"], async () => "b", { now })).toBe("b");
    expect(await sharedRead(["n"], async () => "c", { now })).toBe("b");
  });
});

describe("onOneConnection", () => {
  it("keeps its siblings on the one connection when a read fails early, then reports the failure", async () => {
    vi.resetModules();
    const { onOneConnection, publicConnection } = await import("@/lib/cache");
    const { Client } = await import("pg");
    const connect = vi.spyOn(Client.prototype, "connect");
    const end = vi.spyOn(Client.prototype, "end");
    const on = publicConnection();
    const done: string[] = [];
    // The siblings ask for their turn only after the failure, as a read does that checks its cache first.
    const late = (name: string) => sleep(50).then(() => on.use(async (c) => void (await c.query("select 1"), done.push(name))));
    try {
      await expect(onOneConnection(on, [Promise.reject(new Error("first failure")), late("a"), late("b")])).rejects.toThrow("first failure");
      expect(done).toEqual(["a", "b"]);
      expect(connect).toHaveBeenCalledTimes(1);
      expect(end).toHaveBeenCalledTimes(1);
    } finally {
      vi.restoreAllMocks();
    }
  });
});

describe("publicConnection after a failed read", () => {
  const pidOf = async (client: { query: (q: string) => Promise<{ rows: { pid: number }[] }> }) =>
    (await client.query("select pg_backend_pid() as pid")).rows[0]!.pid;

  it("drops a connection that broke, so the next read works on a new one", async () => {
    vi.resetModules();
    const { publicConnection } = await import("@/lib/cache");
    const on = publicConnection();
    const first = await on.use(pidOf);
    const c = await admin();
    try {
      await c.query("select pg_terminate_backend($1)", [first]);
    } finally {
      await c.end();
    }
    await sleep(100);
    await expect(on.use(pidOf)).rejects.toThrow(); // the read on the dead connection fails
    const next = await on.use(pidOf); // and the one after it does not
    expect(next).not.toBe(first);
    await on.close();
  });

  it("replaces the connection after a plain SQL error too, and the next read works", async () => {
    vi.resetModules();
    const { publicConnection } = await import("@/lib/cache");
    const on = publicConnection();
    const first = await on.use(pidOf);
    await expect(on.use((client) => client.query("select 1 / 0"))).rejects.toThrow(/division by zero/);
    const next = await on.use(pidOf);
    expect(next).not.toBe(first); // replaced, not reused after a failed transaction
    await on.close();
  });
});
