// K-945 (decision 0846): the signed-in workspace bill page waits on a few round trips, one private
// connection and a few cache lookups, and prints what the page printed before for an owner, a
// member and a client guest. The counts are the page's own; the layout is held separately below,
// since every workspace page pays for it. Round trips are counted as decision 0836 did: a query
// sent while none is on the wire, or any query of a client that queues them.
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import type { ReactElement, ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { Client } from "pg";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

const env = vi.hoisted(() => ({
  ctx: null as object | null,
  store: new Map<string, string>(),
  lookups: [] as string[],
  failing: "",
  prefetch: false,
  changesFail: false,
}));
vi.mock("@opennextjs/cloudflare", () => ({
  getCloudflareContext: () => {
    if (!env.ctx) throw new Error("no Worker request");
    return { ctx: env.ctx, env: {} };
  },
}));
vi.mock("next/cache", () => ({
  revalidatePath: () => {},
  revalidateTag: () => {},
  unstable_cache: (fill: () => Promise<string>, parts: string[]) => async () => {
    const key = parts.join(",");
    env.lookups.push(String(JSON.parse(key)[1]));
    if (String(JSON.parse(key)[1]) === env.failing) throw new Error("this entry cannot be read");
    if (!env.store.has(key)) env.store.set(key, await fill());
    return env.store.get(key)!;
  },
}));
vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: ReactNode; prefetch?: unknown; scroll?: unknown }) => (
    <a href={href} {...{ ...rest, prefetch: undefined, scroll: undefined }}>
      {children}
    </a>
  ),
  useLinkStatus: () => ({ pending: false }),
}));
vi.mock("next/navigation", () => ({
  notFound: () => {
    throw new Error("notFound");
  },
  redirect: (url: string) => {
    throw new Error(`redirect:${url}`);
  },
  useRouter: () => ({ push: () => {}, replace: () => {}, refresh: () => {}, prefetch: () => {} }),
  usePathname: () => "/w",
  useSearchParams: () => new URLSearchParams(),
  useSelectedLayoutSegment: () => null,
}));
// A real visit: not a prefetch, so the page marks the bill seen and records the view.
vi.mock("next/headers", () => ({
  headers: async () => (env.prefetch ? new Headers({ "next-router-prefetch": "1" }) : new Headers()),
  cookies: async () => ({ get: () => undefined, getAll: () => [], has: () => false }),
}));
const session = vi.hoisted(() => ({ userId: null as string | null }));
vi.mock("@/lib/auth", async (orig) => ({
  ...(await orig<object>()),
  currentUserId: async () => session.userId,
  requireUserId: async () => session.userId!,
  verifiedAccount: async () => null,
  sessionClaims: async () => null,
}));
// A read the page can do without: made to fail inside the transaction, as a real statement would.
vi.mock("@/lib/data/seen", async (orig) => {
  const actual = await orig<typeof import("@/lib/data/seen")>();
  return {
    ...actual,
    changesSince: async (...args: Parameters<typeof actual.changesSince>) => {
      if (env.changesFail) await args[0].client.query("select 1 / 0");
      return actual.changesSince(...args);
    },
  };
});
vi.mock("@/lib/data/reps", async (orig) => ({ ...(await orig<object>()), readDistrictCookie: async () => null }));

import { inWorkspace } from "@/lib/db";
import { createList, addBills } from "@/lib/data/lists";
import { addClient } from "@/lib/data/members";
import { readFields, setPosition } from "@/lib/data/positions";
import { addMember, admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const db = {
  open: 0,
  max: 0,
  trips: 0,
  pending: new WeakMap<Client, number>(),
  users: new Set<Client>(),
  connects: 0,
  live: new Set<Client>(),
  trace: false,
};
const t = tag();
const slug = `k945-${t}`;
let core: Core;
let owner: { id: string };
let member: { id: string };
let guest: { id: string };
let pam: { id: string };
let eventAt: string;
let c1: string;
let c2: string;

const GOLDEN = join(__dirname, "k945-golden");

beforeAll(async () => {
  core = await makeCore(t);
  owner = await makeUser(t, "Olive");
  member = await makeUser(t, "Mona");
  guest = await makeUser(t, "Gail");
  pam = await makeUser(t, "Pam");
  const ws = await makeWorkspace(owner.id, slug, "K-945 firm");
  await addMember(member.id, ws, "editor");
  await addMember(pam.id, ws, "editor");
  await inWorkspace(owner.id, slug, async (tx) => {
    c1 = await addClient(tx, "Tenants Union");
    c2 = await addClient(tx, "Water District");
    const l1 = await createList(tx, "Tenants bills", c1);
    const l2 = await createList(tx, "Water bills", c2);
    const firm = await createList(tx, "Firm-wide bills", null);
    await addBills(tx, l1, core.jurisdictionId, "HB 1");
    await addBills(tx, l2, core.jurisdictionId, "HB 2");
    await addBills(tx, firm, core.jurisdictionId, "HB 1");
    for (const [client, grade] of [[c1, "support"], [null, "neutral"]] as const) {
      await setPosition(tx, core.bills[0]!.id, client, readFields({ grade, reason: `Reason ${grade}` })!);
    }
    await tx.client.query(
      "insert into app.notes (workspace_id, bill_id, client_id, author_id, body) values ($1, $2, $3, $4, 'internal')",
      [tx.ws.id, core.bills[0]!.id, c1, owner.id],
    );
    await tx.client.query(
      `insert into app.amendment_drafts (workspace_id, bill_version_id, client_id, title, status, author_id)
       values ($1, $2, $3, 'Tenants draft', 'client', $4)`,
      [tx.ws.id, core.versionId, c1, owner.id],
    );
  });
  await addMember(guest.id, ws, "guest", c1);
  const c = await admin();
  try {
    await c.query("update core.bill_versions set text_sha256 = '\\x01', text_object_key = $2 where id = $1", [core.versionId, `k945-${t}`]);
    await c.query(
      `insert into core.bill_version_sections (version_id, ordinal, heading, change_kind, body, char_start, char_end)
       values ($1, 1, 'Sec. 1.', 'amend', 'Text.', 0, 5)`,
      [core.versionId],
    );
    // An event the reader has not seen, so the page shows what is new and marks it seen.
    await c.query(
      `insert into core.event_keys (bill_id, type, dedupe_key) values ($1, 'stage.changed', 'passed_origin>enacted')`,
      [core.bills[0]!.id],
    );
    // A real event on the water bill, detected after the workspace tracked it, so it is new to every
    // member who has not looked.
    const run = await c.query<{ id: string }>(
      `insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)
       values ('k945-test', $1, 'live', 'succeeded', 'test') returning id`,
      [core.jurisdictionId],
    );
    const key = await c.query<{ id: string }>(
      "insert into core.event_keys (bill_id, type, dedupe_key) values ($1, 'action.added', $2) returning id",
      [core.bills[1]!.id, `k945-${t}`],
    );
    const event = await c.query<{ at: string }>(
      `insert into core.bill_events (event_id, bill_id, type, occurred_on, detected_at, payload, run_id)
       values ($1, $2, 'action.added', '2027-02-20', now(), '{"description": "Third reading, passed."}', $3)
       returning detected_at::text as at`,
      [key.rows[0]!.id, core.bills[1]!.id, run.rows[0]!.id],
    );
    eventAt = event.rows[0]!.at;
  } finally {
    await c.end();
  }
});
afterAll(async () => {
  // The event and its key this file made hold each other by foreign key; remove the event first.
  const c = await admin();
  try {
    await c.query(
      "delete from core.bill_events where run_id in (select id from ingest.runs where adapter = 'k945-test')",
    );
    await c.query("delete from ingest.runs where adapter = 'k945-test'");
  } finally {
    await c.end();
  }
  await cleanup(t);
});

beforeEach(() => {
  vi.resetModules();
  env.store.clear();
  env.failing = "";
  env.prefetch = false;
  env.changesFail = false;
  const connect = Client.prototype.connect as (...a: unknown[]) => Promise<unknown>;
  const end = Client.prototype.end as (...a: unknown[]) => Promise<unknown>;
  const query = Client.prototype.query as (...a: unknown[]) => unknown;
  vi.spyOn(Client.prototype, "connect").mockImplementation(async function (this: Client, ...args: unknown[]) {
    const out = await connect.apply(this, args);
    db.connects++;
    db.live.add(this);
    db.max = Math.max(db.max, ++db.open);
    return out as never;
  } as never);
  vi.spyOn(Client.prototype, "query").mockImplementation(function (this: Client, ...args: unknown[]) {
    const before = db.pending.get(this) ?? 0;
    if (before === 0 || !(this as unknown as { pipeline: boolean }).pipeline) db.trips++;
    db.pending.set(this, before + 1);
    const sql = typeof args[0] === "string" ? args[0] : "";
    if (process.env.K945_TRACE && db.trace) console.info(`trip ${db.trips} ${before === 0 ? "new" : "same"}: ${sql.replace(/\s+/g, " ").slice(0, 90)}`);
    // A connection that carries a user: its transaction sets app.user_id to something.
    if (/set_config\('app\.user_id', E?'[^']/.test(sql)) db.users.add(this);
    const out = query.apply(this, args) as Promise<unknown>;
    const done = () => db.pending.set(this, db.pending.get(this)! - 1);
    out.then(done, done);
    return out;
  } as never);
  vi.spyOn(Client.prototype, "end").mockImplementation(async function (this: Client, ...args: unknown[]) {
    const out = await end.apply(this, args);
    if (db.live.delete(this)) db.open--;
    return out as never;
  } as never);
});
afterEach(() => vi.restoreAllMocks());

function reset() {
  Object.assign(db, { open: 0, max: 0, trips: 0, connects: 0, users: new Set<Client>(), live: new Set<Client>() });
  env.lookups.length = 0;
}

/** The title and the page, together, as Next.js asks for them in one request. */
async function visit(who: { id: string }, query: Record<string, string> = {}, billId = core.bills[0]!.id) {
  session.userId = who.id;
  reset();
  env.ctx = {};
  const { default: BillPage, generateMetadata } = await import("@/app/w/[ws]/bills/[id]/page");
  const params = Promise.resolve({ ws: slug, id: billId });
  const searchParams = Promise.resolve(query);
  const [meta, page] = await Promise.all([
    (generateMetadata as (p: unknown) => Promise<unknown>)({ params, searchParams }),
    BillPage({ params, searchParams }),
  ]);
  return { meta, markup: renderToStaticMarkup(page as ReactElement) };
}

/** Ids and times that differ from one run to the next, replaced by names. */
function steady(html: string): string {
  let out = html;
  for (const [name, value] of Object.entries({
    TAG: t,
    BILL1: core.bills[0]!.id,
    BILL2: core.bills[1]!.id,
    VERSION: core.versionId,
    VOTE: core.voteId,
    CLIENT1: c1,
    CLIENT2: c2,
    OWNER: owner.id,
  })) {
    out = out.split(value).join(`<${name}>`);
  }
  return out
    .replace(/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/gi, "<uuid>")
    .replace(/_R_[0-9a-z]+_/g, "_R_")
    // The moment a position was saved, and the "set" time printed from it.
    .replace(/\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d+\+00/g, "<stamp>")
    .replace(/[A-Z][a-z]{2} \d{1,2}, \d{4}, \d{1,2}:\d{2} [AP]M [A-Z]{3}/g, "<moment>")
    // The seed sets its positions as the test runs, so this day is the day of the run.
    .replace(/Set [A-Z][a-z]{2} \d{1,2}, \d{4}/g, "Set <day>")
    .replace(/\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z/g, "<time>");
}

function golden(name: string, html: string) {
  const file = join(GOLDEN, `${name}.html`);
  const text = steady(html);
  if (process.env.K945_WRITE_GOLDEN === "1") {
    mkdirSync(GOLDEN, { recursive: true });
    writeFileSync(file, text);
    return;
  }
  expect(existsSync(file), `${file} is missing: record it from the old page with K945_WRITE_GOLDEN=1`).toBe(true);
  const want = readFileSync(file, "utf8");
  if (text !== want) writeFileSync(`/tmp/k945-${name}-actual.html`, text);
  expect(text).toBe(want);
}

// The ceilings this change holds the page to. Before (main, a cold visit): see decision 0846.
export const LIMITS = { trips: 12, warmTrips: 5, lookups: 1, privateConnections: 1, layoutTrips: 4 };

describe("the workspace bill page", () => {
  it("prints the same page for an owner, a member and a client guest", async () => {
    for (const [name, who] of [["owner", owner], ["member", member], ["guest", guest]] as const) {
      const { meta, markup } = await visit(who);
      expect(meta).toEqual({ title: "HB 1, Concerning tenant protections" });
      expect(markup).toContain("Tenants Union");
      golden(name, markup);
    }
    const text = await visit(owner, { tab: "text" });
    expect(text.markup).toContain("Bill text");
    golden("owner-text", text.markup);
  }, 30_000);

  it("holds a cold visit to a stated number of round trips, one private connection and a few lookups", async () => {
    const first = await visit(owner);
    console.info(
      `K-945 cold visit: ${db.trips} round trips, ${db.connects} connections (${db.users.size} private, most open at once ${db.max}), ` +
        `${env.lookups.length} lookups: ${env.lookups.join(", ")}`,
    );
    expect(first.markup).toContain("Tenants Union");
    expect(db.users.size).toBeLessThanOrEqual(LIMITS.privateConnections);
    expect(db.trips).toBeLessThanOrEqual(LIMITS.trips);
    expect(env.lookups.length).toBeLessThanOrEqual(LIMITS.lookups);
    expect(db.open).toBe(0);
  });

  it("asks the cache for the bill's shared entry once, and no private read goes into it", async () => {
    await visit(owner);
    const stored = [...env.store.values()].join("\n");
    for (const private_ of ["Reason support", "Tenants draft", "Olive", "Tenants Union", owner.id, member.id, guest.id]) {
      expect(stored).not.toContain(private_);
    }
  });

  it("a warm visit reads the private data once and nothing shared", async () => {
    await visit(owner);
    vi.resetModules();
    db.trace = true;
    const again = await visit(owner);
    db.trace = false;
    expect(again.markup).toContain("Tenants Union");
    console.info(`K-945 warm visit: ${db.trips} round trips, ${env.lookups.length} lookups`);
    expect(db.users.size).toBeLessThanOrEqual(LIMITS.privateConnections);
    expect(db.trips).toBeLessThanOrEqual(LIMITS.warmTrips);
    expect(env.lookups.length).toBeLessThanOrEqual(LIMITS.lookups);
  });

  it("a client guest cannot open another client's bill, and a stranger cannot open any", async () => {
    await expect(visit(guest, {}, core.bills[1]!.id)).rejects.toThrow("notFound");
    const stranger = await makeUser(t, "Sam");
    await expect(visit(stranger)).rejects.toThrow("notFound");
  });

  it("reads each shared part on its own when the one entry cannot be read", async () => {
    env.failing = "bill-page-1";
    const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    const again = await visit(member);
    expect(again.markup).toContain("Tenants Union");
    expect(again.markup).toContain("Sponsors");
    expect(env.lookups).toContain("bill-machine-text");
    expect(db.open).toBe(0);
    warn.mockRestore();
  });

  /** What the database holds for a user on the water bill. */
  async function marks(who: { id: string }) {
    const c = await admin();
    try {
      const seen = await c.query<{ at: string }>(
        "select seen_at::text as at from app.seen_marks where user_id = $1 and kind = 'bill' and target_id = $2",
        [who.id, core.bills[1]!.id],
      );
      const views = await c.query("select 1 from app.bill_views where user_id = $1 and bill_id = $2", [who.id, core.bills[1]!.id]);
      return { seen: seen.rows[0]?.at ?? null, views: views.rowCount };
    } finally {
      await c.end();
    }
  }
  const watersBill = () => core.bills[1]!.id;

  it("shows what is new on a bill, marks it seen up to what it read, and records the view", async () => {
    const first = await visit(owner, {}, watersBill());
    expect(first.markup).toContain("new since you last looked");
    golden("owner-news", first.markup);
    const after = await marks(owner);
    expect(after.views).toBe(1);
    // Up to the event, to the microsecond: the event is no longer new, and nothing later is hidden.
    expect(new Date(after.seen!).getTime()).toBeGreaterThanOrEqual(new Date(eventAt).getTime());
    const second = await visit(owner, {}, watersBill());
    expect(second.markup).not.toContain("new since you last looked");
  });

  it("a prefetch is not a look: it marks nothing and records no view", async () => {
    env.prefetch = true;
    const out = await visit(pam, {}, watersBill());
    expect(out.markup).toContain("new since you last looked");
    expect(await marks(pam)).toEqual({ seen: null, views: 0 });
    env.prefetch = false;
    await visit(pam, {}, watersBill());
    expect((await marks(pam)).views).toBe(1);
  });

  it("a failed read of what is new leaves the page, the mark and the view in place", async () => {
    env.changesFail = true;
    const error = vi.spyOn(console, "error").mockImplementation(() => undefined);
    const out = await visit(member, {}, watersBill());
    expect(out.markup).toContain("Water bills");
    expect(error).toHaveBeenCalledWith(expect.stringContaining("what is new"), expect.anything());
    const done = await marks(member);
    expect(done.views).toBe(1);
    expect(done.seen).not.toBeNull();
    error.mockRestore();
  });

  it("holds the workspace layout to one read connection and a few round trips", async () => {
    session.userId = owner.id;
    reset();
    env.ctx = {};
    const { default: WorkspaceLayout } = await import("@/app/w/[ws]/layout");
    const markup = renderToStaticMarkup(
      await WorkspaceLayout({ children: <p>page</p>, params: Promise.resolve({ ws: slug }) }),
    );
    // The frame is drawn before its last reads end (K-1238): the whole transaction is what is counted.
    await vi.waitFor(() => expect(db.open).toBe(0));
    console.info(
      `K-945 layout: ${db.trips} round trips, ${db.connects} connections (${db.users.size} private, most open at once ${db.max}), ${env.lookups.length} lookups`,
    );
    expect(markup).toContain("K-945 firm");
    expect(db.users.size).toBeLessThanOrEqual(1);
    expect(db.trips).toBeLessThanOrEqual(LIMITS.layoutTrips);
    expect(env.lookups).toHaveLength(0);
    expect(db.open).toBe(0);
  });
});

