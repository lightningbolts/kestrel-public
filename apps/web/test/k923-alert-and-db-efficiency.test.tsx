// K-923 (decision 0824): an alert opens at once, whatever its save is doing; marking alerts and
// drawing the workspace frame each use one connection after the request resolves its user.
import { readFileSync } from "node:fs";
import type { ReactElement, ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { Client } from "pg";
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { elements, harness, mockReact, render, settle } from "./k435-hooks";
import type { InboxItem } from "@/lib/inboxKinds";

vi.mock("react", async (orig) => mockReact(await orig<Record<string, unknown>>()));
vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: ReactNode; prefetch?: unknown }) => (
    <a href={href} {...{ ...rest, prefetch: undefined }}>
      {children}
    </a>
  ),
  useLinkStatus: () => ({ pending: false }),
}));
const router = vi.hoisted(() => ({ push: vi.fn(), prefetch: vi.fn(), replace: vi.fn(), refresh: vi.fn() }));
vi.mock("next/navigation", () => ({
  notFound: () => {
    throw new Error("notFound");
  },
  redirect: (url: string) => {
    throw new Error(`redirect:${url}`);
  },
  useRouter: () => router,
  usePathname: () => "/w/x",
  useSearchParams: () => new URLSearchParams(),
  useSelectedLayoutSegment: () => null,
}));
const session = vi.hoisted(() => ({ sub: null as string | null }));
vi.mock("next/headers", () => ({
  headers: async () => new Headers(),
  cookies: async () => ({ getAll: () => (session.sub ? [{ name: "sb-test-auth-token", value: "x" }] : []), get: () => undefined, set: () => undefined }),
}));
vi.mock("@/lib/supabase", async (orig) => ({
  ...(await orig<object>()),
  authConfig: () => ({ url: "https://auth.test", key: "test", cookieDomain: undefined }),
  accessTokenFromCookies: () => (session.sub ? "token" : null),
  verifyAccessToken: async () => (session.sub ? { sub: session.sub, user_metadata: { full_name: "Claim Name" } } : null),
}));
const act = vi.hoisted(() => ({ read: vi.fn(), unread: vi.fn(), fetch: vi.fn(), log: [] as string[] }));
vi.mock("@/lib/inboxClient", () => ({ postMarkRead: act.read, postMarkUnread: act.unread, fetchInbox: act.fetch }));

import { AlertBell, BellBody } from "@/components/AlertBell";
import { markAllReadAction, markReadAction, markUnreadAction } from "@/lib/actions/inbox";
import { currentUserId } from "@/lib/auth";
import { headerIdentity, navUser } from "@/lib/data/account";
import { unreadCount } from "@/lib/data/inbox";
import { workspaceMenu } from "@/lib/data/menu";
import { cachedInbox, clearInboxCache, loadInbox } from "@/lib/inboxCache";
import { sendToSelf, setLiveSender } from "@/lib/live/notify";
import * as db from "@/lib/db";
import { admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const item = (id: string, read = false, billId = `b${id}`): InboxItem =>
  ({ id, workspace: "Acme", slug: "acme", billId, identifier: `HB ${id}`, title: "A bill", text: "Passed", on: "2026-12-01", read }) as InboxItem;

describe("the bell opens an alert at once", () => {
  type El = ReactElement<Record<string, unknown>>;
  const draw = () => {
    return elements(render(AlertBell, { unread: 2, user: "u1" }));
  };
  const body = () => draw().find((e) => e.type === BellBody) as El | undefined;
  const openBell = () => {
    (draw().find((e) => e.props.className === "bell-button")!.props.onClick as () => void)();
    return body()!;
  };
  const links = (b: El) => elements(BellBody(b.props as Parameters<typeof BellBody>[0])).filter((e) => e.type === "a" && e.props.onClick);
  const click = (over = {}) => ({ button: 0, metaKey: false, ctrlKey: false, shiftKey: false, altKey: false, preventDefault: vi.fn(), ...over });
  const badge = () => draw().find((e) => e.props.className === "bell-count")?.props.children;

  beforeEach(async () => {
    harness.reset();
    clearInboxCache();
    act.log = [];
    act.read.mockReset().mockImplementation(() => {
      act.log.push("save");
      return new Promise(() => undefined);
    });
    router.push.mockReset().mockImplementation(() => void act.log.push("push"));
    router.prefetch.mockReset();
    vi.stubGlobal("window", { localStorage: { getItem: () => null, setItem: () => undefined } });
    await loadInbox("u1", async () => ({ items: [item("1"), item("2", true), item("3"), item("4", false, "b1"), item("5")], unread: 4 }));
  });
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("navigates and closes while the save is still pending, the navigation first", () => {
    const link = links(openBell())[0]!;
    const e = click();
    (link.props.onClick as (e: unknown) => void)(e);
    expect(e.preventDefault).toHaveBeenCalled();
    expect(router.push).toHaveBeenCalledWith("/w/acme/bills/b1");
    expect(act.log).toEqual(["push", "save"]);
    expect(body()).toBeUndefined();
    expect(cachedInbox("u1")!.items[0]!.read).toBe(true);
    expect(badge()).toBe("1");
  });

  it.each(["null", "rejection"])("reloads even a fresh inbox after a background save fails (%s)", async (failure) => {
    if (failure === "null") act.read.mockResolvedValueOnce(null);
    else act.read.mockRejectedValueOnce(new Error("offline"));
    act.fetch.mockResolvedValueOnce({ items: [item("1")], unread: 3 });
    (links(openBell())[0]!.props.onClick as (e: unknown) => void)(click());
    expect(badge()).toBe("1");
    await settle();
    expect(badge()).toBe("3");
    expect(cachedInbox("u1")!.items[0]!.read).toBe(false);
  });

  it("ignores a late read response after a newer unread toggle", async () => {
    let finish!: (n: number) => void;
    act.read.mockReturnValueOnce(new Promise<number>((resolve) => { finish = resolve; }));
    (links(openBell())[0]!.props.onClick as (e: unknown) => void)(click());
    act.unread.mockResolvedValueOnce(7);
    const toggle = openBell().props.onToggleRead as (item: InboxItem) => void;
    toggle(cachedInbox("u1")!.items[0]!);
    await settle();
    // Marks reach the server in the order they were made (K-925): the unread waits for the read, and
    // the screen shows the reader's choice meanwhile.
    expect(act.unread).not.toHaveBeenCalled();
    expect(cachedInbox("u1")!.items[0]!.read).toBe(false);
    finish(1);
    await settle();
    expect(act.unread).toHaveBeenCalledWith("1");
    expect(badge()).toBe("7");
    expect(cachedInbox("u1")!.items[0]!.read).toBe(false);
    expect(cachedInbox("u1")!.unread).toBe(7);
  });

  it("reconciles a failed earlier mark after a newer mark succeeds", async () => {
    let finish!: (n: null) => void;
    act.read.mockReturnValueOnce(new Promise<null>((resolve) => { finish = resolve; })).mockResolvedValueOnce(1);
    act.fetch.mockResolvedValueOnce({ items: [item("1"), item("3", true)], unread: 1 });
    (links(openBell())[0]!.props.onClick as (e: unknown) => void)(click());
    (links(openBell())[2]!.props.onClick as (e: unknown) => void)(click());
    await settle();
    finish(null);
    await settle();
    expect(cachedInbox("u1")!.items.map((i) => [i.id, i.read])).toEqual([["1", false], ["3", true]]);
    expect(badge()).toBe("1");
  });

  it("leaves a new-tab click to the browser, and still marks the alert read", () => {
    const e = click({ metaKey: true });
    (links(openBell())[0]!.props.onClick as (e: unknown) => void)(e);
    expect(e.preventDefault).not.toHaveBeenCalled();
    expect(router.push).not.toHaveBeenCalled();
    expect(act.read).toHaveBeenCalledWith("1");
    expect(body()).toBeDefined();
  });

  it("leaves bill pages untouched until a click", () => {
    const rows = links(openBell());
    expect(rows).toHaveLength(5);
    for (const row of rows) {
      expect(row.props.onPointerEnter).toBeUndefined();
      expect(row.props.onFocus).toBeUndefined();
    }
    // The hook harness skips effects, including any prefetch added on open.
    expect(readFileSync(new URL("../components/AlertBell.tsx", import.meta.url), "utf8")).not.toContain("router.prefetch");
    expect(router.prefetch).not.toHaveBeenCalled();
    expect(router.push).not.toHaveBeenCalled();
  });
});

it("refuses an account deleted between requests", async () => {
  session.sub = "account";
  vi.spyOn(db, "userFor").mockResolvedValueOnce("u1").mockResolvedValueOnce(null);
  vi.spyOn(db, "signIn").mockRejectedValueOnce(new Error("account deleted"));
  try {
    expect(await currentUserId()).toBe("u1");
    await expect(currentUserId()).rejects.toThrow("account deleted");
  } finally {
    session.sub = null;
    vi.restoreAllMocks();
  }
});

describe("one connection each", () => {
  const t = tag();
  const slugs = { a: `k923a-${t}`, b: `k923b-${t}` };
  let core: Core;
  let ann: { id: string };
  let ben: { id: string };
  const ws: string[] = [];
  const mine: string[] = [];
  let bens = "";
  let opened = 0;

  async function sql<R extends object>(text: string, params: unknown[] = []): Promise<R[]> {
    const c = await admin();
    try {
      return (await c.query<R>(text, params)).rows;
    } finally {
      await c.end();
    }
  }
  const authId = async (id: string) => (await sql<{ a: string }>("select auth_user_id as a from app.users where id = $1", [id]))[0]!.a;

  beforeAll(async () => {
    core = await makeCore(t);
    ann = await makeUser(t, "Ann");
    ben = await makeUser(t, "Ben");
    ws.push(await makeWorkspace(ann.id, slugs.a, "Ann firm"), await makeWorkspace(ann.id, slugs.b, "Ann coalition"));
    const benWs = await makeWorkspace(ben.id, `k923c-${t}`, "Ben firm");
    ws.push(benWs);
    const deliver = async (user: string, workspace: string, n: number, status = "sent") => {
      const [key] = await sql<{ id: string }>(
        "insert into core.event_keys (bill_id, type, dedupe_key) values ($1, 'action.added', $2) returning id",
        [core.bills[0]!.id, `k923-${t}-${user}-${n}`],
      );
      const [rule] = await sql<{ id: string }>(
        `insert into app.alert_rules (workspace_id, user_id, scope, event_types, channel, cadence)
         values ($1, $2, $3::jsonb, '{action.added}', 'in_app', 'instant') returning id`,
        [workspace, user, JSON.stringify({ bills: [core.bills[0]!.id] })],
      );
      const [d] = await sql<{ id: string }>(
        `insert into app.deliveries (workspace_id, rule_id, user_id, event_id, channel, status, sent_at)
         values ($1, $2, $3, $4, 'in_app', $5, now()) returning id::text`,
        [workspace, rule!.id, user, key!.id, status],
      );
      return d!.id;
    };
    for (let n = 0; n < 3; n++) mine.push(await deliver(ann.id, ws[n % 2]!, n));
    // Not sent yet, so neither the badge nor the nav bar's count includes it.
    await deliver(ann.id, ws[0]!, 9, "pending");
    bens = await deliver(ben.id, benWs, 0);
    session.sub = await authId(ann.id);
  }, 60_000);

  afterAll(async () => {
    session.sub = null;
    await sql("delete from app.deliveries where workspace_id = any($1)", [ws]);
    await cleanup(t);
  }, 60_000);

  beforeEach(() => {
    opened = 0;
    const connect = Client.prototype.connect as (...a: unknown[]) => unknown;
    vi.spyOn(Client.prototype, "connect").mockImplementation(function (this: Client, ...a: unknown[]) {
      opened++;
      return connect.apply(this, a);
    } as typeof Client.prototype.connect);
  });
  afterEach(() => {
    vi.restoreAllMocks();
    setLiveSender(null);
  });

  it("uses one connection after authentication to mark, count and notify every workspace", async () => {
    const told: string[] = [];
    setLiveSender(async (id, envelope) => {
      expect(envelope.audience).toEqual({ to: "self", user: ann.id });
      told.push(id);
    });
    vi.spyOn(db, "userFor").mockResolvedValue(ann.id);
    const once = async (run: () => Promise<number | null>) => {
      opened = 0;
      told.length = 0;
      const n = await run();
      expect(opened).toBe(1);
      expect([...told].sort()).toEqual(ws.slice(0, 2).sort());
      return n;
    };
    expect(await once(() => markReadAction(mine[0]!))).toBe(2);
    expect(await once(() => markUnreadAction(mine[0]!))).toBe(3);
    // Another user's alert, and an id that is no delivery, change nothing.
    expect(await once(() => markReadAction(bens))).toBe(3);
    expect(await once(() => markReadAction("not-an-id"))).toBe(3);
    expect(await unreadCount(ben.id)).toBe(1);
    expect(await once(() => markAllReadAction())).toBe(0);
    expect(await unreadCount(ann.id)).toBe(0);
    await sql("update app.deliveries set read_at = null where user_id = $1", [ann.id]);
  });

  it("still reads the workspaces itself for a caller that does not pass them", async () => {
    const told: string[] = [];
    setLiveSender(async (id) => void told.push(id));
    await sendToSelf(ann.id, "inbox");
    expect(told.sort()).toEqual(ws.slice(0, 2).sort());
    expect(opened).toBe(1);
  });

  it("counts the nav bar's unread alerts as the bell does", async () => {
    expect((await navUser(ann.id))!.unread).toBe(3);
    expect(await unreadCount(ann.id)).toBe(3);
  });

  it("draws the workspace frame on one connection after authentication, with what the separate reads returned", async () => {
    await sql("update app.users set bill_open = 'panel' where id = $1", [ann.id]);
    const identity = (await headerIdentity(ann.id))!;
    const menu = await workspaceMenu(ann.id);
    const { default: Layout } = await import("@/app/w/[ws]/layout");
    vi.spyOn(db, "userFor").mockResolvedValue(ann.id);
    opened = 0;
    const tree = await Layout({ children: <p>page body</p>, params: Promise.resolve({ ws: slugs.a }) });
    expect(opened).toBe(1);
    const frame = tree as ReactElement<{ bar: ReactElement<Record<string, unknown>>; children: ReactNode }>;
    expect(frame.props.bar.props).toMatchObject({ unread: 3, user: ann.id, profile: identity, workspaceName: "Ann firm" });
    expect(elements(frame.props.children).some((e) => e.props.value === "panel")).toBe(true);
    const html = renderToStaticMarkup(tree);
    expect(html).toContain("page body");
    expect(menu.workspaces).toHaveLength(2);
    for (const w of menu.workspaces) expect(html).toContain(w.name);
  });

  it("keeps the frame closed to a user outside the workspace", async () => {
    const { default: Layout } = await import("@/app/w/[ws]/layout");
    await expect(Layout({ children: null, params: Promise.resolve({ ws: `k923c-${t}` }) })).rejects.toThrow("notFound");
  });

  it("falls back to the session's claims when the profile has no name", async () => {
    const [{ name }] = (await sql<{ name: string }>("select name from app.users where id = $1", [ann.id])) as [{ name: string }];
    await sql("update app.users set name = null where id = $1", [ann.id]);
    const { default: Layout } = await import("@/app/w/[ws]/layout");
    const tree = (await Layout({ children: null, params: Promise.resolve({ ws: slugs.a }) })) as ReactElement<{ bar: ReactElement<{ profile: { name: string } }> }>;
    expect(tree.props.bar.props.profile.name).toBe("Claim Name");
    await sql("update app.users set name = $2 where id = $1", [ann.id, name]);
  });
});
