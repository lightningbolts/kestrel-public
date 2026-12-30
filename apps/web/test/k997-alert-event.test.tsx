// K-997: an untracked bill opened from an alert shows the event that sent the reader there.
// The event is read by primary key in the page's existing workspace transaction, only for a
// valid id, only when it belongs to this bill, and never in place of the tracked bill's box.
import type { ReactElement, ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { Client } from "pg";
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";

const env = vi.hoisted(() => ({
  ctx: null as object | null,
  store: new Map<string, string>(),
  lookups: [] as string[],
  prefetch: false,
  queries: [] as string[],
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
vi.mock("@/lib/data/reps", async (orig) => ({ ...(await orig<object>()), readDistrictCookie: async () => null }));

import { inWorkspace } from "@/lib/db";
import { createList, addBills } from "@/lib/data/lists";
import { addClient } from "@/lib/data/members";
import { readFields, setPosition } from "@/lib/data/positions";
import { COPY } from "@/lib/alertEventCopy";
import { addMember, admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const t = tag();
const slug = `k997-${t}`;
const slug2 = `k997b-${t}`;
let core: Core;
let owner: { id: string };
let member: { id: string };
let guest: { id: string };
let runId: string;
const events: Record<string, string> = {};
let bill4 = "";
const query = Client.prototype.query;

const EVENT_SQL = /from core\.bill_events e join core\.event_keys k on k\.id = e\.event_id\s+where e\.event_id/i;

beforeAll(async () => {
  core = await makeCore(t);
  owner = await makeUser(t, "Olive");
  member = await makeUser(t, "Mona");
  guest = await makeUser(t, "Gail");
  const ws = await makeWorkspace(owner.id, slug, "K-997 firm");
  await makeWorkspace(owner.id, slug2, "K-997 second");
  await addMember(member.id, ws, "editor");
  await inWorkspace(owner.id, slug, async (tx) => {
    const c1 = await addClient(tx, "Tenants Union");
    const clientList = await createList(tx, "Tenants bills", c1);
    const firmList = await createList(tx, "Firm bills", null);
    await addBills(tx, clientList, core.jurisdictionId, "HB 1");
    await addBills(tx, firmList, core.jurisdictionId, "HB 2");
    // A position on the newest version is fine; one on an older version is due for review.
    await setPosition(tx, core.bills[0]!.id, null, readFields({ grade: "support", reason: "Help tenants" })!);
  });
  await addMember(guest.id, ws, "guest", (await sql1(
    "select id from app.clients where workspace_id = (select id from app.workspaces where slug = $1) and name = 'Tenants Union'",
    [slug],
  ))!);
  const c = await admin();
  try {
    const meta = await c.query<{ session_id: string; origin_chamber_id: string; jurisdiction_id: string }>(
      "select session_id, origin_chamber_id, jurisdiction_id from core.bills where id = $1",
      [core.bills[0]!.id],
    );
    const m = meta.rows[0]!;
    bill4 = (
      await c.query<{ id: string }>(
        `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number,
                                 identifier, title, stage, introduced_on, last_action_on, content_hash, changed_at)
         values ($1, $2, $3, 'HB', 4, 'HB 4', 'Concerning school levies', 'passed_origin',
                 '2027-01-12', '2027-02-20', '\\x00', now()) returning id`,
        [m.jurisdiction_id, m.session_id, m.origin_chamber_id],
      )
    ).rows[0]!.id;
    // The position is now on an older version than the newest live one.
    await c.query(
      `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url)
       values ($1, 'v2', 'Substitute', 2, 'https://example.test/hb1-v2.pdf')`,
      [core.bills[0]!.id],
    );
    // Make every membership and item old enough for a fresh event to be new.
    await c.query("update app.memberships set joined_at = now() - interval '2 days' where workspace_id in (select id from app.workspaces where slug in ($1, $2))", [slug, slug2]);
    await c.query("update app.watchlist_items set added_at = now() - interval '1 day' where workspace_id in (select id from app.workspaces where slug = $1)", [slug]);
    runId = (
      await c.query<{ id: string }>(
        `insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)
         values ('k997-test', $1, 'live', 'succeeded', 'test') returning id`,
        [core.jurisdictionId],
      )
    ).rows[0]!.id;
    const addEvent = async (key: string, billId: string, description: string) => {
      const k = await c.query<{ id: string }>(
        "insert into core.event_keys (bill_id, type, dedupe_key) values ($1, 'action.added', $2) returning id",
        [billId, `k997-${t}-${key}`],
      );
      events[key] = k.rows[0]!.id;
      await c.query(
        `insert into core.bill_events (event_id, bill_id, type, occurred_on, detected_at, payload, run_id)
         values ($1, $2, 'action.added', '2027-02-20', now() - interval '1 minute', $3::jsonb, $4)`,
        [k.rows[0]!.id, billId, JSON.stringify({ description }), runId],
      );
    };
    await addEvent("bill1", core.bills[0]!.id, "Third reading, passed.");
    await addEvent("bill2", core.bills[1]!.id, "Second reading, passed.");
    await addEvent("bill3", core.bills[2]!.id, "First reading, referred to Housing.");
    await addEvent("bill4", bill4, "Committee reported the bill.");
    // Upcoming hearings: bill 1 has one too, so a stale position must win over it; bill 4 has none.
    const hearing = async (key: string, billId: string) => {
      const h = await c.query<{ id: string }>(
        `insert into core.hearings (jurisdiction_id, session_id, chamber_id, kind, starts_at, status, source_key, content_hash)
         values ($1, $2, $3, 'committee', now() + interval '2 days', 'scheduled', $4, '\\x00') returning id`,
        [m.jurisdiction_id, m.session_id, m.origin_chamber_id, `k997-${t}-${key}`],
      );
      await c.query(
        "insert into core.hearing_items (hearing_id, ordinal, bill_id, item_kind) values ($1, 1, $2, 'public_hearing')",
        [h.rows[0]!.id, billId],
      );
    };
    await hearing("h1", core.bills[0]!.id);
    await hearing("h2", core.bills[1]!.id);
    await hearing("h3", core.bills[2]!.id);
  } finally {
    await c.end();
  }
});

async function sql1(text: string, params: unknown[]): Promise<string | null> {
  const c = await admin();
  try {
    const r = await c.query<{ id: string }>(text, params);
    return r.rows[0]?.id ?? null;
  } finally {
    await c.end();
  }
}

afterAll(async () => {
  const c = await admin();
  try {
    await c.query("delete from core.hearing_items where hearing_id in (select id from core.hearings where source_key like $1)", [`k997-${t}-%`]);
    await c.query("delete from core.hearings where source_key like $1", [`k997-${t}-%`]);
    await c.query("delete from core.bill_events where run_id = $1", [runId]);
    await c.query("delete from ingest.runs where id = $1", [runId]);
  } finally {
    await c.end();
  }
  await cleanup(t);
});

beforeEach(async () => {
  vi.resetModules();
  env.store.clear();
  env.lookups.length = 0;
  env.queries.length = 0;
  env.prefetch = false;
  const c = await admin();
  try {
    await c.query(
      "delete from app.seen_marks where workspace_id in (select id from app.workspaces where slug in ($1, $2))",
      [slug, slug2],
    );
  } finally {
    await c.end();
  }
  vi.spyOn(Client.prototype, "query").mockImplementation(function (this: Client, ...args: unknown[]) {
    if (typeof args[0] === "string") env.queries.push(args[0]);
    return (query as unknown as (...a: unknown[]) => unknown).apply(this, args) as never;
  });
});

async function visit(
  who: { id: string } | null,
  search: Record<string, string> = {},
  billId = core.bills[2]!.id,
  whichSlug = slug,
) {
  session.userId = who ? who.id : null;
  env.ctx = {};
  const { default: BillPage, generateMetadata } = await import("@/app/w/[ws]/bills/[id]/page");
  const params = Promise.resolve({ ws: whichSlug, id: billId });
  const searchParams = Promise.resolve(search);
  const [meta, page] = await Promise.all([
    (generateMetadata as (p: unknown) => Promise<unknown>)({ params, searchParams }),
    BillPage({ params, searchParams }),
  ]);
  return { meta, markup: renderToStaticMarkup(page as ReactElement) };
}

function eventQueries(): number {
  return env.queries.filter((sql) => EVENT_SQL.test(sql.replace(/\s+/g, " "))).length;
}

describe("K-997 an untracked bill opened from an alert", () => {
  it("shows the alert's event, heading, note, source and times, and asks the database once for it", async () => {
    const without = await visit(owner, {}, core.bills[2]!.id);
    expect(without.markup).not.toContain(COPY.alertHeading);
    expect(eventQueries()).toBe(0);

    const withEvent = await visit(owner, { event: events.bill3! }, core.bills[2]!.id);
    expect(withEvent.markup).toContain(COPY.alertHeading);
    expect(withEvent.markup).toContain("First reading, referred to Housing.");
    expect(withEvent.markup).toContain(COPY.alertNote);
    expect(withEvent.markup).not.toContain("Changed since your last visit");
    expect(eventQueries()).toBe(1);
    expect(withEvent.markup).not.toContain(owner.id);
  }, 30_000);

  it("shows nothing without the parameter, and asks nothing", async () => {
    const out = await visit(owner, {}, bill4);
    expect(out.markup).not.toContain(COPY.alertHeading);
    expect(eventQueries()).toBe(0);
  });

  it("ignores a bad, unknown, or another bill's id without an error", async () => {
    for (const event of ["not-a-number", "9999999999999999999", "-1", "999999999999"]) {
      const out = await visit(owner, { event }, core.bills[2]!.id);
      expect(out.markup, event).not.toContain(COPY.alertHeading);
    }
    // A valid decimal id that no event has was still a lookup; a malformed one is not.
    expect(eventQueries()).toBe(1);
    const other = await visit(owner, { event: events.bill1! }, core.bills[2]!.id);
    expect(other.markup).not.toContain(COPY.alertHeading);
  });

  it("keeps the tracked bill's box unchanged, with no second box", async () => {
    const out = await visit(owner, { event: events.bill1! }, core.bills[0]!.id);
    expect(out.markup).toContain("Changed since your last visit");
    expect(out.markup).toContain("Third reading, passed.");
    expect(out.markup).not.toContain(COPY.alertHeading);
  });

  it("keeps a client guest's bill access as it is today", async () => {
    await expect(visit(guest, { event: events.bill3! }, core.bills[2]!.id)).rejects.toThrow("notFound");
    await expect(visit(guest, { event: events.bill2! }, core.bills[1]!.id)).rejects.toThrow("notFound");
    const own = await visit(guest, { event: events.bill1! }, core.bills[0]!.id);
    expect(own.markup).toContain("Changed since your last visit");
    expect(own.markup).not.toContain(COPY.alertHeading);
  });

  it("shows the event in a second workspace too, because it is public record", async () => {
    const out = await visit(owner, { event: events.bill3! }, core.bills[2]!.id, slug2);
    expect(out.markup).toContain(COPY.alertHeading);
    expect(out.markup).toContain("First reading, referred to Housing.");
    expect(out.markup).toContain(COPY.alertNote);
  });
});

describe("K-997 at most one next step in either box", () => {
  it("puts the stale position before a hearing in the tracked box, and links the target on the page", async () => {
    const out = await visit(owner, { event: events.bill1! }, core.bills[0]!.id);
    expect(out.markup).toContain("Changed since your last visit");
    expect(out.markup).toContain(`href="#positions"`);
    expect(out.markup).toContain(COPY.reviewPosition);
    expect(out.markup).not.toContain("Next hearing:");
    expect(out.markup).toContain('id="positions"');
  });

  it("shows the next hearing in the tracked box when no position is stale, and its section exists", async () => {
    const out = await visit(owner, { event: events.bill2! }, core.bills[1]!.id);
    expect(out.markup).toContain("Changed since your last visit");
    expect(out.markup).toContain(`href="#hearings"`);
    expect(out.markup).toMatch(/Next hearing: [A-Z][a-z]+day, [A-Z][a-z]{2} \d+, \d{4}/);
    expect(out.markup).not.toContain(COPY.reviewPosition);
    expect(out.markup).toContain('id="hearings"');
  });

  it("shows the next hearing in the alert box and links its section", async () => {
    const out = await visit(owner, { event: events.bill3! }, core.bills[2]!.id);
    expect(out.markup).toContain(COPY.alertHeading);
    expect(out.markup).toContain(`href="#hearings"`);
    expect(out.markup).toMatch(/Next hearing: [A-Z][a-z]+day, [A-Z][a-z]{2} \d+, \d{4}/);
    expect(out.markup).toContain('id="hearings"');
  });

  it("shows no next step link when neither is true", async () => {
    const out = await visit(owner, { event: events.bill4! }, bill4);
    expect(out.markup).toContain(COPY.alertHeading);
    expect(out.markup).toContain(COPY.alertNote);
    expect(out.markup).not.toContain(COPY.reviewPosition);
    expect(out.markup).not.toContain("Next hearing:");
  });
});
