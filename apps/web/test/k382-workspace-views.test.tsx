// K-382 (decision 0453): the workspace home, its four folder views, a list, a client, a bill, and the
// picker in the redesign's look (the Workspace, WorkspaceTable, WorkspaceBoard, WorkspaceTimeline and
// WorkspaceClient boards). The pages render from the local database as their owner sees them; the
// tests check the boards' structure (headings in order, Share and Export in the head, the labelled
// toolbar, the new-since-last-visit bar, each view's source line) and the boards' words exactly.
import type { ReactElement, ReactNode } from "react";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";

vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: ReactNode; prefetch?: unknown; scroll?: unknown }) => (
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
  useSelectedLayoutSegment: () => null,
}));
vi.mock("next/cache", async (orig) => ({
  ...(await orig<object>()),
  revalidatePath: () => {},
  revalidateTag: () => {},
}));
// A prefetch: the bill page then records no view and marks nothing seen, so the test reads only.
vi.mock("next/headers", () => ({
  headers: async () => new Headers({ "next-router-prefetch": "1" }),
  cookies: async () => ({ get: () => undefined, getAll: () => [], has: () => false }),
}));
const session = vi.hoisted(() => ({ userId: null as string | null }));
vi.mock("@/lib/auth", async (orig) => ({
  ...(await orig<object>()),
  currentUserId: async () => session.userId,
  requireUserId: async () => session.userId!,
  verifiedAccount: async () => null,
}));

import { inWorkspace } from "@/lib/db";
import { addBills, createList } from "@/lib/data/lists";
import { addClient } from "@/lib/data/members";
import { recordView } from "@/lib/data/views";
import type { Activity } from "@/lib/data/activity";
import { ActivityFeed } from "@/components/ActivityFeed";
import { addMember, admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";
import { siteCss } from "./k377-css";

const t = tag();
const slug = `k382-${t}`;
let core: Core;
let owner: { id: string };
let guest: { id: string };
let listId: string;
let clientId: string;
const events: string[] = [];

async function sql<T extends Record<string, unknown>>(text: string, values: unknown[] = []): Promise<T[]> {
  const c = await admin();
  try {
    return (await c.query<T>(text, values)).rows;
  } finally {
    await c.end();
  }
}

/** One event on a tracked bill, detected now, so it is new to the owner. */
async function event(billId: string, key: string): Promise<string> {
  const [run] = await sql<{ id: string }>(
    `insert into ingest.runs (adapter, jurisdiction_id, kind, status, code_version)
     values ('k382-test', $1, 'live', 'succeeded', 'test') returning id`,
    [core.jurisdictionId],
  );
  const [k] = await sql<{ id: string }>(
    "insert into core.event_keys (bill_id, type, dedupe_key) values ($1, 'action.added', $2) returning id",
    [billId, key],
  );
  await sql(
    `insert into core.bill_events (event_id, bill_id, type, occurred_on, detected_at, payload, run_id)
     values ($1, $2, 'action.added', '2027-02-20', now(), '{"description": "Third reading, passed."}', $3)`,
    [k!.id, billId, run!.id],
  );
  return k!.id;
}

beforeAll(async () => {
  core = await makeCore(t);
  owner = await makeUser(t, "Olive");
  guest = await makeUser(t, "Gus");
  const wsId = await makeWorkspace(owner.id, slug, "Views firm");
  await sql("update app.workspaces set plan = 'firm' where id = $1", [wsId]);
  clientId = await inWorkspace(owner.id, slug, (tx) => addClient(tx, "Acme Nurses"));
  await addMember(guest.id, wsId, "guest", clientId);
  listId = await inWorkspace(owner.id, slug, (tx) => createList(tx, "Housing", clientId));
  await inWorkspace(owner.id, slug, (tx) => addBills(tx, listId, core.jurisdictionId, "HB 1, HB 2, HB 3"));
  // The owner looked at the folder before the event, so the event is new since the last visit.
  await inWorkspace(owner.id, slug, (tx) => recordView(tx, core.bills[1]!.id, "workspace"));
  events.push(await event(core.bills[0]!.id, `k382-${t}-a`));
});

afterAll(async () => {
  await sql("delete from core.bill_events where event_id = any($1::bigint[])", [events]);
  await sql("delete from ingest.runs where adapter = 'k382-test' and jurisdiction_id = $1", [core.jurisdictionId]);
  await cleanup(t);
});

type Page = (props: {
  params: Promise<Record<string, string>>;
  searchParams: Promise<Record<string, string>>;
}) => Promise<ReactElement>;

async function render(path: string, params: Record<string, string>, query: Record<string, string> = {}, as = owner.id) {
  session.userId = as;
  const { default: Page } = (await import(path)) as { default: Page };
  return renderToStaticMarkup(await Page({ params: Promise.resolve(params), searchParams: Promise.resolve(query) }));
}
const home = (query: Record<string, string> = {}, as?: string) => render("@/app/w/[ws]/(home)/page", { ws: slug }, query, as);
const list = (query: Record<string, string> = {}) => render("@/app/w/[ws]/lists/[id]/page", { ws: slug, id: listId }, query);
const client = (query: Record<string, string> = {}) => render("@/app/w/[ws]/clients/[id]/page", { ws: slug, id: clientId }, query);

/** The text of every h1 to h3, in document order, each with its level. */
const headings = (markup: string) =>
  [...markup.matchAll(/<h([1-3])[^>]*>([\s\S]*?)<\/h\1>/g)].map((m) => `h${m[1]} ${m[2]!.replace(/<[^>]+>/g, "")}`);
/** The page head: crumbs to the end of its actions. */
const head = (markup: string) => markup.slice(markup.indexOf('<div class="head">'), markup.indexOf('<div class="ws-area">'));
/** The folder toolbar's markup: its div, up to the tag that closes it. */
const toolbar = (markup: string) => {
  const at = markup.indexOf('<div class="folder-tools">');
  if (at < 0) return "";
  let depth = 0;
  for (const m of markup.slice(at).matchAll(/<(\/?)div\b[^>]*>/g)) {
    depth += m[1] ? -1 : 1;
    if (depth === 0) return markup.slice(at, at + m.index! + m[0].length);
  }
  return "";
};
/** The visible labels in the toolbar, in order. */
// K-916 (decision 0817): every folder with bills ends its toolbar with the filter row.
const FILTERS = ["Position", "Owner", "Review", "Client"];
const labels = (markup: string) => [...toolbar(markup).matchAll(/<span class="label-inline">([^<]+)<\/span>/g)].map((m) => m[1]);
const text = (markup: string) => markup.replace(/<[^>]+>/g, "").replace(/&#x27;/g, "'").replace(/&amp;/g, "&");

describe("the workspace home (Workspace board)", () => {
  it("draws the head with Share and Export beside the title, then the new bar, the strip, and the day", async () => {
    const html = await home();
    expect(html).toContain('<div class="ws-area">');
    const h = head(html);
    expect(h).toContain("<h1>All tracked bills</h1>");
    expect(h).toContain('<div class="meta">3 bills</div>');
    expect(h).toMatch(/<div class="actions"><a href="\/w\/[^"]+\/settings" class="btn">Share/);
    expect(h).toContain(`href="/w/${slug}/reports" class="btn">Export</a>`);
    // Share and Export left the toolbar for the head.
    expect(toolbar(html)).not.toContain("Share");
    expect(toolbar(html)).not.toContain("Export");
    const hs = headings(html);
    expect(hs[0]).toBe("h1 All tracked bills");
    expect(hs[1]).toBe("h2 Pick up where you left off");
    expect(hs[2]).toMatch(/^h2 Seen \w+day, /);
  });

  it("marks the new actions in the bar with the yellow mark and keeps Mark all as seen", async () => {
    const html = await home();
    expect(html).toMatch(/<div class="new-line meta seen-bar"><span><span class="hl">1 new action since you last looked<\/span><\/span><form/);
    expect(html).toContain(">Mark all as seen</button>");
  });

  it("keeps Pick up where you left off with its Recently viewed link", async () => {
    const html = await home();
    expect(html).toContain('<h2 id="recent-head">Pick up where you left off</h2>');
    expect(html).toContain(`<a href="/w/${slug}/history">Recently viewed</a>`);
  });

  it("labels each toolbar control above it: View, then Chamber; Activity has no Sort by", async () => {
    const html = await home();
    expect(labels(html)).toEqual(["View", "Chamber", ...FILTERS]);
    expect(toolbar(html)).toContain('<span class="label-inline">View</span><nav class="seg" aria-label="View">');
    for (const v of ["Activity", "Table", "Board", "Timeline"]) expect(toolbar(html)).toContain(`>${v}</a>`);
  });

  it("lays the feed out under the board's column heads, with the source line beside Older activity", async () => {
    const html = await home();
    expect(html).toContain(
      '<thead><tr><th scope="col" class="col-bill">Bill</th><th scope="col" class="col-action">Action</th><th scope="col" class="col-title">Title</th><th scope="col" class="col-position">Position</th><th scope="col" class="col-client">Client</th></tr></thead>',
    );
    expect(html).toMatch(/<div class="feed-foot"><p class="source">/);
  });

  // K-946: Density sits beside View, so it comes second in the toolbar.
  it("offers the table, board, and timeline views with their own controls and source line", async () => {
    const table = await home({ view: "table" });
    expect(labels(table)).toEqual(["View", "Chamber", "Sort by", ...FILTERS]);
    expect(table).toMatch(/<\/table><\/div><p class="source">/);
    const board = await home({ view: "board" });
    expect(labels(board)).toEqual(["View", "Density", "Chamber", "Sort by", ...FILTERS]);
    expect(text(board)).toContain("No bills in: Introduced, In committee,");
    expect(board).toMatch(/<h3><span>Passed origin chamber<\/span><span class="count">3<\/span><\/h3>/);
    const timeline = await home({ view: "timeline" });
    expect(labels(timeline)).toEqual(["View", "Density", "Chamber", "Sort by", ...FILTERS]);
    expect(timeline).toContain('<p class="note">Shown as a table because there are fewer than 20 bills.</p>');
    expect(headings(timeline)).toContain("h2 Session cutoffs");
    for (const col of ["Bill", "Committee", "Floor", "Second chamber", "Hearings", "Votes"]) {
      expect(timeline).toContain(`<th>${col}</th>`);
    }
  });

  it("gives a client guest no Share or Export, and no empty actions block", async () => {
    const html = await home({}, guest.id);
    expect(head(html)).not.toContain('class="actions"');
  });
});

describe("a list and a client (WorkspaceClient board)", () => {
  it("draws a list as a folder: title, Share and Export in the head, the table with its source", async () => {
    const html = await list();
    const h = head(html);
    expect(h).toContain("<h1>Housing</h1>");
    expect(h).toContain(">Share");
    expect(h).toContain(">Export</a>");
    expect(labels(html)).toEqual(["View", "Chamber", "Sort by", ...FILTERS]);
    expect(html).toMatch(/<p class="source">/);
  });

  it("draws a client with its name as the title and the same toolbar", async () => {
    const html = await client({ view: "timeline" });
    const h = head(html);
    expect(h).toContain("<h1>Acme Nurses</h1>");
    expect(h).toContain("3 bills.");
    expect(h).toContain(">Share");
    // The client is fixed on its own page, so there is no Client menu (K-916).
    expect(labels(html)).toEqual(["View", "Density", "Chamber", "Sort by", ...FILTERS.filter((f) => f !== "Client")]);
    expect(html).toContain("Shown as a table because there are fewer than 20 bills.");
  });
});

describe("the workspace bill page and the picker (no board of their own)", () => {
  it("keeps every panel of the bill page inside the area", async () => {
    const html = await render("@/app/w/[ws]/bills/[id]/page", { ws: slug, id: core.bills[0]!.id });
    expect(html).toContain('<div class="ws-area ws-bill">');
    const hs = headings(html);
    expect(hs).toContain("h2 Timeline");
    for (const h of ["h3 In this workspace", "h3 Positions", "h3 Dates"]) expect(hs).toContain(h);
    for (const tab of ["History", "Text", "Votes", "Amendment drafts"]) expect(html).toContain(`>${tab} <span class="count">`);
  });

  it("lays the picker's workspaces out as a ruled list with one create control", async () => {
    session.userId = owner.id;
    const { default: Picker } = await import("@/app/w/page");
    const html = renderToStaticMarkup(await Picker({ searchParams: Promise.resolve({}) }));
    expect(html).toContain('<div class="ws-area">');
    expect(html).toContain('<ul class="ws-list">');
    expect(html).toContain('<span class="ws-row-name">Views firm</span>');
    expect(html).toContain('<span class="ws-row-count">');
    expect(html).toContain('<span class="ws-row-path">/w/');
    expect(headings(html).slice(0, 2)).toEqual(["h1 Your workspaces", "h2 Create a workspace"]);
    // One create control: the disclosure's summary, closed while the reader has a workspace.
    expect(html.match(/<summary class="btn primary">New workspace<\/summary>/g)).toHaveLength(1);
    expect(html).toContain('<details class="new-workspace">');
    expect(html).not.toContain('href="#new-workspace"');
  });
});

describe("the activity row (owner, 2026-12-02)", () => {
  const row = (alerted: boolean): Activity =>
    ({
      eventId: alerted ? "1" : "2",
      type: "action.added",
      dedupeKey: "k",
      billId: "b",
      identifier: "HB 7",
      title: "Concerning ferry fares",
      occurredOn: "2027-02-20",
      detectedAt: "2027-02-20T20:00:00Z",
      payload: { description: "Third reading, passed." },
      position: "support",
      clientName: "Acme Nurses",
      voteId: null,
      alerted,
    }) as unknown as Activity;

  it("shows a row an alert was sent for like any other: yellow marks what is new (K-1225)", () => {
    const html = renderToStaticMarkup(<ActivityFeed events={[row(true), row(false)]} slug="acme" paged={false} news={new Map()} />);
    expect(html).toMatch(/<td class="col-bill"><a href="\/w\/acme\/bills\/b" class="bill-no">HB 7<\/a><\/td>/);
    expect(html).not.toMatch(/feed-tag|Alerted/);
    expect(html).toContain('<td class="col-title"><span class="feed-title" title="Concerning ferry fares">Concerning ferry fares</span></td>');
    expect(html).toContain('<td class="col-client">Acme Nurses</td>');
  });
});

describe("the area's stylesheet", () => {
  const css = readFileSync(join(__dirname, "..", "app", "styles", "workspace.css"), "utf8");

  it("uses only the theme tokens, never a literal color", () => {
    expect(css).not.toMatch(/#[0-9a-f]{3,8}\b/i);
    expect(css).not.toMatch(/\brgba?\(/);
    expect(css).not.toMatch(/\bhsla?\(/);
  });

  it("keeps each segmented control on one row and lets it shrink with its label above", () => {
    expect(siteCss()).toMatch(/\.folder-tools \.tool \{[^}]*min-width: 0;/);
    expect(css).not.toMatch(/\.seg[^{]*\{[^}]*flex-(wrap|direction)/);
  });

  it("gives every tree item a 44 px target at phone width", () => {
    expect(css).toMatch(/@media \(max-width: 900px\) \{[^@]*\.tree \.item \{[^}]*min-height: 44px;/);
  });
});
