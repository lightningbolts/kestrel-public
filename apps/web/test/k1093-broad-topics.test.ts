// K-1093 (decision 0947): what was read of a broad topic outlives a deploy, is read again behind a
// visit, and never claims to be newer than it is. A narrow topic costs no write.
import { beforeEach, describe, expect, it, vi } from "vitest";
import { cloudflare, deploy, later, nextCache, worker } from "./k1052-harness";

vi.mock("@opennextjs/cloudflare", () => cloudflare());
vi.mock("next/cache", () => nextCache());
let bills = 30_000;
let reads: string[] = [];
let fail = false;
const cell = () => ({ abbr: "WA", window: null, chamber: "lower", group: "open", bills, latest: null });
vi.mock("@/lib/data/topicCompare", async (original) => ({
  ...(await original<object>()),
  topicCube: async () => {
    reads.push("cube");
    if (fail) throw new Error("database down");
    return { cells: [cell()], windows: [], loaded: [] };
  },
}));
vi.mock("@/lib/data/topicPeople", () => ({
  matchedIds: async () => (reads.push("search"), { ids: Array.from({ length: bills }, String), places: [], introduced: [], enacted: [] }),
  topicSponsors: async () => (reads.push("parties"), { parties: [], sponsors: [] }),
  topicOrgs: async () => (reads.push("orgs"), []),
  topicTestimony: async () => (reads.push("testimony"), []),
}));
vi.mock("@/lib/data/public", async (original) => ({ ...(await original<object>()), withPublic: async (read: (c: unknown) => unknown) => (reads.push("own connection"), read({})) }));

const { readCube, readPeople, sourcesAsOf } = await import("@/lib/topics/reads");
type On = Parameters<typeof readCube>[1];
const on = { use: (read: (c: unknown) => unknown) => read({}), close: async () => undefined } as unknown as On;
const HOUR = 3600;
const written = () => worker.asked.filter((a) => a.startsWith("write kept/topic")).map((a) => a.split("/")[1]);
const settle = () => new Promise((done) => setTimeout(done, 20));

beforeEach(() => {
  worker.ctx = {};
  worker.bucket.clear();
  worker.data.clear();
  worker.asked.length = 0;
  later(60 * 24 * HOUR);
  reads = [];
  bills = 30_000;
  fail = false;
});

describe("a broad topic's answers", () => {
  it("outlive a deploy, the counts and the people behind them", async () => {
    const people = async () => Promise.all(Object.values(readPeople("tax", on, Promise.resolve())));
    await readCube("tax", on);
    await people();
    await settle();
    expect(written().sort()).toEqual(["topic-cube-1", "topic-people-orgs-1", "topic-people-parties-1", "topic-people-testimony-1"]);
    reads = [];
    deploy();
    const again = await readCube("tax", on);
    expect(again.kind === "ok" && again.value.cells[0]!.bills).toBe(30_000);
    expect((await people()).every((r) => r?.kind === "ok")).toBe(true);
    expect(reads).toEqual([]);
  });

  it("are read again behind a visit after six hours, once, and in front of it after a day", async () => {
    await readCube("tax", on);
    await settle();
    bills = 31_000;
    later(7 * HOUR);
    deploy();
    reads = [];
    const kept = await readCube("tax", on);
    expect(kept.kind === "ok" && kept.value.cells[0]!.bills).toBe(30_000);
    await settle();
    expect(reads).toEqual(["own connection", "cube"]);
    deploy();
    const next = await readCube("tax", on);
    expect(next.kind === "ok" && next.value.cells[0]!.bills).toBe(31_000);
    bills = 32_000;
    later(25 * HOUR);
    deploy();
    const old = await readCube("tax", on);
    expect(old.kind === "ok" && old.value.cells[0]!.bills).toBe(32_000);
  });

  it("are shown when the database cannot answer", async () => {
    await readCube("tax", on);
    await settle();
    later(25 * HOUR);
    deploy();
    fail = true;
    const old = await readCube("tax", on);
    expect(old.kind === "ok" && old.value.cells[0]!.bills).toBe(30_000);
  });

  it("are not kept for a narrow topic", async () => {
    bills = 40;
    await readCube("ice cream", on);
    await Promise.all(Object.values(readPeople("ice cream", on, Promise.resolve())));
    await settle();
    expect(written()).toEqual([]);
  });
});

describe("the sources under a kept answer", () => {
  const answer = (readAt?: string) => Promise.resolve({ kind: "ok" as const, value: { readAt } });
  it("are never said to be newer than the answer", async () => {
    const reads = Promise.resolve([{ adapter: "a", asOf: "2026-12-26T10:00:00Z" }, { adapter: "b", asOf: "2026-12-20T10:00:00Z" }, { adapter: "c", asOf: null }]);
    expect((await sourcesAsOf(reads, answer("2026-12-26T02:00:00.000Z"))).map((r) => r.asOf)).toEqual(["2026-12-26T02:00:00.000Z", "2026-12-20T10:00:00Z", null]);
    expect((await sourcesAsOf(reads, answer())).map((r) => r.asOf)).toEqual(["2026-12-26T10:00:00Z", "2026-12-20T10:00:00Z", null]);
    expect(await sourcesAsOf(reads, Promise.reject(new Error("no")))).toHaveLength(3);
  });
});
