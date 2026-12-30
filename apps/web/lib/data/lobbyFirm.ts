// The firm roll-up and "Mark filed" (K-243, decision 0320).
//
// The roll-up shows owners and admins every lobbyist's month at once: log entries, suggested lines
// not yet reviewed, totals by L-2 section, the due date (the 15th of the next month), and whether
// the L-2 was filed. "Mark filed" records that a member filed it with the state, and on which day;
// Kestrel never files. Owners and admins mark anyone's month, an editor only their own (the
// app.lobby_filings policy says the same). Every mark and unmark goes to the audit log.
import type { WorkspaceTx } from "@/lib/db";
import type { LobbyExpenseKind } from "@kestrel/schema/app";
import { LobbyError, lobbyists, requireLogging, requireReader } from "@/lib/data/lobbying";
import { EXPENSE_ORDER, type Period } from "@/lib/lobbying/l2";

export type Filing = { filedOn: string; markedByName: string; markedAt: string };

export type FilingStatus = "filed" | "overdue" | "due" | "open";

/** Where a month stands on `today`: filed, past the 15th unfiled, ended but not yet due, or still running. */
export function filingStatus(period: Period, filing: Filing | null, today: string): FilingStatus {
  if (filing) return "filed";
  if (today > period.due) return "overdue";
  if (today >= period.end) return "due";
  return "open";
}

/** One lobbyist's filing for one month, or null. */
export async function filingOf(tx: WorkspaceTx, period: Period, lobbyistId: string): Promise<Filing | null> {
  requireReader(tx);
  const { rows } = await tx.client.query<Filing>(
    `select f.filed_on::text as "filedOn", coalesce(nullif(u.name, ''), u.email::text) as "markedByName",
            f.marked_at::text as "markedAt"
       from app.lobby_filings f join app.users u on u.id = f.marked_by
      where f.workspace_id = $1 and f.lobbyist_id = $2 and f.period = $3`,
    [tx.ws.id, lobbyistId, period.start],
  );
  return rows[0] ?? null;
}

/** Whether this member may mark `lobbyistId`'s month: a manager for anyone, an editor for their own. */
export function canMark(ws: WorkspaceTx["ws"], lobbyistId: string): boolean {
  return ws.plan === "firm" && (ws.canManage || (ws.canEdit && ws.userId === lobbyistId));
}

function requireMark(tx: WorkspaceTx, lobbyistId: string): void {
  requireLogging(tx);
  if (!canMark(tx.ws, lobbyistId)) throw new LobbyError("Only an owner or admin can mark another lobbyist's report.");
}

const DAY = /^\d{4}-\d{2}-\d{2}$/;

/**
 * Record that `lobbyistId`'s L-2 for `period` was filed on `filedOn`, replacing an earlier mark.
 * The day must fall after the month began and not after today (Washington time).
 */
export async function markFiled(
  tx: WorkspaceTx,
  period: Period,
  lobbyistId: string,
  filedOn: string,
  today: string,
): Promise<void> {
  requireMark(tx, lobbyistId);
  const d = new Date(`${filedOn}T00:00:00Z`);
  if (!DAY.test(filedOn) || Number.isNaN(d.getTime()) || d.toISOString().slice(0, 10) !== filedOn) {
    throw new LobbyError("Enter the date as YYYY-MM-DD.");
  }
  if (filedOn < period.start) throw new LobbyError(`The filing date cannot be before ${period.label} began.`);
  if (filedOn > today) throw new LobbyError("The filing date cannot be in the future.");
  const lob = await tx.client.query(
    "select 1 from app.memberships where workspace_id = $1 and user_id = $2 and role <> 'guest'",
    [tx.ws.id, lobbyistId],
  );
  if (lob.rowCount === 0) throw new LobbyError("Pick a lobbyist from the list.");
  const before = await filingOf(tx, period, lobbyistId);
  await tx.client.query(
    `insert into app.lobby_filings (workspace_id, lobbyist_id, period, filed_on, marked_by)
     values ($1, $2, $3, $4, $5)
     on conflict (workspace_id, lobbyist_id, period)
     do update set filed_on = excluded.filed_on, marked_by = excluded.marked_by, marked_at = now()`,
    [tx.ws.id, lobbyistId, period.start, filedOn, tx.ws.userId],
  );
  await tx.audit({
    action: "lobby_filing.marked",
    targetType: "lobby_filing",
    targetId: lobbyistId,
    before: before ? { period: period.key, filedOn: before.filedOn } : undefined,
    after: { period: period.key, filedOn },
  });
}

/** Clear a mark. False when there was none. */
export async function unmarkFiled(tx: WorkspaceTx, period: Period, lobbyistId: string): Promise<boolean> {
  requireMark(tx, lobbyistId);
  const { rows } = await tx.client.query<{ filed_on: string }>(
    `delete from app.lobby_filings where workspace_id = $1 and lobbyist_id = $2 and period = $3
     returning filed_on::text`,
    [tx.ws.id, lobbyistId, period.start],
  );
  if (!rows[0]) return false;
  await tx.audit({
    action: "lobby_filing.unmarked",
    targetType: "lobby_filing",
    targetId: lobbyistId,
    before: { period: period.key, filedOn: rows[0].filed_on },
  });
  return true;
}

export type RollupRow = {
  userId: string;
  name: string;
  entries: number;
  /** Positions and notes the lobbyist set on tracked bills this month with no log entry that day. */
  unreviewed: number;
  /** Amount by L-2 section, sections with entries only, in the L-2's order. */
  totals: { kind: LobbyExpenseKind; amountCents: number }[];
  filing: Filing | null;
  status: FilingStatus;
};

/**
 * Every lobbyist's month (owners and admins, Firm plan). Four batched queries, whatever the
 * firm's size. The unreviewed count leaves out hearings: a hearing is on the firm's bills, not on
 * one person's work, so it would add the same lines to every row (decision 0320).
 */
export async function firmRollup(tx: WorkspaceTx, period: Period, today: string): Promise<RollupRow[]> {
  requireReader(tx);
  if (!tx.ws.canManage) throw new LobbyError("The firm roll-up is for owners and admins.");
  if (tx.ws.plan !== "firm") throw new LobbyError("The lobbying report helper is part of the Firm plan.");
  const people = await lobbyists(tx);
  const args = [tx.ws.id, period.start, period.end];
  const sums = await tx.client.query<{ lobbyist_id: string; kind: LobbyExpenseKind | null; n: number; cents: number }>(
    `select lobbyist_id, expense_kind as kind, count(*)::int as n, coalesce(sum(amount_cents), 0)::float8 as cents
       from app.lobby_activity
      where workspace_id = $1 and activity_on >= $2 and activity_on < $3
      group by 1, 2`,
    args,
  );
  const open = await tx.client.query<{ lobbyist_id: string; n: number }>(
    `with day as (
       select p.set_by as lobbyist_id, p.bill_id, p.client_id, 'position'::text as source,
              (p.set_at at time zone j.timezone)::date as d
         from app.positions p join core.bills b on b.id = p.bill_id
         join core.jurisdictions j on j.id = b.jurisdiction_id
        where p.workspace_id = $1 and p.set_by is not null
          and p.set_at >= ($2::date - interval '1 day') and p.set_at < ($3::date + interval '2 days')
       union all
       select n.author_id, n.bill_id, n.client_id, 'note', (n.created_at at time zone j.timezone)::date
         from app.notes n join core.bills b on b.id = n.bill_id
         join core.jurisdictions j on j.id = b.jurisdiction_id
        where n.workspace_id = $1 and n.bill_id is not null
          and n.created_at >= ($2::date - interval '1 day') and n.created_at < ($3::date + interval '2 days')
     )
     select x.lobbyist_id, count(distinct (x.source, x.bill_id, x.client_id, x.d))::int as n
       from day x
      where x.d >= $2::date and x.d < $3::date
        and not exists (select 1 from app.lobby_activity a
                         where a.workspace_id = $1 and a.lobbyist_id = x.lobbyist_id
                           and a.bill_id = x.bill_id and a.activity_on = x.d)
      group by 1`,
    args,
  );
  const filed = await tx.client.query<Filing & { lobbyist_id: string }>(
    `select f.lobbyist_id, f.filed_on::text as "filedOn", f.marked_at::text as "markedAt",
            coalesce(nullif(u.name, ''), u.email::text) as "markedByName"
       from app.lobby_filings f join app.users u on u.id = f.marked_by
      where f.workspace_id = $1 and f.period = $2`,
    [tx.ws.id, period.start],
  );
  const openBy = new Map(open.rows.map((r) => [r.lobbyist_id, r.n]));
  const filedBy = new Map(filed.rows.map(({ lobbyist_id, ...f }) => [lobbyist_id, f]));
  return people.map((p) => {
    const mine = sums.rows.filter((r) => r.lobbyist_id === p.userId);
    const totals = EXPENSE_ORDER.flatMap((kind) => {
      const r = mine.find((m) => m.kind === kind);
      return r ? [{ kind, amountCents: r.cents }] : [];
    });
    const filing = filedBy.get(p.userId) ?? null;
    return {
      userId: p.userId,
      name: p.name,
      entries: mine.reduce((n, r) => n + r.n, 0),
      unreviewed: openBy.get(p.userId) ?? 0,
      totals,
      filing,
      status: filingStatus(period, filing, today),
    };
  });
}
