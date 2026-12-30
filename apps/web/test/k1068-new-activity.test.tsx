// K-1068 (decision 0932): the page of new activity lists exactly the actions the "new since you last
// looked" count counts, for every tracked bill, one list, and one client; paged with none skipped;
// never another workspace's or, for a client guest, another client's. Unread alerts are the alerts
// the bell holds unread. Core rows are written as the superuser, standing in for the normalizer.
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { SeenBar } from "@/components/SeenBar";
import { activity, type ActivityFilter } from "@/lib/data/activity";
import { alertHistory, unreadAlerts } from "@/lib/data/alertHistory";
import { createList } from "@/lib/data/lists";
import { billNews, markSeen, newHref, newSummary } from "@/lib/data/seen";
import { trackBill } from "@/lib/data/track";
import { keysetPage } from "@/lib/paging";
import { addMember, admin, cleanup, inWorkspace, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

vi.mock("@/lib/actions/track", () => ({ markSeenAction: async () => undefined }));

const t = tag();
const slugs = { a: `new-${t}`, b: `new2-${t}` };
let core: Core;
let alice: { id: string }, gina: { id: string }, bob: { id: string };
let wsA: string, clientA: string, clientB: string, listA: string, listB: string, runId: string;
const events: Record<string, string> = {};

async function sql<R extends object = Record<string, unknown>>(text: string, params: unknown[] = []): Promise<R[]> {
  const c = await admin();
  try {
    return (await c.query<R>(text, params)).rows;
  } finally {
    await c.end();
  }
}
/** An action seen `hours` from now (negative is before). */
async function act(name: string, billId: string, hours: number): Promise<void> {
  const [k] = await sql<{ id: string }>("insert into core.event_keys (bill_id, type, dedupe_key) values ($1, 'action.added', $2) returning id", [billId, `${t}-${name}`]);
  events[name] = k!.id;
  await sql(
    `insert into core.bill_events (event_id, bill_id, type, occurred_on, detected_at, payload, run_id)
     values ($1, $2, 'action.added', current_date, now() + make_interval(mins => $3), $4, $5)`,
    [k!.id, billId, Math.round(hours * 60), JSON.stringify({ description: `Did ${name}` }), runId],
  );
}
const names = (ids: string[]) => ids.map((id) => Object.keys(events).find((n) => events[n] === id)).sort();
const fresh = (user: string, slug: string, filter: ActivityFilter = {}) =>
  inWorkspace(user, slug, (tx) => activity(tx, 100, null, { ...filter, onlyNew: true }), { readOnly: true }).then((r) => names(r.map((e) => e.eventId)));
const count = (user: string, slug: string) =>
  inWorkspace(user, slug, async (tx) => {
    const news = await billNews(tx);
    return newSummary([...news.keys()], news).events;
  }, { readOnly: true });

beforeAll(async () => {
  core = await makeCore(t);
  [alice, gina, bob] = [await makeUser(t, "Nadia"), await makeUser(t, "Noel"), await makeUser(t, "Nils")];
  wsA = await makeWorkspace(alice.id, slugs.a, "Nadia firm");
  await makeWorkspace(bob.id, slugs.b, "Nils firm");
  [clientA, clientB] = (await sql<{ id: string }>("insert into app.clients (workspace_id, name) values ($1, 'Nurses'), ($1, 'Ports') returning id", [wsA])).map((r) => r.id) as [string, string];
  await addMember(gina.id, wsA, "guest", clientA);
  listA = await inWorkspace(alice.id, slugs.a, (tx) => createList(tx, "Care", clientA));
  listB = await inWorkspace(alice.id, slugs.a, (tx) => createList(tx, "Harbor", clientB));
  await inWorkspace(alice.id, slugs.a, (tx) => trackBill(tx, listA, core.bills[0]!.id));
  await inWorkspace(alice.id, slugs.a, (tx) => trackBill(tx, listB, core.bills[1]!.id));
  // Tracked and joined a day ago, so an action of two days ago is old and one of an hour ago is new.
  await sql("update app.watchlist_items set added_at = now() - interval '1 day' where workspace_id = $1", [wsA]);
  await sql("update app.memberships set joined_at = now() - interval '1 day' where workspace_id = $1", [wsA]);
  const [run] = await sql<{ id: string }>(
    "insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version) values ('k1068-test', $1, 'live', 'succeeded', 'test') returning id",
    [core.jurisdictionId],
  );
  runId = run!.id;
  await act("old", core.bills[0]!.id, -48);
  for (const [i, n] of ["one", "two", "three"].entries()) await act(n, core.bills[0]!.id, -3 + i * 0.5);
  await act("port", core.bills[1]!.id, -1);
}, 30_000);

afterAll(async () => {
  await sql("delete from app.deliveries where workspace_id = $1", [wsA]);
  await sql("delete from core.bill_events where run_id = $1", [runId]);
  await cleanup(t);
  await sql("delete from ingest.runs where id = $1", [runId]);
}, 30_000);

describe("the new actions", () => {
  it("are the ones the count counts, and no older one", async () => {
    expect(await fresh(alice.id, slugs.a)).toEqual(["one", "port", "three", "two"]);
    expect(await count(alice.id, slugs.a)).toBe(4);
  });

  it("narrow to one list and to one client", async () => {
    expect(await fresh(alice.id, slugs.a, { watchlistId: listA })).toEqual(["one", "three", "two"]);
    expect(await fresh(alice.id, slugs.a, { clientId: clientB })).toEqual(["port"]);
  });

  it("page by keyset with none skipped and none twice", async () => {
    const seen: string[] = [];
    for (let before: string | null = null, i = 0; i < 9; i++) {
      const page = keysetPage(await inWorkspace(alice.id, slugs.a, (tx) => activity(tx, 2, before, { onlyNew: true })), 1);
      seen.push(...page.rows.map((r) => r.eventId));
      if (!page.more) break;
      before = page.rows.at(-1)!.eventId;
    }
    expect(names(seen)).toEqual(["one", "port", "three", "two"]);
  });

  it("show a client guest only their own client's, and another workspace none", async () => {
    expect(await fresh(gina.id, slugs.a)).toEqual(["one", "three", "two"]);
    expect(await fresh(bob.id, slugs.b)).toEqual([]);
  });

  it("leave the page, and the count, once a list is marked as seen", async () => {
    await inWorkspace(alice.id, slugs.a, (tx) => markSeen(tx, "list", listA));
    expect(await fresh(alice.id, slugs.a)).toEqual(["port"]);
    expect(await count(alice.id, slugs.a)).toBe(1);
  });
});

describe("the unread alerts", () => {
  it("are the ones the bell holds unread in this workspace, whatever channels each went out on", async () => {
    const [rule] = await sql<{ id: string }>(
      `insert into app.alert_rules (workspace_id, user_id, scope, event_types, channel, cadence)
       values ($1, $2, $3::jsonb, '{action.added}', 'in_app', 'instant') returning id`,
      [wsA, alice.id, JSON.stringify({ watchlists: [listA] })],
    );
    const send = (name: string, channel: string, read: boolean) =>
      sql(
        `insert into app.deliveries (workspace_id, rule_id, user_id, event_id, channel, status, read_at)
         values ($1, $2, $3, $4, $5, 'sent', case when $6 then now() end)`,
        [wsA, rule!.id, alice.id, events[name], channel, read],
      );
    await send("one", "in_app", true);
    await send("two", "in_app", false);
    await send("three", "email", false);
    const read = (unread: boolean) => inWorkspace(alice.id, slugs.a, (tx) => alertHistory(tx, { before: null, ruleId: null, billId: null, unread }), { readOnly: true });
    expect(names((await read(true)).map((r) => r.eventId))).toEqual(["two"]);
    expect((await read(true))[0]!.text).toContain("Did two");
    expect(names((await read(false)).map((r) => r.eventId))).toEqual(["one", "three", "two"]);
    expect(await inWorkspace(alice.id, slugs.a, (tx) => unreadAlerts(tx), { readOnly: true })).toBe(1);
    expect(await inWorkspace(bob.id, slugs.b, (tx) => unreadAlerts(tx), { readOnly: true })).toBe(0);
  });
});

describe("the way there", () => {
  const bar = (over: object = {}) => renderToStaticMarkup(<SeenBar slug="acme" kind="list" targetId="l1" back="/w/acme" bills={null} events={48} {...over} />);
  it("is beside the count, for the folder on screen", () => {
    expect(bar()).toContain('href="/w/acme/new?list=l1">See what is new</a>');
    expect(newHref("acme", "workspace", "w1")).toBe("/w/acme/new");
    expect(newHref("acme", "client", "c1")).toBe("/w/acme/new?client=c1");
  });
  it("is not on the page itself, nor on Followed legislators, whose feed is the list", () => {
    expect(bar({ listed: true })).not.toContain("See what is new");
    expect(bar({ kind: "people" })).not.toContain("See what is new");
  });
});
