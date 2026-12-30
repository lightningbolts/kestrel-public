// K-33 (decision 0040): Track this bill and its Free-plan limit, "new since you last looked"
// (the highlight floors and pooled-connection isolation of seen marks), and followed legislators
// (row-level security, the limit, and the feed). Core rows and events are written as the
// superuser, standing in for the normalizer; app rows go through the web app's own code.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { asUser, inWorkspace } from "@/lib/db";
import { addBills, createList } from "@/lib/data/lists";
import { LimitReached, PUBLIC_BILL_LIMIT, targetsForBill, trackBill, trackTargets, untrackBill } from "@/lib/data/track";
import { PUBLIC_FOLLOW_LIMIT } from "@/lib/data/limits";
import { billNews, folderNews, isNewEvent, markSeen, newPhrase, newSummary, seenCutoff } from "@/lib/data/seen";
import {
  followPerson,
  followTargets,
  followedPeople,
  honorific,
  peopleFeed,
  peopleNewCount,
  targetsForPerson,
  unfollowPerson,
} from "@/lib/data/follows";
import { folderReturn } from "@/lib/paging";
import { addMember, admin, cleanup, makeCore, makeUser, makeWorkspace, tag, webClient, type Core } from "./fixtures";

const t = tag();
let core: Core;
let alice: { id: string };
let carol: { id: string };
let bob: { id: string };
let vic: { id: string };
let aliceWs: string;
let listA: string;
let listB: string;
const extraBills: string[] = [];
let runId: string;
const people: string[] = [];
let shared: Client;
const aSlug = `alice-${t}`;
const bSlug = `bob-${t}`;

async function event(billId: string, type: string, key: string, detectedAt: string): Promise<string> {
  const c = await admin();
  try {
    const k = await c.query<{ id: string }>(
      "insert into core.event_keys (bill_id, type, dedupe_key) values ($1, $2, $3) returning id",
      [billId, type, key],
    );
    const id = k.rows[0]!.id;
    await c.query(
      `insert into core.bill_events (event_id, bill_id, type, occurred_on, detected_at, payload, run_id)
       values ($1, $2, $3, current_date, $4::timestamptz, '{}', $5)`,
      [id, billId, type, detectedAt, runId],
    );
    return id;
  } finally {
    await c.end();
  }
}

beforeAll(async () => {
  core = await makeCore(t);
  alice = await makeUser(t, "Alice");
  carol = await makeUser(t, "Carol");
  bob = await makeUser(t, "Bob");
  vic = await makeUser(t, "Vic");
  aliceWs = await makeWorkspace(alice.id, aSlug, "Alice firm");
  await makeWorkspace(bob.id, bSlug, "Bob firm");
  await addMember(carol.id, aliceWs, "editor");
  await addMember(vic.id, aliceWs, "viewer");
  listA = await inWorkspace(alice.id, aSlug, (tx) => createList(tx, "Housing", null));
  listB = await inWorkspace(alice.id, aSlug, (tx) => createList(tx, "Water", null));
  const c = await admin();
  try {
    const s = await c.query<{ id: string }>("select id from core.sessions where jurisdiction_id = $1", [core.jurisdictionId]);
    // One statement each for the extra bills and people: row-by-row inserts timed out the hook
    // when other checkouts loaded the database.
    const r = await c.query<{ id: string }>(
      `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number,
                               identifier, title, stage, content_hash, changed_at)
       select $1, $2, $3, 'HB', n, 'HB ' || n, 'Concerning a test', 'introduced', '\\x00', now()
         from generate_series(100, $4::int) n order by n returning id`,
      [core.jurisdictionId, s.rows[0]!.id, core.lower, 100 + PUBLIC_BILL_LIMIT + 1],
    );
    extraBills.push(...r.rows.map((row) => row.id));
    const run = await c.query<{ id: string }>(
      `insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)
       values ('k33-test', $1, 'live', 'succeeded', 'test') returning id`,
      [core.jurisdictionId],
    );
    runId = run.rows[0]!.id;
    const p = await c.query<{ id: string }>(
      `insert into core.people (full_name, sort_name)
       select $1 || i, $1 || i from generate_series(0, $2::int) i order by i returning id`,
      [`K33 ${t} Person `, PUBLIC_FOLLOW_LIMIT],
    );
    people.push(...p.rows.map((row) => row.id));
    await c.query(
      `insert into core.person_roles (person_id, chamber_id, party, start_date) values
       ($1, $3, 'Democratic', '2025-01-13'), ($2, $4, 'Republican', '2025-01-13')`,
      [people[0], people[1], core.lower, core.upper],
    );
    await c.query("update core.people set full_name = 'Jane Doe' where id = $1", [people[0]]);
  } finally {
    await c.end();
  }
  shared = await webClient();
}, 30_000);

afterAll(async () => {
  await shared?.end();
  const jurisdiction = `ocd-jurisdiction/test:k09-${t}/government`;
  const c = await admin();
  try {
    // By test tag, not by the ids above, so a setup that stopped part way still cleans up.
    await c.query("delete from core.bill_events where run_id in (select id from ingest.runs where adapter = 'k33-test' and jurisdiction_id = $1)", [jurisdiction]);
    await c.query("delete from core.person_roles where chamber_id in (select id from core.chambers where jurisdiction_id = $1)", [jurisdiction]);
  } finally {
    await c.end();
  }
  await cleanup(t);
  const d = await admin();
  try {
    await d.query("delete from core.people where sort_name like $1", [`K33 ${t} Person %`]);
    await d.query("delete from ingest.runs where adapter = 'k33-test' and jurisdiction_id = $1", [jurisdiction]);
  } finally {
    await d.end();
  }
}, 30_000);

async function audits(action: string): Promise<number> {
  const c = await admin();
  try {
    const r = await c.query<{ n: number }>(
      "select count(*)::int as n from app.audit_log where workspace_id = $1 and action = $2",
      [aliceWs, action],
    );
    return r.rows[0]!.n;
  } finally {
    await c.end();
  }
}

describe("Track this bill", () => {
  it("adds and removes a bill on a list, with the audit log and the menu state", async () => {
    const b = core.bills[0]!;
    const before = await audits("item.added");
    expect(await inWorkspace(alice.id, aSlug, (tx) => trackBill(tx, listA, b.id))).toBe(b.identifier);
    // A second add is a no-op, and writes no second audit row.
    await inWorkspace(alice.id, aSlug, (tx) => trackBill(tx, listA, b.id));
    expect(await audits("item.added")).toBe(before + 1);
    const menu = targetsForBill(await trackTargets(alice.id, [b.id]), b.id);
    const ws = menu.find((w) => w.slug === aSlug)!;
    expect(ws.canEdit).toBe(true);
    expect(ws.lists.map((l) => [l.name, l.tracked])).toEqual([
      ["Housing", true],
      ["Water", false],
    ]);
    // Bob sees only his own workspace, with no lists of Alice's.
    const bobMenu = await trackTargets(bob.id, [b.id]);
    expect(bobMenu.workspaces.map((w) => w.slug)).toEqual([bSlug]);
    await inWorkspace(alice.id, aSlug, (tx) => untrackBill(tx, listA, b.id));
    expect(await audits("item.removed")).toBeGreaterThan(0);
    const after = targetsForBill(await trackTargets(alice.id, [b.id]), b.id);
    expect(after.find((w) => w.slug === aSlug)!.lists.every((l) => !l.tracked)).toBe(true);
  });

  it("refuses a viewer and an outsider", async () => {
    await expect(inWorkspace(vic.id, aSlug, (tx) => trackBill(tx, listA, core.bills[1]!.id))).rejects.toThrow(
      "Your role does not allow",
    );
    await expect(inWorkspace(bob.id, aSlug, (tx) => trackBill(tx, listA, core.bills[1]!.id))).rejects.toThrow("workspace");
  });

  it("holds a Free-plan workspace to 25 bills, in one add and in bulk", async () => {
    for (const id of extraBills.slice(0, PUBLIC_BILL_LIMIT)) {
      await inWorkspace(alice.id, aSlug, (tx) => trackBill(tx, listA, id));
    }
    const over = extraBills[PUBLIC_BILL_LIMIT]!;
    const err = await inWorkspace(alice.id, aSlug, (tx) => trackBill(tx, listA, over)).catch((e: unknown) => e);
    expect(err).toBeInstanceOf(LimitReached);
    expect((err as Error).message).toMatch(/Free plan tracks up to 25 bills/);
    // A bill already tracked may go on a second list: it is still one of the 25.
    await inWorkspace(alice.id, aSlug, (tx) => trackBill(tx, listB, extraBills[0]!));
    // Bulk input reports the bills it had no room for.
    const bulk = await inWorkspace(alice.id, aSlug, (tx) => addBills(tx, listB, core.jurisdictionId, "HB 125, HB 126, HB 100"));
    expect(bulk.overLimit.sort()).toEqual(["HB 125", "HB 126"]);
    expect(bulk.added).toEqual([]);
    expect(bulk.already).toEqual(["HB 100"]);
    const c = await admin();
    try {
      const n = await c.query<{ n: number }>(
        "select count(distinct bill_id)::int as n from app.watchlist_items where workspace_id = $1",
        [aliceWs],
      );
      expect(n.rows[0]!.n).toBe(PUBLIC_BILL_LIMIT);
      // A paid plan has no such limit.
      await c.query("update app.workspaces set plan = 'team' where id = $1", [aliceWs]);
    } finally {
      await c.end();
    }
    await inWorkspace(alice.id, aSlug, (tx) => trackBill(tx, listA, over));
  }, 20_000);
});

describe("New since you last looked", () => {
  it("highlights events after the floor and clears them on a look", async () => {
    const bill = extraBills[1]!;
    const other = extraBills[2]!;
    // Before the bill joined the workspace: never new.
    await event(bill, "action.added", `${t}-old`, "2020-01-01T00:00:00Z");
    const fresh = await event(bill, "action.added", `${t}-new`, new Date(Date.now() + 1000).toISOString());
    await event(other, "action.added", `${t}-other`, new Date(Date.now() + 1000).toISOString());
    const news = await inWorkspace(alice.id, aSlug, (tx) => billNews(tx));
    expect(news.get(bill)!.newCount).toBe(1);
    expect(isNewEvent(new Date(Date.now() + 1000), news.get(bill))).toBe(true);
    expect(isNewEvent(new Date("2020-01-01T00:00:00Z"), news.get(bill))).toBe(false);
    expect(isNewEvent(new Date(), undefined)).toBe(false);
    expect(newSummary([bill, other, bill, core.bills[2]!.id], news)).toEqual({ bills: 2, events: 2 });
    expect(newPhrase(2)).toBe("2 new actions since you last looked");
    expect(newPhrase(1)).toBe("1 new action since you last looked");
    expect(newPhrase(0)).toBeNull();
    const dots = await inWorkspace(alice.id, aSlug, (tx) => folderNews(tx));
    expect(dots.all).toBe(true);
    expect(dots.lists.has(listA)).toBe(true);
    // The event is still ahead of now, so wait it out before looking.
    await new Promise((r) => setTimeout(r, 1100));
    await inWorkspace(alice.id, aSlug, (tx) => markSeen(tx, "bill", bill));
    const afterLook = await inWorkspace(alice.id, aSlug, (tx) => billNews(tx, [bill, other]));
    expect(afterLook.get(bill)!.newCount).toBe(0);
    expect(afterLook.get(other)!.newCount).toBe(1);
    // Mark all as seen on the list clears every bill on it.
    await inWorkspace(alice.id, aSlug, (tx) => markSeen(tx, "list", listA));
    const cleared = await inWorkspace(alice.id, aSlug, (tx) => billNews(tx, [other]));
    expect(cleared.get(other)!.newCount).toBe(0);
    expect(fresh).toBeTruthy();
  });

  it("marks a bill seen only up to what the page read, and never moves a mark back", async () => {
    const bill = extraBills[5]!;
    const read = new Date(Date.now() + 300).toISOString();
    await event(bill, "action.added", `${t}-read`, read);
    await new Promise((r) => setTimeout(r, 400));
    // The page's read transaction takes its cutoff, then an event lands before the mark.
    const cutoff = await inWorkspace(alice.id, aSlug, (tx) => seenCutoff(tx, bill), { readOnly: true });
    expect(new Date(cutoff!).toISOString()).toBe(read);
    const late = new Date(Date.now() + 300).toISOString();
    await event(bill, "action.added", `${t}-late`, late);
    await new Promise((r) => setTimeout(r, 400));
    await inWorkspace(alice.id, aSlug, (tx) => markSeen(tx, "bill", bill, cutoff!));
    const after = await inWorkspace(alice.id, aSlug, (tx) => billNews(tx, [bill]));
    expect(after.get(bill)!.newCount).toBe(1);
    expect(isNewEvent(new Date(late), after.get(bill))).toBe(true);
    expect(isNewEvent(new Date(read), after.get(bill))).toBe(false);
    // A look that finishes later with an older cutoff keeps the newer mark.
    await inWorkspace(alice.id, aSlug, (tx) => markSeen(tx, "bill", bill, new Date(late)));
    await inWorkspace(alice.id, aSlug, (tx) => markSeen(tx, "bill", bill, cutoff!));
    expect((await inWorkspace(alice.id, aSlug, (tx) => billNews(tx, [bill]))).get(bill)!.newCount).toBe(0);
  });

  it("marks a bill seen through an event's microseconds, not only its milliseconds", async () => {
    const bill = extraBills[6]!;
    // A detection time with six fractional digits, as now() writes; a Date would drop the last three.
    const at = new Date(Date.now() + 300).toISOString().replace("Z", "456Z");
    await event(bill, "action.added", `${t}-micro`, at);
    await new Promise((r) => setTimeout(r, 400));
    const cutoff = await inWorkspace(alice.id, aSlug, (tx) => seenCutoff(tx, bill), { readOnly: true });
    await inWorkspace(alice.id, aSlug, (tx) => markSeen(tx, "bill", bill, cutoff!));
    expect((await inWorkspace(alice.id, aSlug, (tx) => billNews(tx, [bill]))).get(bill)!.newCount).toBe(0);
    // An event one microsecond later is still new.
    await event(bill, "action.added", `${t}-micro-next`, at.replace("456Z", "457Z"));
    expect((await inWorkspace(alice.id, aSlug, (tx) => billNews(tx, [bill]))).get(bill)!.newCount).toBe(1);
  });

  it("keeps one user's seen marks from another on a pooled connection", async () => {
    const bill = extraBills[3]!;
    await event(bill, "stage.changed", `${t}-pooled`, new Date(Date.now() + 500).toISOString());
    await new Promise((r) => setTimeout(r, 600));
    await inWorkspace(alice.id, aSlug, (tx) => markSeen(tx, "bill", bill), { client: shared });
    // Carol is in the same workspace on the same connection; Alice's look is not hers.
    const carolNews = await inWorkspace(carol.id, aSlug, (tx) => billNews(tx, [bill]), { client: shared });
    expect(carolNews.get(bill)!.newCount).toBe(1);
    const seenRows = await asUser(
      carol.id,
      async (_db, client) => (await client.query<{ user_id: string }>("select user_id from app.seen_marks")).rows,
      { client: shared },
    );
    expect(seenRows.every((r) => r.user_id === carol.id)).toBe(true);
    // Carol cannot write a mark in Alice's name, and Bob cannot see or write any here.
    await expect(
      asUser(
        carol.id,
        (_db, client) =>
          client.query(
            "insert into app.seen_marks (user_id, workspace_id, kind, target_id) values ($1, $2, 'bill', $3)",
            [alice.id, aliceWs, bill],
          ),
        { client: shared },
      ),
    ).rejects.toThrow(/row-level security/);
    const bobRows = await asUser(bob.id, async (_db, client) => (await client.query("select 1 from app.seen_marks")).rowCount, {
      client: shared,
    });
    expect(bobRows).toBe(0);
    await expect(
      asUser(
        bob.id,
        (_db, client) =>
          client.query(
            "insert into app.seen_marks (user_id, workspace_id, kind, target_id) values ($1, $2, 'workspace', $2)",
            [bob.id, aliceWs],
          ),
        { client: shared },
      ),
    ).rejects.toThrow(/row-level security/);
    const anon = await asUser(null, async (_db, client) => (await client.query("select 1 from app.seen_marks")).rowCount, {
      client: shared,
    });
    expect(anon).toBe(0);
  });
});

describe("Followed legislators", () => {
  it("follows with a toast label, keeps follows inside the workspace, and lets only editors write", async () => {
    expect(honorific("lower")).toBe("Rep.");
    expect(honorific("congress")).toBe("Rep.");
    expect(honorific("upper")).toBe("Sen.");
    expect(honorific("us-senate")).toBe("Sen.");
    expect(await inWorkspace(alice.id, aSlug, (tx) => followPerson(tx, people[0]!))).toBe("Rep. Jane Doe");
    expect(await inWorkspace(alice.id, aSlug, (tx) => followPerson(tx, people[1]!))).toMatch(/^Sen\. /);
    expect(await audits("person.followed")).toBe(2);
    const menu = targetsForPerson(await followTargets(alice.id, [people[0]!]), people[0]!);
    expect(menu.find((w) => w.slug === aSlug)!.following).toBe(true);
    // Bob, on the same pooled connection, sees no follow of Alice's workspace.
    const bobSees = await asUser(bob.id, async (_db, client) => (await client.query("select 1 from app.follows")).rowCount, {
      client: shared,
    });
    expect(bobSees).toBe(0);
    await expect(inWorkspace(bob.id, aSlug, (tx) => followedPeople(tx), { client: shared })).rejects.toThrow("workspace");
    await expect(
      asUser(
        bob.id,
        (_db, client) =>
          client.query("insert into app.follows (workspace_id, person_id, added_by) values ($1, $2, $3)", [
            aliceWs,
            people[2],
            bob.id,
          ]),
        { client: shared },
      ),
    ).rejects.toThrow(/row-level security/);
    // A viewer reads the follows but cannot change them.
    expect((await inWorkspace(vic.id, aSlug, (tx) => followedPeople(tx))).map((p) => p.personId).sort()).toEqual(
      [people[0], people[1]].sort(),
    );
    await expect(inWorkspace(vic.id, aSlug, (tx) => followPerson(tx, people[2]!))).rejects.toThrow("Your role");
    await expect(
      asUser(vic.id, (_db, client) => client.query("delete from app.follows where workspace_id = $1", [aliceWs])).then(
        async () =>
          (await inWorkspace(vic.id, aSlug, (tx) => followedPeople(tx))).length,
      ),
    ).resolves.toBe(2);
  });

  it("shows a followed person's votes and sponsorships in the feed, new until marked seen", async () => {
    const jane = people[0]!;
    const bill = core.bills[1]!.id;
    const c = await admin();
    try {
      await c.query("update core.vote_casts set person_id = $1 where vote_id = $2 and name_raw = 'Moreno'", [jane, core.voteId]);
      await c.query(
        `insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal) values ($1, $2, 'Doe', 'primary', 1)`,
        [bill, jane],
      );
    } finally {
      await c.end();
    }
    const soon = new Date(Date.now() + 500).toISOString();
    await event(core.bills[0]!.id, "vote.recorded", `k09-${t}-vote`, soon);
    await event(bill, "bill.introduced", `${t}-intro`, soon);
    // An event on an unrelated bill is not Jane's.
    await event(extraBills[4]!, "bill.introduced", `${t}-intro-other`, soon);
    const feed = await inWorkspace(alice.id, aSlug, (tx) => peopleFeed(tx));
    const mine = feed.filter((i) => i.personId === jane);
    expect(mine.map((i) => [i.kind, i.detail, i.isNew]).sort()).toEqual([
      ["introduced", "primary", true],
      ["vote", "aye", true],
    ]);
    expect(feed.every((i) => i.personId === jane)).toBe(true);
    expect(await inWorkspace(alice.id, aSlug, (tx) => peopleNewCount(tx))).toBe(2);
    // Carol has her own floor: Alice's look does not clear hers.
    await new Promise((r) => setTimeout(r, 600));
    await inWorkspace(alice.id, aSlug, (tx) => markSeen(tx, "people", aliceWs));
    expect(await inWorkspace(alice.id, aSlug, (tx) => peopleNewCount(tx))).toBe(0);
    expect((await inWorkspace(alice.id, aSlug, (tx) => peopleFeed(tx))).every((i) => !i.isNew)).toBe(true);
    expect(await inWorkspace(carol.id, aSlug, (tx) => peopleNewCount(tx))).toBe(2);
    // Paging: one item a page, the second page holds the other.
    const first = await inWorkspace(alice.id, aSlug, (tx) => peopleFeed(tx, null, 1));
    const next = await inWorkspace(alice.id, aSlug, (tx) =>
      peopleFeed(tx, { at: first[0]!.cursor, eventId: first[0]!.eventId, personId: first[0]!.personId }, 5),
    );
    expect(next.map((i) => i.eventId)).not.toContain(first[0]!.eventId);
    expect(next.length).toBe(1);
  });

  it("keeps a vote in the feed when the event names a copy that row replaced", async () => {
    const jane = people[0]!;
    const c = await admin();
    try {
      // Open States announced the roll call; the state's own feed later took it over (decision
      // 0095), so the event's key names the retired copy, which points at the live row.
      await c.query(
        `insert into core.votes (session_id, chamber_id, bill_id, voted_on, motion, motion_kind, threshold,
                                 record_kind, source_key, removed_at, replaced_by)
         select session_id, chamber_id, bill_id, voted_on, motion, motion_kind, threshold, record_kind,
                $2, now(), id from core.votes where id = $1`,
        [core.voteId, `${t}-os-copy`],
      );
    } finally {
      await c.end();
    }
    const id = await event(core.bills[0]!.id, "vote.recorded", `${t}-os-copy`, new Date().toISOString());
    const feed = await inWorkspace(alice.id, aSlug, (tx) => peopleFeed(tx, null, 50));
    const item = feed.find((i) => i.eventId === id);
    expect(item).toMatchObject({ kind: "vote", personId: jane, detail: "aye", voteId: core.voteId });
  });

  it("credits a later cosponsor with the sponsorship, not the bill's earlier introduction", async () => {
    const sen = people[1]!;
    const bill = core.bills[1]!.id;
    const c = await admin();
    try {
      // The bill was introduced today (the bill.introduced event above); the senator joins later.
      await c.query(
        `insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal, added_on)
         values ($1, $2, 'Late', 'cosponsor', 2, current_date + 3)`,
        [bill, sen],
      );
    } finally {
      await c.end();
    }
    const before = await inWorkspace(carol.id, aSlug, (tx) => peopleNewCount(tx));
    const soon = new Date(Date.now() + 300).toISOString();
    const c2 = await admin();
    try {
      const k = await c2.query<{ id: string }>(
        "insert into core.event_keys (bill_id, type, dedupe_key) values ($1, 'sponsor.changed', $2) returning id",
        [bill, `${t}-late-cosponsor`],
      );
      await c2.query(
        `insert into core.bill_events (event_id, bill_id, type, occurred_on, detected_at, payload, run_id)
         values ($1, $2, 'sponsor.changed', current_date + 3, $3::timestamptz,
                 '{"name": "Late", "kind": "cosponsor", "change": "add"}', $4)`,
        [k.rows[0]!.id, bill, soon, runId],
      );
    } finally {
      await c2.end();
    }
    const feed = await inWorkspace(carol.id, aSlug, (tx) => peopleFeed(tx));
    expect(feed.filter((i) => i.personId === sen).map((i) => [i.kind, i.detail])).toEqual([["sponsor", "cosponsor"]]);
    // Jane, a sponsor at introduction, keeps the introduction.
    expect(feed.some((i) => i.personId === people[0] && i.kind === "introduced")).toBe(true);
    // The count agrees with the feed: one new item, not two.
    expect(await inWorkspace(carol.id, aSlug, (tx) => peopleNewCount(tx))).toBe(before + 1);
  });

  it("credits a cosponsor a later run found on introduction day with the sponsorship", async () => {
    const jane = people[0]!;
    const sen = people[1]!;
    const bill = extraBills[7]!;
    const soon = new Date(Date.now() + 300).toISOString();
    const c = await admin();
    try {
      const run2 = await c.query<{ id: string }>(
        `insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)
         values ('k33-test', $1, 'live', 'succeeded', 'test') returning id`,
        [core.jurisdictionId],
      );
      // The first run sees the bill with Jane; a later run the same day finds an undated
      // cosponsor, stored with the detection date, which is the introduction day.
      await c.query(
        `insert into core.bill_sponsors (bill_id, person_id, name_raw, kind, ordinal, added_on)
         values ($1, $2, 'Doe', 'primary', 1, null), ($1, $3, 'Same', 'cosponsor', 2, current_date)`,
        [bill, jane, sen],
      );
      const add = async (key: string, name: string, kind: string, run: string) => {
        const k = await c.query<{ id: string }>(
          "insert into core.event_keys (bill_id, type, dedupe_key) values ($1, 'sponsor.changed', $2) returning id",
          [bill, key],
        );
        await c.query(
          `insert into core.bill_events (event_id, bill_id, type, occurred_on, detected_at, payload, run_id)
           values ($1, $2, 'sponsor.changed', null, $3::timestamptz,
                   jsonb_build_object('name', $4::text, 'kind', $5::text, 'change', 'add'), $6)`,
          [k.rows[0]!.id, bill, soon, name, kind, run],
        );
      };
      await add(`${t}-same-doe`, "Doe", "primary", runId);
      await add(`${t}-same-late`, "Same", "cosponsor", run2.rows[0]!.id);
    } finally {
      await c.end();
    }
    await event(bill, "bill.introduced", `${t}-same-intro`, soon);
    const feed = (await inWorkspace(alice.id, aSlug, (tx) => peopleFeed(tx))).filter((i) => i.billId === bill);
    expect(feed.map((i) => [i.personId === jane ? "jane" : "sen", i.kind]).sort()).toEqual([
      ["jane", "introduced"],
      ["sen", "sponsor"],
    ]);
  });

  it("holds a Free-plan workspace to 25 followed legislators", async () => {
    const t2 = `free2-${t}`;
    await makeWorkspace(bob.id, t2, "Bob free");
    for (const p of people.slice(0, PUBLIC_FOLLOW_LIMIT)) {
      await inWorkspace(bob.id, t2, (tx) => followPerson(tx, p));
    }
    const err = await inWorkspace(bob.id, t2, (tx) => followPerson(tx, people[PUBLIC_FOLLOW_LIMIT]!)).catch((e: unknown) => e);
    expect(err).toBeInstanceOf(LimitReached);
    expect((err as Error).message).toMatch(/Free plan follows up to 25 legislators/);
    // Following someone already followed is not a new follow.
    await inWorkspace(bob.id, t2, (tx) => followPerson(tx, people[0]!));
    await inWorkspace(bob.id, t2, (tx) => unfollowPerson(tx, people[0]!));
    await inWorkspace(bob.id, t2, (tx) => followPerson(tx, people[PUBLIC_FOLLOW_LIMIT]!));
  }, 20_000);
});

describe("Mark all as seen return path", () => {
  const done = { done: "Marked all as seen" };
  it("keeps the folder's view and page", () => {
    expect(folderReturn("acme", "/w/acme/lists/abc-1", { view: "board", page: "3" }, done)).toBe(
      "/w/acme/lists/abc-1?view=board&page=3&done=Marked+all+as+seen",
    );
    expect(folderReturn("acme", "/w/acme", { view: "table", page: "2" }, done)).toBe(
      "/w/acme?view=table&page=2&done=Marked+all+as+seen",
    );
    expect(folderReturn("acme", "/w/acme", { before: "12345" }, done)).toBe("/w/acme?before=12345&done=Marked+all+as+seen");
    const cursor = "1763700000000000.42.0193a1b2-0000-7000-8000-000000000001";
    expect(folderReturn("acme", "/w/acme/people", { before: cursor }, {})).toBe(
      `/w/acme/people?before=${encodeURIComponent(cursor)}`,
    );
  });

  it("drops unknown or malformed fields and refuses any other path", () => {
    expect(folderReturn("acme", "/w/acme/clients/x", { view: "evil", page: "1e9", next: "//evil.example" }, {})).toBe(
      "/w/acme/clients/x",
    );
    for (const back of [
      "//evil.example",
      "https://evil.example/w/acme",
      "/w/other",
      "/w/acme/../other",
      "/w/acmeplus",
      "/w/acme/lists?view=board",
      "/w/acme\\evil",
      "",
    ]) {
      expect(folderReturn("acme", back, { view: "board" }, {})).toBe("/w/acme?view=board");
    }
    expect(folderReturn("a?b", "/w/a?b", {}, {})).toBe("/");
  });
});
