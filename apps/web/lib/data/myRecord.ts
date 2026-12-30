// My legislators' record (spec section 18, B10; K-71): how the reader's own members voted on the
// bills the reader follows. A bill the reader follows is one they put on an open list, or one they
// set a position on, in any workspace they belong to (decision 0250). The table is private to the
// reader, so it is read through asUser as that reader, each workspace bound through the shared
// helper (AGENTS.md rules 15 and 16), and never through the shared public cache.
//
// The design spec (section 9) gives one row per bill and one column per legislator. A bill can
// have several floor roll calls (passage, concurrence, a vote in each chamber), so each cell is
// that member's vote on the newest deciding roll call (passage, concurrence, or an override) in which
// they cast one, or on the newest of any kind when they cast none of those, and links to it (K-1031,
// decision 0902).
import type { ClientBase } from "pg";
import { asUser, bindWorkspace, type Db, type TxOptions } from "@/lib/db";
import { billLabelSql } from "@/lib/data/billLabel";
import { DECIDING_KINDS } from "@/lib/decidingVotes";
import { BILL_PATH, sourcesFor, type Source } from "@/lib/data/people";

export type RecordCast = { position: string; voteId: string; votedOn: string };

export type RecordRow = {
  billId: string;
  billIdentifier: string;
  billPath: string;
  title: string;
  /** The newest of the members' floor votes on this bill: the row order. */
  lastVotedOn: string;
  /** Person id to that member's newest floor vote on the bill. */
  casts: Map<string, RecordCast>;
};

export type MyRecord = {
  rows: RecordRow[];
  /** Bills the reader follows that none of these members has a floor vote on yet. */
  unvoted: number;
  sources: Source[];
};

/** The bill ids this reader added to an open list or set a position on, in this workspace. */
const MY_BILLS = `
  select i.bill_id from app.watchlist_items i
    join app.watchlists l on l.id = i.watchlist_id and l.archived_at is null
   where i.workspace_id = $1 and i.added_by = $2
  union
  select p.bill_id from app.positions p where p.workspace_id = $1 and p.set_by = $2`;

// Each member's roll call on each bill ($1 members, $2 bills, $3 deciding kinds), with the bill.
const CASTS = `
  with last as (
    select distinct on (v.bill_id, c.person_id)
           v.bill_id, c.person_id, c.position, v.id as vote_id, v.voted_on, v.last_run_id
      from core.votes v
      join core.vote_casts c on c.vote_id = v.id
     where v.bill_id = any($2::uuid[]) and c.person_id = any($1::uuid[])
       and v.removed_at is null and v.record_kind = 'roll_call' and v.committee_id is null
     order by v.bill_id, c.person_id, v.motion_kind = any($3::text[]) desc, v.voted_on desc, v.voted_at desc nulls last, v.day_seq desc nulls last, v.id desc)
  select last.bill_id as "billId", last.person_id as "personId", last.position,
         last.vote_id as "voteId", last.voted_on::text as "votedOn",
         ${billLabelSql()} as "billIdentifier", ${BILL_PATH} as "billPath", b.title, run.adapter
    from last
    join core.bills b on b.id = last.bill_id
    join core.jurisdictions j on j.id = b.jurisdiction_id
    join core.sessions s on s.id = b.session_id
    left join ingest.runs run on run.id = last.last_run_id`;

/** The reader's record: one row per followed bill that any of these members has a floor vote on. */
export async function myLegislatorsRecord(
  userId: string,
  personIds: string[],
  opts: TxOptions = {},
): Promise<MyRecord> {
  return asUser(userId, (db, client) => myLegislatorsRecordOn(db, client, userId, personIds), { ...opts, readOnly: true });
}

/** myLegislatorsRecord on a transaction the caller already holds as this reader (K-930). */
export async function myLegislatorsRecordOn(
  db: Db,
  client: ClientBase,
  userId: string,
  personIds: string[],
): Promise<MyRecord> {
  const { rows: spaces } = await client.query<{ slug: string }>(
    `select w.slug from app.memberships m join app.workspaces w on w.id = m.workspace_id
      where m.user_id = $1 and w.deleted_at is null order by w.slug`,
    [userId],
  );
  const bills = new Set<string>();
  for (const { slug } of spaces) {
    const ws = await bindWorkspace(db, client, userId, slug);
    const { rows } = await client.query<{ bill_id: string }>(MY_BILLS, [ws.ws.id, userId]);
    for (const r of rows) bills.add(r.bill_id);
  }
  if (bills.size === 0 || personIds.length === 0) return { rows: [], unvoted: bills.size, sources: [] };
  const { rows } = await client.query<{
    billId: string;
    personId: string;
    position: string;
    voteId: string;
    votedOn: string;
    billIdentifier: string;
    billPath: string;
    title: string;
    adapter: string | null;
  }>(CASTS, [personIds, [...bills], DECIDING_KINDS]);
  const byBill = new Map<string, RecordRow>();
  for (const r of rows) {
    let row = byBill.get(r.billId);
    if (!row) {
      row = {
        billId: r.billId,
        billIdentifier: r.billIdentifier,
        billPath: r.billPath,
        title: r.title,
        lastVotedOn: r.votedOn,
        casts: new Map(),
      };
      byBill.set(r.billId, row);
    }
    row.casts.set(r.personId, { position: r.position, voteId: r.voteId, votedOn: r.votedOn });
    if (r.votedOn > row.lastVotedOn) row.lastVotedOn = r.votedOn;
  }
  // Newest vote first; then by bill number, so the order is stable.
  const out = [...byBill.values()].sort(
    (a, b) =>
      b.lastVotedOn.localeCompare(a.lastVotedOn) ||
      a.billIdentifier.localeCompare(b.billIdentifier, "en", { numeric: true }) ||
      a.billId.localeCompare(b.billId),
  );
  return {
    rows: out,
    unvoted: bills.size - out.length,
    sources: await sourcesFor(client, rows.map((r) => r.adapter)),
  };
}
