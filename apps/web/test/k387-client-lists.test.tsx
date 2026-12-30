// K-387 (decision 0456): editors make a list for a client. "New list" offers "List for" (the
// workspace, then each current client) when the workspace has clients, a client's empty folder
// offers the same form set to that client, and the action takes only this workspace's current
// clients, checked in code (AGENTS.md rule 16).
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";

vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: ReactNode; prefetch?: unknown }) => (
    <a href={href} {...{ ...rest, prefetch: undefined }}>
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
vi.mock("next/cache", () => ({ revalidatePath: () => {}, revalidateTag: () => {} }));
const session = vi.hoisted(() => ({ userId: null as string | null }));
vi.mock("@/lib/auth", async (orig) => ({
  ...(await orig<object>()),
  currentUserId: async () => session.userId,
  requireUserId: async () => session.userId!,
}));

import { inWorkspace } from "@/lib/db";
import { createListAction } from "@/lib/actions/workspace";
import { billRows } from "@/lib/data/bills";
import { billPage } from "@/lib/data/billPage";
import { addBills, workspaceHolder } from "@/lib/data/lists";
import { addClient } from "@/lib/data/members";
import { addMember, admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const t = tag();
const firm = `k387firm-${t}`;
const plain = `k387plain-${t}`;
const other = `k387other-${t}`;
let core: Core;
let owner: { id: string };
let viewer: { id: string };
let guest: { id: string };
let firmId: string;
let acme: string;
let beta: string;
let archived: string;
let foreign: string;

async function sql<T extends Record<string, unknown>>(text: string, values: unknown[] = []): Promise<T[]> {
  const c = await admin();
  try {
    return (await c.query<T>(text, values)).rows;
  } finally {
    await c.end();
  }
}

const listCount = async () =>
  Number((await sql<{ n: number }>("select count(*)::int as n from app.watchlists where workspace_id = $1", [firmId]))[0]!.n);

/** Sends the New list form as `userId` and returns where the action redirected. */
async function send(userId: string, slug: string, fields: Record<string, string>): Promise<string> {
  session.userId = userId;
  const form = new FormData();
  for (const [k, v] of Object.entries(fields)) form.set(k, v);
  try {
    await createListAction(slug, form);
  } catch (error) {
    const m = /^redirect:(.*)$/.exec((error as Error).message);
    if (m) return m[1]!;
    throw error;
  }
  throw new Error("no redirect");
}

beforeAll(async () => {
  core = await makeCore(t);
  owner = await makeUser(t, "Dana");
  viewer = await makeUser(t, "Vic");
  guest = await makeUser(t, "Gail");
  firmId = await makeWorkspace(owner.id, firm, "Click Platforms");
  await makeWorkspace(owner.id, plain, "Solo shop");
  await makeWorkspace(owner.id, other, "Other firm");
  await sql("update app.workspaces set plan = 'firm' where slug in ($1, $2)", [firm, other]);
  acme = await inWorkspace(owner.id, firm, (tx) => addClient(tx, "Acme Nurses"));
  beta = await inWorkspace(owner.id, firm, (tx) => addClient(tx, "Beta Farms"));
  archived = await inWorkspace(owner.id, firm, (tx) => addClient(tx, "Gone Co"));
  await sql("update app.clients set archived_at = now() where id = $1", [archived]);
  foreign = await inWorkspace(owner.id, other, (tx) => addClient(tx, "Elsewhere Inc"));
  await addMember(viewer.id, firmId, "viewer");
  await addMember(guest.id, firmId, "guest", acme);
});

afterAll(async () => {
  await cleanup(t);
});

describe("making a list for a client", () => {
  it("gives the list the client, shows its bills in the client's folder, and offers the client as a holder", async () => {
    const to = await send(owner.id, firm, { name: "Acme priorities", clientId: acme });
    const id = /^\/w\/[^/]+\/lists\/([0-9a-f-]{36})$/.exec(to)?.[1];
    expect(id, to).toBeTruthy();
    const [list] = await sql<{ client_id: string | null }>("select client_id from app.watchlists where id = $1", [id]);
    expect(list!.client_id).toBe(acme);

    const bill = core.bills[0]!;
    await inWorkspace(owner.id, firm, (tx) => addBills(tx, id!, core.jurisdictionId, bill.identifier));
    const rows = await inWorkspace(owner.id, firm, (tx) => billRows(tx, { clientId: acme }));
    expect(rows.map((r) => r.billId)).toContain(bill.id);
    const page = await inWorkspace(owner.id, firm, (tx) => billPage(tx, bill.id));
    expect(page!.newHolders.map((h) => h.id)).toEqual(expect.arrayContaining(["", acme, beta]));
    expect(page!.newHolders.find((h) => h.id === "")?.name).toBe(workspaceHolder("Click Platforms"));
  });

  it("makes a list with no client when List for is the workspace", async () => {
    const to = await send(owner.id, firm, { name: "Firm watch", clientId: "" });
    const id = /\/lists\/([0-9a-f-]{36})$/.exec(to)?.[1];
    const [list] = await sql<{ client_id: string | null }>("select client_id from app.watchlists where id = $1", [id]);
    expect(list!.client_id).toBeNull();
  });

  it("refuses another workspace's client, an archived client, and a made-up id, inserting nothing", async () => {
    for (const clientId of [foreign, archived, "0190a1b2-c3d4-7e5f-8a9b-00000000dead", "not-an-id"]) {
      const before = await listCount();
      const to = await send(owner.id, firm, { name: "Sneaky", clientId });
      expect(to, clientId).toBe(`/w/${firm}?error=${encodeURIComponent("Choose a client from the list")}`);
      expect(await listCount(), clientId).toBe(before);
    }
  });

  it("refuses a viewer and a client guest as before", async () => {
    const before = await listCount();
    await expect(send(viewer.id, firm, { name: "Mine", clientId: acme })).rejects.toThrow("Viewers cannot make lists.");
    await expect(send(guest.id, firm, { name: "Mine", clientId: acme })).rejects.toThrow("Viewers cannot make lists.");
    await expect(send(guest.id, firm, { name: "Mine", clientId: "" })).rejects.toThrow("Viewers cannot make lists.");
    expect(await listCount()).toBe(before);
  });
});

async function layout(slug: string): Promise<string> {
  session.userId = owner.id;
  const { default: WorkspaceLayout } = await import("@/app/w/[ws]/layout");
  return renderToStaticMarkup(await WorkspaceLayout({ children: <p>page</p>, params: Promise.resolve({ ws: slug }) }));
}

describe("the New list form", () => {
  it("offers List for, the workspace first and then each current client, defaulting to the workspace", async () => {
    const html = await layout(firm);
    expect(html).toContain("New list");
    expect(html).toContain("List for");
    const at = (s: string) => html.indexOf(s);
    // The label keeps "(the workspace)" on one line with a no-break space (K-927).
    const holder = workspaceHolder("Click Platforms").replace("(the workspace)", "(the\u00a0workspace)");
    expect(at(holder)).toBeGreaterThan(-1);
    expect(at(holder)).toBeLessThan(at("Acme Nurses</option>"));
    expect(at("Acme Nurses</option>")).toBeLessThan(at("Beta Farms</option>"));
    expect(html).not.toContain("Gone Co");
    // Without scripts, the native select submits the workspace by default.
    expect(html).toMatch(/<option value="" selected="">Click Platforms \(the\u00a0workspace\)<\/option>/);
  });

  it("has no List for in a workspace with no clients", async () => {
    const html = await layout(plain);
    expect(html).toContain("New list");
    expect(html).not.toContain("List for");
  });
});

describe("a client's empty folder", () => {
  async function folder(clientId: string): Promise<string> {
    const { default: ClientPage } = await import("@/app/w/[ws]/clients/[id]/page");
    return renderToStaticMarkup(
      await ClientPage({ params: Promise.resolve({ ws: firm, id: clientId }), searchParams: Promise.resolve({}) }),
    );
  }

  it("keeps the sentence and gives editors the form set to that client", async () => {
    session.userId = owner.id;
    const html = await folder(beta);
    expect(html).toContain("No bills for this client yet. Add bills to one of the client&#x27;s lists.");
    expect(html).toContain("List for");
    expect(html).toContain(`<option value="${beta}" selected="">Beta Farms</option>`);
  });

  it("gives a viewer no form", async () => {
    session.userId = viewer.id;
    const html = await folder(beta);
    expect(html).toContain("No bills are tracked for Beta Farms yet.");
    expect(html).not.toContain("List for");
  });
});
