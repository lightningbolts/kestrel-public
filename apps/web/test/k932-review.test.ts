// K-932: defects found reviewing merged pull requests, against the database.
// - Mark reviewed refuses when a newer version arrived than the page showed.
// - A stale untrack never deletes an item tracked again after its check.
// - A reinvited client guest sees no delivery failures on bills they cannot read.
// - Two admins acknowledging one conflict write one audit row.
// - Coverage reads its alert settings in a fixed number of queries.
// - The coverage page reads no more rows however many rules are paused.
// - A first paste with no list named on the form never goes to a client's list.
import type { ReactElement, ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { inWorkspace, type WorkspaceTx } from "@/lib/db";
import { listAlerts, billAlerts, saveBillAlert } from "@/lib/data/billAlerts";
import { conflicts, acknowledgeConflict } from "@/lib/data/conflicts";
import { followAlerts, saveFollowAlert } from "@/lib/data/followAlerts";
import { addBills, createList } from "@/lib/data/lists";
import { addClient } from "@/lib/data/members";
import { markReviewed, positionStamp, readFields, setPosition } from "@/lib/data/positions";
import { saveTopicAlert, setTopicAlertOn, topicAlerts } from "@/lib/data/topicAlerts";
import { untrackBill } from "@/lib/data/track";
import { deliveryIssues } from "@/lib/data/triage";
import { pausedRows } from "@/components/AlertCoverage";
import { addMember, admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const session = vi.hoisted(() => ({ user: "" }));
vi.mock("@/lib/auth", async (orig) => ({
  ...(await orig<object>()),
  currentUserId: async () => session.user,
  requireUserId: async () => session.user,
  verifiedAccount: async () => null,
}));
vi.mock("next/cache", async (orig) => ({ ...(await orig<object>()), revalidatePath: () => undefined }));
vi.mock("next/headers", () => ({
  headers: async () => new Headers(),
  cookies: async () => ({ get: () => undefined, getAll: () => [], has: () => false }),
}));
vi.mock("next/navigation", async (orig) => ({
  ...(await orig<object>()),
  useRouter: () => ({ push: () => {}, replace: () => {}, refresh: () => {}, prefetch: () => {} }),
  usePathname: () => "/w",
  useSearchParams: () => new URLSearchParams(),
  useSelectedLayoutSegment: () => null,
}));
vi.mock("next/link", async () => {
  const { createElement: h } = await import("react");
  return {
    default: ({ href, children }: { href: string; children: ReactNode }) => h("a", { href }, children),
    useLinkStatus: () => ({ pending: false }),
  };
});

const t = tag();
const slug = `k932-${t}`;
let core: Core;
let owner: { id: string };
let second: { id: string };
let guest: { id: string };
let wsId: string;
let acme: string;
let firm: string;
let bill: string;
let people: string[] = [];

const fields = (grade: string) => readFields({ grade })!;
const asOwner = <T>(fn: (tx: WorkspaceTx) => Promise<T>) => inWorkspace(owner.id, slug, fn);

async function sql<T extends object>(text: string, params: unknown[] = []): Promise<T[]> {
  const c = await admin();
  try {
    return (await c.query(text, params)).rows as T[];
  } finally {
    await c.end();
  }
}

beforeAll(async () => {
  core = await makeCore(t);
  bill = core.bills[0]!.id;
  owner = await makeUser(t, "Owen");
  second = await makeUser(t, "Ada");
  guest = await makeUser(t, "Gail");
  wsId = await makeWorkspace(owner.id, slug, "K-932 firm");
  await addMember(second.id, wsId, "admin");
  await asOwner(async (tx) => {
    acme = await addClient(tx, "Acme Health");
    firm = await createList(tx, "Firm bills", null);
    await addBills(tx, firm, core.jurisdictionId, "HB 1");
  });
});

afterAll(async () => {
  await cleanup(t);
  await sql("delete from core.people where id = any($1::uuid[])", [people]);
});

describe("Mark reviewed and the version on screen", () => {
  it("refuses when a newer version arrived, and accepts the one shown", async () => {
    const version = async (ordinal: number) =>
      (
        await sql<{ id: string }>(
          `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url)
           values ($1, $2, 'Substitute', $3, 'https://example.test/k932.pdf') returning id`,
          [bill, `k932-${t}-${ordinal}`, ordinal],
        )
      )[0]!.id;
    await version(901);
    expect(await asOwner((tx) => setPosition(tx, bill, null, fields("support")))).toBe("saved");
    const seen = await version(902);
    const stamp = (await asOwner((tx) => positionStamp(tx, bill, null))).setAt!;
    const newest = await version(903);
    const reviewed = async () =>
      (await sql<{ v: string }>("select bill_version_id as v from app.positions where workspace_id = $1", [wsId]))[0]!.v;
    const before = await reviewed();
    expect(await asOwner((tx) => markReviewed(tx, bill, null, stamp, seen))).toBe("new_version");
    expect(await reviewed()).toBe(before);
    expect(await asOwner((tx) => markReviewed(tx, bill, null, stamp, newest))).toBe(true);
    expect(await reviewed()).toBe(newest);
  });
});

describe("a stale untrack", () => {
  it("leaves an item and its position that arrived after its check found none", async () => {
    const list = await asOwner((tx) => createList(tx, "Race", null));
    const other = core.bills[1]!.id;
    await asOwner(async (tx) => {
      const query = tx.client.query.bind(tx.client) as (...a: unknown[]) => Promise<unknown>;
      let raced = false;
      const client = {
        query: async (...args: unknown[]) => {
          const result = await query(...args);
          if (!raced && String(args[0]).startsWith("select id from app.watchlist_items")) {
            raced = true;
            await inWorkspace(second.id, slug, async (b) => {
              await addBills(b, list, core.jurisdictionId, "HB 2");
              await setPosition(b, other, null, fields("oppose"));
            });
          }
          return result;
        },
      } as unknown as WorkspaceTx["client"];
      await untrackBill({ ...tx, client }, list, other, { dropPositions: "" });
      expect(raced).toBe(true);
    });
    const left = await sql(
      `select 1 from app.watchlist_items wi join app.positions p using (workspace_id, bill_id)
        where wi.workspace_id = $1 and wi.bill_id = $2`,
      [wsId, other],
    );
    expect(left.length).toBe(1);
  });
});

describe("delivery issues for a client guest", () => {
  it("leaves out failures on bills the guest cannot read now", async () => {
    // The guest was an editor who got a failed alert on the firm's own bill, then came back as Acme's guest.
    await addMember(guest.id, wsId, "guest", acme);
    const hidden = core.bills[1]!.id;
    const shown = core.bills[2]!.id;
    await asOwner(async (tx) => {
      const list = await createList(tx, "Acme bills", acme);
      await addBills(tx, list, core.jurisdictionId, "HB 3");
    });
    const [rule] = await sql<{ id: string }>(
      `insert into app.alert_rules (workspace_id, user_id, scope, event_types, channel, cadence)
       values ($1, $2, '{}', '{}', 'email', 'instant') returning id`,
      [wsId, guest.id],
    );
    for (const id of [hidden, shown]) {
      const [event] = await sql<{ id: string }>(
        "insert into core.event_keys (bill_id, type, dedupe_key) values ($1, 'stage.changed', $2) returning id",
        [id, `k932-${t}-${id}`],
      );
      await sql(
        `insert into app.deliveries (workspace_id, rule_id, user_id, event_id, channel, status)
         values ($1, $2, $3, $4, 'email', 'failed')`,
        [wsId, rule!.id, guest.id, event!.id],
      );
    }
    const issues = await inWorkspace(guest.id, slug, (tx) => deliveryIssues(tx));
    expect(issues.count).toBe(1);
    expect(issues.rows.map((r) => r.billId)).toEqual([shown]);
  });
});

/** Until another session waits on a lock, as the second acknowledgment does on the first's. */
async function untilBlocked(): Promise<void> {
  for (let i = 0; i < 100; i++) {
    const waiting = await sql(
      `select 1 from pg_stat_activity
        where datname = current_database() and wait_event_type = 'Lock' and pid <> pg_backend_pid()`,
    );
    if (waiting.length > 0) return;
    await new Promise((r) => setTimeout(r, 50));
  }
  throw new Error("The second acknowledgment never waited on a lock.");
}

describe("two admins acknowledging one conflict", () => {
  it("writes one audit row, and the second hears it was already done", async () => {
    await asOwner(async (tx) => {
      const beta = await addClient(tx, "Beta Water");
      for (const [client, name, grade] of [
        [acme, "Acme conflict", "oppose"],
        [beta, "Beta conflict", "support"],
      ] as const) {
        const list = await createList(tx, name, client);
        await addBills(tx, list, core.jurisdictionId, "HB 1");
        await setPosition(tx, bill, client, fields(grade));
      }
    });
    const [flag] = await asOwner((tx) => conflicts(tx, { billId: bill }));
    expect(flag).toBeDefined();
    let release!: () => void;
    const held = new Promise<void>((r) => (release = r));
    let acked!: () => void;
    const first = new Promise<void>((r) => (acked = r));
    const a = asOwner(async (tx) => {
      const result = await acknowledgeConflict(tx, flag!.key);
      acked();
      await held;
      return result;
    });
    await first;
    const b = inWorkspace(second.id, slug, (tx) => acknowledgeConflict(tx, flag!.key));
    const results = Promise.all([a, b]);
    try {
      await untilBlocked();
    } finally {
      // Both transactions end before the fixtures are cleared, whether or not the wait was seen.
      release();
      await results.catch(() => undefined);
    }
    expect(await results).toEqual(["acknowledged", "already"]);
    const rows = await sql("select 1 from app.audit_log where workspace_id = $1 and target_id = $2", [wsId, flag!.key]);
    expect(rows.length).toBe(1);
  }, 20_000);
});

describe("alert settings reads", () => {
  it("takes the same number of queries however many lists and bill alerts there are", async () => {
    const on = { on: true, types: ["vote.recorded"], channels: ["in_app" as const] };
    const counted = () =>
      asOwner(async (tx) => {
        const query = vi.spyOn(tx.client, "query");
        const lists = await listAlerts(tx);
        const bills = await billAlerts(tx);
        const calls = query.mock.calls.length;
        query.mockRestore();
        return { calls, lists, bills };
      });
    await asOwner((tx) => saveBillAlert(tx, { kind: "bill", id: bill }, on as never));
    const one = await counted();
    await asOwner(async (tx) => {
      // HB 3 is tracked here too, so it can carry an alert.
      await addBills(tx, firm, core.jurisdictionId, "HB 3");
      await saveBillAlert(tx, { kind: "bill", id: core.bills[2]!.id }, on as never);
      await saveBillAlert(tx, { kind: "list", id: firm }, on as never);
    });
    const more = await counted();
    expect(more.calls).toBe(one.calls);
    expect(more.bills.map((b) => b.on)).toEqual([true, true]);
    expect(more.lists.find((l) => l.listId === firm)).toMatchObject({ saved: true, on: true, types: ["vote.recorded"] });
  });
});

type Page = (props: {
  params: Promise<{ ws: string }>;
  searchParams: Promise<Record<string, string>>;
}) => Promise<ReactElement>;

describe("the coverage page", () => {
  const cov = `k932c-${t}`;
  let covWs: string;
  const inCov = <T>(fn: (tx: WorkspaceTx) => Promise<T>) => inWorkspace(owner.id, cov, fn);

  /** The page's HTML, and every row the database sent while drawing it. */
  async function draw(query: Record<string, string>) {
    session.user = owner.id;
    const { default: P } = (await import("@/app/w/[ws]/alerts/coverage/page")) as unknown as { default: Page };
    let read = 0;
    const real = Client.prototype.query as (...a: unknown[]) => unknown;
    const spy = vi.spyOn(Client.prototype, "query").mockImplementation(function (this: Client, ...args: unknown[]) {
      const result = real.apply(this, args);
      if (!(result instanceof Promise)) return result as never;
      return result.then((r: { rows?: unknown[] }) => {
        read += r.rows?.length ?? 0;
        return r;
      }) as never;
    });
    try {
      const html = renderToStaticMarkup(
        await P({ params: Promise.resolve({ ws: cov }), searchParams: Promise.resolve(query) }),
      );
      return { html, read };
    } finally {
      spy.mockRestore();
    }
  }

  /** `n` more paused topic alerts, written directly so the member's limit does not apply. */
  const pausedTopics = (from: number, n: number) =>
    sql(
      `insert into app.alert_rules (workspace_id, user_id, scope, event_types, channel, cadence, paused_at, created_at)
       select $1, $2, jsonb_build_object('filter', jsonb_build_object('key', 'k' || i, 'said', 'Topic ' || i || '.', 'q', 'water')),
              '{vote.recorded}', 'in_app', 'instant', now(), now() + i * interval '1 second'
         from generate_series($3::int, $3::int + $4::int - 1) i`,
      [covWs, owner.id, from, n],
    );

  beforeAll(async () => {
    covWs = await makeWorkspace(owner.id, cov, "K-932 coverage");
    people = (
      await sql<{ id: string }>("insert into core.people (full_name, sort_name) values ($1, $1) returning id", [
        `K932 ${t} Person`,
      ])
    ).map((p) => p.id);
    await sql("insert into app.follows (workspace_id, person_id, added_by) values ($1, $2, $3)", [covWs, people[0], owner.id]);
  });

  it("lists the same paused rules as the full settings, in the same order", async () => {
    const off = { on: false, types: ["vote.recorded"], channels: ["in_app" as const] };
    await inCov(async (tx) => {
      const b = await createList(tx, "Bravo", null);
      const a = await createList(tx, "Alpha", null);
      const on = await createList(tx, "On list", null);
      await addBills(tx, b, core.jurisdictionId, "HB 2, HB 1");
      for (const id of [b, a]) await saveBillAlert(tx, { kind: "list", id }, off);
      await saveBillAlert(tx, { kind: "list", id: on }, { ...off, on: true });
      for (const i of [1, 0]) await saveBillAlert(tx, { kind: "bill", id: core.bills[i]!.id }, off);
      await saveFollowAlert(tx, people[0]!, { on: false, events: ["votes"], channels: ["in_app"] });
      const topic = await saveTopicAlert(tx, null, {
        said: "Water rights.",
        q: "water",
        text: false,
        places: [],
        types: ["vote.recorded"],
        channels: ["in_app"],
      });
      await setTopicAlertOn(tx, topic.key, false);
    });
    const full = await inCov(async (tx) =>
      pausedRows(tx.ws, {
        topics: await topicAlerts(tx),
        lists: await listAlerts(tx),
        bills: await billAlerts(tx),
        people: await followAlerts(tx),
      }),
    );
    expect(full).toHaveLength(6);
    const { html } = await draw({ show: "paused" });
    expect(html).toContain("Paused rules (6)");
    const at = ["Water rights.", ">Alpha<", ">Bravo<", ">HB 1<", ">HB 2<", `K932 ${t} Person`].map((s) => html.indexOf(s));
    expect(at.every((i) => i >= 0)).toBe(true);
    expect([...at].sort((x, y) => x - y)).toEqual(at);
    expect(html).not.toContain(">On list<");
  });

  it("reads no more rows on any tab however many rules there are, and pages the paused ones", async () => {
    await pausedTopics(0, 60);
    const before = {
      issues: await draw({ show: "issues" }),
      uncovered: await draw({ show: "uncovered" }),
      paused: await draw({ show: "paused" }),
    };
    await pausedTopics(60, 60);
    const issues = await draw({ show: "issues" });
    const uncovered = await draw({ show: "uncovered" });
    const paused = await draw({ show: "paused" });
    expect(issues.read).toBe(before.issues.read);
    expect(uncovered.read).toBe(before.uncovered.read);
    expect(paused.read).toBe(before.paused.read);
    expect(issues.html).toContain("Paused rules (126)");
    expect(paused.html).toContain("Paused rules 1 to 50 of 126.");
    const last = await draw({ show: "paused", page: "9" });
    expect(last.html).toContain("Paused rules 101 to 126 of 126.");
    expect(last.html).toContain("Topic 119.");
  });

  it("builds settings only for the page shown, and none at all for the count", async () => {
    type Plan = { "Node Type": string; Output?: string[]; "Actual Rows": number; "Actual Loops": number; Plans?: Plan[] };
    await inCov(async (tx) => {
      const { pausedAlerts } = await import("@/lib/data/pausedAlerts");
      const query = vi.spyOn(tx.client, "query");
      const { count } = await pausedAlerts(tx, null);
      expect(query).toHaveBeenCalledTimes(1);
      expect(String(query.mock.calls[0]![0])).not.toContain("json_agg");
      query.mockClear();
      await pausedAlerts(tx, 1);
      const [text, params] = query.mock.calls.find(([q]) => String(q).includes("json_agg"))! as unknown as [string, unknown[]];
      query.mockRestore();
      const { rows } = await tx.client.query(`explain (analyze, verbose, format json) ${text}`, params);
      let built = 0;
      const walk = (p: Plan) => {
        if (p["Node Type"] === "Aggregate" && p.Output?.some((o) => o.startsWith("json_agg(")))
          built += p.Plans!.reduce((n, c) => n + c["Actual Rows"] * c["Actual Loops"], 0);
        p.Plans?.forEach(walk);
      };
      walk((rows[0] as { "QUERY PLAN": { Plan: Plan }[] })["QUERY PLAN"][0]!.Plan);
      expect(count).toBeGreaterThan(100);
      expect(built).toBeGreaterThan(0);
      expect(built).toBeLessThanOrEqual(60);
    });
  });
});

describe("the first paste", () => {
  /** A workspace whose only list became a client's after the empty form was drawn, then a paste. */
  async function paste(key: string, plan: "firm" | "public") {
    const { EmptyWorkspaceOnboarding } = await import("@/components/EmptyWorkspaceOnboarding");
    const { elements } = await import("./k435-hooks");
    const empty = `${key}-${t}`;
    const ws = await makeWorkspace(owner.id, empty, "K-932 empty");
    await sql("update app.workspaces set plan = $2 where id = $1", [ws, plan]);
    const tree = EmptyWorkspaceOnboarding({ slug: empty, workspace: "Empty", lists: [], jurisdictions: [] });
    const submit = elements(tree).find((e) => typeof e.props.action === "function")!.props.action as (
      prev: undefined,
      form: FormData,
    ) => Promise<{ error?: string }>;
    await inWorkspace(owner.id, empty, async (tx) => createList(tx, "Client only", await addClient(tx, "Beta")));
    session.user = owner.id;
    const form = new FormData();
    form.set("jurisdiction", core.jurisdictionId);
    form.set("bills", "HB 1");
    const items = () =>
      sql<{ name: string; client: string | null }>(
        `select l.name, wi.client_id as client from app.watchlist_items wi
           join app.watchlists l on l.id = wi.watchlist_id where wi.workspace_id = $1`,
        [ws],
      );
    return { sent: () => submit(undefined, form), items };
  }

  it("makes a workspace Watchlist when a client list appeared after the form was drawn", async () => {
    const { sent, items } = await paste("k932e", "firm");
    // A clean add ends in a redirect, which Next throws.
    await expect(sent()).rejects.toThrow("NEXT_REDIRECT");
    expect(await items()).toEqual([{ name: "Watchlist", client: null }]);
  });

  it("adds nothing on the Free plan, and says why it cannot make a Watchlist", async () => {
    const { sent, items } = await paste("k932f", "public");
    expect((await sent()).error).toContain("The Free plan has one list");
    expect(await items()).toEqual([]);
  });
});
