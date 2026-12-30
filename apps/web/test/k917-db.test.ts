// K-917 (decision 0818), against the database through the web app's role:
// - stale positions count distinct (bill, client) holders by REVIEW_DUE's version ordinals;
// - the next hearing skips removed, cancelled, and held hearings;
// - cutoffs are read in the legislature's own date (11:30 PM Pacific is still the day before UTC's);
// - alert coverage leaves out paused rules and legislator-only follow rules, and a client guest
//   sees only their own client's bills (row-level security);
// - delivery issues are the user's own failed sends in the last 7 days.
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { inWorkspace, type WorkspaceTx } from "@/lib/db";
import { addBills, createList } from "@/lib/data/lists";
import { addClient } from "@/lib/data/members";
import { readFields, setPosition } from "@/lib/data/positions";
import { deliveryIssues, nextHearing, staleReviews, triageSummary, uncoveredBills } from "@/lib/data/triage";
import { addMember, admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const t = tag();
const slug = `k917-${t}`;
let core: Core;
let owner: { id: string };
let guest: { id: string };
let wsId: string;
let acme: string;
let beta: string;
let hb1: string;
let hb2: string;
let hb3: string;
let sessionId: string;
// 11:30 PM Pacific on Wednesday, February 10, 2027: already February 11 in UTC.
const NOW = new Date("2027-02-11T07:30:00Z");

const asOwner = <T>(fn: (tx: WorkspaceTx) => Promise<T>) => inWorkspace(owner.id, slug, fn);
const asGuest = <T>(fn: (tx: WorkspaceTx) => Promise<T>) => inWorkspace(guest.id, slug, fn);

async function su(text: string, params: unknown[] = []) {
  const c = await admin();
  try {
    return await c.query(text, params);
  } finally {
    await c.end();
  }
}

beforeAll(async () => {
  core = await makeCore(t);
  [hb1, hb2, hb3] = core.bills.map((b) => b.id) as [string, string, string];
  owner = await makeUser(t, "Owen");
  guest = await makeUser(t, "Gale");
  wsId = await makeWorkspace(owner.id, slug, "K-917 triage");
  await su("update app.workspaces set plan = 'firm' where id = $1", [wsId]);
  acme = await asOwner((tx) => addClient(tx, "Acme Health"));
  beta = await asOwner((tx) => addClient(tx, "Beta Water"));
  await addMember(guest.id, wsId, "guest", acme);
  const acmeList = await asOwner((tx) => createList(tx, "Acme bills", acme));
  const betaList = await asOwner((tx) => createList(tx, "Beta bills", beta));
  await asOwner((tx) => addBills(tx, acmeList, core.jurisdictionId, "HB 1, HB 3"));
  await asOwner((tx) => addBills(tx, betaList, core.jurisdictionId, "HB 1, HB 2"));
  sessionId = (await su("select session_id from core.bills where id = $1", [hb1])).rows[0].session_id;
  await su("update core.bills set stage = 'passed_both' where id = $1", [hb2]);
  await su("update core.bills set stage = 'in_committee' where id = $1", [hb3]);
});

afterAll(async () => {
  await su(
    "delete from core.hearing_items where hearing_id in (select id from core.hearings where jurisdiction_id = $1)",
    [core.jurisdictionId],
  );
  await su("delete from core.hearings where jurisdiction_id = $1", [core.jurisdictionId]);
  await su("delete from core.session_cutoffs where session_id = $1", [sessionId]);
  await cleanup(t);
});

describe("positions to review", () => {
  it("counts each distinct holder REVIEW_DUE flags, not one per bill", async () => {
    const f = readFields({ grade: "support" })!;
    // Three holders on HB 1 (the workspace, Acme, Beta), all set against version 1.
    expect(await asOwner((tx) => setPosition(tx, hb1, null, f))).toBe("saved");
    expect(await asOwner((tx) => setPosition(tx, hb1, acme, f))).toBe("saved");
    expect(await asOwner((tx) => setPosition(tx, hb1, beta, f))).toBe("saved");
    expect(await asOwner(staleReviews)).toEqual([]);
    // A newer version (by ordinal, whatever its date) flags all three.
    const v2 = await su(
      `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url, version_date)
       values ($1, 'v2', 'SHB', 2, 'https://example.test/hb1-s.pdf', '2026-01-01') returning id`,
      [hb1],
    );
    const rows = await asOwner(staleReviews);
    expect(rows.map((r) => r.clientName)).toEqual([null, "Acme Health", "Beta Water"]);
    expect(rows.every((r) => r.fromId === core.versionId && r.toId === v2.rows[0].id && r.toLabel === "SHB")).toBe(true);
    // A client guest sees only their own client's position (positions_read).
    expect((await asGuest(staleReviews)).map((r) => r.clientName)).toEqual(["Acme Health"]);
    // A removed newer version flags nothing.
    await su("update core.bill_versions set removed_at = now() where id = $1", [v2.rows[0].id]);
    expect(await asOwner(staleReviews)).toEqual([]);
    await su("update core.bill_versions set removed_at = null where id = $1", [v2.rows[0].id]);
  });
});

describe("the next hearing", () => {
  it("skips removed, cancelled, and held hearings and hearings on untracked bills", async () => {
    const hearing = async (key: string, startsAt: string, status: string, bill: string, removed = false) => {
      const h = await su(
        `insert into core.hearings (jurisdiction_id, chamber_id, starts_at, status, source_key, content_hash, removed_at)
         values ($1, $2, $3, $4, $5, '\\x00', $6) returning id`,
        [core.jurisdictionId, core.lower, startsAt, status, `k917-${t}-${key}`, removed ? new Date() : null],
      );
      await su("insert into core.hearing_items (hearing_id, ordinal, bill_id, item_kind) values ($1, 1, $2, 'public_hearing')", [
        h.rows[0].id,
        bill,
      ]);
      return h.rows[0].id as string;
    };
    await hearing("cancelled", "2027-02-11T17:00:00Z", "cancelled", hb1);
    await hearing("held", "2027-02-11T18:00:00Z", "held", hb1);
    await hearing("removed", "2027-02-11T19:00:00Z", "scheduled", hb1, true);
    await hearing("past", "2027-02-09T19:00:00Z", "scheduled", hb1);
    const next = await hearing("next", "2027-02-12T21:30:00Z", "changed", hb3);
    const got = await asOwner((tx) => nextHearing(tx, NOW));
    expect(got).toMatchObject({ hearingId: next, identifier: "HB 3", chamberName: "House of Representatives" });
    expect(got!.timeZone).toBe("America/Los_Angeles");
  });
});

describe("cutoffs in the legislature's own date", () => {
  it("warns within 3 days and names the bills that missed a live cutoff", async () => {
    await su(
      `insert into core.session_cutoffs (session_id, kind, chamber_id, cutoff_on, label, exempt_note, source_url) values
       ($1, 'policy_committee_origin', $2, '2027-02-08', 'House policy committee cutoff', 'Budget bills are exempt.', 'https://example.test/c'),
       ($1, 'floor_opposite', $3, '2027-02-13', 'Senate floor cutoff', null, 'https://example.test/c'),
       ($1, 'concurrence', null, '2027-02-14', 'Concurrence cutoff', null, 'https://example.test/c')`,
      [sessionId, core.lower, core.upper],
    );
    const s = await asOwner((tx) => triageSummary(tx, NOW));
    // HB 1 passed the House: the Senate floor cutoff (3 days in Pacific time; 2 by UTC's date) binds it.
    expect(s.near.map((c) => [c.identifier, c.daysLeft, c.label])).toEqual([["HB 1", 3, "Senate floor cutoff"]]);
    // HB 3 never left House committee: it missed the policy cutoff, and is not listed as near again.
    expect(s.missed.map((c) => [c.identifier, c.on, c.exemptNote])).toEqual([["HB 3", "2027-02-08", "Budget bills are exempt."]]);
    // HB 2 passed both chambers: no cutoff binds it.
    expect([...s.near, ...s.missed].some((c) => c.billId === hb2)).toBe(false);
    // The concurrence cutoff is 4 days out: past the warning.
    expect(s.near.some((c) => c.label === "Concurrence cutoff")).toBe(false);
    expect(s.reviews).toHaveLength(3);
  });

  it("clears the policy cutoff once a committee passes the bill", async () => {
    await su(
      `insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id, actor, description, action_hash, classification)
       values ($1, 1, '2027-02-05', $2, 'committee', 'Do pass.', '\\x09', '{committee-passage}')`,
      [hb3, core.lower],
    );
    const s = await asOwner((tx) => triageSummary(tx, NOW));
    expect(s.missed).toEqual([]);
  });
});

describe("alert coverage", () => {
  const rule = (user: string, scope: object, opts: { paused?: boolean; types?: string[]; minPriority?: number } = {}) =>
    su(
      `insert into app.alert_rules (workspace_id, user_id, scope, event_types, channel, cadence, paused_at, min_priority)
       values ($1, $2, $3, $4, 'in_app', 'instant', $5, $6)`,
      [wsId, user, JSON.stringify(scope), opts.types ?? ["stage.changed"], opts.paused ? new Date() : null, opts.minPriority ?? null],
    );
  const ids = async (who: typeof asOwner) => (await who(uncoveredBills)).map((b) => b.identifier);

  it("counts a bill covered only by an active rule that scopes the bill, a list, a client, or the legislature", async () => {
    expect(await ids(asOwner)).toEqual(["HB 1", "HB 2", "HB 3"]);
    // Paused, emptied, and legislator-only follow rules cover nothing.
    await rule(owner.id, { bills: [hb1] }, { paused: true });
    await rule(owner.id, { bills: [hb2] }, { types: [] });
    await rule(owner.id, { people: ["00000000-0000-0000-0000-000000000001"], follow: true });
    expect(await ids(asOwner)).toEqual(["HB 1", "HB 2", "HB 3"]);
    // Another member's rule is not this user's coverage.
    await rule(guest.id, { bills: [hb3] });
    expect(await ids(asOwner)).toEqual(["HB 1", "HB 2", "HB 3"]);
    // A client rule covers that client's bills; a priority-1 rule skips priority-2 items.
    await rule(owner.id, { client: beta }, { minPriority: 1 });
    expect(await ids(asOwner)).toEqual(["HB 1", "HB 2", "HB 3"]);
    await rule(owner.id, { client: beta });
    expect(await ids(asOwner)).toEqual(["HB 3"]);
    await rule(owner.id, { jurisdictions: [core.abbr] });
    expect(await ids(asOwner)).toEqual([]);
  });

  it("reads a client guest's own bills only, and their own rules", async () => {
    // The guest's own active rule covers HB 3; HB 2 (Beta's) is not theirs to see.
    expect(await ids(asGuest)).toEqual(["HB 1"]);
  });

  it("lists the user's own failed deliveries of the last 7 days", async () => {
    const r = await su("select id from app.alert_rules where workspace_id = $1 and user_id = $2 limit 1", [wsId, owner.id]);
    const ev = await su("select id from core.event_keys where bill_id = $1 limit 1", [hb1]);
    await su(
      `insert into app.deliveries (workspace_id, rule_id, user_id, event_id, channel, status, created_at) values
       ($1, $2, $3, $4, 'email', 'failed', $5), ($1, $2, $3, $4, 'in_app', 'sent', $5)`,
      [wsId, r.rows[0].id, owner.id, ev.rows[0].id, new Date("2027-02-09T12:00:00Z")],
    );
    const issues = await asOwner((tx) => deliveryIssues(tx, NOW));
    expect(issues.count).toBe(1);
    expect(issues.rows[0]).toMatchObject({ identifier: "HB 1", channel: "email" });
    // Eight days later it has aged out; and another user never sees it.
    expect((await asOwner((tx) => deliveryIssues(tx, new Date("2027-02-17T13:00:00Z")))).count).toBe(0);
    expect((await asGuest((tx) => deliveryIssues(tx, NOW))).count).toBe(0);
  });
});
