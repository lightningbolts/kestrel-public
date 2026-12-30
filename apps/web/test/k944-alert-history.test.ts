// K-944 (decision 0845): alert history lists rule and organization alerts beside bill alerts, in
// one time order with one keyset, as kestrel_web under row-level security. Workspace isolation: a
// user in two workspaces sees only this one's. Client guest boundary: a guest sees only their own
// alerts about rulemakings on their own client's list. Deliveries are written as the superuser,
// standing in for the dispatcher.
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  alertHistory,
  alertHistoryCursor,
  alertHistoryRules,
  parseAlertHistoryCursor,
  type AlertHistoryQuery,
} from "@/lib/data/alertHistory";
import { addMember, admin, cleanup, inWorkspace, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const t = tag();
const slugs = { a: `ruleh-${t}`, b: `ruleh2-${t}` };
let core: Core;
let alice: { id: string }, gina: { id: string }, bob: { id: string };
const ws: Record<string, string> = {};
const orgs = { acme: "", other: "" };
let runId: string;
let billEvent: string, secondBillEvent: string, billRule: string;

async function sql<R extends object = Record<string, unknown>>(text: string, params: unknown[] = []): Promise<R[]> {
  const c = await admin();
  try {
    return (await c.query<R>(text, params)).rows;
  } finally {
    await c.end();
  }
}

async function rule(userId: string, wsId: string, scope: object, channel = "in_app"): Promise<string> {
  const [r] = await sql<{ id: string }>(
    `insert into app.alert_rules (workspace_id, user_id, scope, event_types, channel, cadence)
     values ($1, $2, $3::jsonb, '{org.filing}', $4, 'instant') returning id`,
    [wsId, userId, JSON.stringify(scope), channel],
  );
  return r!.id;
}

/** A rule or organization delivery `minutes` before the fixed instant the bill alerts use. */
async function deliver(
  wsId: string,
  userId: string,
  ruleId: string,
  eventId: number,
  minutes: number,
  title: string,
  channel = "in_app",
  source = "follow",
): Promise<void> {
  await sql(
    `insert into app.rule_deliveries (workspace_id, rule_id, user_id, source, event_id, channel, title, detail, types, path, status, created_at)
     values ($1, $2, $3, $4, $5, $6, $7, 'New lobbying filing', '{org.filing}', '/lobbying/orgs/x', 'sent',
             timestamptz '2027-03-01T12:00:00Z' - make_interval(mins => $8))`,
    [wsId, ruleId, userId, source, eventId, channel, title, minutes],
  );
}

const q = (over: Partial<AlertHistoryQuery> = {}): AlertHistoryQuery => ({ before: null, ruleId: null, billId: null, ...over });
const read = (over: Partial<AlertHistoryQuery> = {}, user = alice.id, slug = slugs.a) =>
  inWorkspace(user, slug, (tx) => alertHistory(tx, q(over)), { readOnly: true });
const name = (r: { stream: string; eventId: string; identifier: string }) =>
  r.stream ? `${r.identifier}#${r.stream}${r.eventId}` : r.identifier;

let orgRule: string, orgEmailRule: string;

beforeAll(async () => {
  core = await makeCore(t);
  alice = await makeUser(t, "Alma");
  gina = await makeUser(t, "Gwen");
  bob = await makeUser(t, "Boaz");
  ws.a = await makeWorkspace(alice.id, slugs.a, "Alma firm");
  ws.b = await makeWorkspace(alice.id, slugs.b, "Alma coalition");
  await addMember(bob.id, ws.a, "editor");
  const [client] = await sql<{ id: string }>("insert into app.clients (workspace_id, name) values ($1, 'Nurses') returning id", [ws.a]);
  const [second] = await sql<{ id: string }>("insert into app.clients (workspace_id, name) values ($1, 'Ports') returning id", [ws.a]);
  await addMember(gina.id, ws.a, "guest", client!.id);
  for (const key of ["acme", "other"] as const) {
    const [o] = await sql<{ id: string }>("insert into core.orgs (name, normalized_name) values ($1, $2) returning id", [
      `${key} ${t}`,
      `${key} ${t}`,
    ]);
    orgs[key] = o!.id;
  }

  const [run] = await sql<{ id: string }>(
    `insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)
     values ('k944-history-test', $1, 'live', 'succeeded', 'test') returning id`,
    [core.jurisdictionId],
  );
  runId = run!.id;
  const keys = await sql<{ id: string }>(
    `insert into core.event_keys (bill_id, type, dedupe_key)
     select b, 'action.added', $3 || n from (values ($1::uuid, 1), ($2::uuid, 2)) v(b, n) order by n returning id::text`,
    [core.bills[0]!.id, core.bills[1]!.id, `rh-${t}-`],
  );
  [billEvent, secondBillEvent] = keys.map((k) => k.id) as [string, string];
  await sql(
    `insert into core.bill_events (event_id, bill_id, type, occurred_on, detected_at, payload, run_id)
     select k.id, k.bill_id, 'action.added', '2027-03-01', now(), '{"description": "Passed."}', $2
       from core.event_keys k where k.id = any($1::bigint[])`,
    [[billEvent, secondBillEvent], runId],
  );
  billRule = await rule(alice.id, ws.a, { bills: [core.bills[0]!.id] });
  // Bill alerts at 0 and 3 minutes before the instant.
  for (const [event, minutes] of [[billEvent, 0], [secondBillEvent, 3]] as const) {
    await sql(
      `insert into app.deliveries (workspace_id, rule_id, user_id, event_id, channel, status, created_at)
       values ($1, $2, $3, $4, 'in_app', 'sent', timestamptz '2027-03-01T12:00:00Z' - make_interval(mins => $5))`,
      [ws.a, billRule, alice.id, event, minutes],
    );
  }

  const acme = { rule_kind: "org", rule_target: orgs.acme };
  orgRule = await rule(alice.id, ws.a, acme);
  orgEmailRule = await rule(alice.id, ws.a, acme, "email");
  // Two events at the bill's own instant (one of them on two channels), then 1 and 5 minutes on.
  await deliver(ws.a, alice.id, orgRule, 7, 0, `acme ${t}`);
  await deliver(ws.a, alice.id, orgEmailRule, 7, 0, `acme ${t}`, "email");
  await deliver(ws.a, alice.id, orgRule, 8, 0, `acme ${t}`);
  await deliver(ws.a, alice.id, orgRule, 9, 1, "WSR 27-01-010: Water rights", "in_app", "rule");
  await deliver(ws.a, alice.id, orgRule, 10, 5, `acme ${t}`);
  // The other workspace, another member, and the guest.
  await deliver(ws.b, alice.id, await rule(alice.id, ws.b, acme), 20, 0, "coalition only");
  await deliver(ws.a, bob.id, await rule(bob.id, ws.a, acme), 30, 0, "Boaz only");

  // Gwen: one rulemaking on their client's list, one on another client's, and an old org alert.
  for (const [doc, clientId] of [["mine", client!.id], ["theirs", second!.id]] as const) {
    const [list] = await sql<{ id: string }>(
      "insert into app.watchlists (workspace_id, name, client_id, created_by) values ($1, $2, $3, $4) returning id",
      [ws.a, doc, clientId, alice.id],
    );
    const target = `${core.jurisdictionId}|${doc}`;
    await sql(
      "insert into app.watchlist_rules (workspace_id, watchlist_id, target, client_id, added_by) values ($1, $2, $3, $4, $5)",
      [ws.a, list!.id, target, clientId, alice.id],
    );
    const r = await rule(gina.id, ws.a, { rule_kind: "rulemaking", rule_target: target });
    await deliver(ws.a, gina.id, r, doc === "mine" ? 40 : 41, 0, doc, "in_app", "rule");
  }
  await deliver(ws.a, gina.id, await rule(gina.id, ws.a, acme), 42, 0, "org for a guest");
}, 60_000);

afterAll(async () => {
  await sql("delete from core.bill_events where run_id = $1", [runId]);
  await cleanup(t);
  await sql("delete from ingest.runs where id = $1", [runId]);
  await sql("delete from core.orgs where id = any($1::uuid[])", [[orgs.acme, orgs.other]]);
}, 60_000);

const all = () => [`acme ${t}#follow8`, `acme ${t}#follow7`, "HB 1", "WSR 27-01-010#rule9", "HB 2", `acme ${t}#follow10`];

describe("one list", () => {
  it("merges rule and organization alerts with bill alerts in time order", async () => {
    const rows = await read();
    expect(rows.map(name)).toEqual(all());
    expect(rows[1]).toMatchObject({ billId: "", href: "/lobbying/orgs/x", text: "New lobbying filing" });
    expect(rows[1]!.channels.map((c) => c.channel)).toEqual(["email", "in_app"]);
    // Two channels, one followed thing: it is named once, by its own page's name.
    expect(rows[1]!.rules).toEqual([expect.objectContaining({ kind: "Organization alert", name: `acme ${t}` })]);
    expect(rows[3]).toMatchObject({ identifier: "WSR 27-01-010", title: "Water rights" });
  });

  it("pages by one keyset with no row twice and none skipped", async () => {
    for (const size of [1, 2, 3]) {
      const seen: string[] = [];
      let before: AlertHistoryQuery["before"] = null;
      for (let page = 0; page < 10; page++) {
        const rows = await read({ before, limit: size + 1 });
        const shown = rows.slice(0, size);
        seen.push(...shown.map(name));
        if (rows.length <= size) break;
        before = parseAlertHistoryCursor(alertHistoryCursor(shown[shown.length - 1]!));
      }
      expect(seen).toEqual(all());
    }
  });

  it("filters by either channel's setting, and a bill filter keeps bills only", async () => {
    const byOrg = await read({ ruleId: orgEmailRule });
    expect(byOrg.map(name)).toEqual(all().filter((n) => n.includes("#")));
    expect((await read({ ruleId: billRule })).map(name)).toEqual(["HB 1", "HB 2"]);
    expect((await read({ billId: core.bills[0]!.id })).map(name)).toEqual(["HB 1"]);
    const menu = await inWorkspace(alice.id, slugs.a, (tx) => alertHistoryRules(tx), { readOnly: true });
    expect(menu.map((r) => r.id).sort()).toEqual([orgRule, orgEmailRule].sort());
  });

  it("reads a page of rule alerts from its own index", async () => {
    const c = await admin();
    try {
      await c.query("begin");
      await c.query("set local enable_seqscan = off");
      const plan = await c.query<{ "QUERY PLAN": string }>(
        `explain select d.event_id from app.rule_deliveries d
          where d.user_id = $1 and d.workspace_id = $2
          group by d.created_at, d.source, d.event_id
          order by d.created_at desc, d.source desc, d.event_id desc limit 26`,
        [alice.id, ws.a],
      );
      await c.query("rollback");
      expect(plan.rows.map((r) => r["QUERY PLAN"]).join("\n")).toContain("rule_deliveries_history");
    } finally {
      await c.end();
    }
  });
});

describe("boundaries", () => {
  it("shows only this workspace's and this member's alerts", async () => {
    expect((await read({}, alice.id, slugs.b)).map(name)).toEqual(["coalition only#follow20"]);
    expect((await read({}, bob.id)).map(name)).toEqual(["Boaz only#follow30"]);
    expect(await read({ ruleId: orgRule }, bob.id)).toEqual([]);
  });

  it("shows a client guest only alerts about their own client's rulemakings", async () => {
    expect((await read({}, gina.id)).map(name)).toEqual(["mine#rule40"]);
  });
});
