// K-38 (decision 0046): the first Track or Follow makes a personal workspace and a Watchlist in
// one transaction, once even under two concurrent clicks; the Free plan's one list and 25 bills;
// and follow alerts, stored as the user's own alert rules, with their row-level security. Core
// rows are written as the superuser, standing in for the normalizer; app rows go through the web
// app's own code. What the dispatcher matches for these rules is tested in
// services/ingest/tests/wa_wslws/test_k38_follow_alerts.py.
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { followPanel } from "@/lib/data/followPanel";
import { alertLine } from "@/lib/follow/panel";
import { asUser, inWorkspace, signIn } from "@/lib/db";
import { createList } from "@/lib/data/lists";
import { checkListLimit, LimitReached, PUBLIC_BILL_LIMIT } from "@/lib/data/limits";
import { followPerson, unfollowPerson } from "@/lib/data/follows";
import { ensureList, inPersonalWorkspace, personalName, trackOnOnlyList, WATCHLIST_NAME } from "@/lib/data/personal";
import {
  alertSummary,
  followAlert,
  followAlerts,
  saveFollowAlert,
  settingOf,
} from "@/lib/data/followAlerts";
import { SLUG, slugify } from "@/lib/data/newWorkspace";
import { followRoute, NEW_KEY, newListKey, trackRoute } from "@/lib/pickKeys";
import { addMember, admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const t = tag();
let core: Core;
const extraBills: string[] = [];
const people: string[] = [];

/** A user whose first name carries the test tag, so their personal workspace's slug ends in it. */
async function taggedUser(first: string): Promise<string> {
  const id = await signIn(`user_${first}_${t}`, { email: `${first.toLowerCase()}-${t}@k09.test`, name: `${first}-${t} Doe` });
  return id!;
}

async function q<Row extends object>(sql: string, params: unknown[] = []): Promise<Row[]> {
  const c = await admin();
  try {
    return (await c.query<Row>(sql, params)).rows;
  } finally {
    await c.end();
  }
}

async function workspacesOf(userId: string) {
  return q<{ id: string; slug: string; name: string; plan: string; role: string }>(
    `select w.id, w.slug, w.name, w.plan, m.role from app.workspaces w
       join app.memberships m on m.workspace_id = w.id where m.user_id = $1`,
    [userId],
  );
}

async function auditActions(workspaceId: string): Promise<string[]> {
  const rows = await q<{ action: string }>("select action from app.audit_log where workspace_id = $1 order by at, action", [
    workspaceId,
  ]);
  return rows.map((r) => r.action).sort();
}

type RuleRow = { userId: string; channel: string; eventTypes: string[]; paused: boolean; cadence: string; scope: unknown };

async function rulesOf(userId: string, workspaceId: string): Promise<RuleRow[]> {
  return q<RuleRow>(
    `select user_id as "userId", channel, event_types as "eventTypes", paused_at is not null as paused, cadence, scope
       from app.alert_rules where user_id = $1 and workspace_id = $2 order by channel`,
    [userId, workspaceId],
  );
}

beforeAll(async () => {
  core = await makeCore(t);
  const c = await admin();
  try {
    const s = await c.query<{ id: string }>("select id from core.sessions where jurisdiction_id = $1", [core.jurisdictionId]);
    const r = await c.query<{ id: string }>(
      `insert into core.bills (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number,
                               identifier, title, stage, content_hash, changed_at)
       select $1, $2, $3, 'HB', n, 'HB ' || n, 'Concerning a test', 'introduced', '\\x00', now()
         from generate_series(200, $4::int) n order by n returning id`,
      [core.jurisdictionId, s.rows[0]!.id, core.lower, 200 + PUBLIC_BILL_LIMIT],
    );
    extraBills.push(...r.rows.map((row) => row.id));
    const p = await c.query<{ id: string }>(
      `insert into core.people (full_name, sort_name)
       select $1 || i, $1 || i from generate_series(0, 3) i order by i returning id`,
      [`K38 ${t} Person `],
    );
    people.push(...p.rows.map((row) => row.id));
    await c.query(
      "insert into core.person_roles (person_id, chamber_id, party, start_date) values ($1, $2, 'Democratic', '2025-01-13')",
      [people[0], core.lower],
    );
    await c.query("update core.people set full_name = 'Jane Doe' where id = $1", [people[0]]);
  } finally {
    await c.end();
  }
}, 30_000);

afterAll(async () => {
  const jurisdiction = `ocd-jurisdiction/test:k09-${t}/government`;
  const c = await admin();
  try {
    await c.query("delete from core.person_roles where chamber_id in (select id from core.chambers where jurisdiction_id = $1)", [
      jurisdiction,
    ]);
  } finally {
    await c.end();
  }
  await cleanup(t);
  const d = await admin();
  try {
    await d.query("delete from core.people where sort_name like $1", [`K38 ${t} Person %`]);
  } finally {
    await d.end();
  }
}, 30_000);

describe("The first Track", () => {
  it("names a personal workspace from the account name, and slugs it the way the create form does", () => {
    expect(personalName("Jane Doe")).toEqual({ name: "Jane's workspace", slugBase: "jane" });
    expect(personalName(null)).toEqual({ name: "Personal", slugBase: "personal" });
    expect(personalName("  ")).toEqual({ name: "Personal", slugBase: "personal" });
    expect(slugify("Alice & Co.")).toBe("alice-co");
  });

  it("makes exactly one workspace, one Watchlist, and one item, with the audit rows", async () => {
    const pia = await taggedUser("Pia");
    expect(await workspacesOf(pia)).toEqual([]);
    const bill = core.bills[0]!;
    const done = await inPersonalWorkspace(pia, (tx) => trackOnOnlyList(tx, bill.id));
    expect(done.identifier).toBe(bill.identifier);
    const ws = await workspacesOf(pia);
    expect(ws).toHaveLength(1);
    expect(ws[0]).toMatchObject({ slug: `pia-${t}`, name: `Pia-${t}'s workspace`, role: "owner" });
    // The plan is the column default; app code writes no plan (AGENTS.md rule 20).
    expect(ws[0]!.plan).toBe("public");
    expect(done.slug).toBe(ws[0]!.slug);
    const lists = await q<{ id: string; name: string }>("select id, name from app.watchlists where workspace_id = $1", [ws[0]!.id]);
    expect(lists).toEqual([{ id: done.listId, name: WATCHLIST_NAME }]);
    const items = await q<{ bill_id: string }>("select bill_id from app.watchlist_items where workspace_id = $1", [ws[0]!.id]);
    expect(items.map((i) => i.bill_id)).toEqual([bill.id]);
    expect(await auditActions(ws[0]!.id)).toEqual(["item.added", "list.created", "workspace.created"]);
    // The next click goes to the same workspace and list.
    const again = await inPersonalWorkspace(pia, (tx) => trackOnOnlyList(tx, core.bills[1]!.id));
    expect(again.listId).toBe(done.listId);
    expect(await workspacesOf(pia)).toHaveLength(1);
  });

  it("gives one workspace for two concurrent first clicks", async () => {
    const quinn = await taggedUser("Quinn");
    const [a, b] = await Promise.all([
      inPersonalWorkspace(quinn, (tx) => trackOnOnlyList(tx, core.bills[0]!.id)),
      inPersonalWorkspace(quinn, (tx) => trackOnOnlyList(tx, core.bills[1]!.id)),
    ]);
    expect(a.slug).toBe(b.slug);
    expect(a.listId).toBe(b.listId);
    const ws = await workspacesOf(quinn);
    expect(ws).toHaveLength(1);
    expect(await q("select 1 from app.watchlists where workspace_id = $1", [ws[0]!.id])).toHaveLength(1);
    expect(await q("select 1 from app.watchlist_items where workspace_id = $1", [ws[0]!.id])).toHaveLength(2);
    expect((await auditActions(ws[0]!.id)).filter((x) => x === "workspace.created")).toHaveLength(1);
  });

  it("gives one workspace for two concurrent first follows, each with the follower's alert", async () => {
    const rae = await taggedUser("Rae");
    const labels = await Promise.all([
      inPersonalWorkspace(rae, (tx) => followPerson(tx, people[0]!)),
      inPersonalWorkspace(rae, (tx) => followPerson(tx, people[1]!)),
    ]);
    expect(labels).toContain("Rep. Jane Doe");
    const ws = await workspacesOf(rae);
    expect(ws).toHaveLength(1);
    expect(await q("select 1 from app.follows where workspace_id = $1", [ws[0]!.id])).toHaveLength(2);
    // A follow makes no list.
    expect(await q("select 1 from app.watchlists where workspace_id = $1", [ws[0]!.id])).toHaveLength(0);
    const audits = await auditActions(ws[0]!.id);
    expect(audits.filter((x) => x === "workspace.created")).toHaveLength(1);
    expect(audits.filter((x) => x === "person.followed")).toHaveLength(2);
    expect(audits.filter((x) => x === "alert_rule.create")).toHaveLength(2);
  });

  it("makes the Watchlist in a workspace with no list for an editor, and refuses a viewer", async () => {
    const owner = await makeUser(t, "Olga");
    const ed = await makeUser(t, "Eddie");
    const viewer = await makeUser(t, "Val");
    const slug = `empty-${t}`;
    const wsId = await makeWorkspace(owner.id, slug, "Empty firm");
    await addMember(ed.id, wsId, "editor");
    await addMember(viewer.id, wsId, "viewer");
    await expect(inWorkspace(viewer.id, slug, (tx) => trackOnOnlyList(tx, core.bills[0]!.id))).rejects.toThrow(
      "Your role does not allow adding bills.",
    );
    expect(await q("select 1 from app.watchlists where workspace_id = $1", [wsId])).toHaveLength(0);
    // The viewer's only workspace is this one, so the one-click path refuses the same way.
    await expect(inPersonalWorkspace(viewer.id, (tx) => trackOnOnlyList(tx, core.bills[0]!.id))).rejects.toThrow("Your role");
    expect(await workspacesOf(viewer.id)).toHaveLength(1);
    const done = await inWorkspace(ed.id, slug, (tx) => trackOnOnlyList(tx, core.bills[0]!.id));
    expect(done.slug).toBe(slug);
    expect(await q<{ name: string }>("select name from app.watchlists where workspace_id = $1", [wsId])).toEqual([
      { name: WATCHLIST_NAME },
    ]);
  });

  it("sends a user with several workspaces to the menu", async () => {
    const sam = await makeUser(t, "Sam");
    await makeWorkspace(sam.id, `sam1-${t}`, "One");
    await makeWorkspace(sam.id, `sam2-${t}`, "Two");
    await expect(inPersonalWorkspace(sam.id, (tx) => trackOnOnlyList(tx, core.bills[0]!.id))).rejects.toThrow(
      "Choose a workspace",
    );
    expect(await workspacesOf(sam.id)).toHaveLength(2);
  });
});

describe("Free plan limits", () => {
  it("holds a Free workspace to one list and 25 bills, and a paid one to neither", async () => {
    const tess = await taggedUser("Tess");
    for (const b of extraBills.slice(0, PUBLIC_BILL_LIMIT)) {
      await inPersonalWorkspace(tess, (tx) => trackOnOnlyList(tx, b));
    }
    const err = await inPersonalWorkspace(tess, (tx) => trackOnOnlyList(tx, extraBills[PUBLIC_BILL_LIMIT]!)).catch(
      (e: unknown) => e,
    );
    expect(err).toBeInstanceOf(LimitReached);
    expect((err as Error).message).toMatch(/Free plan tracks up to 25 bills/);
    const [ws] = await workspacesOf(tess);
    const listErr = await inWorkspace(tess, ws!.slug, async (tx) => {
      await checkListLimit(tx);
      return createList(tx, "Second", null);
    }).catch((e: unknown) => e);
    expect(listErr).toBeInstanceOf(LimitReached);
    expect((listErr as Error).message).toBe(
      `The Free plan has one list, and Tess-${t}'s workspace has one, Watchlist. Add bills there, or upgrade the workspace to make more lists.`,
    );
    expect(await q("select 1 from app.watchlists where workspace_id = $1", [ws!.id])).toHaveLength(1);
    // An archived list does not count.
    await q("update app.watchlists set archived_at = now() where workspace_id = $1", [ws!.id]);
    await inWorkspace(tess, ws!.slug, (tx) => checkListLimit(tx));
    await q("update app.watchlists set archived_at = null where workspace_id = $1", [ws!.id]);
    // A paid plan (set here as Stripe's webhook would) has neither limit.
    await q("update app.workspaces set plan = 'advocate' where id = $1", [ws!.id]);
    await inWorkspace(tess, ws!.slug, async (tx) => {
      await checkListLimit(tx);
      await createList(tx, "Second", null);
    });
    await expect(inPersonalWorkspace(tess, (tx) => ensureList(tx))).rejects.toThrow("Choose a list");
  }, 60_000);
});

describe("Follow alerts", () => {
  let ann: string;
  let ben: string;
  let gus: string;
  let wsId: string;
  const slug = `alerts-${t}`;

  beforeAll(async () => {
    ann = (await makeUser(t, "Ann")).id;
    ben = (await makeUser(t, "Ben")).id;
    gus = (await makeUser(t, "Gus")).id;
    wsId = await makeWorkspace(ann, slug, "Alert firm");
    await addMember(ben, wsId, "editor");
    const c = await admin();
    try {
      const client = await c.query<{ id: string }>("insert into app.clients (workspace_id, name) values ($1, 'Tenants') returning id", [
        wsId,
      ]);
      await c.query("insert into app.memberships (user_id, workspace_id, role, client_id) values ($1, $2, 'guest', $3)", [
        gus,
        wsId,
        client.rows[0]!.id,
      ]);
      // A paid plan, as Stripe's webhook would set it: the Free plan has no email follow alerts.
      await c.query("update app.workspaces set plan = 'advocate' where id = $1", [wsId]);
    } finally {
      await c.end();
    }
  });

  it("turns on the follower's default alert: votes and sponsorships, in Kestrel", async () => {
    await inWorkspace(ann, slug, (tx) => followPerson(tx, people[0]!));
    const rules = await rulesOf(ann, wsId);
    expect(rules).toEqual([
      {
        userId: ann,
        channel: "in_app",
        eventTypes: ["vote.recorded", "bill.introduced", "sponsor.changed"],
        paused: false,
        cadence: "instant",
        scope: { people: [people[0]], follow: true },
      },
    ]);
    const alert = await inWorkspace(ann, slug, (tx) => followAlert(tx, people[0]!));
    expect(alert).toEqual({ personId: people[0], saved: true, on: true, events: ["votes", "sponsorships"], channels: ["in_app"] });
    expect(alertSummary(alert)).toBe("votes and sponsorships, in Kestrel");
    // Ben, another member, gets no alert he did not ask for, but can see the default to turn on.
    expect(await rulesOf(ben, wsId)).toEqual([]);
    const bens = await inWorkspace(ben, slug, (tx) => followAlerts(tx));
    expect(bens.map((b) => [b.label, b.saved, b.on])).toEqual([["Rep. Jane Doe", false, false]]);
  });

  it("adds instant email to the default on a paid plan when the user already gets email in this workspace", async () => {
    // An email rule in another workspace does not count here (two checks, AGENTS.md rule 16).
    const elsewhere = await makeWorkspace(ann, `annother-${t}`, "Ann's other firm");
    await q(
      `insert into app.alert_rules (workspace_id, user_id, scope, event_types, channel, cadence)
       values ($1, $2, $3, '{stage.changed}', 'email', 'instant')`,
      [elsewhere, ann, JSON.stringify({ bills: [core.bills[0]!.id] })],
    );
    const before = await inWorkspace(ann, slug, (tx) => followAlert(tx, people[1]!));
    expect(before.channels).toEqual(["in_app"]);
    await q(
      `insert into app.alert_rules (workspace_id, user_id, scope, event_types, channel, cadence)
       values ($1, $2, $3, '{stage.changed}', 'email', 'instant')`,
      [wsId, ann, JSON.stringify({ bills: [core.bills[0]!.id] })],
    );
    await inWorkspace(ann, slug, (tx) => followPerson(tx, people[1]!));
    const mine = (await rulesOf(ann, wsId)).filter((r) => (r.scope as { follow?: boolean }).follow);
    expect(mine.filter((r) => (r.scope as { people: string[] }).people[0] === people[1]).map((r) => [r.channel, r.cadence])).toEqual([
      ["email", "instant"],
      ["in_app", "instant"],
    ]);
  });

  it("changes on or off, the activity, and the channels in the rows the dispatcher reads", async () => {
    const p = people[0]!;
    const row = async (channel: string) =>
      (await rulesOf(ann, wsId)).find((r) => r.channel === channel && (r.scope as { people?: string[] }).people?.[0] === p);
    // Votes only: the rule no longer names the sponsorship events.
    await inWorkspace(ann, slug, (tx) => saveFollowAlert(tx, p, { on: true, events: ["votes"], channels: ["in_app"] }));
    expect((await row("in_app"))!.eventTypes).toEqual(["vote.recorded"]);
    // Email added: a second rule, for the same person; in Kestrel stays.
    await inWorkspace(ann, slug, (tx) => saveFollowAlert(tx, p, { on: true, events: ["votes"], channels: ["in_app", "email"] }));
    expect((await row("email"))!).toMatchObject({ eventTypes: ["vote.recorded"], paused: false, cadence: "instant" });
    // In Kestrel taken off: its rule keeps no event types, so it matches nothing.
    let saved = await inWorkspace(ann, slug, (tx) =>
      saveFollowAlert(tx, p, { on: true, events: ["sponsorships"], channels: ["email"] }),
    );
    expect(saved).toEqual({ on: true, events: ["sponsorships"], channels: ["email"] });
    expect((await row("in_app"))!.eventTypes).toEqual([]);
    expect((await row("email"))!.eventTypes).toEqual(["bill.introduced", "sponsor.changed"]);
    // Off pauses every rule and keeps the choices for later.
    saved = await inWorkspace(ann, slug, (tx) => saveFollowAlert(tx, p, { on: false, events: ["sponsorships"], channels: ["email"] }));
    expect(saved).toEqual({ on: false, events: ["sponsorships"], channels: ["email"] });
    expect([(await row("in_app"))!.paused, (await row("email"))!.paused]).toEqual([true, true]);
    saved = await inWorkspace(ann, slug, (tx) => saveFollowAlert(tx, p, { ...saved, on: true }));
    expect(saved.on).toBe(true);
    expect((await row("email"))!.paused).toBe(false);
    expect((await row("in_app"))!.paused).toBe(false);
    await expect(
      inWorkspace(ann, slug, (tx) => saveFollowAlert(tx, p, { on: true, events: [], channels: ["email"] })),
    ).rejects.toThrow("Pick at least one");
    const audits = await q<{ n: number }>(
      "select count(*)::int as n from app.audit_log where workspace_id = $1 and actor_id = $2 and action = 'alert_rule.update'",
      [wsId, ann],
    );
    expect(audits[0]!.n).toBeGreaterThanOrEqual(4);
    // The Follow menu reads the same setting.
    const { places } = await followPanel(ann, { kind: "person", target: p });
    expect(places.filter((a) => a.following).map((a) => [a.slug, a.alert && alertLine(a.alert)])).toEqual([[slug, "Sponsorships, by email"]]);
  });

  it("pauses the alert on unfollow, and needs a follow to set one", async () => {
    const p = people[1]!;
    await inWorkspace(ann, slug, (tx) => unfollowPerson(tx, p));
    const mine = (await rulesOf(ann, wsId)).filter((r) => (r.scope as { people?: string[] }).people?.[0] === p);
    expect(mine.length).toBeGreaterThan(0);
    expect(mine.every((r) => r.paused)).toBe(true);
    await expect(
      inWorkspace(ann, slug, (tx) => saveFollowAlert(tx, p, { on: true, events: ["votes"], channels: ["in_app"] })),
    ).rejects.toThrow("Follow them first");
    // Following again turns the earlier choice back on.
    await inWorkspace(ann, slug, (tx) => followPerson(tx, p));
    const back = await inWorkspace(ann, slug, (tx) => followAlert(tx, p));
    expect(back).toMatchObject({ on: true, events: ["votes", "sponsorships"], channels: ["in_app", "email"] });
  });

  it("offers no email on the Free plan, drops it on save after a downgrade, and makes an old daily row instant", async () => {
    const p = people[0]!;
    const emailRow = async () =>
      (await rulesOf(ann, wsId)).find((r) => r.channel === "email" && (r.scope as { people?: string[] }).people?.[0] === p)!;
    await inWorkspace(ann, slug, (tx) => saveFollowAlert(tx, p, { on: true, events: ["votes"], channels: ["in_app", "email"] }));
    // A row written as daily by the first version of K-38 becomes instant when saved.
    await q("update app.alert_rules set cadence = 'daily' where id in (select id from app.alert_rules where user_id = $1 and channel = 'email' and scope->>'follow' = 'true')", [ann]);
    await inWorkspace(ann, slug, (tx) => saveFollowAlert(tx, p, { on: true, events: ["votes"], channels: ["in_app", "email"] }));
    expect((await emailRow()).cadence).toBe("instant");
    // Downgraded to Free (Stripe's webhook): the default and a save leave email out.
    await q("update app.workspaces set plan = 'public' where id = $1", [wsId]);
    try {
      const saved = await inWorkspace(ann, slug, (tx) =>
        saveFollowAlert(tx, p, { on: true, events: ["votes"], channels: ["in_app", "email"] }),
      );
      expect(saved.channels).toEqual(["in_app"]);
      expect((await emailRow()).eventTypes).toEqual([]);
      await expect(
        inWorkspace(ann, slug, (tx) => saveFollowAlert(tx, p, { on: true, events: ["votes"], channels: ["email"] })),
      ).rejects.toThrow("Pick at least one");
      const fresh = await inWorkspace(ann, slug, (tx) => followAlert(tx, people[2]!));
      expect(fresh.channels).toEqual(["in_app"]);
    } finally {
      await q("update app.workspaces set plan = 'advocate' where id = $1", [wsId]);
    }
  });

  it("keeps each user's follow alerts to that user: other members, outsiders, and client guests", async () => {
    const p = people[0]!;
    // Ben sets his own; Ann's rules are untouched and invisible to him.
    await inWorkspace(ben, slug, (tx) => saveFollowAlert(tx, p, { on: true, events: ["votes"], channels: ["in_app"] }));
    const annBefore = await rulesOf(ann, wsId);
    const benSees = await asUser(ben, async (_db, c) => (await c.query<{ user_id: string }>("select user_id from app.alert_rules")).rows);
    expect(benSees.every((r) => r.user_id === ben)).toBe(true);
    expect(benSees.length).toBe(1);
    const changed = await asUser(ben, (_db, c) =>
      c.query("update app.alert_rules set paused_at = now() where user_id = $1", [ann]).then((r) => r.rowCount),
    );
    expect(changed).toBe(0);
    await expect(
      asUser(ben, (_db, c) =>
        c.query(
          `insert into app.alert_rules (workspace_id, user_id, scope, event_types, channel, cadence)
           values ($1, $2, '{"people": [], "follow": true}', '{vote.recorded}', 'in_app', 'instant')`,
          [wsId, ann],
        ),
      ),
    ).rejects.toThrow(/row-level security/);
    expect(await rulesOf(ann, wsId)).toEqual(annBefore);
    // Ben's alert is his alone.
    expect(settingOf(await q("select channel, event_types as \"eventTypes\", paused_at is not null as paused from app.alert_rules where user_id = $1", [ben]))).toEqual({
      on: true,
      events: ["votes"],
      channels: ["in_app"],
    });
    // An outsider sees no rule and cannot enter the workspace.
    const outsider = (await makeUser(t, "Owen")).id;
    expect(await asUser(outsider, async (_db, c) => (await c.query("select 1 from app.alert_rules")).rowCount)).toBe(0);
    await expect(inWorkspace(outsider, slug, (tx) => followAlerts(tx))).rejects.toThrow("workspace");
    // A client guest reads no one's rules, sees no follows, and cannot set a follow alert.
    expect(await asUser(gus, async (_db, c) => (await c.query("select 1 from app.alert_rules")).rowCount)).toBe(0);
    expect(await inWorkspace(gus, slug, (tx) => followAlerts(tx))).toEqual([]);
    expect((await followPanel(gus, { kind: "person", target: p })).places.map((a) => a.alert)).toEqual([null]);
    await expect(
      inWorkspace(gus, slug, (tx) => saveFollowAlert(tx, p, { on: true, events: ["votes"], channels: ["in_app"] })),
    ).rejects.toThrow("Client guests");
    const guestChanged = await asUser(gus, (_db, c) =>
      c.query("update app.alert_rules set event_types = '{}' where workspace_id = $1", [wsId]).then((r) => r.rowCount),
    );
    expect(guestChanged).toBe(0);
  });
});

describe("Menu keys", () => {
  it("never mistakes a workspace whose address is new for the item a first click makes", () => {
    // "new" is a valid address; the synthetic key is not.
    expect(SLUG.test("new")).toBe(true);
    expect(SLUG.test(NEW_KEY)).toBe(false);
    expect(followRoute("new", false)).toEqual({ kind: "unfollow", slug: "new" });
    expect(followRoute("new", true)).toEqual({ kind: "follow", slug: "new" });
    expect(followRoute(NEW_KEY, true)).toEqual({ kind: "first" });
    const list = "0190a1b2-c3d4-7e5f-8a9b-0c1d2e3f4a5b";
    expect(trackRoute(`new/${list}`, false)).toEqual({ kind: "untrack", slug: "new", listId: list });
    expect(trackRoute(newListKey("new"), true)).toEqual({ kind: "first", slug: "new" });
    expect(trackRoute(NEW_KEY, true)).toEqual({ kind: "first", slug: null });
  });
});
