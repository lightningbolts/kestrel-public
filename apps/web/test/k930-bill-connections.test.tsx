// K-930 (decisions 0831 and 0833): production's web pool holds 30 connections, so the public bill
// page must not open many at once. Its five trailing shared reads (machine text, policy spread,
// fiscal notes, sign-ins, bill graph) take turns on ONE connection when their cache entries miss,
// and open none when they hit. The page runs against the local test database; the count is of
// real pg connections open at the same moment (the maximum), not of connections opened in all.
import { renderToStaticMarkup } from "react-dom/server";
import { Client } from "pg";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { admin, cleanup, makeCore, tag, type Core } from "./fixtures";

vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => null }));
vi.mock("@/lib/data/reps", async (orig) => ({ ...(await orig<object>()), readDistrictCookie: async () => null }));

/** Which trailing reads hit their shared-cache entry: their key's second part. */
const hits = vi.hoisted(() => ({ names: new Set<string>(), keys: [] as string[] }));
vi.mock("@/lib/cache", async (orig) => {
  const real = await orig<typeof import("@/lib/cache")>();
  return {
    ...real,
    sharedRead: ((key: readonly unknown[], read: never, opts: never) => {
      hits.keys.push(String(key[0]));
      // A hit answers from memory: it never calls `read`, so it never reaches a connection.
      if (hits.names.has(String(key[0]))) return Promise.resolve(HIT[String(key[0])]);
      return real.sharedRead(key as never, read, opts);
    }) as typeof real.sharedRead,
  };
});
const HIT: Record<string, unknown> = {
  "bill-machine-text": { detail: null, related: [], lengths: [] },
  "policy-spread": [],
  "bill-fiscal": { packages: [], read: null },
  "bill-sign-ins": { hearings: [], read: null },
  "bill-graph": null,
};

const state = { open: 0, max: 0, opened: 0 };
const t = tag();
let core: Core;

beforeAll(async () => {
  core = await makeCore(t);
  // The page answers only for a legislature of two letters it knows; makeCore makes a city.
  const c = await admin();
  try {
    await c.query("update core.jurisdictions set kind = 'territory', abbr = 'qz' where id = $1", [core.jurisdictionId]);
  } finally {
    await c.end();
  }
});
afterAll(async () => {
  await cleanup(t);
});

beforeEach(() => {
  state.open = state.max = state.opened = 0;
  hits.names.clear();
  hits.keys.length = 0;
  const connect = Client.prototype.connect as (...a: unknown[]) => Promise<unknown>;
  const end = Client.prototype.end as (...a: unknown[]) => Promise<unknown>;
  vi.spyOn(Client.prototype, "connect").mockImplementation(async function (this: Client, ...args: unknown[]) {
    const out = await connect.apply(this, args);
    state.open++;
    state.opened++;
    state.max = Math.max(state.max, state.open);
    return out as never;
  } as never);
  vi.spyOn(Client.prototype, "end").mockImplementation(async function (this: Client, ...args: unknown[]) {
    const out = await end.apply(this, args);
    state.open--;
    return out as never;
  } as never);
});
afterEach(() => vi.restoreAllMocks());

const render = async () => {
  const { default: BillPage } = await import("@/app/(public)/bills/[state]/[session]/[id]/page");
  const bill = core.bills[0]!;
  return renderToStaticMarkup(
    (await BillPage({
      params: Promise.resolve({ state: "qz", session: "2027-2028", id: bill.identifier.toLowerCase().replace(" ", "-") }),
      searchParams: Promise.resolve({}),
    })) as React.ReactElement,
  );
};

const TRAILING = ["bill-machine-text", "policy-spread", "bill-fiscal", "bill-sign-ins", "bill-graph"];

describe("the public bill page's connections", () => {
  it("renders, and holds one connection for all five trailing reads when they all miss", async () => {
    const markup = await render();
    expect(markup).toContain(core.bills[0]!.identifier);
    for (const name of TRAILING) expect(hits.keys).toContain(name);
    // The five trailing reads share one connection, so the page holds no more than the others do
    // (the connection that names the bill's versions, and the one for "is it a simple resolution").
    expect(state.max).toBeLessThanOrEqual(3); // 7 when each read opened its own
    expect(state.open).toBe(0);
  });

  it("opens no connection for the five trailing reads when all of them hit", async () => {
    for (const name of TRAILING) hits.names.add(name);
    await render();
    const withHits = state.opened;
    state.open = state.max = state.opened = 0;
    hits.names.clear();
    await render();
    // Five hits save the shared connection that five misses open; the other reads are the same.
    expect(state.opened - withHits).toBe(1);
  });
});
