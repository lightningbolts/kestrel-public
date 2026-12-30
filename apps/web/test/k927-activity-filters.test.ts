// K-927: the folder's Find, Position, Owner, Review, and Client filters also narrow the Activity
// view, in SQL before its keyset paging, and never past the workspace or a client guest's client.
// Core rows are written as the superuser, standing in for the normalizer.
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { inWorkspace, type WorkspaceTx } from "@/lib/db";
import { activity, type ActivityFilter } from "@/lib/data/activity";
import { addBills, createList } from "@/lib/data/lists";
import { addClient } from "@/lib/data/members";
import { readFields, setPosition } from "@/lib/data/positions";
import { addMember, admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const t = tag();
const slug = `k927a-${t}`;
const other = `k927b-${t}`;
let core: Core;
let owner: { id: string };
let editor: { id: string };
let guest: { id: string };
let outsider: { id: string };
let acme: string;
let acmeList: string;
const events: string[] = [];

const asOwner = <T>(fn: (tx: WorkspaceTx) => Promise<T>) => inWorkspace(owner.id, slug, fn);
const feed = async (where: ActivityFilter["where"], who = owner.id, ws = slug, limit = 50, before: string | null = null) =>
  inWorkspace(who, ws, (tx) => activity(tx, limit, before, { where, clientId: where?.client }));
const bills = async (...args: Parameters<typeof feed>) => (await feed(...args)).map((e) => e.identifier);

async function event(billId: string, key: string, at: string): Promise<string> {
  const c = await admin();
  try {
    const run = await c.query<{ id: string }>(
      `insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)
       values ('k927-test', $1, 'live', 'succeeded', 'test') returning id`,
      [core.jurisdictionId],
    );
    const k = await c.query<{ id: string }>(
      "insert into core.event_keys (bill_id, type, dedupe_key) values ($1, 'action.added', $2) returning id",
      [billId, key],
    );
    await c.query(
      `insert into core.bill_events (event_id, bill_id, type, occurred_on, detected_at, payload, run_id)
       values ($1, $2, 'action.added', current_date, $3::timestamptz, '{}', $4)`,
      [k.rows[0]!.id, billId, at, run.rows[0]!.id],
    );
    return k.rows[0]!.id;
  } finally {
    await c.end();
  }
}

beforeAll(async () => {
  core = await makeCore(t);
  owner = await makeUser(t, "Owen");
  editor = await makeUser(t, "Pat");
  guest = await makeUser(t, "Gail");
  outsider = await makeUser(t, "Olga");
  const wsId = await makeWorkspace(owner.id, slug, "K-927 firm");
  await makeWorkspace(outsider.id, other, "K-927 other");
  await addMember(editor.id, wsId, "editor");
  const c = await admin();
  try {
    await c.query("update app.workspaces set plan = 'firm' where id = $1", [wsId]);
  } finally {
    await c.end();
  }
  const [hb1, hb2, hb3] = core.bills.map((b) => b.id) as [string, string, string];
  await asOwner(async (tx) => {
    acme = await addClient(tx, "Acme Health");
    const firmList = await createList(tx, "Firm", null);
    acmeList = await createList(tx, "Acme", acme);
    await addBills(tx, firmList, core.jurisdictionId, "HB 1, HB 2, HB 3");
    await addBills(tx, acmeList, core.jurisdictionId, "HB 2");
    await setPosition(tx, hb1, null, readFields({ grade: "support" })!);
    await setPosition(tx, hb2, null, readFields({ grade: "oppose" })!);
    await tx.client.query(
      "update app.watchlist_items set assignee_id = $3 where workspace_id = $1 and watchlist_id = $2 and bill_id = $4",
      [tx.ws.id, firmList, editor.id, hb3],
    );
  });
  await inWorkspace(outsider.id, other, async (tx) => {
    const list = await createList(tx, "Theirs", null);
    await addBills(tx, list, core.jurisdictionId, "HB 3");
  });
  await addMember(guest.id, wsId, "guest", acme);
  // A newer version of HB 1 makes the support on it due for review.
  const a = await admin();
  try {
    await a.query(
      `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url)
       values ($1, 'v2', 'Substitute', 2, 'https://example.test/hb1-s.pdf')`,
      [hb1],
    );
  } finally {
    await a.end();
  }
  // HB 1 is oldest, so a filter for it must reach past newer events before the limit applies.
  events.push(await event(hb1, `k927-${t}-1`, "2027-02-20T20:00:00Z"));
  events.push(await event(hb2, `k927-${t}-2`, "2027-02-21T20:00:00Z"));
  events.push(await event(hb3, `k927-${t}-3`, "2027-02-22T20:00:00Z"));
});

afterAll(async () => {
  const c = await admin();
  try {
    await c.query("delete from core.bill_events where event_id = any($1::bigint[])", [events]);
    await c.query("delete from ingest.runs where adapter = 'k927-test' and jurisdiction_id = $1", [core.jurisdictionId]);
  } finally {
    await c.end();
  }
  await cleanup(t);
});

describe("Activity filters (K-927)", () => {
  it("lists every tracked bill's actions with no filter", async () => {
    expect(await bills({})).toEqual(["HB 3", "HB 2", "HB 1"]);
  });

  it("finds by bill number or title words", async () => {
    expect(await bills({ q: "hb1" })).toEqual(["HB 1"]);
    expect(await bills({ q: "water" })).toEqual(["HB 2"]);
    expect(await bills({ q: "no such words" })).toEqual([]);
  });

  it("filters by position, owner, review, and client", async () => {
    expect(await bills({ pos: "support" })).toEqual(["HB 1"]);
    expect(await bills({ pos: "oppose" })).toEqual(["HB 2"]);
    expect(await bills({ assignee: editor.id })).toEqual(["HB 3"]);
    expect(await bills({ assignee: "me" }, editor.id)).toEqual(["HB 3"]);
    expect(await bills({ assignee: "unassigned" })).toEqual(["HB 2", "HB 1"]);
    expect(await bills({ review: "due" })).toEqual(["HB 1"]);
    expect(await bills({ client: acme })).toEqual(["HB 2"]);
  });

  it("applies the filters before the limit and the keyset cursor", async () => {
    expect(await bills({ q: "hb 1" }, owner.id, slug, 1)).toEqual(["HB 1"]);
    const first = await feed({ assignee: "unassigned" }, owner.id, slug, 1);
    expect(first.map((e) => e.identifier)).toEqual(["HB 2"]);
    expect(await bills({ assignee: "unassigned" }, owner.id, slug, 1, first[0]!.eventId)).toEqual(["HB 1"]);
  });

  it("keeps a list's scope with a filter", async () => {
    // The filter alone keeps all three bills; the list holds only HB 2.
    const rows = await asOwner((tx) => activity(tx, 50, null, { watchlistId: acmeList, where: { q: "hb" } }));
    expect(rows.map((e) => e.identifier)).toEqual(["HB 2"]);
  });

  it("never reads another workspace's items", async () => {
    expect(await bills({ q: "hb" }, outsider.id, other)).toEqual(["HB 3"]);
    expect(await bills({ pos: "support" }, outsider.id, other)).toEqual([]);
    expect(await bills({ assignee: editor.id }, outsider.id, other)).toEqual([]);
    expect(await bills({ client: acme }, outsider.id, other)).toEqual([]);
  });

  it("keeps a client guest to their own client's bills", async () => {
    expect(await bills({ q: "hb" }, guest.id)).toEqual(["HB 2"]);
    expect(await bills({ pos: "support" }, guest.id)).toEqual([]);
    expect(await bills({ q: "tenant" }, guest.id)).toEqual([]);
  });
});
