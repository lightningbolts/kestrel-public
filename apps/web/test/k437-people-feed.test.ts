// K-437 (decision 0495): peopleFeed and peopleNewCount read from the newest events instead of
// every cast and sponsorship ever. Their results must equal the queries they replaced, kept here
// verbatim (ORIGINAL_FEED, ORIGINAL_COUNT), on data that covers every rule of the feed: floors
// from follows, joins, and seen marks; an introduction and a later cosponsor; a floor sponsor;
// a vote that replaced a retired copy (decision 0095); a voice vote and a removed roll call; a
// removed bill; events before and after each floor; several workspaces and users.
// Core rows are written as the superuser, standing in for the normalizer.
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { inWorkspace, type WorkspaceTx } from "@/lib/db";
import { newOnFirstPage, peopleFeed, peopleLowFloor, peopleNewCount, type FeedItem } from "@/lib/data/follows";
import { addMember, admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const t = tag();
let core: Core;
let runA: string;
let runB: string;
const people: string[] = [];
const bills: string[] = [];
const users: Record<string, { id: string }> = {};
const slugs = { a: `k437a-${t}`, b: `k437b-${t}`, c: `k437c-${t}` };
const ws: Record<string, string> = {};

// The pre-K-437 queries, copied from lib/data/follows.ts at main 19cff8cd with sponsorEvent()
// expanded, so the comparison does not depend on the code under test.
const ADDS = (sp: string, a: string) =>
  `(${a}.type = 'sponsor.changed' and ${a}.payload->>'change' = 'add'
    and ${a}.payload->>'name' = ${sp}.name_raw and ${a}.payload->>'kind' = ${sp}.kind)`;
const AT_INTRO = (sp: string, i: string) =>
  `(${sp}.kind <> 'floor' and not exists (select 1 from core.bill_events a
     where a.bill_id = ${i}.bill_id and a.run_id <> ${i}.run_id and ${ADDS(sp, "a")})
    and (${sp}.added_on is null or (${i}.occurred_on is not null and ${sp}.added_on <= ${i}.occurred_on)))`;
const SPONSOR_EVENT = (sp: string, e: string) =>
  `(${e}.type = 'bill.introduced' and ${AT_INTRO(sp, e)})
   or (${ADDS(sp, e)} and not exists (select 1 from core.bill_events i
        where i.bill_id = ${e}.bill_id and i.type = 'bill.introduced' and ${AT_INTRO(sp, "i")}))`;
const F = `with f as (
       select f.person_id, greatest(f.added_at, m.joined_at, s.seen_at) as floor
         from app.follows f
         join app.memberships m on m.workspace_id = f.workspace_id and m.user_id = $2
         left join app.seen_marks s on s.workspace_id = f.workspace_id and s.user_id = $2
              and s.kind = 'people' and s.target_id = f.workspace_id
        where f.workspace_id = $1)`;
const ORIGINAL_FEED = `${F},
     items as (
       select e.event_id, case e.type when 'bill.introduced' then 'introduced' else 'sponsor' end as kind,
              f.person_id, f.floor, e.detected_at, e.occurred_on, e.bill_id, sp.kind as detail,
              null::text as motion, null::text as result, null::uuid as vote_id
         from f
         join core.bill_sponsors sp on sp.person_id = f.person_id
         join core.bill_events e on e.bill_id = sp.bill_id
          and (${SPONSOR_EVENT("sp", "e")})
       union all
       select e.event_id, 'vote', f.person_id, f.floor, e.detected_at, e.occurred_on, e.bill_id,
              c.position, v.motion, v.result, v.id
         from f
         join core.vote_casts c on c.person_id = f.person_id
         join core.votes v on v.id = c.vote_id and v.removed_at is null and v.record_kind = 'roll_call'
         join lateral (select v.source_key union all
                       select r.source_key from core.votes r where r.replaced_by = v.id) vk(key) on true
         join core.event_keys k on k.bill_id = v.bill_id and k.type = 'vote.recorded' and k.dedupe_key = vk.key
         join core.bill_events e on e.event_id = k.id)
     select i.event_id::text as "eventId", i.kind, i.person_id as "personId", p.full_name as "personName",
            i.detected_at as "detectedAt", i.occurred_on::text as "occurredOn", i.bill_id as "billId",
            b.identifier, coalesce(b.short_title, b.title) as title,
            '/bills/' || j.abbr || '/' || s.identifier || '/' || lower(b.bill_type) || '-' || b.base_number as path,
            i.detail, i.motion, i.result, i.vote_id as "voteId", (i.detected_at > i.floor) as "isNew",
            ((extract(epoch from i.detected_at) * 1000000)::bigint)::text as cursor
       from items i
       join core.people p on p.id = i.person_id
       join core.bills b on b.id = i.bill_id and b.removed_at is null
       join core.jurisdictions j on j.id = b.jurisdiction_id
       join core.sessions s on s.id = b.session_id
      where ($3::bigint is null
             or ((extract(epoch from i.detected_at) * 1000000)::bigint, i.event_id, i.person_id)
                < ($3::bigint, $4::bigint, $5::uuid))
      order by i.detected_at desc, i.event_id desc, i.person_id desc
      limit $6`;
const ORIGINAL_COUNT = `${F}
     select ((select count(*) from f
                join core.bill_sponsors sp on sp.person_id = f.person_id
                join core.bill_events e on e.bill_id = sp.bill_id and e.detected_at > f.floor
                 and (${SPONSOR_EVENT("sp", "e")}))
           + (select count(*) from f
                join core.vote_casts c on c.person_id = f.person_id
                join core.votes v on v.id = c.vote_id and v.removed_at is null and v.record_kind = 'roll_call'
                join lateral (select v.source_key union all
                              select r.source_key from core.votes r where r.replaced_by = v.id) vk(key) on true
                join core.event_keys k on k.bill_id = v.bill_id and k.type = 'vote.recorded'
                 and k.dedupe_key = vk.key
                join core.bill_events e on e.event_id = k.id and e.detected_at > f.floor))::int as n`;

async function originalFeed(tx: WorkspaceTx, limit = 1000): Promise<FeedItem[]> {
  const { rows } = await tx.client.query<FeedItem>(ORIGINAL_FEED, [tx.ws.id, tx.ws.userId, null, null, null, limit]);
  return rows;
}
async function originalCount(tx: WorkspaceTx): Promise<number> {
  const { rows } = await tx.client.query<{ n: number }>(ORIGINAL_COUNT, [tx.ws.id, tx.ws.userId]);
  return rows[0]!.n;
}

const ago = (hours: number) => new Date(Date.now() - hours * 3_600_000).toISOString();

async function event(
  billId: string,
  type: string,
  key: string,
  detectedAt: string,
  run: string,
  payload: object = {},
  occurredOn = "2027-01-20",
): Promise<void> {
  const c = await admin();
  try {
    const k = await c.query<{ id: string }>(
      "insert into core.event_keys (bill_id, type, dedupe_key) values ($1, $2, $3) returning id",
      [billId, type, key],
    );
    await c.query(
      `insert into core.bill_events (event_id, bill_id, type, occurred_on, detected_at, payload, run_id)
       values ($1, $2, $3, $4, $5::timestamptz, $6, $7)`,
      [k.rows[0]!.id, billId, type, occurredOn, detectedAt, JSON.stringify(payload), run],
    );
  } finally {
    await c.end();
  }
}

/** Every (user, workspace) pair the test reads as. */
const READERS: [string, keyof typeof slugs][] = [
  ["alice", "a"],
  ["carol", "a"],
  ["vic", "a"],
  ["bob", "b"],
  ["dan", "c"],
];

beforeAll(async () => {
  core = await makeCore(t);
  for (const name of ["Alice", "Carol", "Vic", "Bob", "Dan"]) users[name.toLowerCase()] = await makeUser(t, name);
  ws.a = await makeWorkspace(users.alice!.id, slugs.a, "K437 A");
  ws.b = await makeWorkspace(users.bob!.id, slugs.b, "K437 B");
  ws.c = await makeWorkspace(users.dan!.id, slugs.c, "K437 C");
  await addMember(users.carol!.id, ws.a!, "editor");
  await addMember(users.vic!.id, ws.a!, "viewer");
  const c = await admin();
  try {
    const s = await c.query<{ id: string }>("select id from core.sessions where jurisdiction_id = $1", [core.jurisdictionId]);
    const sessionId = s.rows[0]!.id;
    const b = await c.query<{ id: string }>(
      `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number,
                               identifier, title, stage, introduced_on, content_hash, changed_at)
       select $1, $2, $3, 'SB', n, 'SB ' || n, 'Concerning K437 ' || n, 'introduced', '2027-01-15', '\\x00', now()
         from generate_series(5001, 5005) n order by n returning id`,
      [core.jurisdictionId, sessionId, core.upper],
    );
    bills.push(core.bills[0]!.id, ...b.rows.map((r) => r.id));
    const p = await c.query<{ id: string }>(
      `insert into core.people (full_name, sort_name)
       select $1 || i, $1 || i from generate_series(0, 4) i order by i returning id`,
      [`K437 ${t} Person `],
    );
    people.push(...p.rows.map((r) => r.id));
    const runs = await c.query<{ id: string }>(
      `insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)
       values ('k437-test', $1, 'live', 'succeeded', 'test'), ('k437-test', $1, 'live', 'succeeded', 'test')
       returning id`,
      [core.jurisdictionId],
    );
    [runA, runB] = runs.rows.map((r) => r.id) as [string, string];
    // Everyone joined 60 days ago, so the follows and the seen marks set the floors.
    await c.query("update app.memberships set joined_at = now() - interval '60 days' where workspace_id = any($1)", [
      [ws.a, ws.b, ws.c],
    ]);
    // A follows P0 and P3 from 20 days ago, P1 and P2 from 5 days ago; B follows P0 and P4 from
    // 36 hours ago; C follows nobody.
    await c.query(
      `insert into app.follows (workspace_id, person_id, added_by, added_at) values
       ($1, $3, $5, now() - interval '20 days'), ($1, $4, $5, now() - interval '5 days'),
       ($1, $6, $5, now() - interval '5 days'), ($1, $7, $5, now() - interval '20 days'),
       ($2, $3, $8, now() - interval '36 hours'), ($2, $9, $8, now() - interval '36 hours')`,
      [ws.a, ws.b, people[0], people[1], users.alice!.id, people[2], people[3], users.bob!.id, people[4]],
    );
    // Carol marked the folder seen 3 days ago; Vic marked another kind of folder, which does not count.
    await c.query(
      `insert into app.seen_marks (user_id, workspace_id, kind, target_id, seen_at) values
       ($1, $2, 'people', $2, now() - interval '3 days'), ($3, $2, 'workspace', $2, now() - interval '1 day')`,
      [users.carol!.id, ws.a, users.vic!.id],
    );
    // Sponsors. B1 (SB 5001): P0 primary from the start, P1 a cosponsor added later, P2 a floor
    // sponsor. B2: P0 and P4 primary sponsors. B3 (removed below): P0. B4: P3, introduced 30 days
    // ago, before every floor. B5: P1 with the same name a later sponsor.changed also names.
    await c.query(
      `insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal, added_on) values
       ($1, $6, 'Zero', 'primary', 1, null), ($1, $7, 'One', 'cosponsor', 2, '2027-01-25'),
       ($1, $8, 'Two', 'floor', 3, '2027-02-01'),
       ($2, $6, 'Zero', 'primary', 1, null), ($2, $10, 'Four', 'cosponsor', 2, null),
       ($3, $6, 'Zero', 'primary', 1, null), ($4, $9, 'Three', 'primary', 1, null),
       ($5, $7, 'One', 'primary', 1, null)`,
      [bills[1], bills[2], bills[3], bills[4], bills[5], people[0], people[1], people[2], people[3], people[4]],
    );
    await c.query("update core.bills set removed_at = now() where id = $1", [bills[3]]);
    // Votes: the fixture's roll call on HB 1 (P0 aye, P3 nay); a roll call on SB 5002 that replaced
    // a retired copy, whose event names the copy (P0, P4); a voice vote (P0); a removed roll call
    // (P0); a roll call on the removed bill (P0).
    const v = await c.query<{ id: string; source_key: string }>(
      `insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion, motion_kind, threshold,
                               record_kind, result, source_key, removed_at)
       values ($1, $2, $3, '2027-02-10', 'Final passage', 'passage', 'majority_elected', 'roll_call', 'pass', $5 || '-live', null),
              ($1, $2, $3, '2027-02-11', 'Voice', 'passage', 'majority_elected', 'voice', 'pass', $5 || '-voice', null),
              ($1, $2, $3, '2027-02-12', 'Removed', 'passage', 'majority_elected', 'roll_call', 'pass', $5 || '-removed', now()),
              ($1, $2, $4, '2027-02-13', 'On removed bill', 'passage', 'majority_elected', 'roll_call', 'fail', $5 || '-gone', null)
       returning id, source_key`,
      [sessionId, core.upper, bills[2], bills[3], `k437-${t}`],
    );
    const [live, voice, removed, gone] = v.rows;
    await c.query(
      `insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion, motion_kind, threshold,
                               record_kind, result, source_key, removed_at, replaced_by)
       values ($1, $2, $3, '2027-02-10', 'Final passage', 'passage', 'majority_elected', 'roll_call', 'pass', $4, now(), $5)`,
      [sessionId, core.upper, bills[2], `k437-${t}-copy`, live!.id],
    );
    await c.query("update core.vote_casts set person_id = $1 where vote_id = $2 and name_raw = 'Moreno'", [people[0], core.voteId]);
    await c.query("update core.vote_casts set person_id = $1 where vote_id = $2 and name_raw = 'Diaz'", [people[3], core.voteId]);
    await c.query(
      `insert into core.vote_casts (vote_id, person_id, name_raw, position) values
       ($1, $5, 'Zero', 'aye'), ($1, $6, 'Four', 'nay'), ($2, $5, 'Zero', 'aye'),
       ($3, $5, 'Zero', 'nay'), ($4, $5, 'Zero', 'aye')`,
      [live!.id, voice!.id, removed!.id, gone!.id, people[0], people[4]],
    );
    // P2 voted on the fixture's roll call too: followed in A, not in B.
    await c.query("update core.vote_casts set person_id = $1 where vote_id = $2 and name_raw = 'Lee'", [people[2], core.voteId]);
    await c.end();
    // Events, from 30 days ago to an hour from now.
    await event(bills[4]!, "bill.introduced", "intro", ago(30 * 24), runA);
    await event(bills[1]!, "bill.introduced", "intro", ago(10 * 24), runA);
    await event(bills[1]!, "sponsor.changed", "add-one", ago(4 * 24), runB, { change: "add", name: "One", kind: "cosponsor" });
    await event(bills[1]!, "sponsor.changed", "add-two", ago(2 * 24), runB, { change: "add", name: "Two", kind: "floor" });
    await event(bills[1]!, "action.added", "a1", ago(2 * 24), runB);
    await event(bills[2]!, "bill.introduced", "intro", ago(40), runA);
    await event(bills[0]!, "vote.recorded", `k09-${t}-vote`, ago(30), runA);
    await event(bills[2]!, "vote.recorded", `k437-${t}-copy`, ago(12), runA);
    await event(bills[2]!, "vote.recorded", `k437-${t}-voice`, ago(6), runA);
    await event(bills[2]!, "vote.recorded", `k437-${t}-removed`, ago(6), runA);
    await event(bills[3]!, "bill.introduced", "intro", ago(2), runA);
    await event(bills[3]!, "vote.recorded", `k437-${t}-gone`, ago(2), runA);
    // P1's own bill: introduced, then a later run re-announces the same sponsor, which makes the
    // introduction no longer theirs (atIntroduction), and the addition is not either.
    await event(bills[5]!, "bill.introduced", "intro", ago(1), runA);
    await event(bills[5]!, "sponsor.changed", "add-one-again", new Date(Date.now() + 3_600_000).toISOString(), runB, {
      change: "add",
      name: "One",
      kind: "primary",
    });
  } catch (error) {
    await c.end().catch(() => undefined);
    throw error;
  }
}, 60_000);

afterAll(async () => {
  const jurisdiction = `ocd-jurisdiction/test:k09-${t}/government`;
  const c = await admin();
  try {
    await c.query(
      "delete from core.bill_events where run_id in (select id from ingest.runs where adapter = 'k437-test' and jurisdiction_id = $1)",
      [jurisdiction],
    );
    await c.query("delete from core.vote_casts where vote_id in (select id from core.votes where source_key like $1)", [`k437-${t}%`]);
  } finally {
    await c.end();
  }
  await cleanup(t);
  const d = await admin();
  try {
    await d.query("delete from core.bill_sponsors where person_id in (select id from core.people where sort_name like $1)", [
      `K437 ${t} Person %`,
    ]);
    await d.query("delete from core.people where sort_name like $1", [`K437 ${t} Person %`]);
    await d.query("delete from ingest.runs where adapter = 'k437-test' and jurisdiction_id = $1", [jurisdiction]);
  } finally {
    await d.end();
  }
}, 60_000);

const read = <T>(who: string, slug: keyof typeof slugs, fn: (tx: WorkspaceTx) => Promise<T>) =>
  inWorkspace(users[who]!.id, slugs[slug], fn, { readOnly: true });

/** A feed item's identity and every field the page shows, as one comparable value. */
const key = (i: FeedItem) => JSON.stringify({ ...i, detectedAt: new Date(i.detectedAt).toISOString() });

describe("K-437 people feed and new count", () => {
  it("covers the cases it claims to", async () => {
    const feed = await read("alice", "a", (tx) => originalFeed(tx));
    const kinds = new Set(feed.map((i) => `${i.kind}:${i.detail}:${i.isNew}`));
    // Introductions before and after the floor, later and floor sponsors, and both casts.
    for (const k of ["introduced:primary:false", "introduced:primary:true", "sponsor:cosponsor:true", "sponsor:floor:true", "vote:aye:true", "vote:nay:true"]) {
      expect(kinds).toContain(k);
    }
    // The vote whose event names the retired copy shows as the live vote.
    expect(feed.filter((i) => i.kind === "vote" && i.billId === bills[2]).map((i) => i.motion)).toEqual(["Final passage"]);
    expect(await read("alice", "a", originalCount)).toBeGreaterThan(feed.filter((i) => i.isNew).length);
  });

  // The owner decided on 2026-12-03 that the count leaves out events on a removed bill, as the
  // feed always has, so the count is compared with the old feed's new items, not the old count.
  it.each(READERS)("gives %s in workspace %s the same feed as before and counts its new items", async (who, slug) => {
    const [before, after, countAfter, any] = await read(who, slug, async (tx) => [
      await originalFeed(tx),
      await peopleFeed(tx, null, 1000),
      await peopleNewCount(tx),
      await peopleNewCount(tx, 1),
    ] as const);
    expect(after.map(key)).toEqual(before.map(key));
    const newItems = before.filter((i) => i.isNew).length;
    expect(countAfter).toBe(newItems);
    expect(any).toBe(Math.min(newItems, 1));
  });

  // K-1235 (decision 1003): with a walk of one event the newest never answer for a quiet reader, so
  // this is the older read the dot falls back to.
  it.each(READERS)("says whether anything is new for %s in workspace %s when the newest events do not", async (who, slug) => {
    const [all, any] = await read(who, slug, async (tx) =>
      [await originalFeed(tx), await peopleNewCount(tx, 1, undefined, 1)] as const);
    expect(any).toBe(Math.min(all.filter((i) => i.isNew).length, 1));
  });

  it.each(READERS)("pages %s in workspace %s the same way as before", async (who, slug) => {
    const all = await read(who, slug, (tx) => originalFeed(tx));
    const paged: FeedItem[] = [];
    let before: { at: string; eventId: string; personId: string } | null = null;
    for (let i = 0; i < 20; i++) {
      const page: FeedItem[] = await read(who, slug, (tx) => peopleFeed(tx, before, 2));
      paged.push(...page);
      const last = page[page.length - 1];
      if (page.length < 2 || !last) break;
      before = { at: last.cursor, eventId: last.eventId, personId: last.personId };
    }
    expect(paged.map(key)).toEqual(all.map(key));
  });

  // K-1063 (decision 0927): the exact count starts from the people, and equals the same new items.
  it.each(READERS)("counts %s in workspace %s exactly from the followed people", async (who, slug) => {
    const [all, exact, page, low] = await read(who, slug, async (tx) =>
      [await originalFeed(tx), await peopleNewCount(tx), await peopleFeed(tx, null, 3), await peopleLowFloor(tx)] as const);
    const fresh = all.filter((i) => i.isNew).length;
    expect(exact).toBe(fresh);
    // Where the first page says its number is exact, it is; otherwise it is never too high.
    const first = newOnFirstPage(page.slice(0, 2), page.length > 2, low);
    if (first.exact) expect(first.count).toBe(fresh);
    else expect(first.count).toBeLessThanOrEqual(fresh);
  });

  // One legislator's pages held only what they did among everyone's newest items (K-1063).
  it.each(READERS)("pages one legislator of %s in workspace %s to the oldest item", async (who, slug) => {
    const all = await read(who, slug, (tx) => originalFeed(tx));
    for (const person of new Set(all.map((i) => i.personId))) {
      const paged: FeedItem[] = [];
      let before: { at: string; eventId: string; personId: string } | null = null;
      for (let i = 0; i < 40; i++) {
        const page: FeedItem[] = await read(who, slug, (tx) => peopleFeed(tx, before, 1, person));
        paged.push(...page);
        const last = page[0];
        if (!last) break;
        before = { at: last.cursor, eventId: last.eventId, personId: last.personId };
      }
      expect(paged.map(key)).toEqual(all.filter((i) => i.personId === person).map(key));
    }
  });

  it.each([1, 2, 3, 5, 1000])("gives the same feed and count when it reads only the newest %i roll calls first (K-1066)", async (votes) => {
    for (const [who, slug] of READERS) {
      const [all, count] = await read(who, slug, async (tx) =>
        [await originalFeed(tx), await peopleNewCount(tx, null, votes)] as const);
      expect(count).toBe(all.filter((i) => i.isNew).length);
      for (const limit of [1, 3, 1000]) {
        const got = await read(who, slug, (tx) => peopleFeed(tx, null, limit, null, { events: 1, votes }));
        expect(got).toEqual(all.slice(0, limit));
      }
      const from = all[1];
      if (!from) continue;
      const after = { at: from.cursor, eventId: from.eventId, personId: from.personId };
      expect(await read(who, slug, (tx) => peopleFeed(tx, after, 2, null, { events: 1, votes }))).toEqual(all.slice(2, 4));
    }
  });

  it("leaves an event on a removed bill out of the count, as the feed does", async () => {
    const [feed, count, before] = await read("bob", "b", async (tx) =>
      [await peopleFeed(tx, null, 1000), await peopleNewCount(tx), await originalCount(tx)] as const);
    expect(feed.some((i) => i.billId === bills[3])).toBe(false);
    expect(count).toBe(feed.filter((i) => i.isNew).length);
    // The old count included the two new items on the removed bill.
    expect(before).toBe(count + 2);
  });

  it("lets nobody outside the workspace read its follows", async () => {
    await expect(read("bob", "a", (tx) => peopleNewCount(tx))).rejects.toThrow("workspace");
    expect(await read("dan", "c", (tx) => peopleFeed(tx))).toEqual([]);
  });
});
