// K-1078: the workspace frame and the page inside it share a read in one request, and a topic's three
// "who is behind" parts share one search. Nothing is shared between requests, users or workspaces.
import type { ClientBase } from "pg";
import { beforeEach, describe, expect, it, vi } from "vitest";

const now = vi.hoisted(() => ({ ctx: null as object | null }));
vi.mock("@opennextjs/cloudflare", () => ({ getCloudflareContext: () => ({ ctx: now.ctx }) }));
vi.mock("@/lib/cache", async (original) => ({
  ...(await original<typeof import("@/lib/cache")>()),
  sharedRead: (_key: string[], read: (c: ClientBase) => Promise<unknown>) => read(client),
}));
let matches = 0;
let refuse: Error | null = null;
const client = {
  query: async (sql: string) => {
    if (/array_agg\(b\.id::text\)/.test(sql)) {
      matches += 1;
      if (refuse) throw refuse;
      return { rows: [{ ids: [] }] };
    }
    return { rows: [] };
  },
} as unknown as ClientBase;
const { sharedInRequest } = await import("@/lib/requestCache");
const { readPeople } = await import("@/lib/topics/reads");

const tx = (ws = "w1", user = "u1") => ({ ws: { id: ws, userId: user } });
const reader = () => {
  let n = 0;
  return { read: async () => ++n, count: () => n };
};

beforeEach(() => {
  now.ctx = {};
  matches = 0;
  refuse = null;
});

describe("sharedInRequest", () => {
  it("reads once for the frame and the page", async () => {
    const r = reader();
    expect(await Promise.all([sharedInRequest(tx(), "a", r.read), sharedInRequest(tx(), "a", r.read)])).toEqual([1, 1]);
    expect(await sharedInRequest(tx(), "a", r.read)).toBe(1);
    expect(r.count()).toBe(1);
  });
  it("never crosses a user, a workspace, a name or a request", async () => {
    const r = reader();
    await sharedInRequest(tx(), "a", r.read);
    await sharedInRequest(tx("w1", "u2"), "a", r.read);
    await sharedInRequest(tx("w2"), "a", r.read);
    await sharedInRequest(tx(), "b", r.read);
    now.ctx = {};
    await sharedInRequest(tx(), "a", r.read);
    expect(r.count()).toBe(5);
  });
  it("shares nothing outside a request", async () => {
    now.ctx = null;
    const r = reader();
    await sharedInRequest(tx(), "a", r.read);
    await sharedInRequest(tx(), "a", r.read);
    expect(r.count()).toBe(2);
  });
  it("lets the page read for itself when the frame's read fails", async () => {
    const failed = sharedInRequest(tx(), "a", () => Promise.reject(new Error("frame lost its connection")));
    const page = sharedInRequest(tx(), "a", async () => "own");
    await expect(failed).rejects.toThrow("frame lost");
    expect(await page).toBe("own");
    expect(await sharedInRequest(tx(), "a", async () => "later")).toBe("later");
  });
});

describe("who is behind a topic's bills", () => {
  const on = {} as Parameters<typeof readPeople>[1];
  const all = async () => {
    const r = readPeople("tax", on, Promise.resolve());
    return Promise.all([r.sponsors, r.orgs, r.testimony]);
  };
  it("searches for the bills once for all three parts", async () => {
    await all();
    expect(matches).toBe(1);
  });
  it("does not try a search again that ran out of time", async () => {
    refuse = Object.assign(new Error("canceling statement due to statement timeout"), { code: "57014" });
    expect(await all()).toEqual([{ kind: "timeout" }, { kind: "timeout" }, { kind: "timeout" }]);
    expect(matches).toBe(1);
  });
});
