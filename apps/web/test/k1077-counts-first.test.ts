// K-1077: a broad topic's people are read once its counts have settled, never beside them.
import { beforeEach, describe, expect, it, vi } from "vitest";

const started: string[] = [];
vi.mock("@/lib/cache", async (original) => ({
  ...(await original<typeof import("@/lib/cache")>()),
  sharedRead: async (key: string[]) => {
    started.push(key[0]!);
    return key[0] === "topic-people-parties" ? { parties: [], sponsors: [] } : [];
  },
}));
const { readPeople } = await import("@/lib/topics/reads");
const on = {} as Parameters<typeof readPeople>[1];
const turn = () => new Promise((done) => setTimeout(done));

beforeEach(() => {
  started.length = 0;
});

describe("who is behind a topic's bills", () => {
  it("starts no read until the counts are in, then all three", async () => {
    let counted!: (v: unknown) => void;
    const reads = readPeople("tax", on, new Promise((done) => (counted = done)));
    await turn();
    expect(started).toEqual([]);
    counted({ kind: "ok" });
    expect(await reads.sponsors).toEqual({ kind: "ok", value: { parties: [], sponsors: [] } });
    expect(await reads.orgs).toEqual({ kind: "ok", value: [] });
    expect(await reads.testimony).toEqual({ kind: "ok", value: [] });
    expect(started).toEqual(["topic-people-parties", "topic-people-orgs", "topic-people-testimony"]);
  });

  it("still reads when the counts fail", async () => {
    const reads = readPeople("tax", on, Promise.reject(new Error("counts failed")));
    expect(await reads.orgs).toEqual({ kind: "ok", value: [] });
    expect(started).toHaveLength(3);
  });
});
