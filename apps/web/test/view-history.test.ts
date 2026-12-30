// K-159 (decision 0155): bill view history. Visits fold reloads together, the history counts what
// changed since the last visit, the Team view shows members but never client guests, each user
// writes and clears only their own views, a pooled connection keeps users apart, and a public
// bill page visit lands in the reader's current workspace. Core rows and events are written as
// the superuser, standing in for the normalizer.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { asUser, inWorkspace } from "@/lib/db";
import { addBills, createList } from "@/lib/data/lists";
import {
  VISIT_MINUTES,
  clearViews,
  historyCursor,
  historyStats,
  parseHistoryCursor,
  recentBills,
  recordPublicView,
  recordView,
  teamMembers,
  viewHistory,
  viewedCount,
  workspaceSlugOf,
  type HistoryQuery,
} from "@/lib/data/views";
import { addMember, admin, cleanup, makeCore, makeUser, makeWorkspace, tag, webClient, type Core } from "./fixtures";

const t = tag();
let core: Core;
let alice: { id: string };
let carol: { id: string };
let vic: { id: string };
let gina: { id: string };
let bob: { id: string };
let nobody: { id: string };
let aliceWs: string;
let bobWs: string;
let runId: string;
let shared: Client;
const aSlug = `alice-${t}`;
const bSlug = `bob-${t}`;

const mine = (over: Partial<HistoryQuery> = {}): HistoryQuery => ({
  scope: "mine",
  filter: "all",
  q: "",
  member: null,
  before: null,
  limit: 50,
  ...over,
});

async function sql<T extends object = Record<string, unknown>>(text: string, params: unknown[] = []): Promise<T[]> {
  const c = await admin();
  try {
    return (await c.query<T>(text, params)).rows;
  } finally {
    await c.end();
  }
}

/** Move every visit of this user to this bill back by `minutes`, as if it happened earlier. */
async function age(userId: string, billId: string, minutes: number): Promise<void> {
  await sql("update app.bill_views set viewed_at = viewed_at - make_interval(mins => $3) where user_id = $1 and bill_id = $2", [
    userId,
    billId,
    minutes,
  ]);
}

async function event(billId: string, key: string): Promise<void> {
  const [k] = await sql<{ id: string }>(
    "insert into core.event_keys (bill_id, type, dedupe_key) values ($1, 'stage.changed', $2) returning id",
    [billId, key],
  );
  await sql(
    `insert into core.bill_events (event_id, bill_id, type, occurred_on, detected_at, payload, run_id)
     values ($1, $2, 'stage.changed', current_date, now(), '{}', $3)`,
    [k!.id, billId, runId],
  );
}

beforeAll(async () => {
  core = await makeCore(t);
  alice = await makeUser(t, "Alice");
  carol = await makeUser(t, "Carol");
  vic = await makeUser(t, "Vic");
  gina = await makeUser(t, "Gina");
  bob = await makeUser(t, "Bob");
  nobody = await makeUser(t, "Nobody");
  aliceWs = await makeWorkspace(alice.id, aSlug, "Alice firm");
  bobWs = await makeWorkspace(bob.id, bSlug, "Bob firm");
  await addMember(carol.id, aliceWs, "editor");
  await addMember(vic.id, aliceWs, "viewer");
  const [client] = await sql<{ id: string }>("insert into app.clients (workspace_id, name) values ($1, 'Port') returning id", [aliceWs]);
  await addMember(gina.id, aliceWs, "guest", client!.id);
  // Alice and Bob share a workspace too, so the public page has two to choose from.
  await addMember(alice.id, bobWs, "editor");
  const [run] = await sql<{ id: string }>(
    `insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)
     values ('k158-test', $1, 'live', 'succeeded', 'test') returning id`,
    [core.jurisdictionId],
  );
  runId = run!.id;
  // The first bill is tracked on a list; the others are not.
  const list = await inWorkspace(alice.id, aSlug, (tx) => createList(tx, "Ports", null));
  await inWorkspace(alice.id, aSlug, (tx) => addBills(tx, list, core.jurisdictionId, core.bills[0]!.identifier));
  shared = await webClient();
}, 30_000);

afterAll(async () => {
  await shared?.end();
  await sql("delete from core.bill_events where run_id in (select id from ingest.runs where adapter = 'k158-test' and jurisdiction_id = $1)", [
    core.jurisdictionId,
  ]);
  await cleanup(t);
  await sql("delete from ingest.runs where adapter = 'k158-test' and jurisdiction_id = $1", [core.jurisdictionId]);
}, 30_000);

describe("Recording a visit", () => {
  it("folds opens within the visit window into one visit, and starts a new one after", async () => {
    const bill = core.bills[0]!.id;
    await inWorkspace(alice.id, aSlug, (tx) => recordView(tx, bill, "workspace"));
    await inWorkspace(alice.id, aSlug, (tx) => recordView(tx, bill, "workspace"));
    let rows = await inWorkspace(alice.id, aSlug, (tx) => viewHistory(tx, mine()));
    expect(rows.find((r) => r.billId === bill)!.visits).toBe(1);
    await age(alice.id, bill, VISIT_MINUTES + 1);
    await inWorkspace(alice.id, aSlug, (tx) => recordView(tx, bill, "public"));
    rows = await inWorkspace(alice.id, aSlug, (tx) => viewHistory(tx, mine()));
    expect(rows.find((r) => r.billId === bill)!.visits).toBe(2);
    expect(await inWorkspace(alice.id, aSlug, (tx) => viewedCount(tx))).toBe(1);
  });
});

describe("Your history", () => {
  it("lists bills newest first, with changes since the last visit, tracking, filters, and search", async () => {
    const [b0, b1, b2] = core.bills.map((b) => b.id);
    await age(alice.id, b0!, 120);
    await inWorkspace(alice.id, aSlug, (tx) => recordView(tx, b1!, "workspace"));
    await age(alice.id, b1!, 60);
    await inWorkspace(alice.id, aSlug, (tx) => recordView(tx, b2!, "workspace"));
    // Something happens on the oldest bill after Alice's visit.
    await event(b0!, `${t}-after`);
    const rows = await inWorkspace(alice.id, aSlug, (tx) => viewHistory(tx, mine()));
    expect(rows.map((r) => r.billId)).toEqual([b2, b1, b0]);
    const oldest = rows[2]!;
    expect(oldest.newSince).toBe(1);
    expect(oldest.tracked).toBe(true);
    expect(rows[0]!.newSince).toBe(0);
    expect(rows[0]!.tracked).toBe(false);
    expect(rows[0]!.viewers).toEqual([]);

    const changed = await inWorkspace(alice.id, aSlug, (tx) => viewHistory(tx, mine({ filter: "changed" })));
    expect(changed.map((r) => r.billId)).toEqual([b0]);
    const tracked = await inWorkspace(alice.id, aSlug, (tx) => viewHistory(tx, mine({ filter: "tracked" })));
    expect(tracked.map((r) => r.billId)).toEqual([b0]);
    const untracked = await inWorkspace(alice.id, aSlug, (tx) => viewHistory(tx, mine({ filter: "untracked" })));
    expect(untracked.map((r) => r.billId)).toEqual([b2, b1]);
    // A bill number matches without its space or case.
    const number = core.bills[1]!.identifier.replace(" ", "").toLowerCase();
    const found = await inWorkspace(alice.id, aSlug, (tx) => viewHistory(tx, mine({ q: number })));
    expect(found.map((r) => r.billId)).toContain(b1);
    expect(found.map((r) => r.billId)).not.toContain(b2);

    const stats = await inWorkspace(alice.id, aSlug, (tx) => historyStats(tx, { scope: "mine", member: null }));
    expect(stats).toEqual({ bills: 3, visits: 4, thisWeek: 3, changed: 1 });
    const recent = await inWorkspace(alice.id, aSlug, (tx) => recentBills(tx, 2));
    expect(recent.map((r) => r.billId)).toEqual([b2, b1]);
  });

  it("pages by a keyset cursor that survives the address", async () => {
    const first = await inWorkspace(alice.id, aSlug, (tx) => viewHistory(tx, mine({ limit: 1 })));
    const before = parseHistoryCursor(historyCursor(first[0]!));
    expect(before).not.toBeNull();
    const next = await inWorkspace(alice.id, aSlug, (tx) => viewHistory(tx, mine({ limit: 1, before })));
    expect(next[0]!.billId).not.toBe(first[0]!.billId);
    expect(parseHistoryCursor("not-a-cursor")).toBeNull();
    expect(parseHistoryCursor("2026-11-26T10:00:00.000Z_'; drop")).toBeNull();
  });
});

describe("Team view", () => {
  it("shows editors who opened each bill, but never a client guest's views", async () => {
    const bill = core.bills[2]!.id;
    await inWorkspace(carol.id, aSlug, (tx) => recordView(tx, bill, "workspace"));
    await inWorkspace(gina.id, aSlug, (tx) => recordView(tx, bill, "workspace"));
    const team = await inWorkspace(carol.id, aSlug, (tx) => viewHistory(tx, { ...mine(), scope: "team" }));
    const row = team.find((r) => r.billId === bill)!;
    expect(row.viewers.map((v) => v.userId).sort()).toEqual([alice.id, carol.id].sort());
    const members = await inWorkspace(carol.id, aSlug, (tx) => teamMembers(tx));
    expect(members.map((m) => m.userId)).not.toContain(gina.id);
    // One member's views.
    const justAlice = await inWorkspace(carol.id, aSlug, (tx) =>
      viewHistory(tx, { ...mine(), scope: "team", member: alice.id }),
    );
    expect(justAlice.every((r) => r.viewers.every((v) => v.userId === alice.id))).toBe(true);
  });

  it("gives a viewer and a client guest only their own views, even when they ask for the team's", async () => {
    await inWorkspace(vic.id, aSlug, (tx) => recordView(tx, core.bills[1]!.id, "workspace"));
    for (const who of [vic, gina]) {
      const rows = await asUser(who.id, async (_db, client) => (await client.query<{ user_id: string }>("select user_id from app.bill_views")).rows);
      expect(rows.length).toBeGreaterThan(0);
      expect(rows.every((r) => r.user_id === who.id)).toBe(true);
    }
  });
});

describe("Writes and clearing", () => {
  it("lets no one write, move, or clear another member's views", async () => {
    const bill = core.bills[0]!.id;
    await expect(
      asUser(carol.id, (_db, client) =>
        client.query("insert into app.bill_views (user_id, workspace_id, bill_id, surface) values ($1, $2, $3, 'workspace')", [
          alice.id,
          aliceWs,
          bill,
        ]),
      ),
    ).rejects.toThrow(/row-level security/);
    const moved = await asUser(carol.id, async (_db, client) => (await client.query("update app.bill_views set viewed_at = now() where user_id = $1", [alice.id])).rowCount);
    expect(moved).toBe(0);
    const deleted = await asUser(carol.id, async (_db, client) => (await client.query("delete from app.bill_views where user_id = $1", [alice.id])).rowCount);
    expect(deleted).toBe(0);
    // An outsider sees and writes nothing here.
    const bobSees = await asUser(bob.id, async (_db, client) =>
      (await client.query("select 1 from app.bill_views where workspace_id = $1", [aliceWs])).rowCount,
    );
    expect(bobSees).toBe(0);
    await expect(
      asUser(bob.id, (_db, client) =>
        client.query("insert into app.bill_views (user_id, workspace_id, bill_id, surface) values ($1, $2, $3, 'workspace')", [
          bob.id,
          aliceWs,
          bill,
        ]),
      ),
    ).rejects.toThrow(/row-level security/);
  });

  it("keeps one user's views from another on a pooled connection", async () => {
    await inWorkspace(alice.id, aSlug, (tx) => viewHistory(tx, mine()), { client: shared });
    const vicRows = await inWorkspace(vic.id, aSlug, (tx) => viewHistory(tx, mine()), { client: shared });
    const vicAll = await asUser(vic.id, async (_db, client) => (await client.query<{ user_id: string }>("select user_id from app.bill_views")).rows, {
      client: shared,
    });
    expect(vicRows.length).toBe(1);
    expect(vicAll.every((r) => r.user_id === vic.id)).toBe(true);
    const anon = await asUser(null, async (_db, client) => (await client.query("select 1 from app.bill_views")).rowCount, { client: shared });
    expect(anon).toBe(0);
  });

  it("removes one bill, then clears the rest, of the reader's own history only", async () => {
    const bill = core.bills[2]!.id;
    expect(await inWorkspace(alice.id, aSlug, (tx) => clearViews(tx, bill))).toBe(1);
    const left = await inWorkspace(alice.id, aSlug, (tx) => viewHistory(tx, mine()));
    expect(left.map((r) => r.billId)).not.toContain(bill);
    // Carol's visit to the same bill stays.
    const carols = await inWorkspace(carol.id, aSlug, (tx) => viewHistory(tx, mine()));
    expect(carols.map((r) => r.billId)).toContain(bill);
    await inWorkspace(alice.id, aSlug, (tx) => clearViews(tx, null));
    expect(await inWorkspace(alice.id, aSlug, (tx) => viewedCount(tx))).toBe(0);
    expect(await inWorkspace(carol.id, aSlug, (tx) => viewedCount(tx))).toBe(1);
  });
});

describe("Public bill page visits", () => {
  it("land in the cookie's workspace, else the last one visited, else nowhere", async () => {
    const bill = core.bills[1]!.id;
    await recordPublicView(alice.id, bill, bSlug);
    const inBob = await sql<{ surface: string }>("select surface from app.bill_views where user_id = $1 and workspace_id = $2", [alice.id, bobWs]);
    expect(inBob).toEqual([{ surface: "public" }]);
    // A cookie for a workspace Alice is not in falls back to where she last recorded a visit.
    await inWorkspace(alice.id, aSlug, (tx) => recordView(tx, core.bills[0]!.id, "workspace"));
    await recordPublicView(alice.id, core.bills[2]!.id, `nowhere-${t}`);
    const landed = await sql<{ workspace_id: string }>("select workspace_id from app.bill_views where user_id = $1 and bill_id = $2", [
      alice.id,
      core.bills[2]!.id,
    ]);
    expect(landed).toEqual([{ workspace_id: aliceWs }]);
    // A reader in no workspace records nothing, and nothing throws.
    await expect(recordPublicView(nobody.id, bill, null)).resolves.toBeUndefined();
    expect(await sql("select 1 from app.bill_views where user_id = $1", [nobody.id])).toEqual([]);
  });

  it("reads the workspace from a workspace path only", () => {
    expect(workspaceSlugOf(`/w/${aSlug}`)).toBe(aSlug);
    expect(workspaceSlugOf(`/w/${aSlug}/bills/x`)).toBe(aSlug);
    expect(workspaceSlugOf("/w")).toBeNull();
    expect(workspaceSlugOf("/bills/wa/2027/1")).toBeNull();
  });
});
