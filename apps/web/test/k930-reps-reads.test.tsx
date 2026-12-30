// K-930 (decisions 0831 and 0833): production's web pool holds 30 connections, so /reps may hold at
// most two at a time beyond the layout's: one public connection for the members, the district names,
// and both week strips, and one connection as the reader for the follows and the record (sent
// together). The real asUser and withPublic run here on a counting stand-in for pg's Client, so the
// number is of connections actually open at once, not of calls.
import { beforeEach, describe, expect, it, vi } from "vitest";

const log = vi.hoisted(() => ({
  open: 0,
  max: 0,
  opened: 0,
  userId: "user-1" as string | null,
  queries: [] as { conn: number; text: string }[],
  holdsDuring: [] as number[],
}));
const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

vi.mock("pg", async (orig) => {
  const real = await orig<typeof import("pg")>();
  class CountingClient {
    id = 0;
    on() {
      return this;
    }
    async connect() {
      this.id = ++log.opened;
      log.open++;
      log.max = Math.max(log.max, log.open);
    }
    async end() {
      log.open--;
    }
    async query(text: string) {
      log.queries.push({ conn: this.id, text: String(text) });
      await sleep(5);
      return { rows: [], rowCount: 0 };
    }
  }
  return { ...real, default: { ...real, Client: CountingClient }, Client: CountingClient };
});
vi.mock("@/lib/db/connection", () => ({ resolveConnection: async () => "postgres://test/none", BINDINGS: {} }));
vi.mock("next/headers", () => ({
  cookies: async () => ({ get: () => undefined, has: () => false, getAll: () => [], set: () => {}, delete: () => {} }),
  headers: async () => new Headers(),
}));
vi.mock("@/lib/auth", async (orig) => ({
  ...(await orig<object>()),
  // The reader's id costs one connection when someone is signed in, like userFor does.
  currentUserId: async () => {
    if (!log.userId) return null;
    const { asUser } = await import("@/lib/db");
    await asUser(null, (_db, client) => client.query("select 1"), { readOnly: true });
    return log.userId;
  },
}));
const member = (personId: string, kind: string, jurisdictionId: string) => ({
  personId, name: personId, kind, jurisdictionId, district: "1", seatLabel: null, adapter: null, timeZone: "UTC",
});
vi.mock("@/lib/data/reps", async (orig) => ({
  ...(await orig<object>()),
  readDistrictCookie: async () => ({ stateAbbr: "zz", districts: [{ kind: "lower", code: "1" }] }),
}));
vi.mock("@/lib/data/people", async (orig) => ({
  ...(await orig<object>()),
  membersFor: async (client: { query: (t: string) => Promise<unknown> }) => {
    await client.query("members");
    return [member("p1", "lower", "zz"), member("p2", "congress", "us")];
  },
  committeesFor: async () => new Map(),
  recentVotes: async () => [],
  sessionVoteGrid: async () => ({ rows: [], older: null }),
  sourcesFor: async () => [],
}));

import * as repsModule from "@/app/(public)/reps/(index)/page";

const render = () => repsModule.default({ searchParams: Promise.resolve({}) });

beforeEach(() => {
  log.open = 0;
  log.max = 0;
  log.opened = 0;
  log.queries.length = 0;
  log.userId = "user-1";
});

describe("/reps connections", () => {
  it("never holds more than two connections at once for a signed-in reader", async () => {
    await render();
    expect(log.max).toBeLessThanOrEqual(2);
    // Both of the reader's reads ran on one connection, and the whole page opened three in all.
    const mine = log.queries.filter((q) => q.text.includes("app.memberships"));
    expect(new Set(mine.map((q) => q.conn)).size).toBe(1);
    expect(log.opened).toBe(3);
    expect(log.open).toBe(0);
  });

  it("holds one connection for a signed-out reader, and opens none as a reader", async () => {
    log.userId = null;
    await render();
    expect(log.max).toBe(1);
    expect(log.opened).toBe(1);
    expect(log.queries.some((q) => q.text.includes("app.follows") || q.text.includes("app.memberships"))).toBe(false);
  });

  it("reads the members, the names, and both week strips on the one public connection", async () => {
    await render();
    const publicConn = log.queries.find((q) => q.text === "members")!.conn;
    const hearings = log.queries.filter((q) => q.text.includes("core.hearings"));
    expect(hearings).toHaveLength(2);
    expect(new Set(hearings.map((q) => q.conn))).toEqual(new Set([publicConn]));
    expect(log.queries.filter((q) => q.text.includes("ml.member_party_breaks"))).toHaveLength(2);
  });

  it("releases every connection when a read fails", async () => {
    const original = repsModule.default;
    log.userId = "user-1";
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    const people = await import("@/lib/data/people");
    vi.spyOn(people, "committeesFor").mockRejectedValueOnce(new Error("read failed"));
    await expect(original({ searchParams: Promise.resolve({}) })).rejects.toThrow("read failed");
    await sleep(50); // the reader's id read, started beside the failed one, finishes on its own
    expect(log.open).toBe(0);
    expect(log.max).toBeLessThanOrEqual(2);
  });
});
