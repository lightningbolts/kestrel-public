// K-975 (decision 0872): a bill alert is readable, and can be marked read, only by its own user
// while they belong to the workspace it came from; a client guest only while its bill is on one of
// their own client's open lists. Checked as direct SQL under kestrel_web (the policies) and
// through the app's own functions. Deliveries are written as the superuser, for the dispatcher.
import type { Client, ClientBase } from "pg";
import { afterAll, beforeAll, beforeEach, describe, expect, it } from "vitest";
import { asUser } from "@/lib/db";
import { changeableBy, IN_MINE, myWorkspaces, READABLE } from "@/lib/db/deliveries";
import { alertHistory } from "@/lib/data/alertHistory";
import { inbox, markAllRead, markRead, markReadAndCount, markUnread, unreadCount } from "@/lib/data/inbox";
import { deliveryIssues } from "@/lib/data/triage";
import { addMember, admin, cleanup, inWorkspace, makeCore, makeUser, makeWorkspace, tag, webClient, type Core } from "./fixtures";

const t = tag();
const slugs = { a: `access-${t}`, b: `access2-${t}` };
const people = ["owner", "gone", "turned", "guest", "two"] as const;
type Person = (typeof people)[number];
const user = {} as Record<Person, string>;
const ws = { a: "", b: "" };
let core: Core;
let root: Client;
/** Delivery ids by person, then by what the bill is: on client A's list, B's, or A's archived list. */
const alert = {} as Record<Person, { mine: string; theirs: string; archived: string }>;
let twoInB = "";
const ruleOf = {} as Record<string, string>;

async function sql<R extends object = Record<string, unknown>>(text: string, params: unknown[] = []): Promise<R[]> {
  return (await root.query<R>(text, params)).rows;
}

async function one(text: string, params: unknown[]): Promise<string> {
  return (await sql<{ id: string }>(text, params))[0]!.id;
}

async function deliver(userId: string, wsId: string, bill: number, channel = "in_app", status = "sent"): Promise<string> {
  const key = `${userId}|${wsId}`;
  ruleOf[key] ??= await one(
    `insert into app.alert_rules (workspace_id, user_id, scope, event_types, channel, cadence)
     values ($1, $2, '{}', '{action.added}', 'in_app', 'instant') returning id`,
    [wsId, userId],
  );
  const event = await one(
    `insert into core.event_keys (bill_id, type, dedupe_key) values ($1, 'action.added', $2) returning id::text`,
    [core.bills[bill]!.id, `k975-${t}-${Math.random()}`],
  );
  return one(
    `insert into app.deliveries (workspace_id, rule_id, user_id, event_id, channel, status, sent_at)
     values ($1, $2, $3, $4, $5, $6, now()) returning id::text`,
    [wsId, ruleOf[key], userId, event, channel, status],
  );
}

beforeAll(async () => {
  root = await admin();
  core = await makeCore(t);
  for (const p of people) user[p] = (await makeUser(t, p)).id;
  ws.a = await makeWorkspace(user.owner, slugs.a, "Access firm");
  ws.b = await makeWorkspace(user.owner, slugs.b, "Access coalition");
  const [a, b] = await Promise.all(
    ["Nurses", "Ports"].map((name) => one("insert into app.clients (workspace_id, name) values ($1, $2) returning id", [ws.a, name])),
  );
  for (const [bill, client, archived] of [[0, a, false], [1, b, false], [2, a, true]] as const) {
    const list = await one(
      `insert into app.watchlists (workspace_id, name, client_id, created_by, archived_at)
       values ($1, $2, $3, $4, case when $5 then now() end) returning id`,
      [ws.a, `List ${bill}`, client, user.owner, archived],
    );
    await sql("insert into app.watchlist_items (workspace_id, watchlist_id, bill_id, client_id, added_by) values ($1, $2, $3, $4, $5)", [
      ws.a, list, core.bills[bill]!.id, client, user.owner,
    ]);
  }
  await addMember(user.gone, ws.a, "editor");
  await addMember(user.turned, ws.a, "editor");
  await addMember(user.guest, ws.a, "guest", a);
  await addMember(user.two, ws.a, "viewer");
  await addMember(user.two, ws.b, "viewer");
  for (const p of people) {
    alert[p] = {
      mine: await deliver(user[p], ws.a, 0),
      theirs: await deliver(user[p], ws.a, 1),
      archived: await deliver(user[p], ws.a, 2),
    };
  }
  twoInB = await deliver(user.two, ws.b, 0);
  // What happened since: one member left, one became a guest of client A, and one left the coalition.
  await sql("delete from app.memberships where user_id = $1", [user.gone]);
  await sql("update app.memberships set role = 'guest', client_id = $2 where user_id = $1", [user.turned, a]);
  await sql("delete from app.memberships where user_id = $1 and workspace_id = $2", [user.two, ws.b]);
}, 60_000);

afterAll(async () => {
  await sql("delete from app.deliveries where workspace_id = any($1)", [Object.values(ws)]);
  await root.end();
  await cleanup(t);
}, 60_000);

beforeEach(async () => {
  await sql("update app.deliveries set read_at = null where workspace_id = any($1)", [Object.values(ws)]);
});

/** What each person may read: everything of theirs, only client A's open bill, or nothing. */
const allowed = (p: Person): string[] => {
  const all = [alert[p].mine, alert[p].theirs, alert[p].archived];
  return { owner: all, gone: [], turned: [alert[p].mine], guest: [alert[p].mine], two: all }[p].sort();
};
const ids = (rows: { id: string }[]) => rows.map((r) => r.id).sort();
const readSet = async (p: Person) =>
  ids(await sql<{ id: string }>("select id::text from app.deliveries where user_id = $1 and read_at is not null", [user[p]]));

describe("direct SQL as kestrel_web", () => {
  it.each(people)("%s reads only the alerts they may", async (p) => {
    const rows = await asUser(user[p], async (_db, c) => (await c.query<{ id: string }>("select id::text from app.deliveries")).rows);
    expect(ids(rows)).toEqual(allowed(p));
  });

  it.each(people)("%s marks only the alerts they may, even in an update that reads no column", async (p) => {
    // No WHERE clause: Postgres holds this to the update policy alone.
    const n = await asUser(user[p], async (_db, c) => (await c.query("update app.deliveries set read_at = now()")).rowCount);
    expect(n).toBe(allowed(p).length);
    expect(await readSet(p)).toEqual(allowed(p));
  });

  it("gives a member back their alerts when they rejoin: no row was deleted", async () => {
    await addMember(user.gone, ws.a, "viewer");
    try {
      const n = await asUser(user.gone, async (_db, c) => (await c.query("select 1 from app.deliveries")).rowCount);
      expect(n).toBe(3);
    } finally {
      await sql("delete from app.memberships where user_id = $1", [user.gone]);
    }
  });

  it("keeps two users on one pooled connection apart", async () => {
    const client = await webClient();
    try {
      const read = (id: string) =>
        asUser(id, async (_db, c) => ids((await c.query<{ id: string }>("select id::text from app.deliveries")).rows), { client });
      expect(await read(user.owner)).toEqual(allowed("owner"));
      expect(await read(user.gone)).toEqual([]);
      expect(await read(user.guest)).toEqual(allowed("guest"));
      expect(await read(user.owner)).toEqual(allowed("owner"));
      // With no user set, nothing is readable.
      expect((await client.query("select 1 from app.deliveries")).rowCount).toBe(0);
    } finally {
      await client.end();
    }
  });
});

describe("the app's own functions", () => {
  it.each(people)("the bell shows and counts what %s may read", async (p) => {
    expect(ids(await inbox(user[p]))).toEqual(allowed(p));
    expect(await unreadCount(user[p])).toBe(allowed(p).length);
  });

  it.each(people)("%s marks one alert read and unread only when they may read it", async (p) => {
    const every = [alert[p].mine, alert[p].theirs, alert[p].archived];
    for (const id of every) await markRead(user[p], id);
    expect(await readSet(p)).toEqual(allowed(p));
    expect((await markReadAndCount(user[p], every[0]!)).unread).toBe(0);
    await sql("update app.deliveries set read_at = now() where id = any($1::bigint[])", [every]);
    for (const id of every) await markUnread(user[p], id);
    expect(await readSet(p)).toEqual(every.filter((id) => !allowed(p).includes(id)).sort());
  });

  it.each(people)("mark all read touches only what %s may read", async (p) => {
    await markAllRead(user[p]);
    expect(await readSet(p)).toEqual(allowed(p));
  });

  it("never marks an alert from a workspace the user left, though they are still in another", async () => {
    await markRead(user.two, twoInB);
    await markAllRead(user.two);
    expect(await readSet("two")).toEqual(allowed("two"));
  });

  it("alert history follows the same rule", async () => {
    const bills = (p: Person, slug = slugs.a) =>
      inWorkspace(user[p], slug, async (tx) =>
        (await alertHistory(tx, { before: null, ruleId: null, billId: null })).map((r) => r.identifier).sort());
    expect(await bills("owner")).toEqual(["HB 1", "HB 2", "HB 3"]);
    expect(await bills("two")).toEqual(["HB 1", "HB 2", "HB 3"]);
    expect(await bills("turned")).toEqual(["HB 1"]);
    expect(await bills("guest")).toEqual(["HB 1"]);
    await expect(bills("gone")).rejects.toThrow();
    await expect(bills("two", slugs.b)).rejects.toThrow();
  });

  it("failed deliveries on the attention page follow the same rule", async () => {
    const failed: string[] = [];
    for (const p of ["owner", "guest"] as const) for (const bill of [0, 1, 2]) failed.push(await deliver(user[p], ws.a, bill, "email", "failed"));
    try {
      const read = (p: Person) =>
        inWorkspace(user[p], slugs.a, async (tx) => (await deliveryIssues(tx)).rows.map((r) => r.identifier).sort());
      expect(await read("owner")).toEqual(["HB 1", "HB 2", "HB 3"]);
      expect(await read("guest")).toEqual(["HB 1"]);
    } finally {
      await sql("delete from app.deliveries where id = any($1::bigint[])", [failed]);
    }
  });
});

describe("the app's check without the policies", () => {
  // As the superuser, row-level security does not apply, so only the app's own SQL can say no.
  const bare = async (fn: (c: ClientBase) => Promise<unknown>) => {
    await root.query("begin");
    try {
      return await fn(root);
    } finally {
      await root.query("rollback");
    }
  };

  it.each(people)("still limits what %s reads and marks", async (p) => {
    const read = await bare(async (c) =>
      ids((await c.query<{ id: string }>(
        `with ${myWorkspaces("$1")} select d.id::text from app.deliveries d ${IN_MINE} where d.user_id = $1 and ${READABLE}`,
        [user[p]],
      )).rows));
    expect(read).toEqual(allowed(p));
    const marked = await bare(async (c) =>
      ids((await c.query<{ id: string }>(
        `update app.deliveries set read_at = now() where user_id = $1 and ${changeableBy("$1")} returning id::text`,
        [user[p]],
      )).rows));
    expect(marked).toEqual(allowed(p));
  });
});

describe("the plans", () => {
  it("run the policy's helpers once per query and walk the inbox index", async () => {
    const plan = await asUser(user.owner, async (_db, c) => {
      await c.query("set local enable_seqscan = off");
      const { rows } = await c.query<{ "QUERY PLAN": string }>(
        `explain (verbose) select id from app.deliveries
          where user_id = '${user.owner}' and channel = 'in_app' order by created_at desc limit 20`,
      );
      return rows.map((r) => r["QUERY PLAN"]);
    });
    // Each helper is the output of an InitPlan, never part of a row's filter.
    for (const name of ["member_workspaces", "guest_workspaces", "guest_clients"]) {
      const lines = plan.filter((l) => l.includes(`${name}()`));
      expect(lines).toHaveLength(1);
      expect(lines[0]).toContain("Output:");
    }
    expect(plan.join("\n")).toContain("deliveries_inbox");
  });
});
