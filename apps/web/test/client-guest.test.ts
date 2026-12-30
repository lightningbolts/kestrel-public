// Client guest boundary (AGENTS.md section 6; spec section 6): a client guest cannot read
// another client's bill, note, or draft, and sees only what is shared with their client.
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { asUser, inWorkspace } from "@/lib/db";
import { billRows } from "@/lib/data/bills";
import { billPage } from "@/lib/data/billPage";
import { addBills, createList, folderTree } from "@/lib/data/lists";
import { addClient } from "@/lib/data/members";
import { readFields, setPosition } from "@/lib/data/positions";
import { addMember, admin, cleanup, makeCore, makeUser, makeWorkspace, tag, type Core } from "./fixtures";

const t = tag();
const slug = `firm-${t}`;
let core: Core;
let owner: { id: string };
let guest: { id: string };
let ws: string;
let c1: string;
let c2: string;

beforeAll(async () => {
  core = await makeCore(t);
  owner = await makeUser(t, "Owen");
  guest = await makeUser(t, "Gail");
  ws = await makeWorkspace(owner.id, slug, "Guest test firm");
  await inWorkspace(owner.id, slug, async (tx) => {
    c1 = await addClient(tx, "Tenants Union");
    c2 = await addClient(tx, "Water District");
    const l1 = await createList(tx, "Tenants bills", c1);
    const l2 = await createList(tx, "Water bills", c2);
    const firm = await createList(tx, "Firm-wide bills", null);
    await addBills(tx, l1, core.jurisdictionId, "HB 1");
    await addBills(tx, l2, core.jurisdictionId, "HB 2");
    await addBills(tx, firm, core.jurisdictionId, "HB 3");
    // K-88: a graded position on each bill, held for its list's client (or the firm's own).
    const items = await tx.client.query<{ bill_id: string; client_id: string | null }>(
      "select bill_id, client_id from app.watchlist_items where workspace_id = $1",
      [tx.ws.id],
    );
    for (const i of items.rows) {
      const grade = i.client_id === c1 ? "oppose_unless_amended" : i.client_id === c2 ? "support" : "neutral";
      await setPosition(tx, i.bill_id, i.client_id, readFields({ grade, reason: `Reason for ${grade}` })!);
    }
    for (const [bill, client] of [[core.bills[0]!.id, c1], [core.bills[1]!.id, c2]] as const) {
      await tx.client.query(
        "insert into app.notes (workspace_id, bill_id, client_id, author_id, body) values ($1, $2, $3, $4, 'internal')",
        [tx.ws.id, bill, client, owner.id],
      );
    }
    for (const [client, status, title] of [
      [c1, "client", "Tenants draft for review"],
      [c1, "drafting", "Tenants draft in progress"],
      [c2, "client", "Water draft for review"],
    ] as const) {
      await tx.client.query(
        `insert into app.amendment_drafts (workspace_id, bill_version_id, client_id, title, status, author_id)
         values ($1, $2, $3, $4, $5, $6)`,
        [tx.ws.id, core.versionId, client, title, status, owner.id],
      );
    }
    for (const [client, shared, name] of [
      [c1, true, "Tenants weekly"],
      [c1, false, "Tenants internal"],
      [c2, true, "Water weekly"],
    ] as const) {
      await tx.client.query(
        `insert into app.reports (workspace_id, client_id, name, kind, params, format, shared_with_client, created_by)
         values ($1, $2, $3, 'weekly', '{}', 'pdf', $4, $5)`,
        [tx.ws.id, client, name, shared, owner.id],
      );
    }
  });
  await addMember(guest.id, ws, "guest", c1);
  // Workspace AI answers (K-729): one workspace-wide, and one scoped to each client. RLS through
  // app.memberships must give the guest only client A's.
  const c = await admin();
  try {
    for (const [i, [client, body]] of ([[null, "answer for the workspace"], [c1, "answer for client A"], [c2, "answer for client B"]] as const).entries()) {
      await c.query(
        `insert into app.ai_outputs (cache_key, subject_kind, subject_id, facts_sha256, task, audience, length, format,
           language, preset_version, provider, mode, model, prompt_template, text_sha256, input_chars, text_chars,
           status, claimed_at, visibility, workspace_id, client_id, body)
         values ($1, 'ws_insights', $2, repeat('f', 64), 'ws_brief', 'public', 'words_100', 'paragraph', 'en',
                 's1', 'anthropic', 'byok', 'claude-x', 't', repeat('f', 64), 10, 10, 'done', now(), 'workspace', $3, $4, $5)`,
        [`${t}${i}`.padEnd(64, "0"), ws, ws, client, body],
      );
    }
  } finally {
    await c.end();
  }
});

afterAll(async () => {
  await cleanup(t);
});

async function asGuest<T>(sql: string, params: unknown[] = []): Promise<T[]> {
  return asUser(guest.id, async (_db, client) => (await client.query(sql, params)).rows as T[], { readOnly: true });
}

describe("client guest boundary", () => {
  it("sees only their client's bills", async () => {
    const rows = await inWorkspace(guest.id, slug, (tx) => billRows(tx));
    expect(rows.map((r) => r.identifier)).toEqual(["HB 1"]);
    const direct = await asGuest<{ bill_id: string }>("select bill_id from app.watchlist_items");
    expect(direct.map((r) => r.bill_id)).toEqual([core.bills[0]!.id]);
  });

  it("sees only their client's lists and client folder", async () => {
    const tree = await inWorkspace(guest.id, slug, (tx) => folderTree(tx));
    expect(tree.lists.map((l) => l.name)).toEqual(["Tenants bills"]);
    expect(tree.clients.map((c) => c.id)).toEqual([c1]);
  });

  it("cannot open another client's bill or a firm-wide bill", async () => {
    const own = await inWorkspace(guest.id, slug, (tx) => billPage(tx, core.bills[0]!.id));
    expect(own?.bill.identifier).toBe("HB 1");
    expect(own?.items.every((i) => i.clientName === "Tenants Union")).toBe(true);
    expect(await inWorkspace(guest.id, slug, (tx) => billPage(tx, core.bills[1]!.id))).toBeNull();
    expect(await inWorkspace(guest.id, slug, (tx) => billPage(tx, core.bills[2]!.id))).toBeNull();
  });

  it("reads only their client's positions (K-88)", async () => {
    const direct = await asGuest<{ grade: string; client_id: string | null }>(
      "select grade, client_id from app.positions",
    );
    expect(direct).toEqual([{ grade: "oppose_unless_amended", client_id: c1 }]);
    const page = await inWorkspace(guest.id, slug, (tx) => billPage(tx, core.bills[0]!.id));
    expect(page?.positions.map((p) => [p.grade, p.clientName, p.reason])).toEqual([
      ["oppose_unless_amended", "Tenants Union", "Reason for oppose_unless_amended"],
    ]);
  });

  it("gets a position's draft link only for a draft shared with them (K-88)", async () => {
    const draft = async (title: string) =>
      inWorkspace(owner.id, slug, async (tx) => {
        const { rows } = await tx.client.query<{ id: string }>(
          "select id from app.amendment_drafts where workspace_id = $1 and title = $2",
          [tx.ws.id, title],
        );
        const id = rows[0]!.id;
        const f = readFields({
          grade: "oppose_unless_amended",
          reason: "Reason for oppose_unless_amended",
          draftId: id,
        })!;
        expect(await setPosition(tx, core.bills[0]!.id, c1, f)).toBe("saved");
        return id;
      });
    const linked = async (user: string) =>
      (await inWorkspace(user, slug, (tx) => billPage(tx, core.bills[0]!.id)))!.positions.find((p) => p.clientId === c1)
        ?.draftId;
    // A draft still in progress is not shared with the client: its id never reaches the guest.
    const hidden = await draft("Tenants draft in progress");
    expect(await linked(owner.id)).toBe(hidden);
    expect(await linked(guest.id)).toBeNull();
    // A draft marked for the client is, so the guest sees which draft the position names.
    const shared = await draft("Tenants draft for review");
    expect(await linked(guest.id)).toBe(shared);
  });

  it("reads no notes", async () => {
    expect(await asGuest("select id from app.notes")).toEqual([]);
  });

  it("reads only their client's drafts marked for the client", async () => {
    const drafts = await asGuest<{ title: string }>("select title from app.amendment_drafts");
    expect(drafts.map((d) => d.title)).toEqual(["Tenants draft for review"]);
  });

  it("reads only reports shared with their client", async () => {
    const reports = await asGuest<{ name: string }>("select name from app.reports");
    expect(reports.map((r) => r.name)).toEqual(["Tenants weekly"]);
  });

  it("reads only the AI answers scoped to their client (K-729)", async () => {
    const rows = await asGuest<{ body: string }>(
      "select body from app.ai_outputs where workspace_id = $1 order by body",
      [ws],
    );
    expect(rows.map((r) => r.body)).toEqual(["answer for client A"]);
    const ownerSees = await asUser(owner.id, async (_db, client) =>
      (
        await client.query<{ body: string }>(
          "select body from app.ai_outputs where workspace_id = $1 order by body",
          [ws],
        )
      ).rows.map((r) => r.body),
    );
    expect(ownerSees).toEqual(["answer for client A", "answer for client B", "answer for the workspace"]);
  });

  it("sees no other member and no audit log", async () => {
    const members = await asGuest<{ user_id: string }>("select user_id from app.memberships");
    expect(members.map((m) => m.user_id)).toEqual([guest.id]);
    expect(await asGuest("select id from app.audit_log")).toEqual([]);
  });

  it("cannot write", async () => {
    await expect(
      inWorkspace(guest.id, slug, (tx) => createList(tx, "Guest list", c1)),
    ).rejects.toThrow(/row-level security/);
    const changed = await asUser(guest.id, async (_db, client) =>
      (await client.query("update app.positions set grade = 'oppose'")).rowCount,
    );
    expect(changed).toBe(0);
  });

  it("the owner still sees everything", async () => {
    const rows = await inWorkspace(owner.id, slug, (tx) => billRows(tx));
    expect(rows.map((r) => r.identifier).sort()).toEqual(["HB 1", "HB 2", "HB 3"]);
  });
});
