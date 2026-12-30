// K-951 part 3: the workspace topic comparison. Pure address, cleaning, CSV, alert prefill, and
// link tests; database tests for saved topics isolation, side-by-side reads, list adds and the
// export route; rendered page tests for workspace links, checkboxes, and the guest 404.
import { Writable } from "node:stream";
import type { ReactElement } from "react";
import { renderToPipeableStream, renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import type { Client } from "pg";

vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: React.ReactNode; prefetch?: unknown; scroll?: unknown }) => (
    <a href={href} {...{ ...rest, prefetch: undefined, scroll: undefined }}>
      {children}
    </a>
  ),
  useLinkStatus: () => ({ pending: false }),
}));
vi.mock("next/navigation", () => ({
  notFound: () => {
    throw new Error("notFound");
  },
  redirect: (url: string) => {
    throw new Error(`redirect:${url}`);
  },
  useRouter: () => ({ push: () => {}, replace: () => {}, refresh: () => {}, prefetch: () => {} }),
  usePathname: () => "/w",
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("next/cache", () => ({ revalidatePath: () => {}, revalidateTag: () => {} }));
vi.mock("next/headers", () => ({
  headers: async () => new Headers(),
  cookies: async () => ({ get: () => undefined, getAll: () => [], has: () => false }),
}));
const session = vi.hoisted(() => ({ userId: null as string | null }));
vi.mock("@/lib/auth", async (orig) => ({
  ...(await orig<object>()),
  currentUserId: async () => session.userId,
  requireUserId: async () => session.userId!,
  verifiedAccount: async () => null,
}));

const mock = vi.hoisted(() => ({
  calls: [] as unknown[][],
  handler: null as ((key: readonly unknown[]) => unknown) | null,
}));
vi.mock("@/lib/cache", async (orig) => ({
  ...(await orig<object>()),
  sharedRead: async (key: readonly unknown[], read: (client: unknown) => unknown) => {
    mock.calls.push([...key]);
    const handler = mock.handler;
    if (!handler) return (await import("@/lib/data/public")).withPublic(read as never);
    const out = handler(key);
    if (out instanceof Error) throw out;
    if (out === undefined) return read({});
    return out;
  },
}));

import { inWorkspace, asUser } from "@/lib/db";
import { withPublic } from "@/lib/data/public";
import { addBills, archiveList, createList } from "@/lib/data/lists";
import { addClient } from "@/lib/data/members";
import { listViews, saveView } from "@/lib/data/savedViews";
import { cleanViewQuery } from "@/lib/savedViews";
import { topicStateSide, type TopicCube, type TopicHeadings, type TopicStateSide } from "@/lib/data/topicCompare";
import { prefillTopicAlertDraft } from "@/lib/data/topicAlerts";
import { addTopicBillsAction } from "@/lib/actions/workspace";
import { interpretTopic } from "@/lib/topics/interpret";
import { parseTopicAddress, topicHref } from "@/lib/topics/address";
import { topicAlertHref, topicExportHref } from "@/lib/topics/workspaceLinks";
import { csvCell, topicCsv } from "@/lib/topics/csv";
import { COPY, fill } from "@/lib/topics/copy";
import { addMember, admin, cleanup, makeUser, makeWorkspace, tag } from "./fixtures";
import WorkspaceTopicsPage from "@/app/w/[ws]/insights/topics/page";
import AlertsPage from "@/app/w/[ws]/settings/alerts/page";
import { GET as exportGet } from "@/app/w/[ws]/insights/topics/export/route";

const t = tag();
// A session name with four digits in a row reads as a year (1673 is long over), so the tag's digits
// become letters there.
const sessionTag = t.replace(/[0-9]/g, (d) => "ghijklmnop"[Number(d)]!);
const topicWord = `k951${t}`;
const base = `/w/k951w-${t}/insights/topics`;
const slug = `k951w-${t}`;
const otherSlug = `k951o-${t}`;

describe("topic address, query cleaning, CSV, and links", () => {
  it("uses a base path for every link and keeps the public default", () => {
    const pub = parseTopicAddress({ q: "AI" });
    expect(topicHref(pub)).toBe("/dashboards/topics?q=AI");
    const addr = parseTopicAddress({ q: "AI", states: "wa,or,tx,ca,ny,zz" }, base);
    expect(addr.base).toBe(base);
    expect(addr.states).toEqual(["wa", "or", "tx", "ca"]);
    expect(parseTopicAddress({ states: "wa" }).states).toEqual([]);
    expect(parseTopicAddress({ states: "wa,zz" }).states).toEqual([]);
    expect(parseTopicAddress({ states: "wa,or,zz" }).states).toEqual(["wa", "or"]);
    const href = topicHref(addr, { years: "2025-2026" });
    const u = new URL(href, "https://k.test");
    expect(u.pathname).toBe(base);
    expect(u.searchParams.get("q")).toBe("AI");
    expect(u.searchParams.get("states")).toBe("wa,or,tx,ca");
    expect(u.searchParams.get("years")).toBe("2025-2026");
  });

  it("cleans saved topic queries to the address fields plus states and drops unknown fields", () => {
    const q = cleanViewQuery("topics", {
      q: "  AI  ",
      years: "2025-2026",
      chamber: "upper",
      status: "open",
      group: "enacted",
      sort: "recent",
      state: "wa",
      states: "wa,or,zz,ny,tx,ca",
      show: "sections",
      page: "2",
      evil: "1",
      part: "x",
      chamber2: "lower",
    });
    expect(Object.fromEntries(new URLSearchParams(q))).toEqual({
      q: "AI",
      years: "2025-2026",
      chamber: "upper",
      status: "open",
      group: "enacted",
      sort: "recent",
      state: "wa",
      states: "wa,or,ny,tx",
      show: "sections",
      page: "2",
    });
    expect(cleanViewQuery("topics", { q: "AI", chamber: "middle", states: "zz", evil: "1" })).toBe("q=AI");
  });

  it("escapes formula-leading and quoted CSV cells", () => {
    expect(csvCell("=SUM(A1)")).toBe("'=SUM(A1)");
    expect(csvCell("+1")).toBe("'+1");
    expect(csvCell("-1")).toBe("'-1");
    expect(csvCell("@x")).toBe("'@x");
    expect(csvCell('a,b"c')).toBe('"a,b""c"');
    expect(csvCell("line\nbreak")).toBe('"line\nbreak"');
    const csv = topicCsv({
      topic: "=topic",
      terms: '"AI"',
      filters: "Years: All",
      exported: "Dec 22, 2026",
      sources: ["Open States, as of Dec 21, 2026"],
      state: {
        name: "Washington",
        total: 1200,
        cap: 1000,
        bills: [{ identifier: "HB 1", title: "+bill", stage: "Introduced", session: "2025-2026", lastAction: "@act", link: "http://x" }],
      },
    });
    expect(csv).toContain("'=topic\r\n");
    expect(csv).toContain('Source,"Open States, as of Dec 21, 2026"');
    expect(csv).toContain("'+bill");
    expect(csv.trimEnd().split("\r\n").at(-1)).toBe('"Export limited to 1,000 of 1,200 matching bills."');
  });

  it("builds the alert and export links from the topic address", () => {
    const addr = parseTopicAddress({ q: "immigration in Texas and Oregon", years: "2025-2026" }, base);
    const alert = topicAlertHref(slug, addr);
    const u = new URL(alert, "https://k.test");
    expect(u.pathname).toBe(`/w/${slug}/settings/alerts`);
    expect(u.hash).toBe("#topics");
    expect(u.searchParams.get("topic")).toBe(addr.active.bills);
    expect(u.searchParams.get("said")).toBe(addr.q);
    expect((u.searchParams.get("places") ?? "").split(",").sort()).toEqual(["or", "tx"]);
    const exp = topicExportHref(slug, addr);
    expect(exp).toContain(`/w/${slug}/insights/topics/export?`);
    expect(exp).toContain("years=2025-2026");
  });

  it("prefills an alert draft through cleanDraft and applies plan limits", () => {
    const draft = prefillTopicAlertDraft(
      { topic: "artificial intelligence", said: "email me when a bill about AI is enacted in Washington or Oregon", places: "wa,zz,or" },
      "public",
    );
    expect(draft).not.toBeNull();
    expect(draft!.q).toBe("artificial intelligence");
    expect(draft!.said).toContain("email me");
    expect(draft!.places.sort()).toEqual(["or", "wa"]);
    expect(draft!.channels).not.toContain("email");
    expect(draft!.types).not.toContain("law.effective");
    const long = prefillTopicAlertDraft({ topic: "x".repeat(500), said: "y".repeat(500), places: "wa" }, "team");
    expect(long!.q.length).toBeLessThanOrEqual(200);
    expect(long!.said.length).toBeLessThanOrEqual(300);
    expect(prefillTopicAlertDraft({ places: "zz" }, "team")).toBeNull();
  });
});

let core: Client;
let owner: { id: string };
let editor: { id: string };
let viewer: { id: string };
let guest: { id: string };
let outsider: { id: string };
let wsId: string;

let listId: string;
let otherListId: string;
let waId: string;
let sessionId: string;
let billIds: string[];

async function sql(text: string, values: unknown[] = []) {
  return (await core.query(text, values)).rows;
}

beforeAll(async () => {
  core = await admin();
  const wa = await sql("select id from core.jurisdictions where abbr = 'wa' and kind = 'state'");
  waId = wa[0]!.id;
  const sess = await sql(
    `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
     values ($1, $2, $2, 'biennium', true, '2025-01-13') returning id`,
    [waId, `k951-${sessionTag}`],
  );
  sessionId = sess[0]!.id;
  const stages = ["enacted", "introduced", "vetoed"];
  const dates = ["2026-03-10", "2026-02-01", "2026-04-01"];
  billIds = [];
  for (let i = 0; i < 28; i++) {
    const n = 9001 + i;
    const topic = i < 3;
    const r = await sql(
      `insert into core.bills
         (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number,
          identifier, title, stage, introduced_on, last_action_on, content_hash, changed_at)
       values ($1, $2, null, 'HB', $3, $4, $5, $6, '2025-01-14', $7, '\\x00', now())
       returning id`,
      [
        waId,
        sessionId,
        n,
        `HB ${n}`,
        topic ? `${topicWord} cottage access ${i + 1}` : `Budget item ${i + 1}`,
        topic ? stages[i]! : "introduced",
        topic ? dates[i]! : "2025-06-01",
      ],
    );
    billIds.push(r[0]!.id);
  }
  await sql(
    `insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id, actor, description, action_hash)
     values ($1, 1, '2026-03-10', null, 'chamber', 'Signed by Governor', decode(md5($2), 'hex'))`,
    [billIds[0]!, `k951-${t}-action`],
  );
  for (let i = 1; i <= 6; i++) {
    const cite = `RCW 99.${t}.${i}`;
    await sql(
      `insert into core.statute_nodes
         (jurisdiction_id, cite, level, parent_cite, sort_key, heading, source_url, official_url)
       values ($1, $2, 'section', null, $2, $3, 'https://x.test', 'https://x.test')`,
      [waId, cite, `${topicWord} cottage heading ${i}`],
    );
  }
  owner = await makeUser(t, "Owner");
  editor = await makeUser(t, "Editor");
  viewer = await makeUser(t, "Viewer");
  guest = await makeUser(t, "Guest");
  outsider = await makeUser(t, "Outsider");
  wsId = await makeWorkspace(owner.id, slug, "Topic firm");
  await makeWorkspace(outsider.id, otherSlug, "Other firm");
  await addMember(editor.id, wsId, "editor");
  await addMember(viewer.id, wsId, "viewer");
  const clientId = await inWorkspace(owner.id, slug, (tx) => addClient(tx, "Acme"));
  await addMember(guest.id, wsId, "guest", typeof clientId === "string" ? clientId : (clientId as { id: string }).id);
  listId = await inWorkspace(owner.id, slug, (tx) => createList(tx, "Housing", null));
  otherListId = await inWorkspace(outsider.id, otherSlug, (tx) => createList(tx, "Theirs", null));
  expect(otherListId).toBeTruthy();
  // Free-plan fixture: 25 bills already tracked, so the 26th is over the limit.
  await inWorkspace(owner.id, slug, (tx) =>
    addBills(tx, listId, waId, Array.from({ length: 25 }, (_, i) => `HB ${9001 + i}`).join(", ")),
  );
});

afterAll(async () => {
  await cleanup(t);
  if (core) {
    await core.query(
      "delete from core.bill_actions where bill_id in (select id from core.bills where session_id = $1)",
      [sessionId],
    );
    await core.query("delete from core.bills where session_id = $1", [sessionId]);
    await core.query("delete from core.statute_nodes where jurisdiction_id = $1 and cite like $2", [
      waId,
      `RCW 99.${t}.%`,
    ]);
    await core.query("delete from core.sessions where id = $1", [sessionId]);
  }
  await core?.end();
});

describe.sequential("workspace topic data and actions", () => {
  it("never reads another workspace's saved topic, through listViews or direct SQL", async () => {
    const saved = await inWorkspace(editor.id, slug, (tx) =>
      saveView(tx, { scope: "topics", listId: null, name: "Housing", fields: { q: "AI", states: "wa,or" }, shared: true }),
    );
    expect(saved.query).toBe("q=AI&states=wa%2Cor");
    const mine = await inWorkspace(owner.id, slug, (tx) => listViews(tx, "topics", null));
    expect(mine.map((v) => v.name)).toContain("Housing");
    expect(await inWorkspace(outsider.id, otherSlug, (tx) => listViews(tx, "topics", null))).toEqual([]);
    const rows = await asUser(outsider.id, async (_db, client) => (await client.query("select id from app.saved_views")).rowCount);
    expect(rows).toBe(0);
    const forged = asUser(outsider.id, async (_db, client) =>
      client.query(
        "insert into app.saved_views (workspace_id, created_by, name, scope, query) values ($1, $2, 'x', 'topics', 'q=a')",
        [wsId, outsider.id],
      ),
    );
    await expect(forged).rejects.toThrow(/row-level security/i);
  });

  it("reads one state side by side in one statement", async () => {
    const topic = interpretTopic(topicWord);
    let statements = 0;
    const result = await withPublic(async (client) => {
      const spy = {
        query: (...args: Parameters<Client["query"]>) => {
          statements += 1;
          return client.query(...args);
        },
      } as unknown as Client;
      return topicStateSide(spy, {
        q: topic.bills,
        headingsQuery: topic.headings,
        abbr: "wa",
        today: "2026-12-22",
      });
    });
    expect(statements).toBe(1);
    expect(result).toMatchObject({ abbr: "wa", name: "Washington", enacted: 1, open: 1, ended: 1, headings: 6 });
    expect(result!.bills).toHaveLength(3);
    expect(result!.sections).toHaveLength(5);
    expect(result!.latest).toBe("2026-04-01");
  });

  it("adds ticked bills through addBills and respects the Free plan limit", async () => {
    session.userId = owner.id;
    const form = (bill: string) => {
      const f = new FormData();
      f.set("listId", listId);
      f.append("bill", bill);
      return f;
    };
    const before = await sql("select count(*)::int as n from app.watchlist_items where workspace_id = $1", [wsId]);
    expect(before[0].n).toBe(25);
    const refused = await addTopicBillsAction(slug, form(billIds[25]!));
    expect(refused.ok).toBe(false);
    expect(refused.message).toMatch(/Free plan tracks up to 25 bills/);
    const still = await sql("select count(*)::int as n from app.watchlist_items where workspace_id = $1", [wsId]);
    expect(still[0].n).toBe(25);
    // Free one slot, then the same action adds it and audits the add with an undo token.
    await core.query(
      "delete from app.watchlist_items where workspace_id = $1 and bill_id = $2",
      [wsId, billIds[24]!],
    );
    const added = await addTopicBillsAction(slug, form(billIds[25]!));
    expect(added.ok).toBe(true);
    expect(added.undo).toMatchObject({ kind: "bulk" });
    const row = await sql(
      `select wi.id from app.watchlist_items wi join core.bills b on b.id = wi.bill_id
        where wi.workspace_id = $1 and b.identifier = 'HB 9026'`,
      [wsId],
    );
    expect(row).toHaveLength(1);
    const audit = await sql(
      "select action, after from app.audit_log where workspace_id = $1 and action = 'item.added' and after ->> 'undo' = $2",
      [wsId, added.undo!.token],
    );
    expect(audit).toHaveLength(1);
  });

  it("refuses to add ticked bills to an archived list", async () => {
    session.userId = editor.id;
    const listId = await inWorkspace(editor.id, slug, async (tx) => {
      const list = await createList(tx, `Archived ${t}`, null);
      await archiveList(tx, list);
      return list;
    });
    const f = new FormData();
    f.set("listId", listId);
    f.append("bill", billIds[0]!);
    expect((await addTopicBillsAction(slug, f)).ok).toBe(false);
    expect(await sql("select 1 from app.watchlist_items where watchlist_id = $1", [listId])).toHaveLength(0);
  });

  it("adds the ticked bill itself when another session has a bill of the same number", async () => {
    const olderSession = (
      await sql(
        `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date)
         values ($1, $2, $2, 'biennium', true, '2023-01-09') returning id`,
        [waId, `k951-${sessionTag}-old`],
      )
    )[0]!.id;
    const older = (
      await sql(
        `insert into core.bills
           (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title, stage, content_hash, changed_at)
         values ($1, $2, null, 'HB', 9001, 'HB 9001', $3, 'dead', '\\x00', now()) returning id`,
        [waId, olderSession, `Older bill ${t}`],
      )
    )[0]!.id;
    try {
      await core.query("delete from app.watchlist_items where workspace_id = $1 and bill_id = $2", [wsId, billIds[25]!]);
      session.userId = owner.id;
      const f = new FormData();
      f.set("listId", listId);
      f.append("bill", older);
      const added = await addTopicBillsAction(slug, f);
      expect(added.ok).toBe(true);
      const rows = await sql("select 1 from app.watchlist_items where watchlist_id = $1 and bill_id = $2", [listId, older]);
      expect(rows).toHaveLength(1);
      // A bill number, or a list of another workspace, adds nothing.
      const byNumber = new FormData();
      byNumber.set("listId", listId);
      byNumber.append("bill", "HB 9002");
      expect((await addTopicBillsAction(slug, byNumber)).ok).toBe(false);
      const foreign = new FormData();
      foreign.set("listId", otherListId);
      foreign.append("bill", billIds[1]!);
      expect((await addTopicBillsAction(slug, foreign)).ok).toBe(false);
      expect(await sql("select 1 from app.watchlist_items where watchlist_id = $1", [otherListId])).toHaveLength(0);
    } finally {
      await core.query("delete from app.watchlist_items where bill_id = $1", [older]);
      await core.query("delete from core.bills where id = $1", [older]);
      await core.query("delete from core.sessions where id = $1", [olderSession]);
    }
  });

  it("exports CSV, needs a session, and gives a client guest a 404", async () => {
    session.userId = null;
    const unauth = await exportGet(
      new Request(`http://localhost/w/${slug}/insights/topics/export?q=${topicWord}`),
      { params: Promise.resolve({ ws: slug }) },
    );
    expect(unauth.status).toBe(401);
    session.userId = guest.id;
    const forbidden = await exportGet(
      new Request(`http://localhost/w/${slug}/insights/topics/export?q=${topicWord}`),
      { params: Promise.resolve({ ws: slug }) },
    );
    expect(forbidden.status).toBe(404);
    session.userId = owner.id;
    const res = await exportGet(
      new Request(`http://localhost/w/${slug}/insights/topics/export?q=${topicWord}`),
      { params: Promise.resolve({ ws: slug }) },
    );
    expect(res.status).toBe(200);
    expect(res.headers.get("content-type")).toContain("text/csv");
    const text = await res.text();
    expect(text).toContain(`Topic,${topicWord}`);
    expect(text).toContain("Terms searched,");
    expect(text).toContain("Filters,");
    expect(text).toContain("Exported,");
    expect(text).not.toContain("As of,");
    expect(text).toMatch(/Washington,1,1,1,6,2026-04-01,/);
    const billsRes = await exportGet(
      new Request(`http://localhost/w/${slug}/insights/topics/export?q=${topicWord}&state=wa`),
      { params: Promise.resolve({ ws: slug }) },
    );
    const csv = await billsRes.text();
    expect(csv).toContain("State,Washington");
    expect(csv).toContain("Bill,Title,Stage,Session,Last action,Link");
    expect(csv).toContain("HB 9001");
    expect(csv).toContain(`/w/${slug}/bills/`);
  });

  it("gives a client guest the page's normal 404", async () => {
    session.userId = guest.id;
    await expect(
      WorkspaceTopicsPage({
        params: Promise.resolve({ ws: slug }),
        searchParams: Promise.resolve({}),
      }),
    ).rejects.toThrow("notFound");
  });

  it("prefills the alerts editor from the link and saves nothing", async () => {
    const addr = parseTopicAddress({ q: "AI in Washington", years: "2025-2026" }, base);
    const href = topicAlertHref(slug, addr);
    const u = new URL(href, "https://k.test");
    session.userId = owner.id;
    const before = await sql("select count(*)::int as n from app.alert_rules where workspace_id = $1", [wsId]);
    const page = await AlertsPage({
      params: Promise.resolve({ ws: slug }),
      searchParams: Promise.resolve(Object.fromEntries(u.searchParams)),
    });
    const html = renderToStaticMarkup(page as ReactElement);
    expect(html).toContain('value="&quot;artificial intelligence&quot;');
    expect(html).toContain("Washington");
    expect(html).toContain("Save alert");
    const after = await sql("select count(*)::int as n from app.alert_rules where workspace_id = $1", [wsId]);
    expect(after[0].n).toBe(before[0].n);
  });
});

const loaded = [
  { abbr: "us", name: "United States", kind: "federal", timeZone: "America/New_York" },
  { abbr: "wa", name: "Washington", kind: "state", timeZone: "America/Los_Angeles" },
  { abbr: "or", name: "Oregon", kind: "state", timeZone: "America/Los_Angeles" },
];
const cube: TopicCube = {
  cells: [
    { abbr: "wa", window: "2025-2026", chamber: "lower", group: "enacted", bills: 1, latest: "2026-03-10" },
    { abbr: "wa", window: "2025-2026", chamber: "lower", group: "open", bills: 1, latest: "2026-02-01" },
    { abbr: "wa", window: "2025-2026", chamber: "lower", group: "ended", bills: 1, latest: "2026-04-01" },
    { abbr: "or", window: "2025-2026", chamber: "lower", group: "enacted", bills: 2, latest: "2026-05-01" },
  ],
  windows: ["2025-2026"],
  loaded,
};
const headings: TopicHeadings = {
  counts: [{ abbr: "wa", headings: 6 }],
  codes: [
    { abbr: "wa", sections: 100, headed: true },
    { abbr: "or", sections: 20, headed: true },
  ],
  missing: [],
};
const side = (abbr: string): TopicStateSide => ({
  abbr,
  name: abbr === "wa" ? "Washington" : "Oregon",
  kind: "state",
  timeZone: "America/Los_Angeles",
  enacted: 1,
  open: 1,
  ended: 1,
  latest: "2026-04-01",
  headings: 6,
  headed: true,
  bills: [
    {
      id: "b1",
      identifier: "HB 9001",
      title: `${topicWord} cottage access`,
      stage: "enacted",
      group: "enacted",
      session: "2025-2026",
      href: "/bills/wa/k951/hb-9001",
      lastActionOn: "2026-03-10",
      lastAction: "Signed by Governor",
    },
  ],
  sections: [{ id: "s1", cite: "RCW 99.1.1", heading: `${topicWord} cottage heading`, kind: "section", href: "/law/wa/RCW-99.1.1" }],
});

function renderStream(el: ReactElement): Promise<string> {
  return new Promise((resolve, reject) => {
    let html = "";
    const out = new Writable({
      write(chunk, _enc, cb) {
        html += String(chunk);
        cb();
      },
    });
    out.on("finish", () => resolve(html));
    out.on("error", reject);
    const stream = renderToPipeableStream(el, {
      onAllReady() {
        stream.pipe(out);
      },
      onShellError(error) {
        reject(error);
      },
      onError(error) {
        reject(error);
      },
    });
  });
}

function handler(key: readonly unknown[]): unknown {
  switch (key[0]) {
    case "topic-cube":
      return cube;
    case "topic-headings":
      return headings;
    case "topic-sources":
      return [{ adapter: "wa-wslws", asOf: "2026-12-22T12:00:00Z" }];
    case "topic-bills":
      return {
        rows: side("wa").bills.map((b) => ({ ...b, href: "/bills/wa/k951/hb-9001" })),
        total: 1,
      };
    case "topic-sections":
      return { rows: side("wa").sections, total: 1 };
    case "topic-state-source":
      return { reads: [{ adapter: "wa-wslws", asOf: "2026-12-22T12:00:00Z" }], timeZone: "America/Los_Angeles" };
    case "topic-fulltext":
      return { hits: [], total: 0, more: false, page: 1, pageSize: 10 };
    case "topic-side":
      return side(String(key[1]));
    default:
      return [];
  }
}

describe.sequential("the workspace topic page renders its actions and side-by-side columns", () => {
  it("keeps bill links in the workspace, shows the alert and export links, checkboxes, and add form", async () => {
    mock.calls.length = 0;
    mock.handler = handler;
    session.userId = owner.id;
    const addr = parseTopicAddress({ q: `${topicWord} in Washington`, state: "wa" }, base);
    const tree = await WorkspaceTopicsPage({
      params: Promise.resolve({ ws: slug }),
      searchParams: Promise.resolve({ q: `${topicWord} in Washington`, state: "wa" }),
    });
    const html = await renderStream(tree as ReactElement);
    expect(html).toContain(`/w/${slug}/bills/b1`);
    expect(html).not.toContain('href="/bills/wa/k951/hb-9001"');
    expect(html).toContain(`/w/${slug}/settings/alerts?`);
    expect(html).toContain("#topics");
    expect(html).toContain(`/w/${slug}/insights/topics/export?`);
    expect(html).toContain("type=\"checkbox\"");
    expect(html).toContain('name="bill"');
    expect(html).toContain('value="b1"');
    expect(html).toContain('name="listId"');
    expect(html).toContain("Housing");
    expect(html).toContain(fill(COPY.ws_add, { count: "0" }));
    expect(html).toContain(COPY.ws_save);
    expect(html).toContain(COPY.ws_saved_title);
    // The saved topics fold sits under the search box, not alone in a band of its own.
    const box = html.slice(html.indexOf("topic-box"));
    expect(box.slice(0, box.indexOf("</section>"))).toContain(COPY.ws_saved_title);
    // The public page's full-width bands would run through the workspace menu.
    expect(html).toContain('class="dash topic-page"');
    expect(html).not.toContain("dash-bands");
    expect(addr.state).toBe("wa");
  });

  it("lists saved topics when no topic is typed and renders side-by-side columns for two states", async () => {
    mock.calls.length = 0;
    mock.handler = handler;
    session.userId = outsider.id;
    const empty = await WorkspaceTopicsPage({
      params: Promise.resolve({ ws: otherSlug }),
      searchParams: Promise.resolve({}),
    });
    const emptyHtml = await renderStream(empty as ReactElement);
    expect(emptyHtml).toContain(COPY.ws_saved_title);
    expect(emptyHtml).toContain(COPY.ws_saved_empty);
    expect(emptyHtml).toContain(COPY.empty_prompt);
    session.userId = owner.id;
    const saved = await WorkspaceTopicsPage({
      params: Promise.resolve({ ws: slug }),
      searchParams: Promise.resolve({}),
    });
    const savedHtml = await renderStream(saved as ReactElement);
    expect(savedHtml).toContain(COPY.ws_saved_title);
    expect(savedHtml).toContain("Housing");
    const both = await WorkspaceTopicsPage({
      params: Promise.resolve({ ws: slug }),
      searchParams: Promise.resolve({ q: topicWord, states: "wa,or" }),
    });
    const html = await renderStream(both as ReactElement);
    expect(html).toContain(COPY.ws_side_title);
    expect(html).toContain(COPY.ws_side_help);
    expect(html).toContain('data-side-abbr="wa"');
    expect(html).toContain('data-side-abbr="or"');
    const panel = html.slice(html.indexOf("data-topic-side"));
    expect(panel).toMatch(/class="source"/);
    const sideCalls = mock.calls.filter((k) => k[0] === "topic-side").map((k) => k[1]);
    expect(sideCalls).toEqual(["wa", "or"]);
  });

  it("says a state's code is not loaded instead of saying nothing matched", async () => {
    const column = async (over: Partial<TopicStateSide>, extra: Record<string, string> = {}) => {
      mock.handler = (key) =>
        key[0] === "topic-side" ? { ...side(String(key[1])), ...over } : handler(key);
      session.userId = owner.id;
      const tree = await WorkspaceTopicsPage({
        params: Promise.resolve({ ws: slug }),
        searchParams: Promise.resolve({ q: topicWord, states: "wa,or", ...extra }),
      });
      const html = await renderStream(tree as ReactElement);
      const from = html.indexOf('data-side-abbr="wa"');
      return html.slice(from, html.indexOf("</article>", from)).replaceAll("&#x27;", "'");
    };
    const { name } = side("wa");
    const missing = await column({ headings: null, headed: false, sections: [] });
    expect(missing).toContain(fill(COPY.codes_missing, { states: name }));
    expect(missing).not.toContain(COPY.none_in_state);
    const unheaded = await column({ headings: 0, headed: false, sections: [] });
    expect(unheaded).toContain(fill(COPY.codes_unheaded, { states: name }));
    // Bills matched and no heading did: the counts say 0, and nothing says that no bill matched.
    const noHeading = await column({ headings: 0, headed: true, sections: [] });
    expect(noHeading).not.toContain(COPY.none_in_state);
    const none = await column({ headings: 0, headed: true, sections: [], bills: [] });
    expect(none).toContain(COPY.none_in_state);
    const filtered = await column({ bills: [] }, { status: "enacted" });
    expect(filtered).toContain(COPY.none_in_state_filtered);
    mock.handler = handler;
  });
});
