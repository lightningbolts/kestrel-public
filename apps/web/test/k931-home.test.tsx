// K-931 against the real database: the empty home page's paste form (who gets it, who may use it,
// what stays after a partly refused paste) and the alert history's setting menu.
import type { ReactElement, ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";

const session = vi.hoisted(() => ({ userId: "" }));
vi.mock("@/lib/auth", async (orig) => ({
  ...(await orig<object>()),
  currentUserId: async () => session.userId,
  requireUserId: async () => session.userId,
}));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: () => undefined, refresh: () => undefined }),
  usePathname: () => "/w/acme",
  useSearchParams: () => new URLSearchParams(),
  redirect: (to: string) => {
    throw new Error(`redirect ${to}`);
  },
  notFound: () => {
    throw new Error("not found");
  },
}));
vi.mock("next/cache", () => ({ revalidatePath: () => undefined }));
vi.mock("@/components/MenuSelect", () => ({
  MenuSelect: ({ name, options }: { name: string; options: { value: string; label: string }[] }) => (
    <ul data-menu={name}>
      {options.map((o) => (
        <li key={o.value} data-value={o.value}>
          {o.label}
        </li>
      ))}
    </ul>
  ),
}));

import AlertHistoryPage from "@/app/w/[ws]/alerts/page";
import Home from "@/app/w/[ws]/(home)/page";
import { AddBills } from "@/app/w/[ws]/lists/[id]/AddBills";
import { EmptyWorkspaceOnboarding } from "@/components/EmptyWorkspaceOnboarding";
import { alertHistoryRules } from "@/lib/data/alertHistory";
import type { BulkResult } from "@/lib/data/lists";
import { addMember, admin, cleanup, inWorkspace, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const t = tag();
const slug = `k931-${t}`;
let core: Core;
let wsId = "";
let owner = "", editor = "", viewer = "", guest = "", outsider = "";

async function sql<R extends object = Record<string, unknown>>(text: string, params: unknown[] = []): Promise<R[]> {
  const c = await admin();
  try {
    return (await c.query<R>(text, params)).rows;
  } finally {
    await c.end();
  }
}

beforeAll(async () => {
  core = await makeCore(t);
  // The paste form offers states and territories, not a test city.
  await sql("update core.jurisdictions set kind = 'territory' where id = $1", [core.jurisdictionId]);
  [owner, editor, viewer, guest, outsider] = (await Promise.all(
    ["Ona", "Eli", "Vic", "Gus", "Ozzy"].map(async (n) => (await makeUser(t, n)).id),
  )) as [string, string, string, string, string];
  wsId = await makeWorkspace(owner, slug, "K931 firm");
  await makeWorkspace(outsider, `k931o-${t}`, "Other firm");
  await addMember(editor, wsId, "editor");
  await addMember(viewer, wsId, "viewer");
  const [client] = await sql<{ id: string }>("insert into app.clients (workspace_id, name) values ($1, 'Nurses') returning id", [wsId]);
  await addMember(guest, wsId, "guest", client!.id);
}, 60_000);

afterAll(async () => {
  await cleanup(t);
}, 60_000);

async function home(user: string, searchParams: Record<string, string> = {}) {
  session.userId = user;
  return renderToStaticMarkup(await Home({ params: Promise.resolve({ ws: slug }), searchParams: Promise.resolve(searchParams) }));
}

type Action = (prev: undefined, form: FormData) => Promise<BulkResult>;

/** The server action the paste form posts to. */
function pasteAction(lists: { id: string; name: string; holder: string }[] = []): Action {
  const find = (node: ReactNode): Action | null => {
    if (Array.isArray(node)) return node.map(find).find(Boolean) ?? null;
    const el = node as ReactElement<{ action?: Action; children?: ReactNode }> | null;
    if (!el?.props) return null;
    return el.type === AddBills ? el.props.action! : find(el.props.children);
  };
  return find(EmptyWorkspaceOnboarding({ slug, workspace: "K931 firm", lists, jurisdictions: [], path: `/w/${slug}` }))!;
}

function paste(user: string, bills: string, action = pasteAction()) {
  session.userId = user;
  const form = new FormData();
  form.set("jurisdiction", core.jurisdictionId);
  form.set("bills", bills);
  return action(undefined, form);
}

const items = async () => (await sql("select 1 from app.watchlist_items where workspace_id = $1", [wsId])).length;

describe("the empty home page", () => {
  it("offers the paste form to people who can add bills, and no one else", async () => {
    const html = await home(owner);
    expect(html).toContain('name="bills"');
    expect(html).toContain("<h2>Track your first bills</h2>");
    // The legislature selector (this file's MenuSelect stand-in) with the loaded legislature.
    expect(html).toMatch(new RegExp(`<ul data-menu="jurisdiction">.*data-value="${core.jurisdictionId}"`));
    expect(await home(editor)).toContain('name="bills"');
    expect(await home(viewer)).not.toContain('name="bills"');
    expect(await home(viewer, { paste: "1" })).not.toContain('name="bills"');
    expect(await home(guest)).not.toContain('name="bills"');
    expect(await home(guest, { paste: "1" })).not.toContain('name="bills"');
  }, 60_000);

  it("refuses a viewer, a guest and an outsider who post to it anyway", async () => {
    for (const who of [viewer, guest, outsider]) {
      expect((await paste(who, "HB 1")).error).toBe("Could not add bills. Check the list and your edit access.");
    }
    expect(await items()).toBe(0);
  }, 60_000);

  it("refuses another workspace's list", async () => {
    const [list] = await sql<{ id: string }>(
      `insert into app.watchlists (workspace_id, name, created_by)
       select id, 'Theirs', $2 from app.workspaces where slug = $1 returning id`,
      [`k931o-${t}`, outsider],
    );
    const forged = pasteAction([{ id: list!.id, name: "Theirs", holder: "Other firm" }]);
    expect((await paste(editor, "HB 1", forged)).error).toContain("Could not add bills");
    expect((await sql("select 1 from app.watchlist_items where watchlist_id = $1", [list!.id])).length).toBe(0);
  }, 60_000);

  // What a browser without scripts then shows is k931-week-focus's.
  it("answers with what was added and refused instead of leaving the page", async () => {
    const result = await paste(editor, "HB 1, HB 999999");
    expect(result.added).toEqual(["HB 1"]);
    expect(result.unresolved).toEqual(["HB 999999"]);
  }, 60_000);

  it("stays on the home page after adding, and shows the bill there", async () => {
    await expect(paste(editor, "HB 2")).rejects.toThrow(`redirect /w/${slug}?view=table`);
    const html = await home(editor, { view: "table" });
    expect(html).toContain("HB 2");
    expect(html).not.toContain('name="bills"');
    // No shown bill has a client, so the table has no Client column.
    expect(html).not.toContain("col-client");
  }, 60_000);
});

describe("the alert history's setting menu", () => {
  /** An editor's bill alert made `age` days ago. */
  const rule = async (age: number, paused = false, types = "{action.added}") => {
    const [r] = await sql<{ id: string }>(
      `insert into app.alert_rules (workspace_id, user_id, scope, event_types, channel, cadence, paused_at, created_at)
       values ($1, $2, $3::jsonb, $4::text[], 'in_app', 'instant', case when $5 then now() end, now() - make_interval(days => $6))
       returning id`,
      [wsId, editor, JSON.stringify({ bills: [core.bills[0]!.id] }), types, paused, age],
    );
    return r!.id;
  };

  const menu = async (searchParams: Record<string, string> = {}) => {
    session.userId = editor;
    const html = renderToStaticMarkup(await AlertHistoryPage({ params: Promise.resolve({ ws: slug }), searchParams: Promise.resolve(searchParams) }));
    return [...html.matchAll(/<li data-value="([^"]*)">([^<]*)</g)].map((m) => ({ id: m[1]!, label: m[2]! }));
  };

  it("lists every setting on the page and the one filtered by, past the 200 oldest", async () => {
    const old: string[] = [];
    for (let i = 0; i < 200; i++) old.push(await rule(300 - i));
    const off = await rule(3, true);
    const removed = await rule(2, true, "{}");
    const quiet = await rule(1);
    const [key] = await sql<{ id: string }>(
      "insert into core.event_keys (bill_id, type, dedupe_key) values ($1, 'action.added', $2) returning id::text",
      [core.bills[0]!.id, `k931-${t}`],
    );
    const [delivery] = await sql<{ id: string }>(
      `insert into app.deliveries (workspace_id, rule_id, user_id, event_id, channel, status)
       values ($1, $2, $3, $4, 'in_app', 'sent') returning id::text`,
      [wsId, old[0], editor, key!.id],
    );
    await sql(
      `insert into app.delivery_rules (delivery_id, rule_id, workspace_id, user_id)
       select $1, x, $2, $3 from unnest($4::uuid[]) as x`,
      [delivery!.id, wsId, editor, [...old, off, removed]],
    );
    try {
      const oldest = await inWorkspace(editor, slug, (tx) => alertHistoryRules(tx), { readOnly: true });
      expect(oldest.map((r) => r.id)).not.toContain(off);

      const onPage = await menu();
      const ids = onPage.map((o) => o.id);
      expect(ids).toEqual([...new Set(ids)]);
      expect(onPage.find((o) => o.id === off)?.label).toContain("(turned off)");
      expect(onPage.find((o) => o.id === removed)?.label).toContain("(removed)");
      // A setting that sent nothing is listed only while it is the filter.
      expect(ids).not.toContain(quiet);
      expect((await menu({ rule: quiet })).map((o) => o.id)).toContain(quiet);
    } finally {
      await sql("delete from app.deliveries where id = $1", [delivery!.id]);
      await sql("delete from core.event_keys where id = $1", [key!.id]);
    }
  }, 120_000);
});
