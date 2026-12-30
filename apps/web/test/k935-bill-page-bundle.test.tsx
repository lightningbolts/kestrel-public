// K-935 (decision 0836): on a Worker, the public bill page waits on three cache lookups (the
// legislature codes, the bill's id, the page's one entry), and a first visit reads everything on one
// pipelined connection in a few round trips. It prints what the separate reads print, and falls
// back to them when the one entry cannot be read.
import { renderToStaticMarkup } from "react-dom/server";
import { Client } from "pg";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { admin, cleanup, makeCore, tag, type Core } from "./fixtures";

const env = vi.hoisted(() => ({
  ctx: null as object | null,
  store: new Map<string, string>(),
  lookups: [] as string[],
  failing: "",
}));
vi.mock("@opennextjs/cloudflare", () => ({
  getCloudflareContext: () => {
    if (!env.ctx) throw new Error("no Worker request");
    return { ctx: env.ctx, env: {} };
  },
}));
vi.mock("next/cache", () => ({
  unstable_cache: (fill: () => Promise<string>, parts: string[]) => async () => {
    const key = parts.join(",");
    const name = String(JSON.parse(key)[1]);
    env.lookups.push(name);
    if (name === env.failing) throw new Error("this entry cannot be read");
    if (!env.store.has(key)) env.store.set(key, await fill());
    return env.store.get(key)!;
  },
}));
vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => null }));
vi.mock("@/lib/data/reps", async (orig) => ({ ...(await orig<object>()), readDistrictCookie: async () => null }));

const db = { open: 0, max: 0, trips: 0, pending: new WeakMap<Client, number>() };
const t = tag();
let core: Core;

beforeAll(async () => {
  core = await makeCore(t);
  const c = await admin();
  try {
    await c.query("update core.jurisdictions set kind = 'territory', abbr = 'qx' where id = $1", [core.jurisdictionId]);
    await c.query("update core.bill_versions set text_sha256 = '\\x01', text_object_key = $2 where id = $1", [core.versionId, `k935-${t}`]);
    await c.query(
      `insert into core.bill_version_sections (version_id, ordinal, heading, change_kind, body, char_start, char_end)
       values ($1, 1, 'Sec. 1.', 'amend', 'Text.', 0, 5)`,
      [core.versionId],
    );
  } finally {
    await c.end();
  }
});
afterAll(async () => {
  await cleanup(t);
});

beforeEach(() => {
  // Each test starts in a fresh isolate, so its ten-second memory is empty.
  vi.resetModules();
  env.store.clear();
  env.failing = "";
  const connect = Client.prototype.connect as (...a: unknown[]) => Promise<unknown>;
  const end = Client.prototype.end as (...a: unknown[]) => Promise<unknown>;
  const query = Client.prototype.query as (...a: unknown[]) => unknown;
  vi.spyOn(Client.prototype, "connect").mockImplementation(async function (this: Client, ...args: unknown[]) {
    const out = await connect.apply(this, args);
    db.max = Math.max(db.max, ++db.open);
    return out as never;
  } as never);
  // A round trip: a query sent while none is on the wire, or any query of a client that queues them.
  vi.spyOn(Client.prototype, "query").mockImplementation(function (this: Client, ...args: unknown[]) {
    const before = db.pending.get(this) ?? 0;
    if (before === 0 || !(this as unknown as { pipeline: boolean }).pipeline) db.trips++;
    db.pending.set(this, before + 1);
    const out = query.apply(this, args) as Promise<unknown>;
    const done = () => db.pending.set(this, db.pending.get(this)! - 1);
    out.then(done, done);
    return out;
  } as never);
  vi.spyOn(Client.prototype, "end").mockImplementation(async function (this: Client, ...args: unknown[]) {
    const out = await end.apply(this, args);
    db.open--;
    return out as never;
  } as never);
});
afterEach(() => vi.restoreAllMocks());

/** The title and the page, together, as Next.js asks for them in one request. */
async function visit(worker: boolean, id = core.bills[0]!.identifier.toLowerCase().replace(" ", "-")) {
  Object.assign(db, { open: 0, max: 0, trips: 0 });
  env.lookups.length = 0;
  env.ctx = worker ? {} : null;
  const { default: BillPage, generateMetadata } = await import("@/app/(public)/bills/[state]/[session]/[id]/page");
  const params = Promise.resolve({ state: "qx", session: "2027-2028", id });
  const [meta, page] = await Promise.all([
    generateMetadata({ params }),
    BillPage({ params, searchParams: Promise.resolve({}) }),
  ]);
  return { meta, markup: renderToStaticMarkup(page as React.ReactElement) };
}

describe("the public bill page's one entry", () => {
  it("prints what the separate reads print, from three lookups, one connection and few round trips", async () => {
    const separate = await visit(false);
    const tripsBefore = db.trips;
    env.store.clear();
    vi.resetModules();
    const first = await visit(true);
    expect(first).toEqual(separate);
    expect(first.markup).toContain("Sec. 1.");
    const entry = [...env.store].find(([key]) => key.includes("bill-page-1"))![1];
    for (const part of ["vote-page-3", "bill-statutes", "bill-section-heads", "bill-graph"]) expect(entry).toContain(part);
    expect(env.lookups).toEqual(["legislature-codes", "bill-id", "bill-page-1"]);
    // The legislature codes, a miss only here, take a connection of their own first.
    expect(db.max).toBe(1);
    expect(db.open).toBe(0);
    console.info(`round trips: ${tripsBefore} apart, ${db.trips} together`);
    expect(db.trips).toBeLessThanOrEqual(20);
    expect(tripsBefore).toBeGreaterThan(db.trips * 2);
  });

  it("opens no connection when its entries are kept", async () => {
    await visit(true);
    vi.resetModules();
    const again = await visit(true);
    expect(again.markup).toContain(core.bills[0]!.identifier);
    expect(db.trips).toBe(0);
    expect(env.lookups).toHaveLength(3);
  });

  it("reads each part on its own when the one entry cannot be read", async () => {
    const separate = await visit(false);
    env.store.clear();
    vi.resetModules();
    env.failing = "bill-page-1";
    const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    expect(await visit(true)).toEqual(separate);
    expect(warn).toHaveBeenCalled();
    expect(env.lookups).toContain("bill-machine-text");
    expect(db.open).toBe(0);
  });

  it("holds nothing past the request, and asks once for a bill that does not exist", async () => {
    await expect(visit(true, "hb-999999")).rejects.toThrow();
    expect(env.lookups.filter((n) => n === "bill-id")).toHaveLength(1);
    const { sharedRead, shareInRequest } = await import("@/lib/cache");
    shareInRequest([[["k935", "a"], "held"]]);
    expect(await sharedRead(["k935", "a"], async () => "read")).toBe("held");
    env.ctx = {};
    expect(await sharedRead(["k935", "a"], async () => "read")).toBe("read");
  });
});
