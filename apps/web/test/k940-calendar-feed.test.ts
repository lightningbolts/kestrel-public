// K-940 item 5 (decision 0841): the calendar feed of a workspace's tracked hearings. The token is
// unguessable and stored only as a hash; the feed route answers for a live feed and 404s at once
// for a revoked feed, a removed member, a client guest, and a token that never existed; it holds
// only the tracked hearings of its own workspace; and its table is under row-level security.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { asUser, inWorkspace } from "@/lib/db";
import { addBills, createList } from "@/lib/data/lists";
import { addClient } from "@/lib/data/members";
import { createFeed, feedOwner, feedStatus, revokeFeed } from "@/lib/data/calendarFeed";
import { buildFeedIcs, feedLinks, hashFeedToken, newFeedToken, tokenFromSegment } from "@/lib/calendarFeed";
import { isPublic, isPublicPath } from "@/lib/route";
import { GET } from "@/app/api/calendar/[token]/route";
import { logPath } from "@/middleware";
import { addMember, admin, cleanup, makeCore, makeUser, makeWorkspace, tag, webClient, type Core } from "./fixtures";

describe("the feed token and the ics text", () => {
  it("makes 256-bit url-safe tokens that never repeat, and hashes them to 64 hex digits", async () => {
    const a = newFeedToken();
    expect(a).toMatch(/^[A-Za-z0-9_-]{43}$/);
    expect(newFeedToken()).not.toBe(a);
    const h = await hashFeedToken(a);
    expect(h).toMatch(/^[0-9a-f]{64}$/);
    expect(h).toBe(await hashFeedToken(a));
    expect(h).not.toContain(a.slice(0, 8));
  });
  it("accepts a token with or without .ics and nothing else", () => {
    const a = newFeedToken();
    expect(tokenFromSegment(a)).toBe(a);
    expect(tokenFromSegment(`${a}.ics`)).toBe(a);
    for (const bad of ["", "short", `${a}x`, `${a.slice(0, 42)}!`, `../${a}`, `${a}.txt`]) expect(tokenFromSegment(bad)).toBeNull();
  });
  it("writes one calendar with one event per hearing, even for none", () => {
    const now = new Date("2027-01-10T12:00:00Z");
    const empty = buildFeedIcs([], { name: "Firm", now });
    expect(empty).toMatch(/^BEGIN:VCALENDAR\r\n/);
    expect(empty).not.toContain("BEGIN:VEVENT");
    const ics = buildFeedIcs(
      [
        { id: "h1", title: "Housing", startsAt: "2027-02-01T18:00:00Z", timeZone: "America/Los_Angeles", description: "Tracked bills:\n- HB 1" },
        { id: "h2", title: "Water", startsAt: "2027-02-02T18:00:00Z", timeZone: "America/Los_Angeles", status: "cancelled" },
      ],
      { name: "Firm", now },
    );
    expect(ics.match(/BEGIN:VEVENT/g)).toHaveLength(2);
    expect(ics.match(/BEGIN:VCALENDAR/g)).toHaveLength(1);
    expect(ics).toContain("UID:hearing-h1@kestrel");
    expect(ics).toContain("STATUS:CANCELLED");
    expect(ics).toContain("X-WR-CALNAME:Firm");
  });
  it("builds Google, Apple, and Outlook links from one address", () => {
    const l = feedLinks("https://kestrel.example/", "T".repeat(43));
    expect(l.https).toBe(`https://kestrel.example/api/calendar/${"T".repeat(43)}.ics`);
    expect(l.apple.startsWith("webcal://kestrel.example/api/calendar/")).toBe(true);
    expect(l.google).toContain("calendar.google.com/calendar/r?cid=webcal");
    expect(l.outlook).toContain("outlook.live.com/calendar/0/addfromweb?url=https");
  });
  it("is a public route behind the public rate limit", () => {
    expect(isPublic(GET)).toBe(true);
    expect(isPublicPath(`/api/calendar/${"a".repeat(43)}.ics`)).toBe(true);
  });
  it("redacts the calendar token from logged paths", () => {
    const token = "A".repeat(43);
    expect(logPath(`/api/calendar/${token}.ics`)).toBe("/api/calendar/[redacted]");
    expect(logPath(`/invite/abc`)).toBe("/invite/[redacted]");
    expect(logPath(`/api/unsubscribe/tok`)).toBe("/api/unsubscribe/[redacted]");
  });
});

const t = tag();
const slug = `k940c-${t}`;
const otherSlug = `k940d-${t}`;
let core: Core;
let owner: { id: string };
let editor: { id: string };
let guest: { id: string };
let outsider: { id: string };
let wsId: string;
let shared: Client;

const feedReq = (token: string) => GET(new Request(`http://localhost/api/calendar/${token}.ics`), { params: Promise.resolve({ token: `${token}.ics` }) });

async function addHearing(billId: string, sourceKey: string, startsAt: string, status = "scheduled") {
  const c = await admin();
  try {
    const h = await c.query<{ id: string }>(
      `insert into core.hearings (jurisdiction_id, kind, starts_at, status, source_key, content_hash, location)
       values ($1, 'committee', $2, $3, $4, '\\x00', 'Room 100') returning id`,
      [core.jurisdictionId, startsAt, status, sourceKey],
    );
    await c.query("insert into core.hearing_items (hearing_id, ordinal, bill_id, item_kind) values ($1, 1, $2, 'public_hearing')", [h.rows[0]!.id, billId]);
    return h.rows[0]!.id;
  } finally {
    await c.end();
  }
}

beforeAll(async () => {
  core = await makeCore(t);
  owner = await makeUser(t, "Owner");
  editor = await makeUser(t, "Editor");
  guest = await makeUser(t, "Guest");
  outsider = await makeUser(t, "Outsider");
  wsId = await makeWorkspace(owner.id, slug, "Feed firm");
  await makeWorkspace(outsider.id, otherSlug, "Other firm");
  await addMember(editor.id, wsId, "editor");
  const client = await inWorkspace(owner.id, slug, (tx) => addClient(tx, "Acme"));
  await addMember(guest.id, wsId, "guest", client);
  const list = await inWorkspace(owner.id, slug, (tx) => createList(tx, "Tracked", null));
  await inWorkspace(owner.id, slug, (tx) => addBills(tx, list, core.jurisdictionId, "HB 1"));
  const otherList = await inWorkspace(outsider.id, otherSlug, (tx) => createList(tx, "Theirs", null));
  await inWorkspace(outsider.id, otherSlug, (tx) => addBills(tx, otherList, core.jurisdictionId, "HB 2"));
  const soon = new Date(Date.now() + 5 * 86400_000).toISOString();
  await addHearing(core.bills[0]!.id, `k940-${t}-a`, soon);
  await addHearing(core.bills[1]!.id, `k940-${t}-b`, soon);
  await addHearing(core.bills[2]!.id, `k940-${t}-c`, soon);
  shared = await webClient();
});
afterAll(async () => {
  await shared?.end();
  const c = await admin();
  try {
    await c.query("delete from core.hearings where source_key like $1", [`k940-${t}-%`]);
  } finally {
    await c.end();
  }
  await cleanup(t);
});

describe("the calendar feed", () => {
  it("stores only a hash, and serves the tracked hearings of its own workspace", async () => {
    const token = await inWorkspace(owner.id, slug, (tx) => createFeed(tx));
    const c = await admin();
    try {
      const rows = (await c.query<{ token_hash: string }>("select token_hash from app.calendar_feeds where workspace_id = $1", [wsId])).rows;
      expect(rows.map((r) => r.token_hash)).toEqual([await hashFeedToken(token)]);
      const everything = JSON.stringify((await c.query("select * from app.calendar_feeds")).rows);
      expect(everything).not.toContain(token);
    } finally {
      await c.end();
    }
    const res = await feedReq(token);
    expect(res.status).toBe(200);
    expect(res.headers.get("content-type")).toContain("text/calendar");
    expect(res.headers.get("cache-control")).toContain("no-store");
    const body = await res.text();
    // HB 1 is tracked here; HB 2 only by the other workspace; HB 3 by nobody.
    expect(body.match(/BEGIN:VEVENT/g)).toHaveLength(1);
    expect(body).toContain("HB 1");
    expect(body).not.toContain("HB 2");
    expect(body).not.toContain("HB 3");
    expect(body).toContain("LOCATION:Room 100");
  });

  it("answers 404 for a token that never existed or cannot be one, without a lookup", async () => {
    expect((await feedReq(newFeedToken())).status).toBe(404);
    expect((await feedReq("short")).status).toBe(404);
  });

  it("stops at once when revoked, and Replace makes the old link dead", async () => {
    const first = await inWorkspace(editor.id, slug, (tx) => createFeed(tx));
    expect((await feedReq(first)).status).toBe(200);
    const second = await inWorkspace(editor.id, slug, (tx) => createFeed(tx));
    expect((await feedReq(first)).status).toBe(404);
    expect((await feedReq(second)).status).toBe(200);
    expect(await inWorkspace(editor.id, slug, (tx) => feedStatus(tx))).toMatchObject({ active: true });
    expect(await inWorkspace(editor.id, slug, (tx) => revokeFeed(tx))).toBe(true);
    expect((await feedReq(second)).status).toBe(404);
    expect(await inWorkspace(editor.id, slug, (tx) => feedStatus(tx))).toMatchObject({ active: false });
    expect(await feedOwner(second)).toBeNull();
  });

  it("keeps one live feed per member, even under concurrent replacements", async () => {
    await inWorkspace(editor.id, slug, (tx) => createFeed(tx));
    // A direct second live row for the same member is refused.
    await expect(
      asUser(editor.id, async (_d, client) =>
        client.query("insert into app.calendar_feeds (workspace_id, user_id, token_hash) values ($1, $2, $3)", [
          wsId,
          editor.id,
          "b".repeat(64),
        ]),
      ),
    ).rejects.toThrow(/duplicate key|unique/i);
    // Two replacements at once leave exactly one live credential: the later one.
    const tokens = await Promise.all([
      inWorkspace(editor.id, slug, (tx) => createFeed(tx)),
      inWorkspace(editor.id, slug, (tx) => createFeed(tx)),
    ]);
    const c = await admin();
    let live: string[];
    try {
      live = (await c.query<{ token_hash: string }>(
        "select token_hash from app.calendar_feeds where workspace_id = $1 and user_id = $2 and revoked_at is null",
        [wsId, editor.id],
      )).rows.map((r) => r.token_hash);
    } finally {
      await c.end();
    }
    expect(live).toHaveLength(1);
    const working: string[] = [];
    for (const t of tokens) if ((await feedReq(t)).status === 200) working.push(t);
    expect(working).toHaveLength(1);
    expect(live[0]).toBe(await hashFeedToken(working[0]!));
  });

  it("answers 404 at once for a member who was removed, and for one who became a client guest", async () => {
    const token = await inWorkspace(editor.id, slug, (tx) => createFeed(tx));
    expect((await feedReq(token)).status).toBe(200);
    const c = await admin();
    try {
      await c.query("update app.memberships set role = 'guest', client_id = (select id from app.clients where workspace_id = $1 limit 1) where workspace_id = $1 and user_id = $2", [wsId, editor.id]);
      expect((await feedReq(token)).status).toBe(404);
      await c.query("update app.memberships set role = 'editor', client_id = null where workspace_id = $1 and user_id = $2", [wsId, editor.id]);
      expect((await feedReq(token)).status).toBe(200);
      await c.query("delete from app.memberships where workspace_id = $1 and user_id = $2", [wsId, editor.id]);
      expect((await feedReq(token)).status).toBe(404);
    } finally {
      await c.end();
    }
  });

  it("gives a client guest no feed", async () => {
    await expect(inWorkspace(guest.id, slug, (tx) => createFeed(tx))).rejects.toThrow(/guest/i);
  });

  it("keeps each member's feed rows from other users, in code and under direct SQL", async () => {
    await inWorkspace(owner.id, slug, (tx) => createFeed(tx));
    expect(await asUser(outsider.id, async (_d, client) => (await client.query("select 1 from app.calendar_feeds")).rowCount)).toBe(0);
    await expect(
      asUser(outsider.id, async (_d, client) =>
        client.query("insert into app.calendar_feeds (workspace_id, user_id, token_hash) values ($1, $2, $3)", [wsId, outsider.id, "a".repeat(64)]),
      ),
    ).rejects.toThrow(/row-level security/i);
    // A teammate (the former guest, now an editor) cannot read the owner's row.
    const c = await admin();
    try {
      await c.query("update app.memberships set role = 'editor', client_id = null where workspace_id = $1 and user_id = $2", [wsId, guest.id]);
    } finally {
      await c.end();
    }
    expect(await inWorkspace(guest.id, slug, async (tx) => (await tx.client.query("select 1 from app.calendar_feeds where user_id <> $1", [guest.id])).rowCount)).toBe(0);
  });

  it("does not carry one user's feed rows into the next request on a pooled connection", async () => {
    const mine = await asUser(owner.id, async (_d, client) => (await client.query("select 1 from app.calendar_feeds")).rowCount, { client: shared });
    expect(mine).toBeGreaterThan(0);
    const theirs = await asUser(outsider.id, async (_d, client) => (await client.query("select 1 from app.calendar_feeds")).rowCount, { client: shared });
    expect(theirs).toBe(0);
    const left = await shared.query<{ v: string | null }>("select current_setting('app.user_id', true) as v");
    expect(left.rows[0]!.v ?? "").toBe("");
  });

  it("is not callable by the public role for anything but the owner lookup, and returns nothing for a wrong hash", async () => {
    expect(await feedOwner(newFeedToken())).toBeNull();
    const rows = await asUser(null, async (_d, client) => (await client.query("select 1 from app.calendar_feeds")).rowCount);
    expect(rows).toBe(0);
  });
});
