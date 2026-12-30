// K-87 alert bell (technical spec section 10, "Bell icon and the activity feed"; decision 0132):
// a user's in-app deliveries across their workspaces, an unread count on one indexed query, and
// read marks that only the user can set, on read_at only.
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { asUser } from "@/lib/db";
import { activity } from "@/lib/data/activity";
import { BADGE_CAP, inbox, INBOX_LIMIT, markAllRead, markRead, unreadCount } from "@/lib/data/inbox";
import { admin, cleanup, inWorkspace, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const t = tag();
const slugs = { a: `bella-${t}`, b: `bellb-${t}`, c: `bellc-${t}` };
let core: Core;
let alice: { id: string }, bob: { id: string };
const ws: Record<string, string> = {};
let runId: string;
let actionEvent: string;
let bobDelivery: string;

async function sql<R extends object = Record<string, unknown>>(text: string, params: unknown[] = []): Promise<R[]> {
  const c = await admin();
  try {
    return (await c.query<R>(text, params)).rows;
  } finally {
    await c.end();
  }
}

/** One rule for this user in this workspace, as the dispatcher would match. */
async function rule(userId: string, wsId: string): Promise<string> {
  const [r] = await sql<{ id: string }>(
    `insert into app.alert_rules (workspace_id, user_id, scope, event_types, channel, cadence)
     values ($1, $2, $3::jsonb, '{action.added}', 'in_app', 'instant') returning id`,
    [wsId, userId, JSON.stringify({ bills: [core.bills[0]!.id] })],
  );
  return r!.id;
}

/** n event keys on bill 1, oldest first. */
async function events(n: number, prefix: string): Promise<string[]> {
  const rows = await sql<{ id: string }>(
    `insert into core.event_keys (bill_id, type, dedupe_key)
     select $1, 'action.added', $2 || g from generate_series(1, $3::int) g order by g returning id`,
    [core.bills[0]!.id, `${prefix}-${t}-`, n],
  );
  return rows.map((r) => r.id);
}

async function deliver(
  wsId: string,
  ruleId: string,
  userId: string,
  eventId: string,
  minutesAgo: number,
  channel = "in_app",
  status = "sent",
): Promise<string> {
  const [r] = await sql<{ id: string }>(
    `insert into app.deliveries (workspace_id, rule_id, user_id, event_id, channel, status, sent_at, created_at)
     values ($1, $2, $3, $4, $5, $6, now(), now() - make_interval(mins => $7)) returning id::text`,
    [wsId, ruleId, userId, eventId, channel, status, minutesAgo],
  );
  return r!.id;
}

beforeAll(async () => {
  core = await makeCore(t);
  alice = await makeUser(t, "Alba");
  bob = await makeUser(t, "Bran");
  ws.a = await makeWorkspace(alice.id, slugs.a, "Alba firm");
  ws.b = await makeWorkspace(alice.id, slugs.b, "Alba coalition");
  ws.c = await makeWorkspace(bob.id, slugs.c, "Bran firm");
  await sql("insert into app.watchlists (workspace_id, name, created_by) values ($1, 'Housing', $2)", [ws.a, alice.id]);
  await sql(
    `insert into app.watchlist_items (workspace_id, watchlist_id, bill_id, added_by)
     select $1, w.id, $2, $3 from app.watchlists w where w.workspace_id = $1`,
    [ws.a, core.bills[0]!.id, alice.id],
  );
  const [run] = await sql<{ id: string }>(
    `insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)
     values ('k87-bell-test', $1, 'live', 'succeeded', 'test') returning id`,
    [core.jurisdictionId],
  );
  runId = run!.id;
  const ra = await rule(alice.id, ws.a);
  const rb = await rule(alice.id, ws.b);
  const rc = await rule(bob.id, ws.c);
  // 22 sent in-app alerts for Alba: 18 in her firm, 4 in the coalition, the newest first.
  const ids = await events(26, "bell");
  for (let i = 0; i < 22; i++) await deliver(i < 4 ? ws.b : ws.a, i < 4 ? rb : ra, alice.id, ids[i]!, i);
  // Not in the bell: a pending in-app alert and a sent email.
  await deliver(ws.a, ra, alice.id, ids[22]!, 30, "in_app", "pending");
  await deliver(ws.a, ra, alice.id, ids[23]!, 31, "email", "sent");
  bobDelivery = await deliver(ws.c, rc, bob.id, ids[24]!, 0);
  // The newest of Alba's alerts has a real event, so it reads in plain words.
  actionEvent = ids[0]!;
  await sql(
    `insert into core.bill_events (event_id, bill_id, type, occurred_on, detected_at, payload, run_id)
     values ($1, $2, 'action.added', '2027-02-20', now(), '{"description": "Third reading, passed."}', $3)`,
    [actionEvent, core.bills[0]!.id, runId],
  );
}, 60_000);

afterAll(async () => {
  await sql("delete from core.bill_events where run_id = $1", [runId]);
  await sql("delete from app.deliveries where workspace_id = any($1)", [Object.values(ws)]);
  await cleanup(t);
  await sql("delete from ingest.runs where id = $1", [runId]);
}, 60_000);

describe("the list", () => {
  it("shows the newest 20 sent in-app alerts across the user's workspaces, and no one else's", async () => {
    const items = await inbox(alice.id);
    expect(items).toHaveLength(INBOX_LIMIT);
    expect(new Set(items.map((i) => i.slug))).toEqual(new Set([slugs.a, slugs.b]));
    expect(items.every((i) => !i.read && i.billId === core.bills[0]!.id && i.identifier === "HB 1")).toBe(true);
    expect(items[0]).toMatchObject({ workspace: "Alba coalition", text: "Third reading, passed.", on: "2027-02-20" });
    expect(items.map((i) => i.slug).slice(0, 4)).toEqual(Array(4).fill(slugs.b));
    expect((await inbox(bob.id)).map((i) => i.id)).toEqual([bobDelivery]);
  });

  it("drops a workspace the user has left", async () => {
    await sql("delete from app.memberships where user_id = $1 and workspace_id = $2", [alice.id, ws.b]);
    try {
      const items = await inbox(alice.id);
      expect(items.every((i) => i.slug === slugs.a)).toBe(true);
      expect(items).toHaveLength(18);
    } finally {
      await sql("insert into app.memberships (user_id, workspace_id, role) values ($1, $2, 'owner')", [alice.id, ws.b]);
    }
  });
});

describe("the badge count", () => {
  it("counts unread sent in-app alerts, up to the badge cap", async () => {
    expect(await unreadCount(alice.id)).toBe(BADGE_CAP);
    expect(await unreadCount(bob.id)).toBe(1);
  });

  it("is one query on the deliveries_inbox index", async () => {
    const c = await admin();
    try {
      await c.query("begin; set local enable_seqscan = off");
      const { rows } = await c.query<{ "QUERY PLAN": string }>(
        `explain select count(*) from (select 1 from app.deliveries d
           join app.workspaces w on w.id = d.workspace_id and w.deleted_at is null
          where d.user_id = $1 and d.channel = 'in_app' and d.status = 'sent' and d.read_at is null
          order by d.created_at desc limit ${BADGE_CAP}) x`,
        [alice.id],
      );
      expect(rows.map((r) => r["QUERY PLAN"]).join("\n")).toContain("deliveries_inbox");
    } finally {
      await c.query("rollback");
      await c.end();
    }
  });
});

describe("read marks", () => {
  it("marks one alert read, and only the user's own", async () => {
    const [first] = await inbox(alice.id);
    await markRead(alice.id, first!.id);
    // Alba cannot mark Bran's alert read, even by its id.
    await markRead(alice.id, bobDelivery);
    const [again] = await inbox(alice.id);
    expect(again).toMatchObject({ id: first!.id, read: true });
    expect(await unreadCount(bob.id)).toBe(1);
  });

  it("lets a user read and change only their own deliveries, and only read_at", async () => {
    await asUser(alice.id, async (_db, c) => {
      expect((await c.query("select 1 from app.deliveries where user_id = $1", [bob.id])).rowCount).toBe(0);
      expect((await c.query("update app.deliveries set read_at = now() where id = $1", [bobDelivery])).rowCount).toBe(0);
    });
    await expect(
      asUser(alice.id, (_db, c) => c.query("update app.deliveries set status = 'failed' where user_id = $1", [alice.id])),
    ).rejects.toThrow(/permission denied/);
    // No policy lets the web role delete a delivery, so a delete removes nothing.
    const gone = await asUser(alice.id, (_db, c) => c.query("delete from app.deliveries where user_id = $1", [alice.id]));
    expect(gone.rowCount).toBe(0);
  });

  it("marks all read, leaving other users' alerts alone", async () => {
    await markAllRead(alice.id);
    expect(await unreadCount(alice.id)).toBe(0);
    expect((await inbox(alice.id)).every((i) => i.read)).toBe(true);
    expect(await unreadCount(bob.id)).toBe(1);
  });
});

describe("the activity feed", () => {
  it("marks an event the user got an in-app alert for", async () => {
    const feed = await inWorkspace(alice.id, slugs.a, (tx) => activity(tx, 100));
    const row = feed.find((e) => e.eventId === actionEvent);
    // The newest event was delivered in the coalition workspace, not this one.
    expect(row?.alerted).toBe(false);
    await sql(
      `insert into core.bill_events (event_id, bill_id, type, occurred_on, detected_at, payload, run_id)
       select k.id, k.bill_id, 'action.added', '2027-02-19', now() - interval '1 hour', '{}', $2
         from app.deliveries d join core.event_keys k on k.id = d.event_id
        where d.workspace_id = $1 and d.channel = 'in_app' and d.status = 'sent'
        order by d.created_at desc limit 1`,
      [ws.a, runId],
    );
    const after = await inWorkspace(alice.id, slugs.a, (tx) => activity(tx, 100));
    expect(after.filter((e) => e.alerted)).toHaveLength(1);
  });
});
