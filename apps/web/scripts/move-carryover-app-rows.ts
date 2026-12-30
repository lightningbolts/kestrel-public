// Move a workspace's rows from one copy of a carried-over bill to the copy the merge keeps (K-328,
// docs/decisions/0401-term-bill-links.md). A one-off for step 3 of decision 0389, section 7.
//
//   pnpm --filter @kestrel/web carryover:move-app-rows -- --pair <kept bill id>,<other bill id> \
//        [--pair ...] [--dry-run]
//
// The carryover merge (python -m kestrel_ingest.merge_carryover) leaves a group in place when
// every copy has app rows, and the normalizer may not write app (AGENTS.md rule 2). This script
// runs as the web app's role (KESTREL_WEB_DATABASE_URL). For each pair, app.carryover_app_rows
// lists the other copy's rows and the member each move runs as; the script then moves each row as
// that member, under the usual row-level security, and writes one app.audit_log row per move:
// - a list entry, a position, a note, a lobbying entry, a view, and a text note move to the kept
//   bill; a list entry already on the kept bill in the same list is merged into it, and of two
//   positions for one client the one set later is kept;
// - a position, a text note, or a draft that names a version of the other copy is pointed at the
//   kept copy's version with the same source_version_key. A version the kept copy lacks moves to
//   it with the merge, so those rows keep it.
// One pair is one transaction. A pair with a row no member may move (a note whose author can no
// longer edit, a view of a user who left) is left whole and reported. --dry-run runs each pair and
// rolls it back, so it prints the same moves and writes nothing. A second run finds nothing left.
// Never run it against production from a laptop: production changes go through the runbook.
import { parseArgs } from "node:util";
import pg from "pg";

type ClientLike = Pick<pg.ClientBase, "query">;

export type Pair = { kept: string; other: string };

export type Move = {
  action: "moved" | "merged" | "repointed";
  table: string;
  rowId: string;
  workspaceId: string;
  /** For a merge: the row on the kept copy that took this one's place. */
  into?: string;
};

export type PairReport = Pair & { moves: Move[]; blocked: string[] };

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** The audit log's name for a row of each table. */
const TARGET: Record<string, string> = {
  watchlist_items: "watchlist_item",
  positions: "position",
  notes: "note",
  lobby_activity: "lobby_activity",
  bill_views: "bill_view",
  text_annotations: "text_annotation",
  amendment_drafts: "amendment_draft",
};

/** Why no member may move a row of this table, for the report. */
const BLOCKED: Record<string, string> = {
  notes: "its author can no longer edit the workspace",
  text_annotations: "its author can no longer edit the workspace",
  bill_views: "its user is no longer a member",
};

type Row = { tbl: string; row_id: string; workspace_id: string; actor: string | null };

async function audit(
  c: ClientLike,
  row: Row,
  action: "bill.carryover_moved" | "bill.carryover_merged",
  before: object,
  after: object,
): Promise<void> {
  await c.query(
    `insert into app.audit_log (workspace_id, actor_id, action, target_type, target_id, before, after)
     values ($1, $2, $3, $4, $5, $6, $7)`,
    [row.workspace_id, row.actor, action, TARGET[row.tbl], row.row_id, JSON.stringify(before), JSON.stringify(after)],
  );
}

/** Move one row as its actor. Returns the move, or null when the row needs nothing. */
async function moveRow(c: ClientLike, pair: Pair, row: Row, twin: Map<string, string>): Promise<Move | null> {
  await c.query("select set_config('app.user_id', $1, true)", [row.actor]);
  const { kept, other } = pair;
  const move = (action: Move["action"], into?: string): Move => ({
    action,
    table: row.tbl,
    rowId: row.row_id,
    workspaceId: row.workspace_id,
    ...(into ? { into } : {}),
  });
  const version = (v: string | null) => (v && twin.get(v)) ?? v;
  switch (row.tbl) {
    case "watchlist_items": {
      const item = (
        await c.query<{ watchlist_id: string; priority: number; client_id: string | null; assignee_id: string | null }>(
          "select watchlist_id, priority, client_id, assignee_id from app.watchlist_items where id = $1",
          [row.row_id],
        )
      ).rows[0]!;
      const dup = (
        await c.query<{ id: string }>("select id from app.watchlist_items where watchlist_id = $1 and bill_id = $2", [
          item.watchlist_id,
          kept,
        ])
      ).rows[0];
      if (dup) {
        // One entry per list: the kept copy's entry takes the higher priority, and the client and
        // assignee it lacks.
        await c.query(
          `update app.watchlist_items set priority = least(priority, $2), client_id = coalesce(client_id, $3),
                  assignee_id = coalesce(assignee_id, $4) where id = $1`,
          [dup.id, item.priority, item.client_id, item.assignee_id],
        );
        await c.query("delete from app.watchlist_items where id = $1", [row.row_id]);
        await audit(c, row, "bill.carryover_merged", { bill_id: other }, { bill_id: kept, merged_into: dup.id });
        return move("merged", dup.id);
      }
      await c.query("update app.watchlist_items set bill_id = $2 where id = $1", [row.row_id, kept]);
      break;
    }
    case "positions": {
      const p = (
        await c.query<{ client_id: string | null; set_at: Date; bill_version_id: string | null }>(
          "select client_id, set_at, bill_version_id from app.positions where id = $1",
          [row.row_id],
        )
      ).rows[0]!;
      const dup = (
        await c.query<{ id: string; set_at: Date }>(
          `select id, set_at from app.positions
            where workspace_id = $1 and bill_id = $2 and client_id is not distinct from $3`,
          [row.workspace_id, kept, p.client_id],
        )
      ).rows[0];
      if (dup && dup.set_at >= p.set_at) {
        // The kept copy's position is the newer one: it stays, and this one goes.
        await c.query("delete from app.positions where id = $1", [row.row_id]);
        await audit(c, row, "bill.carryover_merged", { bill_id: other }, { bill_id: kept, merged_into: dup.id });
        return move("merged", dup.id);
      }
      if (dup) await c.query("delete from app.positions where id = $1", [dup.id]);
      await c.query("update app.positions set bill_id = $2, bill_version_id = $3 where id = $1", [
        row.row_id,
        kept,
        version(p.bill_version_id),
      ]);
      await audit(
        c,
        row,
        "bill.carryover_moved",
        { bill_id: other, bill_version_id: p.bill_version_id },
        { bill_id: kept, bill_version_id: version(p.bill_version_id), ...(dup ? { replaced: dup.id } : {}) },
      );
      return move("moved");
    }
    case "notes":
    case "lobby_activity":
    case "bill_views":
      await c.query(`update app.${row.tbl} set bill_id = $2 where id = $1`, [row.row_id, kept]);
      break;
    case "text_annotations": {
      // Text notes are added and deleted, never edited: the move deletes the note and adds it
      // again with the same id, as its author.
      const a = (
        await c.query<{
          version_id: string;
          page: number | null;
          line: number | null;
          quote: string | null;
          author_id: string;
          body: string;
          created_at: Date;
        }>(
          `delete from app.text_annotations where id = $1
           returning version_id, page, line, quote, author_id, body, created_at`,
          [row.row_id],
        )
      ).rows[0]!;
      await c.query(
        `insert into app.text_annotations (id, workspace_id, bill_id, version_id, page, line, quote, author_id, body, created_at)
         values ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)`,
        [row.row_id, row.workspace_id, kept, version(a.version_id), a.page, a.line, a.quote, a.author_id, a.body, a.created_at],
      );
      await audit(
        c,
        row,
        "bill.carryover_moved",
        { bill_id: other, version_id: a.version_id },
        { bill_id: kept, version_id: version(a.version_id) },
      );
      return move("moved");
    }
    case "amendment_drafts": {
      const d = (
        await c.query<{ bill_version_id: string }>("select bill_version_id from app.amendment_drafts where id = $1", [
          row.row_id,
        ])
      ).rows[0]!;
      const to = twin.get(d.bill_version_id);
      // A version the kept copy lacks moves to it with the merge, so the draft keeps it.
      if (!to) return null;
      await c.query("update app.amendment_drafts set bill_version_id = $2 where id = $1", [row.row_id, to]);
      await audit(c, row, "bill.carryover_moved", { bill_version_id: d.bill_version_id }, { bill_version_id: to });
      return move("repointed");
    }
    default:
      throw new Error(`unknown table ${row.tbl}`);
  }
  await audit(c, row, "bill.carryover_moved", { bill_id: other }, { bill_id: kept });
  return move("moved");
}

/** Move the app rows of each pair's other copy to its kept copy, one transaction per pair. */
export async function moveCarryoverRows(
  c: ClientLike,
  pairs: Pair[],
  { dryRun }: { dryRun: boolean },
): Promise<PairReport[]> {
  const reports: PairReport[] = [];
  for (const pair of pairs) {
    const report: PairReport = { ...pair, moves: [], blocked: [] };
    await c.query("begin");
    try {
      const rows = (
        await c.query<Row>("select tbl, row_id, workspace_id, actor from app.carryover_app_rows($1, $2)", [
          pair.kept,
          pair.other,
        ])
      ).rows;
      report.blocked = rows
        .filter((r) => r.actor === null)
        .map((r) => `${TARGET[r.tbl]} ${r.row_id} in workspace ${r.workspace_id}: ${BLOCKED[r.tbl] ?? "no member may edit it"}`);
      if (report.blocked.length === 0) {
        // The kept copy's version with the same source key, for each version of the other copy.
        const twin = new Map(
          (
            await c.query<{ other: string; kept: string }>(
              `select o.id as other, k.id as kept from core.bill_versions o
                 join core.bill_versions k on k.bill_id = $1 and k.source_version_key = o.source_version_key
                where o.bill_id = $2`,
              [pair.kept, pair.other],
            )
          ).rows.map((v) => [v.other, v.kept]),
        );
        for (const row of rows) {
          const moved = await moveRow(c, pair, row, twin);
          if (moved) report.moves.push(moved);
        }
      }
      await c.query(dryRun || report.blocked.length ? "rollback" : "commit");
    } catch (error) {
      await c.query("rollback").catch(() => undefined);
      throw error;
    }
    reports.push(report);
  }
  return reports;
}

/** "<kept>,<other>" to a pair of bill ids. */
export function parsePair(text: string): Pair {
  const [kept, other, ...rest] = text.split(",").map((s) => s.trim());
  if (!kept || !other || rest.length || !UUID.test(kept) || !UUID.test(other) || kept === other) {
    throw new Error(`--pair takes two different bill ids, kept first: "${text}"`);
  }
  return { kept: kept.toLowerCase(), other: other.toLowerCase() };
}

async function main(): Promise<void> {
  const { values } = parseArgs({
    options: { pair: { type: "string", multiple: true }, "dry-run": { type: "boolean", default: false } },
  });
  const pairs = (values.pair ?? []).map(parsePair);
  if (pairs.length === 0) throw new Error("Give at least one --pair <kept bill id>,<other bill id>.");
  const url = process.env.KESTREL_WEB_DATABASE_URL;
  if (!url) throw new Error("KESTREL_WEB_DATABASE_URL is not set.");
  const dryRun = values["dry-run"] ?? false;
  const db = new pg.Client({ connectionString: url });
  await db.connect();
  try {
    for (const r of await moveCarryoverRows(db, pairs, { dryRun })) {
      for (const b of r.blocked) console.log(`left ${r.other}: ${b}`);
      for (const m of r.moves) {
        const into = m.into ? ` into ${m.into}` : "";
        console.log(`${m.action} ${TARGET[m.table]} ${m.rowId} in workspace ${m.workspaceId}: ${r.other} to ${r.kept}${into}`);
      }
      const what = r.blocked.length ? "left in place" : `${r.moves.length} ${r.moves.length === 1 ? "move" : "moves"}`;
      console.log(`${r.other} to ${r.kept}: ${what}${dryRun ? " (dry run, nothing written)" : ""}`);
    }
  } finally {
    await db.end();
  }
}

if (process.argv[1] && import.meta.url === new URL(`file://${process.argv[1]}`).href) {
  main().catch((error: unknown) => {
    console.error(error instanceof Error ? error.message : error);
    process.exit(1);
  });
}
