// K-966: start a workspace from a state and a topic. Data reads, the add/alert action, limits,
// refusals, and both workspace pages against the real database.
import type { ReactElement, ReactNode } from "react";
import { Writable } from "node:stream";
import { renderToPipeableStream, renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";

const session = vi.hoisted(() => ({ userId: "" }));
vi.mock("@/lib/auth", async (orig) => ({
  ...(await orig<object>()),
  currentUserId: async () => session.userId,
  requireUserId: async () => session.userId,
  verifiedAccount: async () => null,
}));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: () => undefined, refresh: () => undefined, prefetch: () => undefined, replace: () => undefined }),
  usePathname: () => "/w/acme",
  useSearchParams: () => new URLSearchParams(),
  redirect: (to: string) => {
    throw new Error(`redirect ${to}`);
  },
  notFound: () => {
    throw new Error("not found");
  },
}));
vi.mock("next/cache", async (orig) => ({
  ...(await orig<object>()),
  revalidatePath: () => undefined,
  revalidateTag: () => undefined,
}));
vi.mock("next/headers", () => ({
  headers: async () => new Headers(),
  cookies: async () => ({ get: () => undefined, getAll: () => [], has: () => false }),
}));
vi.mock("@/lib/live/notify", () => ({
  live: () => ({ bind: (fn: unknown) => fn, send: async () => undefined }),
}));

import Home from "@/app/w/[ws]/(home)/page";
import { ActionForm } from "@/components/ActionForm";
import { EmptyWorkspaceOnboarding } from "@/components/EmptyWorkspaceOnboarding";
import { START_COPY, StartByTopic, StartSuggestionsView } from "@/components/StartByTopic";
import { addClient } from "@/lib/data/members";
import { createList } from "@/lib/data/lists";
import { withPublic } from "@/lib/data/public";
import { topicBills } from "@/lib/data/topicCompare";
import { loadStartSuggestions, MAX_START_LEGISLATURES, parseStartQuery, topicPageHref, validateStartBills } from "@/lib/data/startTopics";
import { parseTopicAddress } from "@/lib/topics/address";
import { interpretTopic } from "@/lib/topics/interpret";
import { topicToday } from "@/lib/topics/reads";
import { inWorkspace } from "@/lib/db";
import { addMember, admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";
import { elements } from "./k435-hooks";

const t = tag();
const sessionTag = t.replace(/[0-9]/g, (d) => "ghijklmnop"[Number(d)]!);
const word = `zqf${sessionTag}`;
const missingWord = `zzq${sessionTag}`;

type Action = (form: FormData) => Promise<{
  ok: boolean;
  message: string;
  to?: string;
  undo?: { slug: string; token: string; kind?: string };
}>;

let core: Core;
let runId: number;
let waId: string;
let openSession: string;
let closedSession: string;
let otherSession: string;
let fallbackSession: string;
let enactedId: string;
let fallbackBillId: string;
const openIds: string[] = [];
const endedIds: string[] = [];
const otherOpenIds: string[] = [];
const otherEndedIds: string[] = [];
let owner: { id: string };
let editor: { id: string };
let viewer: { id: string };
let guest: { id: string };
let outsider: { id: string };
let mainSlug: string;
let mainWs: string;
let noListSlug: string;
let freeSlug: string;
let alertFreeSlug: string;
let otherSlug: string;
let otherListId: string;
let clientListId: string;
let mainListId: string;
let pageSlug: string;
let pageWs: string;
let pageClientId: string;

const jurisdictions = () => [
  { id: waId, name: "Washington", abbr: "wa" },
  { id: core.jurisdictionId, name: `Test ${t}`, abbr: core.abbr },
];

async function sql<R extends object = Record<string, unknown>>(text: string, params: unknown[] = []): Promise<R[]> {
  const c = await admin();
  try {
    return (await c.query<R>(text, params)).rows;
  } finally {
    await c.end();
  }
}

async function renderStream(el: ReactElement): Promise<string> {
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

async function makeBill(
  jurisdictionId: string,
  sessionId: string,
  n: number,
  title: string,
  stage = "introduced",
  identifier = `HB ${n}`,
) {
  const [row] = await sql<{ id: string }>(
    `insert into core.bills
       (jurisdiction_id, session_id, origin_chamber_id, bill_type, base_number, identifier, title,
        stage, introduced_on, last_action_on, content_hash, changed_at, last_run_id)
     values ($1, $2, null, 'HB', $3, $4, $5, $6, '2025-01-14', '2026-02-01', '\\x00', now(), $7)
     returning id`,
    [jurisdictionId, sessionId, n, identifier, title, stage, runId],
  );
  return row!.id;
}

beforeAll(async () => {
  core = await makeCore(t);
  // The test jurisdiction takes part as a territory, so the start form can offer it.
  await sql("update core.jurisdictions set kind = 'territory' where id = $1", [core.jurisdictionId]);
  const [wa] = await sql<{ id: string }>("select id from core.jurisdictions where abbr = 'wa' and kind = 'state'");
  waId = wa!.id;
  const [run] = await sql<{ id: string }>(
    `insert into ingest.runs (adapter, jurisdiction_id, kind, status, started_at, finished_at, code_version)
     values ('openstates', null, 'live', 'succeeded', '2026-12-20 11:55Z', '2026-12-20 12:00Z', 'test')
     returning id::text as id`,
  );
  runId = Number(run!.id);
  const makeSession = async (jurisdictionId: string, id: string, start: string, end: string) =>
    (
      await sql<{ id: string }>(
        `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date, end_date)
         values ($1, $2, $2, 'biennium', true, $3, $4) returning id`,
        [jurisdictionId, id, start, end],
      )
    )[0]!.id;
  openSession = await makeSession(waId, `k966-${sessionTag}-open`, "2025-01-13", "2027-01-10");
  closedSession = await makeSession(waId, `k966-${sessionTag}-closed`, "2023-01-09", "2024-12-31");
  otherSession = await makeSession(core.jurisdictionId, `k966-${sessionTag}-other`, "2025-01-13", "2027-01-10");
  fallbackSession = (
    await sql<{ id: string }>(
      `insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering, start_date, end_date)
       values ($1, $2, $2, 'biennium', true, '2023-01-09', null) returning id`,
      [waId, `k966-${sessionTag}-2023-2024`],
    )
  )[0]!.id;

  let n = 70000 + (parseInt(t.slice(0, 4), 16) % 5000) * 10;
  for (let i = 0; i < 12; i++) {
    const id = await makeBill(waId, openSession, n++, `${word} clinic access ${i + 1}`, i % 2 ? "in_committee" : "introduced");
    openIds.push(id);
  }
  // Ended bills in an open session and in a session whose own end date passed.
  endedIds.push(await makeBill(waId, openSession, n++, `${word} ended by veto`, "vetoed"));
  endedIds.push(await makeBill(waId, closedSession, n++, `${word} session ended`, "introduced"));
  endedIds.push(await makeBill(waId, openSession, n++, `${missingWord} vetoed`, "vetoed"));
  // Enacted in an open session, and an active bill in a session whose identifier carries 2023-2024
  // with no recorded end date; neither is open.
  enactedId = await makeBill(waId, openSession, n++, `${word} enacted law`, "enacted");
  endedIds.push(enactedId);
  fallbackBillId = await makeBill(waId, fallbackSession, n++, `${word} fallback year`, "introduced");
  endedIds.push(fallbackBillId);
  // The last action shown on the first suggestion.
  await sql(
    `insert into core.bill_actions (bill_id, ordinal, acted_on, chamber_id, actor, description, action_hash)
     values ($1, 1, '2026-02-01', null, 'committee', 'Referred to Health Care', decode(md5($2), 'hex'))`,
    [openIds[0]!, `k966-${t}-action`],
  );
  // Enough other bills to fill a Free workspace at 24 before a topic start.
  for (let i = 0; i < 24; i++) {
    await makeBill(waId, openSession, n++, `Budget item ${i + 1}`);
  }
  for (let i = 0; i < 2; i++) {
    otherOpenIds.push(await makeBill(core.jurisdictionId, otherSession, n++, `${word} territory bill ${i + 1}`));
  }
  otherEndedIds.push(await makeBill(core.jurisdictionId, closedSession, n++, `${word} territory ended`, "vetoed"));

  const people = await Promise.all(["Ona", "Eli", "Vic", "Gus", "Ozzy"].map(async (name) => makeUser(t, name)));
  [owner, editor, viewer, guest, outsider] = people as unknown as [
    { id: string },
    { id: string },
    { id: string },
    { id: string },
    { id: string },
  ];

  mainSlug = `k966a-${t}`;
  mainWs = await makeWorkspace(owner.id, mainSlug, "K966 Firm");
  await sql("update app.workspaces set plan = 'firm' where id = $1", [mainWs]);
  await addMember(editor.id, mainWs, "editor");
  await addMember(viewer.id, mainWs, "viewer");
  const clientId = await inWorkspace(owner.id, mainSlug, (tx) => addClient(tx, "Nurses"));
  await addMember(guest.id, mainWs, "guest", typeof clientId === "string" ? clientId : (clientId as { id: string }).id);
  clientListId = await inWorkspace(owner.id, mainSlug, (tx) => createList(tx, "Client bills", typeof clientId === "string" ? clientId : (clientId as { id: string }).id));
  mainListId = await inWorkspace(owner.id, mainSlug, (tx) => createList(tx, "Workspace bills", null));

  pageSlug = `k966g-${t}`;
  pageWs = await makeWorkspace(owner.id, pageSlug, "K966 Page");
  await sql("update app.workspaces set plan = 'firm' where id = $1", [pageWs]);
  await addMember(editor.id, pageWs, "editor");
  await addMember(viewer.id, pageWs, "viewer");
  pageClientId = await inWorkspace(owner.id, pageSlug, (tx) => addClient(tx, "Page client"));
  await addMember(guest.id, pageWs, "guest", pageClientId);

  noListSlug = `k966n-${t}`;
  await makeWorkspace(owner.id, noListSlug, "K966 No List");

  freeSlug = `k966f-${t}`;
  const freeWs = await makeWorkspace(owner.id, freeSlug, "K966 Free");
  await sql("update app.workspaces set plan = 'public' where id = $1", [freeWs]);
  const [freeList] = await sql<{ id: string }>(
    `insert into app.watchlists (workspace_id, name, created_by) values ($1, 'Watchlist', $2) returning id`,
    [freeWs, owner.id],
  );
  // 24 tracked bills already on the Free plan's one list.
  const filler = await sql<{ id: string }>(
    `select id from core.bills where session_id = $1 and title like 'Budget item %' order by base_number limit 24`,
    [openSession],
  );
  for (const row of filler) {
    await sql(
      `insert into app.watchlist_items (workspace_id, watchlist_id, bill_id, added_by)
       values ($1, $2, $3, $4)`,
      [freeWs, freeList!.id, row.id, owner.id],
    );
  }

  alertFreeSlug = `k966p-${t}`;
  const alertFreeWs = await makeWorkspace(owner.id, alertFreeSlug, "K966 Free Alert");
  await sql("update app.workspaces set plan = 'public' where id = $1", [alertFreeWs]);

  otherSlug = `k966o-${t}`;
  await makeWorkspace(outsider.id, otherSlug, "Other Firm");
  otherListId = await inWorkspace(outsider.id, otherSlug, (tx) => createList(tx, "Theirs", null));
  expect(otherListId).toBeTruthy();
}, 120_000);

afterAll(async () => {
  await cleanup(t);
  if (core) {
    const sessions = [openSession, closedSession, otherSession, fallbackSession].filter(Boolean);
    if (sessions.length) {
      await sql("delete from core.bills where session_id = any($1::uuid[])", [sessions]);
      await sql("delete from core.sessions where id = any($1::uuid[])", [sessions]);
    }
    if (runId) await sql("delete from ingest.runs where id = $1", [runId]);
  }
}, 120_000);

async function suggestionsFor(topicText: string, abbrs: string[] = ["wa"], limit = 10) {
  const topic = interpretTopic(topicText);
  return withPublic((client) => loadStartSuggestions(client, { topic, abbrs, limit }));
}

async function actionFor(
  slug: string,
  opts: {
    topic?: string;
    abbrs?: string[];
    plan?: string;
    listId?: string | null;
    workspace?: string;
  } = {},
): Promise<Action> {
  const abbrs = opts.abbrs ?? ["wa"];
  const rawTopic = opts.topic ?? word;
  const topic = interpretTopic(rawTopic);
  const suggestions = await withPublic((client) => loadStartSuggestions(client, { topic, abbrs }));
  const tree = StartSuggestionsView({
    slug,
    workspace: opts.workspace ?? "K966 Firm",
    path: `/w/${slug}`,
    plan: opts.plan ?? "firm",
    jurisdictions: jurisdictions(),
    query: opts.listId ? { list: opts.listId } : {},
    listId: opts.listId ?? null,
    rawTopic,
    topic,
    abbrs,
    suggestions,
  });
  const form = elements(tree as ReactNode).find((e) => e.type === ActionForm);
  expect(form).toBeDefined();
  return form!.props.action as Action;
}

function choiceForm(opts: {
  topic?: string;
  abbrs?: string[];
  bills?: string[];
  alert?: boolean;
  intent?: "add" | "alert";
  list?: string | null;
  inPlace?: boolean;
}): FormData {
  const f = new FormData();
  f.set("topic", opts.topic ?? word);
  for (const a of opts.abbrs ?? ["wa"]) f.append("legislature", a);
  for (const id of opts.bills ?? []) f.append("bill", id);
  if (opts.alert) f.set("alert", "on");
  if (opts.intent) f.set("intent", opts.intent);
  if (opts.list) f.set("list", opts.list);
  if (opts.inPlace !== false) f.set("_inplace", "1");
  return f;
}

const itemCount = async (wsId: string) =>
  Number((await sql<{ n: number }>("select count(*)::int as n from app.watchlist_items where workspace_id = $1", [wsId]))[0]!.n);

function attrOf(tag: string, name: string): string | null {
  const m = new RegExp(`\\b${name}="([^"]*)"`).exec(tag);
  return m ? m[1]!.replace(/&amp;/g, "&").replace(/&quot;/g, '"').replace(/&#x27;/g, "'") : null;
}

/** The fields a browser posts for a form with scripts off, including its intent button value. */
function noScriptForm(html: string, picks: { bill?: string; alert?: boolean } = {}): FormData {
  const form = new FormData();
  for (const m of html.matchAll(/<input\b[^>]*>/g)) {
    const tag = m[0];
    const type = attrOf(tag, "type");
    const name = attrOf(tag, "name");
    if (!name || type === "checkbox") continue;
    if (type === "hidden") form.append(name, attrOf(tag, "value") ?? "");
  }
  const button = [...html.matchAll(/<button\b[^>]*>/g)].map((m) => m[0]).find((tag) => attrOf(tag, "name") === "intent");
  if (button) form.set("intent", attrOf(button, "value") ?? "");
  if (picks.bill) form.append("bill", picks.bill);
  if (picks.alert) form.append("alert", "on");
  return form;
}

async function freshWorkspace(key: string, name: string, plan = "firm") {
  const slug = `k966${key}-${t}`;
  const id = await makeWorkspace(owner.id, slug, name);
  await sql("update app.workspaces set plan = $2 where id = $1", [id, plan]);
  return { slug, id };
}

describe("reading open bills for a topic", () => {
  it("suggests only open bills, at most 10, from the chosen legislatures", async () => {
    const wa = await suggestionsFor(word, ["wa"]);
    expect(wa.totalOpen).toBe(12);
    expect(wa.rows).toHaveLength(10);
    const openSet = new Set(openIds);
    for (const row of wa.rows) {
      expect(openSet.has(row.id)).toBe(true);
      expect(endedIds).not.toContain(row.id);
      expect(row.abbr).toBe("wa");
    }
    expect(wa.rows.every((r) => ["introduced", "in_committee"].includes(r.stage))).toBe(true);
    expect(wa.sources.some((s) => s.adapter === "openstates" && s.asOf)).toBe(true);
    expect(wa.timeZone).toBe("America/Los_Angeles");

    const other = await suggestionsFor(word, [core.abbr]);
    expect(other.totalOpen).toBe(2);
    expect(other.rows).toHaveLength(2);
    expect(other.rows.every((r) => otherOpenIds.includes(r.id))).toBe(true);
    expect(other.rows.some((r) => endedIds.includes(r.id) || otherEndedIds.includes(r.id))).toBe(false);

    const both = await suggestionsFor(word, ["wa", core.abbr]);
    expect(both.totalOpen).toBe(14);
    expect(both.rows).toHaveLength(10);
    expect(new Set(both.rows.map((r) => r.abbr))).toEqual(new Set(["wa", core.abbr]));
  }, 60_000);

  it("reads zero open bills without inventing matches, and a meaningless topic has no query", async () => {
    const none = await suggestionsFor(missingWord, ["wa"]);
    expect(none.totalOpen).toBe(0);
    expect(none.rows).toEqual([]);

    const blank = interpretTopic("the of and");
    expect(blank.parts).toEqual([]);
    expect(blank.bills).toBe("");
    const result = await withPublic((client) =>
      loadStartSuggestions(client, { topic: blank, abbrs: ["wa"] }),
    );
    expect(result).toEqual({ rows: [], totalOpen: 0, sources: [], timeZone: "America/Los_Angeles" });
  }, 60_000);

  it("never invents an as-of time when no source is recorded", async () => {
    const none = await suggestionsFor(missingWord, [core.abbr]);
    expect(none.totalOpen).toBe(0);
    expect(none.rows).toEqual([]);
    expect(none.sources).toEqual([]);
    const html = renderToStaticMarkup(
      StartSuggestionsView({
        slug: mainSlug,
        workspace: "K966 Firm",
        path: `/w/${mainSlug}`,
        plan: "firm",
        jurisdictions: jurisdictions(),
        query: {},
        listId: null,
        rawTopic: missingWord,
        topic: interpretTopic(missingWord),
        abbrs: [core.abbr],
        suggestions: none,
      }) as ReactElement,
    );
    expect(html).toContain("No source is recorded yet.");
    expect(html).not.toContain("As of ");
  }, 60_000);

  it("caps the legislatures at four in the address and in the read", async () => {
    const js = ["wa", "or", "ca", "tx", "ny"].map((abbr) => ({ id: abbr, name: abbr, abbr }));
    const over = parseStartQuery(
      { start: "topic", topic: word, legislature: ["wa", "or", "ca", "tx", "ny"] },
      js,
    );
    expect(over.tooManyLegislatures).toBe(true);
    expect(over.abbrs).toEqual(["wa", "or", "ca", "tx"]);
    const atCap = parseStartQuery(
      { start: "topic", topic: word, legislature: ["wa", "or", "ca", "tx"] },
      js,
    );
    expect(atCap.tooManyLegislatures).toBe(false);
    expect(atCap.abbrs).toEqual(["wa", "or", "ca", "tx"]);
    const topic = interpretTopic(word);
    const result = await withPublic(async (client) => {
      const spy = vi.spyOn(client, "query");
      const found = await loadStartSuggestions(client, {
        topic,
        abbrs: ["wa", "or", "ca", "tx", "ny"],
      });
      const calls = spy.mock.calls.filter(([q]) =>
        String(q).includes("select count(*)::int as n from core.bills"),
      ).length;
      spy.mockRestore();
      return { found, calls };
    });
    expect(result.calls).toBe(MAX_START_LEGISLATURES);
    expect(result.found.totalOpen).toBe(12);
  }, 60_000);

  it("validates ticked bills with one cheap query, including a bill outside the top ten", async () => {
    const top = await suggestionsFor(word, ["wa"]);
    const topIds = new Set(top.rows.map((r) => r.id));
    const outside = openIds.find((id) => !topIds.has(id))!;
    expect(outside).toBeTruthy();
    const topic = interpretTopic(word);
    const checked = await withPublic(async (client) => {
      const spy = vi.spyOn(client, "query");
      const good = await validateStartBills(client, { topic, ids: [outside], abbrs: ["wa"] });
      const calls = spy.mock.calls.length;
      spy.mockRestore();
      return { good, calls };
    });
    expect(checked).toEqual({ good: true, calls: 1 });
    expect(await withPublic((c) => validateStartBills(c, { topic, ids: [endedIds[0]!], abbrs: ["wa"] }))).toBe(false);
    expect(await withPublic((c) => validateStartBills(c, { topic, ids: [outside], abbrs: [core.abbr] }))).toBe(false);
    expect(await withPublic((c) => validateStartBills(c, { topic, ids: openIds.slice(0, 11), abbrs: ["wa"] }))).toBe(false);
  }, 60_000);

  it("accepts every suggested bill and refuses what topicBills calls not open", async () => {
    const topic = interpretTopic(word);
    const today = topicToday();
    const suggestions = await suggestionsFor(word, ["wa"]);
    expect(suggestions.rows.length).toBeGreaterThan(0);
    const suggestedIds = suggestions.rows.map((r) => r.id);
    expect(
      await withPublic((c) => validateStartBills(c, { topic, ids: suggestedIds, abbrs: ["wa"], today })),
    ).toBe(true);
    for (const id of suggestedIds) {
      expect(
        await withPublic((c) => validateStartBills(c, { topic, ids: [id], abbrs: ["wa"], today })),
      ).toBe(true);
    }
    const open = await withPublic((c) =>
      topicBills(c, { q: topic.bills, abbr: "wa", group: "open", pageSize: 50, today }),
    );
    const openIdsOnPage = new Set(open.rows.map((r) => r.id));
    for (const id of suggestedIds) expect(openIdsOnPage.has(id)).toBe(true);
    const closedSessionBill = endedIds[1]!;
    const notOpen = [
      ["enacted", enactedId],
      ["session over", closedSessionBill],
      ["identifier-year fallback", fallbackBillId],
    ] as const;
    for (const [label, id] of notOpen) {
      expect(openIdsOnPage.has(id), label).toBe(false);
      expect(
        await withPublic((c) => validateStartBills(c, { topic, ids: [id], abbrs: ["wa"], today })),
        label,
      ).toBe(false);
    }
    const ended = await withPublic((c) =>
      topicBills(c, { q: topic.bills, abbr: "wa", group: "ended", pageSize: 50, today }),
    );
    expect(new Set(ended.rows.map((r) => r.id)).has(closedSessionBill)).toBe(true);
    expect(new Set(ended.rows.map((r) => r.id)).has(fallbackBillId)).toBe(true);
    const enacted = await withPublic((c) =>
      topicBills(c, { q: topic.bills, abbr: "wa", group: "enacted", pageSize: 50, today }),
    );
    expect(new Set(enacted.rows.map((r) => r.id)).has(enactedId)).toBe(true);
  }, 60_000);

  it("tracks nothing and saves no alert when the suggestions render", async () => {
    const before = await sql<{ n: number }>("select count(*)::int as n from app.watchlist_items where workspace_id = $1", [mainWs]);
    const alerts = await sql<{ n: number }>("select count(*)::int as n from app.alert_rules where workspace_id = $1", [mainWs]);
    session.userId = owner.id;
    const topic = interpretTopic(word);
    const tree = StartByTopic({
      slug: mainSlug,
      workspace: "K966 Firm",
      path: `/w/${mainSlug}`,
      jurisdictions: jurisdictions(),
      plan: "firm",
      query: { start: "topic", topic: word, legislature: "wa" },
    });
    expect(tree).toBeTruthy();
    const html = await renderStream(
      EmptyWorkspaceOnboarding({
        slug: mainSlug,
        workspace: "K966 Firm",
        lists: [],
        jurisdictions: jurisdictions(),
        path: `/w/${mainSlug}`,
        plan: "firm",
        query: { start: "topic", topic: word, legislature: "wa" },
      }) as ReactElement,
    );
    expect(html).toContain(topic.raw);
    expect((await sql<{ n: number }>("select count(*)::int as n from app.watchlist_items where workspace_id = $1", [mainWs]))[0]!.n).toBe(before[0]!.n);
    expect((await sql<{ n: number }>("select count(*)::int as n from app.alert_rules where workspace_id = $1", [mainWs]))[0]!.n).toBe(alerts[0]!.n);
  }, 60_000);
});

describe("the reader's choice", () => {
  it("adds ticked bills to the workspace's own list, with audit and Undo", async () => {
    session.userId = owner.id;
    const action = await actionFor(mainSlug, { listId: clientListId });
    const result = await action(choiceForm({ bills: [openIds[0]!, openIds[1]!], list: clientListId }));
    expect(result.ok).toBe(true);
    expect(result.to).toBe(`/w/${mainSlug}?view=table`);
    expect(result.undo).toMatchObject({ slug: mainSlug, kind: "bulk" });
    const rows = await sql<{ name: string; client: string | null; undo: string | null }>(
      `select l.name, l.client_id as client, a.after ->> 'undo' as undo
         from app.watchlist_items wi
         join app.watchlists l on l.id = wi.watchlist_id
         join app.audit_log a on a.workspace_id = wi.workspace_id and a.action = 'item.added'
          and a.target_id = wi.id::text
        where wi.workspace_id = $1 and wi.bill_id = any($2::uuid[])
        order by l.name`,
      [mainWs, [openIds[0]!, openIds[1]!]],
    );
    expect(rows).toHaveLength(2);
    expect(rows.every((r) => r.name === "Workspace bills" && r.client === null)).toBe(true);
    expect(rows.every((r) => r.undo === result.undo!.token)).toBe(true);
    expect(
      (await sql("select 1 from app.watchlist_items where watchlist_id = $1", [clientListId])).length,
    ).toBe(0);
  }, 60_000);

  it("accepts the alert alone with open bills and saves no bills", async () => {
    session.userId = owner.id;
    const fresh = await freshWorkspace("alone", "K966 Alert Alone");
    const action = await actionFor(fresh.slug, { workspace: "K966 Alert Alone" });
    const result = await action(choiceForm({ alert: true, intent: "add" }));
    expect(result.ok).toBe(true);
    expect(result.to).toContain("startSaved=alert");
    expect(await itemCount(fresh.id)).toBe(0);
    const rules = await sql<{ channel: string; key: string }>(
      `select channel, scope->'filter'->>'key' as key from app.alert_rules where workspace_id = $1 order by channel`,
      [fresh.id],
    );
    expect(rules.map((r) => r.channel)).toEqual(["email", "in_app"]);
    expect(new Set(rules.map((r) => r.key)).size).toBe(1);
    const [filter] = await sql<{ q: string; places: string[] }>(
      `select scope->'filter'->>'q' as q, scope->'filter'->'jurisdictions' as places
         from app.alert_rules where workspace_id = $1 limit 1`,
      [fresh.id],
    );
    expect(filter!.q).toBe(interpretTopic(word).bills);
    expect(filter!.places).toEqual(["wa"]);
  }, 60_000);

  it("says Undo removes only the bills when bills and an alert are saved together", async () => {
    session.userId = owner.id;
    const fresh = await freshWorkspace("both", "K966 Both");
    const action = await actionFor(fresh.slug, { workspace: "K966 Both" });
    const result = await action(choiceForm({ bills: [openIds[9]!], alert: true, intent: "add" }));
    expect(result.ok).toBe(true);
    expect(result.undo).toMatchObject({ slug: fresh.slug, kind: "bulk" });
    expect(result.message).toContain("topic alert saved");
    expect(result.message).toContain("Undo removes the bills only, not the topic alert.");
    expect(
      (await sql("select 1 from app.watchlist_items where workspace_id = $1 and bill_id = $2", [fresh.id, openIds[9]!])).length,
    ).toBe(1);
    const rules = await sql("select 1 from app.alert_rules where workspace_id = $1", [fresh.id]);
    expect(rules.length).toBe(2);
  }, 60_000);

  it("adds a valid bill that is not in the current top ten", async () => {
    session.userId = owner.id;
    const top = await suggestionsFor(word, ["wa"]);
    const topIds = new Set(top.rows.map((r) => r.id));
    const outside = openIds.find((id) => !topIds.has(id))!;
    expect(outside).toBeTruthy();
    const fresh = await freshWorkspace("outside", "K966 Outside");
    const action = await actionFor(fresh.slug, { workspace: "K966 Outside" });
    const result = await action(choiceForm({ bills: [outside] }));
    expect(result.ok).toBe(true);
    expect(
      (await sql("select 1 from app.watchlist_items where workspace_id = $1 and bill_id = $2", [fresh.id, outside])).length,
    ).toBe(1);
  }, 60_000);

  it("still adds bills when a chosen legislature cannot take a topic alert", async () => {
    session.userId = owner.id;
    const fresh = await freshWorkspace("place", "K966 Place");
    const action = await actionFor(fresh.slug, { workspace: "K966 Place" });
    const result = await action(
      choiceForm({ bills: [otherOpenIds[0]!], abbrs: ["wa", core.abbr], alert: true, intent: "add" }),
    );
    expect(result.ok).toBe(true);
    expect(
      (await sql("select 1 from app.watchlist_items where workspace_id = $1 and bill_id = $2", [fresh.id, otherOpenIds[0]!])).length,
    ).toBe(1);
    expect((await sql("select 1 from app.alert_rules where workspace_id = $1", [fresh.id])).length).toBe(0);
  }, 60_000);

  it("refuses more than 10 ids, more than 4 legislatures and an empty post without writing", async () => {
    session.userId = owner.id;
    const fresh = await freshWorkspace("limits", "K966 Limits");
    const action = await actionFor(fresh.slug, { workspace: "K966 Limits" });
    const beforeItems = await itemCount(fresh.id);
    const beforeAlerts = (await sql("select 1 from app.alert_rules where workspace_id = $1", [fresh.id])).length;
    const tooManyIds = await action(choiceForm({ bills: openIds.slice(0, 11) }));
    expect(tooManyIds.ok).toBe(false);
    expect(tooManyIds.message).toBe(START_COPY.maxTen);
    const tooManyPlaces = await action(
      choiceForm({ bills: [openIds[0]!], abbrs: ["wa", "or", "ca", "tx", "ny"] }),
    );
    expect(tooManyPlaces.ok).toBe(false);
    expect(tooManyPlaces.message).toBe(START_COPY.maxLegislatures);
    const empty = new FormData();
    empty.set("_inplace", "1");
    const emptyResult = await action(empty);
    expect(emptyResult.ok).toBe(false);
    expect(emptyResult.message).toBe(START_COPY.emptyTopic);
    await expect(action(new FormData())).rejects.toThrow(/startError=emptyTopic/);
    expect(await itemCount(fresh.id)).toBe(beforeItems);
    expect((await sql("select 1 from app.alert_rules where workspace_id = $1", [fresh.id])).length).toBe(beforeAlerts);
  }, 60_000);

  it("links counts with every chosen legislature, from one to the cap, to the topic page's same places", () => {
    expect(MAX_START_LEGISLATURES).toBe(4);
    const pool = ["wa", "or", "ca", "tx"];
    for (let n = 1; n <= MAX_START_LEGISLATURES; n++) {
      const chosen = pool.slice(0, n);
      const href = topicPageHref("acme", interpretTopic("prescription drugs"), chosen, "open");
      const url = new URL(href, "https://k.test");
      expect(url.pathname).toBe("/w/acme/insights/topics");
      expect(url.searchParams.get("status")).toBe("open");
      if (n === 1) {
        expect(url.searchParams.get("state")).toBe(chosen[0]);
        expect(url.searchParams.get("states")).toBeNull();
      } else {
        expect(url.searchParams.get("state")).toBeNull();
        expect(url.searchParams.get("states")).toBe(chosen.join(","));
      }
      const addr = parseTopicAddress(Object.fromEntries(url.searchParams), url.pathname);
      const places = addr.state ? [addr.state] : addr.states;
      expect(places).toEqual(chosen);
      expect(new Set(places)).toEqual(new Set(chosen));
      expect(new Set(addr.topic.abbrs)).toEqual(new Set(chosen));
      expect(addr.states).toEqual(n === 1 ? [] : chosen);
      if (n === 1) {
        expect(addr.state).toBe(chosen[0]);
        expect(addr.limitedPlaces).toEqual([]);
      } else {
        expect(addr.state).toBeNull();
        expect(new Set(addr.limitedPlaces)).toEqual(new Set(chosen));
      }
    }
  });

  it("links counts and ended bills to the topic page with open status and chosen legislatures", () => {
    const multi = topicPageHref("acme", interpretTopic("prescription drugs"), ["wa", "or"], "open");
    const multiUrl = new URL(multi, "https://k.test");
    expect(multiUrl.pathname).toBe("/w/acme/insights/topics");
    expect(multiUrl.searchParams.get("status")).toBe("open");
    expect(multiUrl.searchParams.get("q")).toContain("Washington");
    expect(multiUrl.searchParams.get("q")).toContain("Oregon");
    expect(multiUrl.searchParams.get("state")).toBeNull();
    expect(multiUrl.searchParams.get("states")).toBe("wa,or");
    const one = topicPageHref("acme", interpretTopic("prescription drugs"), ["wa"]);
    const oneUrl = new URL(one, "https://k.test");
    expect(oneUrl.searchParams.get("status")).toBe("ended");
    expect(oneUrl.searchParams.get("state")).toBe("wa");
    expect(oneUrl.searchParams.get("q")).toContain("Washington");
  });

  it("uses the selected workspace list when one is named", async () => {
    session.userId = owner.id;
    const action = await actionFor(mainSlug, { listId: mainListId });
    const result = await action(choiceForm({ bills: [openIds[2]!], list: mainListId }));
    expect(result.ok).toBe(true);
    expect(
      (await sql("select 1 from app.watchlist_items where watchlist_id = $1 and bill_id = $2", [mainListId, openIds[2]!])).length,
    ).toBe(1);
  }, 60_000);

  it("makes Watchlist when the workspace has no list yet", async () => {
    session.userId = owner.id;
    const [ws] = await sql<{ id: string }>("select id from app.workspaces where slug = $1", [noListSlug]);
    const action = await actionFor(noListSlug, { workspace: "K966 No List" });
    const result = await action(choiceForm({ bills: [openIds[3]!] }));
    expect(result.ok).toBe(true);
    const rows = await sql<{ name: string; client: string | null }>(
      `select l.name, wi.client_id as client from app.watchlist_items wi
         join app.watchlists l on l.id = wi.watchlist_id
        where wi.workspace_id = $1`,
      [ws!.id],
    );
    expect(rows).toEqual([{ name: "Watchlist", client: null }]);
  }, 60_000);

  it("holds the Free plan's 25-bill limit and names what was left out", async () => {
    session.userId = owner.id;
    const action = await actionFor(freeSlug, { plan: "public", workspace: "K966 Free" });
    const result = await action(choiceForm({ bills: [openIds[4]!, openIds[5]!] }));
    expect(result.ok).toBe(true);
    expect(result.to).toContain(`/w/${freeSlug}?view=table`);
    expect(result.message).toContain("Not added, because the Free plan tracks up to 25 bills");
    // One added, the other named. The table view opens and shows the refusal.
    const u = new URL(result.to!, "https://k.test");
    expect(u.searchParams.get("error")).toContain("HB ");
    const [ws] = await sql<{ id: string }>("select id from app.workspaces where slug = $1", [freeSlug]);
    expect(await itemCount(ws!.id)).toBe(25);
  }, 60_000);

  it("refuses a forged bill id, a list from another workspace, and an outsider workspace", async () => {
    session.userId = owner.id;
    const action = await actionFor(mainSlug);
    const forged = await action(choiceForm({ bills: ["00000000-0000-4000-8000-000000000000"], alert: true }));
    expect(forged.ok).toBe(false);
    expect(forged.message).toMatch(/Choose bills from the list/);
    const notAllowed = await action(choiceForm({ bills: [endedIds[0]!] }));
    expect(notAllowed.ok).toBe(false);
    const foreignList = await action(choiceForm({ bills: [openIds[0]!], list: otherListId }));
    expect(foreignList.ok).toBe(false);
    expect(foreignList.message).toMatch(/gone or you do not have access/);
    expect((await sql("select 1 from app.watchlist_items where watchlist_id = $1", [otherListId])).length).toBe(0);
    expect((await sql("select 1 from app.alert_rules where workspace_id = $1", [mainWs])).length).toBe(0);

    session.userId = outsider.id;
    const outsiderAction = await actionFor(mainSlug);
    const refused = await outsiderAction(choiceForm({ bills: [openIds[0]!], alert: true }));
    expect(refused.ok).toBe(false);
    expect(refused.message).toMatch(/workspace is gone or you do not have access/);
    expect((await sql("select 1 from app.alert_rules where workspace_id = $1", [mainWs])).length).toBe(0);
  }, 60_000);

  it("checks edit access before any public bill read for a viewer, a client guest and an outsider", async () => {
    for (const [who, expected] of [
      [viewer.id, /role/i],
      [guest.id, /role/i],
      [outsider.id, /workspace is gone or you do not have access/],
    ] as const) {
      session.userId = who;
      const action = await actionFor(mainSlug);
      const publicReads = await import("@/lib/data/public");
      const spy = vi.spyOn(publicReads, "withPublic");
      try {
        const result = await action(choiceForm({ bills: [openIds[0]!], alert: true }));
        expect(result.ok).toBe(false);
        expect(result.message).toMatch(expected);
        expect(spy).not.toHaveBeenCalled();
      } finally {
        spy.mockRestore();
      }
    }
    // The spy sees a real public read for an editor, so the refusals above prove no read ran.
    session.userId = owner.id;
    const allowed = await freshWorkspace("access", "K966 Access");
    const allowedAction = await actionFor(allowed.slug, { workspace: "K966 Access" });
    const publicReads = await import("@/lib/data/public");
    const spy = vi.spyOn(publicReads, "withPublic");
    try {
      const ok = await allowedAction(choiceForm({ alert: true, intent: "alert" }));
      expect(ok.ok).toBe(true);
      expect(spy).toHaveBeenCalled();
    } finally {
      spy.mockRestore();
    }
  }, 60_000);

  it("refuses a viewer and a client guest who post, and hides the form from them", async () => {
    for (const who of [viewer.id, guest.id]) {
      session.userId = who;
      const action = await actionFor(mainSlug);
      const result = await action(choiceForm({ bills: [openIds[0]!], alert: true }));
      expect(result.ok).toBe(false);
      expect(result.message).toMatch(/Viewers cannot add bills|role/i);
      const html = await renderStream(
        (await Home({
          params: Promise.resolve({ ws: pageSlug }),
          searchParams: Promise.resolve({ start: "topic", topic: word, legislature: "wa" }),
        })) as ReactElement,
      );
      expect(html).not.toContain('name="topic"');
      expect(html).not.toContain('name="bills"');
      const { default: Insights } = await import("@/app/w/[ws]/insights/page");
      const insightsHtml = await renderStream(
        (await Insights({
          params: Promise.resolve({ ws: pageSlug }),
          searchParams: Promise.resolve({ start: "topic", topic: word, legislature: "wa" }),
        })) as ReactElement,
      );
      expect(insightsHtml).not.toContain('name="topic"');
      expect(insightsHtml).not.toContain('name="bills"');
    }
    session.userId = outsider.id;
    await expect(
      Home({
        params: Promise.resolve({ ws: pageSlug }),
        searchParams: Promise.resolve({ start: "topic", topic: word, legislature: "wa" }),
      }),
    ).rejects.toThrow("not found");
  }, 60_000);

  it("saves a topic alert with the chosen legislatures and event type, following the plan's email rule", async () => {
    session.userId = owner.id;
    const action = await actionFor(mainSlug, { plan: "firm" });
    const result = await action(choiceForm({ alert: true, intent: "alert" }));
    expect(result.ok).toBe(true);
    expect(result.to).toContain("startSaved=alert");
    const rows = await sql<{
      channel: string;
      event_types: string[];
      key: string;
      filter: Record<string, unknown>;
    }>(
      `select channel, event_types, scope->'filter'->>'key' as key, scope->'filter' as filter
         from app.alert_rules where workspace_id = $1 order by channel`,
      [mainWs],
    );
    expect(rows.map((r) => r.channel)).toEqual(["email", "in_app"]);
    expect(rows.every((r) => r.event_types.join(",") === "bill.introduced")).toBe(true);
    expect(new Set(rows.map((r) => r.key)).size).toBe(1);
    expect(rows[0]!.filter.jurisdictions).toEqual(["wa"]);
    expect(rows[0]!.filter.q).toBe(interpretTopic(word).bills);
    expect(rows[0]!.filter.said).toContain(word);

    // The Free plan saves the in-app alert only; email stays off.
    session.userId = owner.id;
    const freeAction = await actionFor(alertFreeSlug, { plan: "public", workspace: "K966 Free Alert" });
    const freeResult = await freeAction(choiceForm({ alert: true, intent: "alert" }));
    expect(freeResult.ok).toBe(true);
    const [ws] = await sql<{ id: string }>("select id from app.workspaces where slug = $1", [alertFreeSlug]);
    const freeRows = await sql<{ channel: string }>("select channel from app.alert_rules where workspace_id = $1", [ws!.id]);
    expect(freeRows.map((r) => r.channel)).toEqual(["in_app"]);

    // The 25-alert plan limit is saveTopicAlert's own.
    const limitSlug = `k966l-${t}`;
    const limitWs = await makeWorkspace(owner.id, limitSlug, "K966 Alert Limit");
    await sql("update app.workspaces set plan = 'firm' where id = $1", [limitWs]);
    await sql(
      `insert into app.alert_rules (workspace_id, user_id, scope, event_types, channel, cadence)
       select $1, $2,
              jsonb_build_object('filter', jsonb_build_object('key', gen_random_uuid()::text, 'said', 'x', 'q', 'x')),
              array['bill.introduced'], 'in_app', 'instant'
         from generate_series(1, 25)`,
      [limitWs, owner.id],
    );
    session.userId = owner.id;
    const limitAction = await actionFor(limitSlug, { plan: "firm" });
    const limited = await limitAction(choiceForm({ alert: true, intent: "alert" }));
    expect(limited.ok).toBe(false);
    expect(limited.message).toContain("up to 25 topic alerts");
    expect(
      (await sql("select 1 from app.alert_rules where workspace_id = $1", [limitWs])).length,
    ).toBe(25);
  }, 60_000);

  it("uses the no-script redirect when the form is not submitted in place", async () => {
    session.userId = owner.id;
    const action = await actionFor(mainSlug);
    await expect(action(choiceForm({ bills: [openIds[6]!], inPlace: false }))).rejects.toThrow(
      `redirect /w/${mainSlug}?view=table`,
    );
    const alertAction = await actionFor(mainSlug);
    await expect(alertAction(choiceForm({ alert: true, intent: "alert", inPlace: false }))).rejects.toThrow(
      /startSaved=alert/,
    );
  }, 60_000);

  it("posts a real no-script form including the button value", async () => {
    session.userId = owner.id;
    const fresh = await freshWorkspace("noscript", "K966 No Script");
    const topic = interpretTopic(word);
    const suggestions = await withPublic((client) => loadStartSuggestions(client, { topic, abbrs: ["wa"] }));
    const tree = StartSuggestionsView({
      slug: fresh.slug,
      workspace: "K966 No Script",
      path: `/w/${fresh.slug}`,
      plan: "firm",
      jurisdictions: jurisdictions(),
      query: {},
      listId: null,
      rawTopic: word,
      topic,
      abbrs: ["wa"],
      suggestions,
    });
    const html = renderToStaticMarkup(tree as ReactElement);
    expect(html).toMatch(/<button(?=[^>]*name="intent")(?=[^>]*value="add")[^>]*>Add selected bills<\/button>/);
    const action = elements(tree as ReactNode).find((e) => e.type === ActionForm)!.props.action as Action;
    const form = noScriptForm(html, { bill: suggestions.rows[0]!.id });
    expect(form.get("intent")).toBe("add");
    expect(form.get("_inplace")).toBeNull();
    await expect(action(form)).rejects.toThrow(new RegExp(`/w/${fresh.slug}\\?view=table`));
    expect(
      (await sql("select 1 from app.watchlist_items where workspace_id = $1 and bill_id = $2", [fresh.id, suggestions.rows[0]!.id])).length,
    ).toBe(1);

    const alertWs = await freshWorkspace("noscriptalert", "K966 No Script Alert");
    const emptyTree = StartSuggestionsView({
      slug: alertWs.slug,
      workspace: "K966 No Script Alert",
      path: `/w/${alertWs.slug}`,
      plan: "firm",
      jurisdictions: jurisdictions(),
      query: {},
      listId: null,
      rawTopic: word,
      topic,
      abbrs: ["wa"],
      suggestions: { ...suggestions, rows: [], totalOpen: 0 },
    });
    const emptyHtml = renderToStaticMarkup(emptyTree as ReactElement);
    expect(emptyHtml).not.toContain('type="checkbox"');
    expect(emptyHtml).toMatch(/<button(?=[^>]*name="intent")(?=[^>]*value="alert")[^>]*>Save topic alert<\/button>/);
    const emptyAction = elements(emptyTree as ReactNode).find((e) => e.type === ActionForm)!.props.action as Action;
    const alertForm = noScriptForm(emptyHtml);
    expect(alertForm.get("intent")).toBe("alert");
    expect(alertForm.get("alert")).toBeNull();
    await expect(emptyAction(alertForm)).rejects.toThrow(/startSaved=alert/);
    const saved = await sql<{ channel: string; q: string; places: string[] }>(
      `select channel, scope->'filter'->>'q' as q, scope->'filter'->'jurisdictions' as places
         from app.alert_rules where workspace_id = $1 order by channel`,
      [alertWs.id],
    );
    expect(saved.map((r) => r.channel)).toEqual(["email", "in_app"]);
    expect(saved.every((r) => r.q === topic.bills && r.places.length === 1 && r.places[0] === "wa")).toBe(true);
  }, 60_000);

  it("shows a saved confirmation only when this user's matching alert exists", async () => {
    const fresh = await freshWorkspace("saved", "K966 Saved");
    await addMember(editor.id, fresh.id, "editor");
    session.userId = owner.id;
    const query = { start: "topic", topic: word, legislature: "wa", startSaved: "alert" };
    const render = async (user: string, q: Record<string, string | string[] | undefined>) => {
      session.userId = user;
      return renderStream(
        (await Home({ params: Promise.resolve({ ws: fresh.slug }), searchParams: Promise.resolve(q) })) as ReactElement,
      );
    };
    expect(await render(owner.id, query)).not.toContain("Topic alert saved.");
    const action = await actionFor(fresh.slug, { workspace: "K966 Saved" });
    const saved = await action(choiceForm({ alert: true, intent: "alert" }));
    expect(saved.ok).toBe(true);
    expect(await render(owner.id, query)).toContain("Topic alert saved.");
    expect(await render(editor.id, query)).not.toContain("Topic alert saved.");
    expect(await render(owner.id, { ...query, topic: missingWord })).not.toContain("Topic alert saved.");
    expect(await render(owner.id, { ...query, startSaved: "forged" })).not.toContain("Topic alert saved.");
  }, 60_000);
});

describe("few or no open bills, and both pages", () => {
  it("says how many are open and offers the alert and ended-bill link", async () => {
    session.userId = owner.id;
    const html = await renderStream(
      EmptyWorkspaceOnboarding({
        slug: mainSlug,
        workspace: "K966 Firm",
        lists: [],
        jurisdictions: jurisdictions(),
        path: `/w/${mainSlug}`,
        plan: "firm",
        query: { start: "topic", topic: missingWord, legislature: "wa" },
      }) as ReactElement,
    );
    expect(html).toContain("No open bills match this topic in Washington");
    expect(html).toContain("Save topic alert");
    expect(html).not.toContain('name="alert"');
    expect(html).not.toMatch(/name="(?:bill|alert)"/);
    expect(html).not.toContain('data-label="Bill"');
    expect(html).toContain("/insights/topics?");
    expect(html).not.toContain("status=open");
    expect(html).toContain("status=ended");
    expect(html).toContain("See ended bills for this topic");
    expect(html).not.toContain('name="bill"');
  }, 60_000);

  it("asks for another topic when the words name no topic", async () => {
    const html = await renderStream(
      StartByTopic({
        slug: mainSlug,
        workspace: "K966 Firm",
        path: `/w/${mainSlug}`,
        jurisdictions: jurisdictions(),
        plan: "firm",
        query: { start: "topic", topic: "the of and", legislature: "wa" },
      }) as ReactElement,
    );
    expect(html).toContain(START_COPY.noTopic);
    expect(html).not.toContain("Save topic alert");
    expect(html).not.toContain('name="bill"');
  });

  it("shows the start on the home page and the Insights page with the choices in the address", async () => {
    session.userId = owner.id;
    for (const [label, el] of [
      ["home", await Home({
        params: Promise.resolve({ ws: pageSlug }),
        searchParams: Promise.resolve({ start: "topic", topic: word, legislature: "wa" }),
      })],
    ] as const) {
      const html = await renderStream(el as ReactElement);
      expect(html, label).toContain('method="get"');
      expect(html).toContain(`action="/w/${pageSlug}"`);
      expect(html).toContain('name="topic"');
      expect(html).toContain('name="legislature"');
      expect(html).toContain("value=\"wa\"");
      expect(html).toContain("Searched for:");
      expect(html).toContain("As of");
      expect(html).toContain("from Open States");
      expect(html).toContain("Referred to Health Care");
      expect(html).toContain("Add selected bills");
      expect(html).toContain('name="alert"');
      expect(html).toMatch(/name="bill" value="[0-9a-f-]{36}"/);
      expect(html).not.toMatch(/name="bill"[^>]*checked/);
      expect(html).not.toMatch(/name="alert"[^>]*checked/);
    }
    const { default: Insights } = await import("@/app/w/[ws]/insights/page");
    const insightsHtml = await renderStream(
      (await Insights({
        params: Promise.resolve({ ws: pageSlug }),
        searchParams: Promise.resolve({ start: "topic", topic: word, legislature: "wa" }),
      })) as ReactElement,
    );
    expect(insightsHtml).toContain('method="get"');
    expect(insightsHtml).toContain(`action="/w/${pageSlug}/insights"`);
    expect(insightsHtml).toContain("Searched for:");
    expect(insightsHtml).toContain('name="bills"');
  }, 120_000);

  it("works with scripts off through GET form fields and the plain action", async () => {
    session.userId = owner.id;
    const html = await renderStream(
      StartByTopic({
        slug: mainSlug,
        workspace: "K966 Firm",
        path: `/w/${mainSlug}`,
        jurisdictions: jurisdictions(),
        plan: "firm",
        query: { start: "topic", topic: word, legislature: "wa" },
      }) as ReactElement,
    );
    // A GET form carries start, legislature and topic in the address.
    expect(html).toMatch(/<form[^>]*action="\/w\/k966a-[^"]+"[^>]*method="get"/);
    expect(html).toContain('<input type="hidden" name="start" value="topic"');
    expect(html).toContain('name="legislature"');
    expect(html).toContain('name="topic"');
    // Each example is a link carrying the topic in the address.
    expect(html).toContain("start=topic");
    expect(html).toContain("topic=");
  }, 60_000);
});
