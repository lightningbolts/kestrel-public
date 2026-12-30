// K-328 (decision 0401): the one-off script that moves a workspace's rows from one copy of a
// carried-over bill to the copy the merge keeps (decision 0389, section 7, step 3). Core and app
// rows are seeded as the superuser; the script runs as kestrel_web, under row-level security.
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { moveCarryoverRows, parsePair, type Pair } from "@/scripts/move-carryover-app-rows";
import { addMember, admin, cleanup, makeUser, makeWorkspace, tag, webClient } from "./fixtures";

const t = tag();
const jid = `ocd-jurisdiction/test:k09-${t}/government`;
let web: Client;
let c: Client;
const ids: Record<string, string> = {};

/** Every app row that names a bill or one of its versions, by table. */
async function rowsOn(bill: string): Promise<Record<string, number>> {
  const versions = "(select id from core.bill_versions where bill_id = $1)";
  const out: Record<string, number> = {};
  for (const [table, where] of [
    ["watchlist_items", "bill_id = $1"],
    ["positions", `bill_id = $1 or bill_version_id in ${versions}`],
    ["notes", "bill_id = $1"],
    ["lobby_activity", "bill_id = $1"],
    ["bill_views", "bill_id = $1"],
    ["text_annotations", `bill_id = $1 or version_id in ${versions}`],
    ["amendment_drafts", `bill_version_id in ${versions}`],
  ] as const) {
    out[table] = (await c.query<{ n: number }>(`select count(*)::int as n from app.${table} where ${where}`, [bill])).rows[0]!.n;
  }
  return out;
}

const auditCount = async () =>
  (
    await c.query<{ n: number }>(
      "select count(*)::int as n from app.audit_log where workspace_id = any($1::uuid[]) and action like 'bill.carryover_%'",
      [[ids.wsA, ids.wsB]],
    )
  ).rows[0]!.n;

beforeAll(async () => {
  web = await webClient();
  c = await admin();
  await c.query(
    `insert into core.jurisdictions (id, kind, name, abbr, timezone, legislature_name)
     values ($1, 'city', $2, $3, 'America/Chicago', 'Test Legislature')`,
    [jid, `K-328 ${t}`, `t${t}`],
  );
  const session = async (identifier: string, parent: string | null) =>
    (
      await c.query<{ id: string }>(
        `insert into core.sessions (jurisdiction_id, parent_id, identifier, name, kind, bill_numbering)
         values ($1, $2, $3, $3, $4, $5) returning id`,
        [jid, parent, identifier, parent ? "regular" : "biennium", !parent],
      )
    ).rows[0]!.id;
  const term = await session("2025-2026", null);
  const y2025 = await session("2025", term);
  const y2026 = await session("2026", term);
  const other = await session("2023-2024", null);
  const bill = async (sessionId: string, n: number) =>
    (
      await c.query<{ id: string }>(
        `insert into core.bills (jurisdiction_id, session_id, bill_type, base_number, identifier, title, stage, content_hash, changed_at)
         values ($1, $2, 'HB', $3, $4, 'Concerning carryover', 'introduced', '\\x00', now()) returning id`,
        [jid, sessionId, n, `HB ${n}`],
      )
    ).rows[0]!.id;
  const version = async (billId: string, key: string) =>
    (
      await c.query<{ id: string }>(
        `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url)
         values ($1, $2, 'Introduced', 1, $3) returning id`,
        [billId, key, `https://example.test/${key}.pdf`],
      )
    ).rows[0]!.id;
  ids.kept = await bill(y2025, 2000);
  ids.other = await bill(y2026, 2000);
  ids.keptV = await version(ids.kept, `hb2000-${t}`);
  ids.otherV = await version(ids.other, `hb2000-${t}`);
  ids.otherOnlyV = await version(ids.other, `hb2000-s-${t}`);
  // A second group whose only row is a note by a viewer: nobody may move it.
  ids.kept2 = await bill(y2025, 2001);
  ids.other2 = await bill(y2026, 2001);
  // HB 2000 of an earlier term is another bill.
  ids.stranger = await bill(other, 2000);

  const owner = await makeUser(t, "Owner");
  const editor = await makeUser(t, "Editor");
  const viewer = await makeUser(t, "Viewer");
  const ownerB = await makeUser(t, "OwnerB");
  ids.owner = owner.id;
  ids.editor = editor.id;
  ids.viewer = viewer.id;
  ids.wsA = await makeWorkspace(owner.id, `k328-a-${t}`, "K-328 A");
  ids.wsB = await makeWorkspace(ownerB.id, `k328-b-${t}`, "K-328 B");
  await addMember(editor.id, ids.wsA, "editor");
  await addMember(viewer.id, ids.wsA, "viewer");

  const list = async (ws: string, by: string, name: string) =>
    (
      await c.query<{ id: string }>(
        "insert into app.watchlists (workspace_id, name, created_by) values ($1, $2, $3) returning id",
        [ws, name, by],
      )
    ).rows[0]!.id;
  const both = await list(ids.wsA, owner.id, "Both copies");
  const one = await list(ids.wsA, owner.id, "Other copy");
  const listB = await list(ids.wsB, ownerB.id, "B list");
  ids.both = both;
  await c.query(
    `insert into app.watchlist_items (workspace_id, watchlist_id, bill_id, priority, added_by) values
       ($1, $2, $3, 2, $6), ($1, $2, $4, 1, $6), ($1, $5, $4, 2, $6), ($7, $8, $4, 2, $9)`,
    [ids.wsA, both, ids.kept, ids.other, one, owner.id, ids.wsB, listB, ownerB.id],
  );
  // The other copy's position was set later, so it is the one kept, on the kept copy's version.
  await c.query(
    `insert into app.positions (workspace_id, bill_id, grade, tags, set_by, set_at, bill_version_id) values
       ($1, $2, 'support', '{}', $4, now() - interval '2 days', $5),
       ($1, $3, 'oppose', '{}', $4, now() - interval '1 day', $6)`,
    [ids.wsA, ids.kept, ids.other, owner.id, ids.keptV, ids.otherV],
  );
  await c.query(
    `insert into app.notes (workspace_id, bill_id, author_id, body, visibility) values
       ($1, $2, $3, 'Shared note', 'workspace'), ($1, $2, $3, 'Private note', 'author'),
       ($1, $4, $5, 'A viewer''s note', 'workspace')`,
    [ids.wsA, ids.other, editor.id, ids.other2, viewer.id],
  );
  await c.query("insert into app.bill_views (user_id, workspace_id, bill_id, surface) values ($1, $2, $3, 'public')", [
    viewer.id,
    ids.wsA,
    ids.other,
  ]);
  await c.query(
    `insert into app.text_annotations (workspace_id, bill_id, version_id, quote, author_id, body)
     values ($1, $2, $3, 'the words', $4, 'A text note')`,
    [ids.wsA, ids.other, ids.otherV, editor.id],
  );
  await c.query(
    `insert into app.lobby_activity (workspace_id, lobbyist_id, activity_on, bill_id, created_by)
     values ($1, $2, '2026-02-03', $3, $2)`,
    [ids.wsA, owner.id, ids.other],
  );
  await c.query(
    `insert into app.amendment_drafts (workspace_id, bill_version_id, title, author_id) values
       ($1, $2, 'On the shared version', $4), ($1, $3, 'On the other copy''s own version', $4)`,
    [ids.wsA, ids.otherV, ids.otherOnlyV, editor.id],
  );
});

afterAll(async () => {
  await web?.end();
  await c?.end();
  await cleanup(t);
});

const pair = (): Pair => ({ kept: ids.kept!, other: ids.other! });

describe("moving a left group's app rows (decision 0401)", () => {
  it("refuses two bills that are not copies of one bill", async () => {
    await expect(moveCarryoverRows(web, [{ kept: ids.kept!, other: ids.stranger! }], { dryRun: true })).rejects.toThrow(
      /not two copies of one carried-over bill/,
    );
    expect(() => parsePair(`${ids.kept},${ids.kept}`)).toThrow();
    expect(parsePair(`${ids.kept!.toUpperCase()}, ${ids.other}`)).toEqual(pair());
  });

  it("reports the moves on a dry run and writes nothing", async () => {
    const before = { kept: await rowsOn(ids.kept!), other: await rowsOn(ids.other!), audit: await auditCount() };
    const [report] = await moveCarryoverRows(web, [pair()], { dryRun: true });
    expect(report!.blocked).toEqual([]);
    const summary = report!.moves.map((m) => `${m.action} ${m.table}`).sort();
    expect(summary).toEqual([
      "merged watchlist_items",
      "moved bill_views",
      "moved lobby_activity",
      "moved notes",
      "moved notes",
      "moved positions",
      "moved text_annotations",
      "moved watchlist_items",
      "moved watchlist_items",
      "repointed amendment_drafts",
    ]);
    // Workspace B's entry is found too.
    expect(report!.moves.filter((m) => m.workspaceId === ids.wsB)).toHaveLength(1);
    expect({ kept: await rowsOn(ids.kept!), other: await rowsOn(ids.other!), audit: await auditCount() }).toEqual(before);
  });

  it("moves every row, keeps one list entry, and writes an audit row per move", async () => {
    const audits = await auditCount();
    const [report] = await moveCarryoverRows(web, [pair()], { dryRun: false });
    expect(report!.moves).toHaveLength(10);
    // Only the draft on a version the kept copy lacks still names the other copy: that version
    // moves to the kept copy with the merge.
    expect(await rowsOn(ids.other!)).toEqual({
      watchlist_items: 0,
      positions: 0,
      notes: 0,
      lobby_activity: 0,
      bill_views: 0,
      text_annotations: 0,
      amendment_drafts: 1,
    });
    const entries = (
      await c.query<{ priority: number }>("select priority from app.watchlist_items where watchlist_id = $1", [ids.both])
    ).rows;
    expect(entries).toEqual([{ priority: 1 }]);
    const positions = (
      await c.query<{ grade: string; bill_version_id: string }>(
        "select grade, bill_version_id from app.positions where workspace_id = $1 and bill_id = $2",
        [ids.wsA, ids.kept],
      )
    ).rows;
    expect(positions).toEqual([{ grade: "oppose", bill_version_id: ids.keptV }]);
    const annotation = (
      await c.query<{ bill_id: string; version_id: string; author_id: string }>(
        "select bill_id, version_id, author_id from app.text_annotations where workspace_id = $1",
        [ids.wsA],
      )
    ).rows;
    expect(annotation).toEqual([{ bill_id: ids.kept, version_id: ids.keptV, author_id: ids.editor }]);
    expect((await c.query("select 1 from app.notes where bill_id = $1 and visibility = 'author'", [ids.kept])).rowCount).toBe(1);
    expect(await auditCount()).toBe(audits + 10);
    const actors = (
      await c.query<{ actor_id: string; target_type: string }>(
        `select actor_id, target_type from app.audit_log where workspace_id = $1 and action like 'bill.carryover_%'
          and target_type in ('note', 'bill_view')`,
        [ids.wsA],
      )
    ).rows;
    // A note moves as its author, a view as its user.
    expect(actors.filter((a) => a.target_type === "note").every((a) => a.actor_id === ids.editor)).toBe(true);
    expect(actors.filter((a) => a.target_type === "bill_view").map((a) => a.actor_id)).toEqual([ids.viewer]);
  });

  it("changes nothing on a second run", async () => {
    const before = { kept: await rowsOn(ids.kept!), other: await rowsOn(ids.other!), audit: await auditCount() };
    const [report] = await moveCarryoverRows(web, [pair()], { dryRun: false });
    expect(report!.moves).toEqual([]);
    expect({ kept: await rowsOn(ids.kept!), other: await rowsOn(ids.other!), audit: await auditCount() }).toEqual(before);
  });

  it("leaves a group whole when a row has nobody who may move it", async () => {
    const [report] = await moveCarryoverRows(web, [{ kept: ids.kept2!, other: ids.other2! }], { dryRun: false });
    expect(report!.moves).toEqual([]);
    expect(report!.blocked).toEqual([
      expect.stringMatching(/^note .* its author can no longer edit the workspace$/),
    ]);
    expect((await rowsOn(ids.other2!)).notes).toBe(1);
  });
});
