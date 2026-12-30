// K-1052 (decision 0920): lib/kept.ts serves an entry only for the version it was read from.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { cloudflare, deploy, edge, nextCache, later, worker } from "./k1052-harness";

vi.mock("@opennextjs/cloudflare", () => cloudflare());
vi.mock("next/cache", () => nextCache());

const store = await import("@/lib/kept");
const { keptKey, canKeep, HOMES, SHAPES } = store;
// These tests keep values of their own under a real kind: only the store's rules are at stake here.
const kept = store.kept as unknown as <T>(where: [string, ...string[]], options: import("@/lib/kept").KeptOptions<T>) => Promise<T>;
const { together } = await import("@/lib/data/lawPages");
let reads = 0;
const read = async () => ({ n: ++reads, on: new Date("2026-12-24T00:00:00Z") });

beforeEach(() => {
  worker.ctx = {};
  worker.bucket.clear();
  edge.clear();
  worker.asked.length = 0;
  reads = 0;
});

describe("kept", () => {
  it("reads once for a version, again for the next, and leaves one object behind", async () => {
    const get = (version: string) => kept(["vote-core", "a"], { version, read });
    expect((await get("1")).n).toBe(1);
    const second = await get("1");
    expect(second).toEqual({ n: 1, on: new Date("2026-12-24T00:00:00Z") });
    expect((await get("2")).n).toBe(2);
    expect((await get("2")).n).toBe(2);
    expect(worker.bucket.size).toBe(1);
  });

  it("keys an entry by its inputs, so commas and nulls never share one", () => {
    const keys = [["vote-core", "a,b", "c"], ["vote-core", "a", "b,c"], ["vote-core", "a", null], ["panels", "a", null]].map((k) => keptKey(k as ["vote-core", string]));
    expect(new Set(keys).size).toBe(4);
    expect(keys[0]).toMatch(new RegExp(`^kept/vote-core-${SHAPES["vote-core"]}/[0-9a-f]{64}$`));
  });

  it("reads again past the oldest age, whatever the version", async () => {
    const get = () => kept(["vote-core", "age"], { version: "1", read, maxAge: 60 });
    await get();
    later(59);
    expect((await get()).n).toBe(1);
    later(2);
    expect((await get()).n).toBe(2);
  });

  it("asks for a stamp only after its wait, and reads again only when it moved", async () => {
    let stamp = "s1";
    let asked = 0;
    const get = () =>
      kept(["vote-core", "stamp"], {
        version: "1",
        read: async () => ({ stamp, n: ++reads }),
        recheck: { after: 300, was: (v) => v.stamp, is: async () => (asked++, stamp) },
      });
    await get();
    later(200);
    await get();
    expect(asked).toBe(0);
    later(200);
    expect((await get()).n).toBe(1);
    expect(asked).toBe(1);
    // The check itself is remembered for the next wait.
    later(200);
    await get();
    expect(asked).toBe(1);
    // Remembered outside R2, which charges for a write (K-1086): the object was written once.
    expect(worker.asked.filter((a) => a.startsWith("write kept/"))).toHaveLength(1);
    stamp = "s2";
    later(200);
    expect(await get()).toEqual({ stamp: "s2", n: 2 });
  });

  it("checks an empty answer as it checks any other", async () => {
    let stamp = "0";
    const get = () => kept(["vote-core", "empty"], { version: "1", read: async () => ({ stamp, rows: stamp === "0" ? [] : ["back"] }), recheck: { after: 300, was: (v) => v.stamp, is: async () => stamp } });
    expect((await get()).rows).toEqual([]);
    stamp = "1";
    later(301);
    expect((await get()).rows).toEqual(["back"]);
  });

  it("never keeps a miss or an answer its reader refuses", async () => {
    expect(await kept(["vote-core", "none"], { version: "1", read: async () => null })).toBeNull();
    await kept(["vote-core", "partial"], { version: "1", read, keep: () => false });
    expect(worker.bucket.size).toBe(0);
  });

  it("serves the last entry when the read fails only if asked to, and treats a broken object as a miss", async () => {
    await kept(["vote-core", "err"], { version: "1", read });
    const fail = async (): Promise<Awaited<ReturnType<typeof read>>> => {
      throw new Error("database down");
    };
    expect((await kept(["vote-core", "err"], { version: "2", read: fail, staleOnError: true })).n).toBe(1);
    await expect(kept(["vote-core", "err"], { version: "2", read: fail })).rejects.toThrow("database down");
    worker.bucket.set(keptKey(["vote-core", "err"]), "{not json");
    expect((await kept(["vote-core", "err"], { version: "1", read })).n).toBe(2);
  });

  it("does not hold a first read back for the version", async () => {
    let tell: (version: string) => void = () => {};
    const version = new Promise<string>((done) => (tell = done));
    const first = kept(["vote-core", "first"], { version, read });
    await vi.waitFor(() => expect(reads).toBe(1));
    tell("7");
    await first;
    expect((await kept(["vote-core", "first"], { version: "7", read })).n).toBe(1);
  });

  it("keeps nothing outside a Worker request", async () => {
    worker.ctx = null;
    expect(canKeep()).toBe(false);
    // Nor does it ask for a version, which can cost a statement.
    const version = vi.fn(async () => "1");
    await kept(["vote-core", "out"], { version, read });
    expect(version).not.toHaveBeenCalled();
    reads = 0;
    await kept(["vote-core", "out"], { version: "1", read });
    await kept(["vote-core", "out"], { version: "1", read });
    expect(reads).toBe(2);
    expect(worker.bucket.size).toBe(0);
  });
});

// K-1092 (decision 0946): R2 charged for one write for each law section a crawler opened.
describe("a kind whose home is Cloudflare's own cache", () => {
  const get = (version: string) => kept(["law-base", "z"], { version, read });

  it("is every law page's, and writes nothing to R2", async () => {
    const law = Object.entries(HOMES).filter(([kind]) => kind.startsWith("law-"));
    expect(law.length).toBeGreaterThan(0);
    expect(law.every(([, home]) => home === "edge")).toBe(true);
    for (const [kind] of law) await kept([kind, "a"], { version: "1", read });
    expect(worker.bucket.size).toBe(0);
    await kept(["vote-core", "a"], { version: "1", read });
    expect(worker.bucket.size).toBe(1);
  });

  it("outlives a deploy, and is read again for a new version or past the oldest age", async () => {
    await get("1");
    deploy();
    expect((await get("1")).n).toBe(1);
    expect((await get("2")).n).toBe(2);
    later(store.KEPT_MAX_AGE + 1);
    expect((await get("2")).n).toBe(3);
  });

  it("is read from the database when the cache drops it or fails", async () => {
    await get("1");
    edge.clear();
    expect((await get("1")).n).toBe(2);
    const open = vi.spyOn(caches, "open").mockRejectedValue(new Error("cache down"));
    expect((await get("1")).n).toBe(3);
    open.mockRestore();
  });

  it("keeps nothing outside a Worker request", async () => {
    worker.ctx = null;
    await get("1");
    await get("1");
    expect(reads).toBe(2);
    expect(edge.size).toBe(0);
  });
});

describe("a law page's reads", () => {
  type On = Parameters<typeof together>[0];
  type Client = Parameters<Parameters<On["use"]>[0]>[0];
  /** A connection that opens slowly and counts its transactions. */
  const connection = (opens = true) => {
    let turns = 0;
    let turn: Promise<unknown> = new Promise((done) => setTimeout(done, 5));
    const on = {
      use: <T,>(read: (client: Client) => Promise<T>) => {
        const run = turn.then(() => {
          if (!opens) throw new Error("no connection");
          turns++;
          return read({} as Client);
        });
        turn = run.catch(() => undefined);
        return run;
      },
      close: async () => {},
    } as On;
    return { on: together(on), turns: () => turns };
  };

  it("share one transaction when asked for together", async () => {
    const { on, turns } = connection();
    expect(await Promise.all([on.use(async () => 1), on.use(async () => 2)])).toEqual([1, 2]);
    expect(turns()).toBe(1);
    expect(await on.use(async () => 3)).toBe(3);
  });

  it("fail alone: the others are asked again without the one at fault", async () => {
    const { on } = connection();
    let spoiled = true;
    const answers = await Promise.allSettled([
      on.use(async () => 1),
      on.use(async () => Promise.reject(new Error("timeout"))),
      // Its transaction was ended by the read before it.
      on.use(async () => (spoiled ? ((spoiled = false), Promise.reject(new Error("aborted"))) : 3)),
    ]);
    expect(answers.map((a) => (a.status === "fulfilled" ? a.value : (a.reason as Error).message))).toEqual([1, "timeout", 3]);
  });

  it("all fail when no connection opens", async () => {
    const { on } = connection(false);
    const answers = await Promise.allSettled([on.use(async () => 1), on.use(async () => 2)]);
    expect(answers.map((a) => a.status)).toEqual(["rejected", "rejected"]);
  });
});
