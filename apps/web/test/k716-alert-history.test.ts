// K-716 alert history (decision 0696): every alert a user received in one workspace, newest first,
// one row per event with the channels it went out on and every rule that matched it, paged by
// keyset on the deliveries_history index. Workspace isolation: a user in two workspaces sees only
// this one's alerts; no one sees another member's. Client guest boundary: a guest sees only their
// own alerts and rules, even by direct SQL. Core rows, rules, and deliveries are written as the
// superuser, standing in for the web app and the dispatcher.
import { readFileSync } from "node:fs";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { asUser } from "@/lib/db";
import {
  ALERT_HISTORY_PAGE_SIZE,
  alertHistory,
  alertHistoryCursor,
  alertHistoryRules,
  channelText,
  parseAlertHistoryCursor,
  ruleOf,
  type AlertHistoryQuery,
} from "@/lib/data/alertHistory";
import { addMember, admin, cleanup, inWorkspace, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const t = tag();
const slugs = { a: `hista-${t}`, b: `histb-${t}` };
let core: Core;
let alice: { id: string }, gina: { id: string }, bob: { id: string };
const ws: Record<string, string> = {};
let runId: string;
let listRule: string, billRule: string, emailRule: string, otherWsRule: string, ginaRule: string, bobRule: string;
let events: string[];
let clientA: string;

async function sql<R extends object = Record<string, unknown>>(text: string, params: unknown[] = []): Promise<R[]> {
  const c = await admin();
  try {
    return (await c.query<R>(text, params)).rows;
  } finally {
    await c.end();
  }
}

async function rule(userId: string, wsId: string, scope: object, channel = "in_app", paused = false): Promise<string> {
  const [r] = await sql<{ id: string }>(
    `insert into app.alert_rules (workspace_id, user_id, scope, event_types, channel, cadence, paused_at)
     values ($1, $2, $3::jsonb, '{action.added}', $4, 'instant', case when $5 then now() end) returning id`,
    [wsId, userId, JSON.stringify(scope), channel, paused],
  );
  return r!.id;
}

/** Deliveries for one event, made in one statement as the dispatcher makes them, with their rules. */
async function deliver(
  wsId: string,
  userId: string,
  eventId: string,
  minutesAgo: number,
  channels: { channel: string; rule: string; status?: string; also?: string[] }[],
): Promise<void> {
  const rows = await sql<{ id: string; channel: string }>(
    `insert into app.deliveries (workspace_id, rule_id, user_id, event_id, channel, status, created_at)
     select $1, x.rule_id, $2, $3, x.channel, x.status, now() - make_interval(mins => $4)
       from unnest($5::uuid[], $6::text[], $7::text[]) as x(rule_id, channel, status)
     returning id::text, channel`,
    [
      wsId,
      userId,
      eventId,
      minutesAgo,
      channels.map((c) => c.rule),
      channels.map((c) => c.channel),
      channels.map((c) => c.status ?? "sent"),
    ],
  );
  for (const r of rows) {
    const c = channels.find((x) => x.channel === r.channel)!;
    for (const rid of [c.rule, ...(c.also ?? [])]) {
      await sql(
        `insert into app.delivery_rules (delivery_id, rule_id, workspace_id, user_id) values ($1, $2, $3, $4)`,
        [r.id, rid, wsId, userId],
      );
    }
  }
}

const q = (over: Partial<AlertHistoryQuery> = {}): AlertHistoryQuery => ({ before: null, ruleId: null, billId: null, ...over });

beforeAll(async () => {
  core = await makeCore(t);
  alice = await makeUser(t, "Alma");
  gina = await makeUser(t, "Gwen");
  bob = await makeUser(t, "Boaz");
  ws.a = await makeWorkspace(alice.id, slugs.a, "Alma firm");
  ws.b = await makeWorkspace(alice.id, slugs.b, "Alma coalition");
  await addMember(bob.id, ws.a, "editor");
  const [c] = await sql<{ id: string }>("insert into app.clients (workspace_id, name) values ($1, 'Nurses') returning id", [ws.a]);
  clientA = c!.id;
  await addMember(gina.id, ws.a, "guest", clientA);
  await sql("insert into app.watchlists (workspace_id, name, created_by) values ($1, 'Housing', $2)", [ws.a, alice.id]);
  const [list] = await sql<{ id: string }>("select id from app.watchlists where workspace_id = $1", [ws.a]);
  // Gina's client tracks bill 1: a guest reads only alerts on their client's open lists (K-975).
  await sql(
    `with l as (insert into app.watchlists (workspace_id, name, client_id, created_by) values ($1, 'Nurses bills', $2, $3) returning id)
     insert into app.watchlist_items (workspace_id, watchlist_id, bill_id, client_id, added_by) select $1, l.id, $4, $2, $3 from l`,
    [ws.a, clientA, alice.id, core.bills[0]!.id],
  );
  const [run] = await sql<{ id: string }>(
    `insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)
     values ('k716-history-test', $1, 'live', 'succeeded', 'test') returning id`,
    [core.jurisdictionId],
  );
  runId = run!.id;
  listRule = await rule(alice.id, ws.a, { watchlists: [list!.id] });
  billRule = await rule(alice.id, ws.a, { bills: [core.bills[0]!.id] }, "in_app", true);
  emailRule = await rule(alice.id, ws.a, { filter: { key: "00000000-0000-7000-8000-000000000001", said: "rent control", q: "rent" } }, "email");
  otherWsRule = await rule(alice.id, ws.b, { bills: [core.bills[0]!.id] });
  ginaRule = await rule(gina.id, ws.a, { client: [clientA] });
  bobRule = await rule(bob.id, ws.a, { bills: [core.bills[1]!.id] });

  // 30 events on bill 1, 2 on bill 2.
  const keys = await sql<{ id: string }>(
    `insert into core.event_keys (bill_id, type, dedupe_key)
     select case when g > 30 then $2::uuid else $1::uuid end, 'action.added', $3 || g
       from generate_series(1, 32) g order by g returning id::text`,
    [core.bills[0]!.id, core.bills[1]!.id, `hist-${t}-`],
  );
  events = keys.map((k) => k.id);
  await sql(
    `insert into core.bill_events (event_id, bill_id, type, occurred_on, detected_at, payload, run_id)
     select k.id, k.bill_id, 'action.added', '2027-02-20', now(), '{"description": "Third reading, passed."}', $2
       from core.event_keys k where k.id = any($1::bigint[])`,
    [events, runId],
  );
  // Alice in the firm: the newest event went out in the bell (two rules matched) and by email.
  await deliver(ws.a, alice.id, events[0]!, 0, [
    { channel: "in_app", rule: listRule, also: [billRule] },
    { channel: "email", rule: emailRule, status: "failed" },
  ]);
  // 29 more, one a minute, in the bell only.
  for (let i = 1; i < 30; i++) await deliver(ws.a, alice.id, events[i]!, i, [{ channel: "in_app", rule: listRule }]);
  // One on bill 2 in the coalition, which the firm's history never shows.
  await deliver(ws.b, alice.id, events[30]!, 0, [{ channel: "in_app", rule: otherWsRule }]);
  // Gina (client guest) and Bob (editor) in the firm.
  await deliver(ws.a, gina.id, events[1]!, 1, [{ channel: "in_app", rule: ginaRule }]);
  await deliver(ws.a, bob.id, events[31]!, 0, [{ channel: "in_app", rule: bobRule }]);
}, 60_000);

afterAll(async () => {
  await sql("delete from core.bill_events where run_id = $1", [runId]);
  await cleanup(t);
  await sql("delete from ingest.runs where id = $1", [runId]);
}, 60_000);

describe("the list", () => {
  it("shows one row per event, newest first, with its channels and every matching rule", async () => {
    const rows = await inWorkspace(alice.id, slugs.a, (tx) => alertHistory(tx, q()), { readOnly: true });
    expect(rows).toHaveLength(ALERT_HISTORY_PAGE_SIZE + 1);
    const first = rows[0]!;
    expect(first).toMatchObject({ eventId: events[0], identifier: "HB 1", text: "Third reading, passed.", actedOn: "2027-02-20" });
    expect(first.channels.map(channelText).sort()).toEqual(["Email, failed", "In Kestrel"]);
    expect(first.rules.map((r) => [r.kind, r.state]).sort()).toEqual([
      ["Bill alert", "off"],
      ["List alert", "on"],
      ["Topic alert", "on"],
    ]);
    expect(first.rules.find((r) => r.kind === "List alert")).toMatchObject({ name: "Housing", href: `/w/${slugs.a}/settings/alerts#lists` });
    expect(first.rules.find((r) => r.kind === "Topic alert")!.name).toBe("“rent control”");
    expect(rows.slice(1).every((r) => r.rules.length === 1 && r.channels.length === 1)).toBe(true);
  });

  it("pages by keyset with no row twice and none skipped", async () => {
    const seen: string[] = [];
    let before = null as AlertHistoryQuery["before"];
    for (let page = 0; page < 5; page++) {
      const rows = await inWorkspace(alice.id, slugs.a, (tx) => alertHistory(tx, q({ before })), { readOnly: true });
      const shown = rows.slice(0, ALERT_HISTORY_PAGE_SIZE);
      seen.push(...shown.map((r) => r.eventId));
      if (rows.length <= ALERT_HISTORY_PAGE_SIZE) break;
      before = parseAlertHistoryCursor(alertHistoryCursor(shown[shown.length - 1]!));
    }
    expect(seen).toEqual(events.slice(0, 30));
  });

  it("filters by rule and by bill", async () => {
    const byRule = await inWorkspace(alice.id, slugs.a, (tx) => alertHistory(tx, q({ ruleId: billRule })), { readOnly: true });
    expect(byRule.map((r) => r.eventId)).toEqual([events[0]]);
    const byBill = await inWorkspace(alice.id, slugs.a, (tx) => alertHistory(tx, q({ billId: core.bills[1]!.id })), { readOnly: true });
    expect(byBill).toEqual([]);
    const rules = await inWorkspace(alice.id, slugs.a, (tx) => alertHistoryRules(tx), { readOnly: true });
    expect(rules.map((r) => r.id).sort()).toEqual([listRule, billRule, emailRule].sort());
  });

  it("reads one index range for a page", async () => {
    const c = await admin();
    try {
      await c.query("begin");
      await c.query("set local enable_seqscan = off");
      // On a few test rows, sorting them can look cheaper than reading the index in order. Without
      // the index the plan still sorts, and this test still fails.
      await c.query("set local enable_sort = off");
      const plan = await c.query<{ "QUERY PLAN": string }>(
        `explain select d.event_id from app.deliveries d
          where d.user_id = $1 and d.workspace_id = $2
            and (d.created_at, d.event_id) < (now(), 9223372036854775807)
          group by d.created_at, d.event_id order by d.created_at desc, d.event_id desc limit 26`,
        [alice.id, ws.a],
      );
      await c.query("rollback");
      expect(plan.rows.map((r) => r["QUERY PLAN"]).join("\n")).toContain("deliveries_history");
    } finally {
      await c.end();
    }
  });
});

describe("workspace isolation", () => {
  it("shows only this workspace's alerts to a user in two workspaces", async () => {
    const coalition = await inWorkspace(alice.id, slugs.b, (tx) => alertHistory(tx, q()), { readOnly: true });
    expect(coalition.map((r) => r.eventId)).toEqual([events[30]]);
    expect(coalition[0]!.rules.map((r) => r.id)).toEqual([otherWsRule]);
  });

  it("never shows another member's alerts or rules", async () => {
    const mine = await inWorkspace(bob.id, slugs.a, (tx) => alertHistory(tx, q()), { readOnly: true });
    expect(mine.map((r) => r.eventId)).toEqual([events[31]]);
    // A rule filter naming someone else's rule finds nothing.
    const theirs = await inWorkspace(bob.id, slugs.a, (tx) => alertHistory(tx, q({ ruleId: listRule })), { readOnly: true });
    expect(theirs).toEqual([]);
  });
});

describe("client guest boundary", () => {
  it("shows a guest only their own alerts and rules", async () => {
    const rows = await inWorkspace(gina.id, slugs.a, (tx) => alertHistory(tx, q()), { readOnly: true });
    expect(rows.map((r) => r.eventId)).toEqual([events[1]]);
    expect(rows[0]!.rules).toEqual([expect.objectContaining({ id: ginaRule, kind: "Client alert", name: "Nurses" })]);
  });

  it("keeps other members' deliveries and matched rules out of direct SQL", async () => {
    const seen = await asUser(
      gina.id,
      async (_db, c) => ({
        deliveries: (await c.query("select 1 from app.deliveries where workspace_id = $1 and user_id <> $2", [ws.a, gina.id])).rowCount,
        rules: (await c.query("select 1 from app.delivery_rules where workspace_id = $1 and user_id <> $2", [ws.a, gina.id])).rowCount,
      }),
      { readOnly: true },
    );
    expect(seen).toEqual({ deliveries: 0, rules: 0 });
  });
});

describe("words", () => {
  it("names each kind of rule and its setting's place", () => {
    const names = new Map([["11111111-1111-1111-1111-111111111111", "Housing"]]);
    const base = { id: "r", channel: "in_app", paused: false, removed: false, slackChannel: null };
    expect(ruleOf({ ...base, scope: { jurisdictions: ["ocd-jurisdiction/country:us/state:wa/government", "us"] } }, names, "f")).toMatchObject({
      kind: "Legislature alert",
      name: "WA, US",
    });
    expect(
      ruleOf({ ...base, channel: "slack", slackChannel: "leg", scope: { watchlists: ["11111111-1111-1111-1111-111111111111"] } }, names, "f"),
    ).toMatchObject({ kind: "Slack alert", name: "#leg: Housing", href: "/w/f/settings/slack" });
    expect(ruleOf({ ...base, removed: true, scope: { people: ["x"], follow: true } }, names, "f")).toMatchObject({
      kind: "Followed legislator",
      state: "removed",
      href: "/w/f/settings/alerts#people",
    });
    expect(parseAlertHistoryCursor("1796789101622000_42")).toEqual({ us: "1796789101622000", eventId: "42" });
    expect(parseAlertHistoryCursor("2026-12-01_42")).toBeNull();
  });
});

describe("the sidebar", () => {
  it("reaches Alert history from the sidebar's one Alerts row, for every member (K-1063)", () => {
    const layout = readFileSync(new URL("../app/w/[ws]/layout.tsx", import.meta.url), "utf8");
    // The row is outside every role check, and is marked on the history page too.
    expect(layout).toMatch(/<NavLink className="item" href=\{`\$\{base\}\/settings\/alerts`\} also=\{`\$\{base\}\/alerts`\}>\s*<span>Alerts<\/span>/);
    const row = layout.indexOf("<span>Alerts</span>");
    expect(layout.slice(layout.indexOf('<div className="group">Manage</div>'), row)).not.toMatch(/canManage|role/);
    const page = readFileSync(new URL("../app/w/[ws]/settings/alerts/page.tsx", import.meta.url), "utf8");
    expect(page).toContain("<Link href={`/w/${ws.slug}/alerts`}>Alert history</Link>");
  });
});
