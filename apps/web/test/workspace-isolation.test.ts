import { workspaceItems } from "@/lib/data/workspaceSearch";
// Workspace isolation (AGENTS.md section 6): direct SQL as a user in two workspaces returns no
// row from a third workspace, in any app table that holds workspace data.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { asUser, inWorkspace, NotFound } from "@/lib/db";
import { addBills, createList } from "@/lib/data/lists";
import { addClient } from "@/lib/data/members";
import { admin, cleanup, makeCore, makeUser, makeWorkspace, tag, workspaceTables, type Core } from "./fixtures";

vi.mock("next/headers", () => ({ cookies: async () => ({ get: () => undefined }) }));
const session = vi.hoisted(() => ({ id: null as string | null }));
vi.mock("@/lib/auth", () => ({ currentUserId: async () => session.id }));

const t = tag();
let core: Core;
let user: { id: string };
let other: { id: string };
let w1: string;
let w2: string;
let w3: string;
let tables: string[];

/** Fill one workspace with a client, a list, items, a note, a draft, a report, a lobbying entry, and audit rows. */
async function fill(userId: string, slug: string, label: string) {
  await inWorkspace(userId, slug, async (tx) => {
    const clientId = await addClient(tx, `${label} client`);
    const listId = await createList(tx, `${label} list`, clientId);
    await addBills(tx, listId, core.jurisdictionId, "HB 1, HB 2");
    await tx.client.query(
      "insert into app.notes (workspace_id, bill_id, author_id, body) values ($1, $2, $3, $4)",
      [tx.ws.id, core.bills[0]!.id, userId, `${label} note`],
    );
    await tx.client.query(
      `insert into app.amendment_drafts (workspace_id, bill_version_id, client_id, title, author_id)
       values ($1, $2, $3, $4, $5)`,
      [tx.ws.id, core.versionId, clientId, `${label} draft`, userId],
    );
    await tx.client.query(
      `insert into app.reports (workspace_id, client_id, name, kind, params, format, created_by)
       values ($1, $2, $3, 'weekly', '{}', 'pdf', $4)`,
      [tx.ws.id, clientId, `${label} report`, userId],
    );
    // The lobbying log (K-63), as direct SQL: the helper's Firm plan gate is app code, not policy.
    await tx.client.query(
      `insert into app.lobby_activity (workspace_id, lobbyist_id, client_id, activity_on, bill_id, subject, created_by)
       values ($1, $2, $3, '2027-02-02', $4, $5, $2)`,
      [tx.ws.id, userId, clientId, core.bills[0]!.id, `${label} lobbying`],
    );
    // The bot tables (K-78): a linked address and one command it sent.
    const email = (await tx.client.query<{ email: string }>("select email from app.users where id = $1", [userId])).rows[0]!.email;
    const identity = await tx.client.query<{ id: string }>(
      `insert into app.channel_identities (workspace_id, user_id, provider, external_id, verified_at)
       values ($1, $2, 'email', lower($3), now()) returning id`,
      [tx.ws.id, userId, email],
    );
    await tx.client.query(
      `insert into app.bot_messages (workspace_id, user_id, identity_id, channel, external_message_id, raw_input, parser, status)
       values ($1, $2, $3, 'email', $4, 'track HB 1', 'regex', 'success')`,
      [tx.ws.id, userId, identity.rows[0]!.id, `<${label}-${t}@k09.test>`],
    );
  });
}

beforeAll(async () => {
  core = await makeCore(t);
  user = await makeUser(t, "Dana");
  other = await makeUser(t, "Omar");
  w1 = await makeWorkspace(user.id, `one-${t}`, "Firm one");
  w2 = await makeWorkspace(user.id, `two-${t}`, "Firm two");
  w3 = await makeWorkspace(other.id, `three-${t}`, "Firm three");
  await fill(user.id, `one-${t}`, "One");
  await fill(user.id, `two-${t}`, "Two");
  await fill(other.id, `three-${t}`, "Three");
  const c: Client = await admin();
  try {
    tables = await workspaceTables(c);
  } finally {
    await c.end();
  }
});

afterAll(async () => {
  await cleanup(t);
});

describe("workspace isolation", () => {
  it("covers the workspace tables", () => {
    for (const name of ["watchlists", "watchlist_items", "notes", "amendment_drafts", "reports", "clients", "audit_log", "memberships", "lobby_activity", "channel_identities", "bot_messages"]) {
      expect(tables).toContain(name);
    }
  });

  it("returns no row from the third workspace in any app table", async () => {
    const seen = await asUser(user.id, async (_db, client) => {
      const out: Record<string, string[]> = {};
      for (const table of tables) {
        const r = await client.query<{ workspace_id: string }>(
          // A public row of a mixed table (ai_outputs, K-725) has no workspace and is no leak.
          `select distinct workspace_id::text from app.${table} where workspace_id is not null`,
        );
        out[table] = r.rows.map((row) => row.workspace_id);
      }
      return out;
    }, { readOnly: true });
    for (const table of tables) {
      expect(seen[table], table).not.toContain(w3);
      for (const ws of seen[table]!) expect([w1, w2], table).toContain(ws);
    }
    // And the user does see their own two workspaces' rows.
    expect(new Set(seen.watchlist_items)).toEqual(new Set([w1, w2]));
    expect(new Set(seen.notes)).toEqual(new Set([w1, w2]));
    expect(new Set(seen.lobby_activity)).toEqual(new Set([w1, w2]));
    expect(new Set(seen.channel_identities)).toEqual(new Set([w1, w2]));
    expect(new Set(seen.bot_messages)).toEqual(new Set([w1, w2]));
  });

  it("hides the third workspace itself", async () => {
    const slugs = await asUser(user.id, async (_db, client) =>
      (await client.query<{ id: string }>("select id from app.workspaces where id = $1", [w3])).rowCount,
    );
    expect(slugs).toBe(0);
    await expect(inWorkspace(user.id, `three-${t}`, async () => "opened")).rejects.toBeInstanceOf(NotFound);
  });

  it("rejects a write into the third workspace", async () => {
    await expect(
      asUser(user.id, async (_db, client) => {
        await client.query(
          "insert into app.notes (workspace_id, bill_id, author_id, body) values ($1, $2, $3, 'sneak')",
          [w3, core.bills[0]!.id, user.id],
        );
      }),
    ).rejects.toThrow(/row-level security/);
    const changed = await asUser(user.id, async (_db, client) =>
      (await client.query("update app.watchlists set name = 'renamed' where workspace_id = $1", [w3])).rowCount,
    );
    expect(changed).toBe(0);
    const c = await admin();
    try {
      const r = await c.query("select 1 from app.watchlists where workspace_id = $1 and name = 'renamed'", [w3]);
      expect(r.rowCount).toBe(0);
    } finally {
      await c.end();
    }
  });

  it("filters by workspace in app code too", async () => {
    // Inside workspace one, the helper's own filter keeps workspace two's rows out, although
    // row-level security would let this user read them.
    const names = await inWorkspace(user.id, `one-${t}`, async (tx) =>
      (await tx.client.query<{ name: string }>("select name from app.watchlists where workspace_id = $1", [tx.ws.id]))
        .rows.map((r) => r.name),
    );
    expect(names).toEqual(["One list"]);
  });
});

it("limits search to the authenticated membership and selected workspace", async () => {
  const slug = `one-${t}`;
  expect(await workspaceItems(null, slug, "One")).toEqual([]);
  expect(await workspaceItems(other.id, slug, "One")).toEqual([]);
  expect(await workspaceItems(user.id, slug, "Two")).toEqual([]);
  expect((await workspaceItems(user.id, slug, "One")).map(i => i.title).sort())
    .toEqual(["One client", "One draft", "One list"]);
});

it("never serves workspace or chat results to an anonymous request with the same URL", async () => {
  const { GET } = await import("@/app/api/search/route");
  const url = `https://k.test/api/search?q=One&ws=one-${t}`;
  session.id = user.id;
  const signed = await GET(new Request(url));
  session.id = null;
  expect(signed.headers.get("cache-control")).toContain("no-store");
  expect((await signed.json()).groups).toContainEqual(expect.objectContaining({ kind: "workspace" }));
  const anonymous = await GET(new Request(url));
  expect(anonymous.status).toBe(200);
  const kinds = (await anonymous.json()).groups.map((g: { kind: string }) => g.kind);
  expect(kinds).not.toContain("workspace");
  expect(kinds).not.toContain("chats");
});
