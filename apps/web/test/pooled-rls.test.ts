// Pooled RLS (AGENTS.md section 6): two users' requests on one pooled connection. The second
// request never sees the first user's rows, because app.user_id is set per transaction.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { asUser, inWorkspace } from "@/lib/db";
import { createList, folderTree } from "@/lib/data/lists";
import { handleMessage } from "@/lib/bot/executor";
import { admin, cleanup, makeUser, makeWorkspace, tag, webClient } from "./fixtures";

const t = tag();
let shared: Client;
let alice: { id: string; email: string };
let bob: { id: string; email: string };

beforeAll(async () => {
  alice = await makeUser(t, "Alice");
  bob = await makeUser(t, "Bob");
  await makeWorkspace(alice.id, `alice-${t}`, "Alice firm");
  await makeWorkspace(bob.id, `bob-${t}`, "Bob firm");
  await inWorkspace(alice.id, `alice-${t}`, (tx) => createList(tx, "Alice housing bills", null));
  // The bot tables (K-78): each user links their own address on a Team workspace.
  const c = await admin();
  try {
    await c.query("update app.workspaces set plan = 'team' where slug in ($1, $2)", [`alice-${t}`, `bob-${t}`]);
  } finally {
    await c.end();
  }
  for (const [u, slug] of [[alice, `alice-${t}`], [bob, `bob-${t}`]] as const) {
    await inWorkspace(u.id, slug, (tx) =>
      tx.client.query(
        `insert into app.channel_identities (workspace_id, user_id, provider, external_id, verified_at)
         values ($1, $2, 'email', lower($3), now())`,
        [tx.ws.id, u.id, u.email],
      ),
    );
  }
  shared = await webClient();
});

afterAll(async () => {
  await shared?.end();
  await cleanup(t);
});

async function setting(client: Client): Promise<string> {
  const r = await client.query<{ v: string | null }>("select current_setting('app.user_id', true) as v");
  return r.rows[0]?.v ?? "";
}

describe("pooled RLS", () => {
  it("does not carry one user's id into the next request on the same connection", async () => {
    const first = await asUser(
      alice.id,
      async (_db, client) =>
        (await client.query<{ name: string }>("select name from app.watchlists")).rows.map((r) => r.name),
      { client: shared },
    );
    expect(first).toContain("Alice housing bills");
    expect(await setting(shared)).toBe("");

    const second = await asUser(
      bob.id,
      async (_db, client) => ({
        lists: (await client.query("select id from app.watchlists")).rowCount,
        workspaces: (await client.query<{ slug: string }>("select slug from app.workspaces")).rows.map((r) => r.slug),
      }),
      { client: shared },
    );
    expect(second.lists).toBe(0);
    expect(second.workspaces).toEqual([`bob-${t}`]);
  });

  it("clears the id after a rolled-back request", async () => {
    await expect(
      asUser(
        alice.id,
        async (_db, client) => {
          await client.query("select 1");
          throw new Error("request failed");
        },
        { client: shared },
      ),
    ).rejects.toThrow("request failed");
    expect(await setting(shared)).toBe("");
    const anon = await asUser(null, async (_db, client) => (await client.query("select id from app.watchlists")).rowCount, {
      client: shared,
    });
    expect(anon).toBe(0);
  });

  it("keeps workspace helpers apart on one connection", async () => {
    const a = await inWorkspace(alice.id, `alice-${t}`, (tx) => folderTree(tx), { client: shared });
    await expect(inWorkspace(bob.id, `alice-${t}`, (tx) => folderTree(tx), { client: shared })).rejects.toThrow(
      "workspace",
    );
    const b = await inWorkspace(bob.id, `bob-${t}`, (tx) => folderTree(tx), { client: shared });
    expect(JSON.stringify(a)).toContain("Alice housing bills");
    expect(JSON.stringify(b)).not.toContain("Alice housing bills");
  });

  it("keeps one member's bot rows out of the next member's request on the same connection", async () => {
    const first = await handleMessage(
      { channel: "email", sender: alice.email, messageId: `<pooled-a-${t}@k09.test>`, text: "Hello there" },
      { client: shared },
    );
    expect(first.outcome).toBe("failed");
    expect(await setting(shared)).toBe("");
    await handleMessage(
      { channel: "email", sender: bob.email, messageId: `<pooled-b-${t}@k09.test>`, text: "Hello again" },
      { client: shared },
    );
    const seen = await asUser(
      bob.id,
      async (_db, client) => ({
        messages: (await client.query<{ raw: string }>("select raw_input as raw from app.bot_messages")).rows.map((r) => r.raw),
        identities: (await client.query<{ e: string }>("select external_id as e from app.channel_identities")).rows.map((r) => r.e),
      }),
      { client: shared },
    );
    expect(seen.messages).toEqual(["Hello again"]);
    expect(seen.identities).toEqual([bob.email.toLowerCase()]);
    expect(await setting(shared)).toBe("");
  });

  it("never sets app.user_id at session level", async () => {
    await asUser(alice.id, async () => undefined, { client: shared });
    const r = await shared.query<{ v: string | null }>(
      "select setting as v from pg_settings where name = 'app.user_id'",
    );
    expect(r.rows[0]?.v ?? "").toBe("");
  });
});
