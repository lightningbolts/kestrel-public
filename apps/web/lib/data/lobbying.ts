// The lobbying activity log (K-63, spec section 18 B2, decision 0247).
//
// A lobbyist logs contacts and expenses in app.lobby_activity against a client (the L-2's
// employer) and a bill or subject. At period end lib/lobbying/l2.ts fills the Washington PDC L-2
// fields from one lobbyist's entries for one month. Every query runs in inWorkspace (row-level
// security plus an explicit workspace_id filter, AGENTS.md rules 15 and 16). Client guests never
// read the log: it holds every client's contacts and spending. The helper is a Firm feature
// (spec section 11): other plans can read entries they already have but cannot add or remove one.
import type { WorkspaceTx } from "@/lib/db";
import type { LobbyExpenseKind } from "@kestrel/schema/app";
import { findBill } from "@/lib/data/lists";
import { isExpenseKind, type L2Entry, type Period } from "@/lib/lobbying/l2";

export class LobbyError extends Error {}

/** Whether this member may add or remove log entries: an editor or above, on the Firm plan. */
export function canLog(ws: WorkspaceTx["ws"]): boolean {
  return ws.canEdit && ws.plan === "firm";
}

export function requireLogging(tx: WorkspaceTx): void {
  if (tx.ws.role === "guest" || !tx.ws.canEdit) throw new LobbyError("Your role does not allow this change.");
  if (tx.ws.plan !== "firm") throw new LobbyError("The lobbying report helper is part of the Firm plan.");
}

export function requireReader(tx: WorkspaceTx): void {
  if (tx.ws.role === "guest") throw new LobbyError("Client guests cannot see the lobbying log.");
}

export type Lobbyist = { userId: string; name: string };

/** Members who can have an L-2: everyone but client guests, by name. */
export async function lobbyists(tx: WorkspaceTx): Promise<Lobbyist[]> {
  requireReader(tx);
  return (
    await tx.client.query<Lobbyist>(
      `select m.user_id as "userId", coalesce(nullif(u.name, ''), u.email::text) as name
         from app.memberships m join app.users u on u.id = m.user_id
        where m.workspace_id = $1 and m.role <> 'guest'
        order by 2`,
      [tx.ws.id],
    )
  ).rows;
}

export type LogEntry = L2Entry & {
  billId: string | null;
  clientId: string | null;
  lobbyistId: string;
  lobbyistName: string;
};

/** One lobbyist's entries in one period, oldest first. */
export async function listEntries(tx: WorkspaceTx, period: Period, lobbyistId: string): Promise<LogEntry[]> {
  requireReader(tx);
  const { rows } = await tx.client.query<LogEntry>(
    `select a.id, a.activity_on as "activityOn", a.client_id as "clientId", c.name as "clientName",
            a.contact, a.bill_id as "billId", b.identifier as "billIdentifier",
            coalesce(b.short_title, b.title) as "billTitle", a.subject, a.expense_kind as "expenseKind",
            a.amount_cents::float8 as "amountCents", a.description, a.place, a.attendees,
            a.lobbyist_id as "lobbyistId", coalesce(nullif(u.name, ''), u.email::text) as "lobbyistName"
       from app.lobby_activity a
       join app.users u on u.id = a.lobbyist_id
       left join app.clients c on c.id = a.client_id
       left join core.bills b on b.id = a.bill_id
      where a.workspace_id = $1 and a.lobbyist_id = $2 and a.activity_on >= $3 and a.activity_on < $4
      order by a.activity_on, a.created_at, a.id`,
    [tx.ws.id, lobbyistId, period.start, period.end],
  );
  return rows;
}

export type NewEntry = {
  activityOn: string;
  lobbyistId: string;
  /** null for the lobbyist's own funds (Personal expenses only). */
  clientId: string | null;
  contact?: string;
  /** A bill number such as "HB 1110", resolved in `jurisdictionId`. */
  bill?: string;
  jurisdictionId?: string;
  subject?: string;
  expenseKind?: LobbyExpenseKind | null;
  amountCents?: number | null;
  description?: string;
  place?: string;
  attendees?: string;
};

const DAY = /^\d{4}-\d{2}-\d{2}$/;

function validDay(v: string): boolean {
  if (!DAY.test(v)) return false;
  const d = new Date(`${v}T00:00:00Z`);
  return !Number.isNaN(d.getTime()) && d.toISOString().slice(0, 10) === v;
}

const clean = (v: string | undefined, max: number): string | null => {
  const t = (v ?? "").trim().slice(0, max);
  return t ? t : null;
};

/** "184.50", "$1,200", "35" as cents; null when blank; NaN when it does not read as money. */
export function parseAmount(v: string): number | null {
  const t = v.trim().replace(/^\$/, "").replace(/,/g, "");
  if (!t) return null;
  if (!/^\d+(\.\d{1,2})?$/.test(t)) return Number.NaN;
  return Math.round(Number(t) * 100);
}

/** Add one entry and record it in the audit log. Returns the new id. */
export async function addEntry(tx: WorkspaceTx, input: NewEntry): Promise<string> {
  requireLogging(tx);
  if (!validDay(input.activityOn)) throw new LobbyError("Enter the date as YYYY-MM-DD.");
  const kind = input.expenseKind ?? null;
  if (kind !== null && !isExpenseKind(kind)) throw new LobbyError("Pick an expense type from the list.");
  const amount = input.amountCents ?? null;
  if (kind && (amount === null || !Number.isFinite(amount) || amount < 0)) {
    throw new LobbyError("Enter the amount in dollars, such as 184.50.");
  }
  if (!kind && amount !== null) throw new LobbyError("Pick the expense type for this amount.");
  if (!input.clientId && kind !== "personal") {
    throw new LobbyError("Pick the client. Only personal expenses can come from your own funds.");
  }

  const lob = await tx.client.query(
    "select 1 from app.memberships where workspace_id = $1 and user_id = $2 and role <> 'guest'",
    [tx.ws.id, input.lobbyistId],
  );
  if (lob.rowCount === 0) throw new LobbyError("Pick a lobbyist from the list.");
  if (input.clientId) {
    const c = await tx.client.query("select 1 from app.clients where workspace_id = $1 and id = $2", [
      tx.ws.id,
      input.clientId,
    ]);
    if (c.rowCount === 0) throw new LobbyError("Pick a client from the list.");
  }

  let billId: string | null = null;
  const billText = clean(input.bill, 40);
  if (billText) {
    const j = await tx.client.query<{ abbr: string }>("select abbr from core.jurisdictions where id = $1", [
      input.jurisdictionId ?? "",
    ]);
    const abbr = j.rows[0]?.abbr;
    if (!abbr) throw new LobbyError("Pick the legislature for the bill.");
    const found = await findBill(tx, input.jurisdictionId!, abbr, billText);
    if (!found) throw new LobbyError(`No matching bill found: ${billText}. Check the number, or leave it blank and enter the subject.`);
    billId = found.id;
  }
  const subject = clean(input.subject, 300);
  if (!billId && !subject && !kind) {
    throw new LobbyError("Enter a bill, a subject, or an expense.");
  }

  const { rows } = await tx.client.query<{ id: string }>(
    `insert into app.lobby_activity
       (workspace_id, lobbyist_id, client_id, activity_on, contact, bill_id, subject, expense_kind,
        amount_cents, description, place, attendees, created_by)
     values ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13) returning id`,
    [
      tx.ws.id,
      input.lobbyistId,
      input.clientId,
      input.activityOn,
      clean(input.contact, 200),
      billId,
      subject,
      kind,
      kind ? amount : null,
      clean(input.description, 500),
      clean(input.place, 200),
      clean(input.attendees, 1000),
      tx.ws.userId,
    ],
  );
  const id = rows[0]!.id;
  await tx.audit({
    action: "lobby_activity.added",
    targetType: "lobby_activity",
    targetId: id,
    after: { activityOn: input.activityOn, lobbyistId: input.lobbyistId, clientId: input.clientId, billId, kind, amount },
  });
  return id;
}

/** Remove one entry and record it in the audit log. False when it is not in this workspace. */
export async function removeEntry(tx: WorkspaceTx, id: string): Promise<boolean> {
  requireLogging(tx);
  const { rows } = await tx.client.query<{ id: string; activity_on: string; amount_cents: string | null }>(
    "delete from app.lobby_activity where workspace_id = $1 and id = $2 returning id, activity_on, amount_cents",
    [tx.ws.id, id],
  );
  if (!rows[0]) return false;
  await tx.audit({
    action: "lobby_activity.removed",
    targetType: "lobby_activity",
    targetId: id,
    before: { activityOn: rows[0].activity_on, amountCents: rows[0].amount_cents },
  });
  return true;
}

// -- suggested activity and carry-forward (K-241, decision 0317) ------------------------------

/** One line the log may be missing: something the lobbyist did on a tracked bill this month. */
export type Suggestion = {
  key: string;
  source: "position" | "note" | "hearing";
  /** The day, in the bill's legislature's own time zone (rule 7). */
  on: string;
  billId: string;
  identifier: string;
  title: string;
  abbr: string;
  clientId: string | null;
  clientName: string | null;
  /** The committee, for a hearing: the body lobbied. */
  contact: string | null;
};

/** Suggestions shown at most, newest first. */
export const SUGGESTION_ROWS = 40;

/**
 * What the lobbyist did on tracked bills in the period that the log does not hold yet: positions
 * they set, notes they wrote on a bill, and hearings on bills a holder supports or opposes (up to
 * today). A suggestion is dropped once the lobbyist has an entry on that bill that day. Reads
 * only the workspace's own rows and core; app.audit_log is not read, because only managers may.
 */
export async function suggestions(
  tx: WorkspaceTx,
  period: Period,
  lobbyistId: string,
  today: string,
): Promise<Suggestion[]> {
  requireReader(tx);
  const { rows } = await tx.client.query<Omit<Suggestion, "key">>(
    `with day as (
       select 'position'::text as source, p.bill_id, p.client_id,
              (p.set_at at time zone j.timezone)::date as d, null::text as contact
         from app.positions p join core.bills b on b.id = p.bill_id
         join core.jurisdictions j on j.id = b.jurisdiction_id
        where p.workspace_id = $1 and p.set_by = $2
       union all
       select 'note', n.bill_id, n.client_id, (n.created_at at time zone j.timezone)::date, null
         from app.notes n join core.bills b on b.id = n.bill_id
         join core.jurisdictions j on j.id = b.jurisdiction_id
        where n.workspace_id = $1 and n.author_id = $2 and n.bill_id is not null
       union all
       select distinct 'hearing', hi.bill_id, p.client_id, (h.starts_at at time zone j.timezone)::date,
              coalesce(c.name, ch.name)
         from app.positions p
         join core.hearing_items hi on hi.bill_id = p.bill_id
         join core.hearings h on h.id = hi.hearing_id
         join core.jurisdictions j on j.id = h.jurisdiction_id
         left join core.committees c on c.id = h.committee_id
         left join core.chambers ch on ch.id = h.chamber_id
        where p.workspace_id = $1 and h.removed_at is null and h.status <> 'cancelled'
          and p.grade not in ('monitor', 'neutral')
          and (h.starts_at at time zone j.timezone)::date <= $5::date
          and h.starts_at >= $3::date - interval '1 day' and h.starts_at < $4::date + interval '1 day'
     )
     select distinct on (x.source, x.bill_id, x.client_id, x.d)
            x.source, x.d::text as "on", x.bill_id as "billId", b.identifier,
            coalesce(b.short_title, b.title) as title, j.abbr, x.client_id as "clientId",
            cl.name as "clientName", x.contact
       from day x
       join core.bills b on b.id = x.bill_id
       join core.jurisdictions j on j.id = b.jurisdiction_id
       left join app.clients cl on cl.id = x.client_id
      where x.d >= $3::date and x.d < $4::date
        and not exists (select 1 from app.lobby_activity a
                         where a.workspace_id = $1 and a.lobbyist_id = $2
                           and a.bill_id = x.bill_id and a.activity_on = x.d)
      order by x.source, x.bill_id, x.client_id, x.d, x.contact`,
    [tx.ws.id, lobbyistId, period.start, period.end, today],
  );
  return rows
    .map((r) => ({ ...r, key: `${r.source}|${r.billId}|${r.clientId ?? ""}|${r.on}` }))
    .sort((a, b) => b.on.localeCompare(a.on) || a.identifier.localeCompare(b.identifier) || a.source.localeCompare(b.source))
    .slice(0, SUGGESTION_ROWS);
}

/** The sections carried forward: the monthly amounts that repeat (decision 0317). */
export const CARRIED_KINDS: LobbyExpenseKind[] = ["compensation", "personal"];

/** The same day of the month in `period`, or its last day when the month is shorter. */
export function sameDayIn(day: string, period: Period): string {
  const want = Number(day.slice(8, 10));
  const [y, m] = period.start.split("-").map(Number) as [number, number];
  const last = new Date(Date.UTC(y, m, 0)).getUTCDate();
  return `${period.start.slice(0, 8)}${String(Math.min(want, last)).padStart(2, "0")}`;
}

/**
 * Copy one lobbyist's compensation and personal-expense entries from the month before `period`
 * into it, on the same day of the month, and record each in the audit log. An entry already in
 * this month with the same client, section, amount, and description is not copied again, so
 * carrying twice adds nothing. Returns the number of entries added.
 */
export async function carryForward(tx: WorkspaceTx, period: Period, previous: Period, lobbyistId: string): Promise<number> {
  requireLogging(tx);
  // Two quick presses arrive as two requests: the second waits here until the first commits,
  // then finds its copies and adds nothing. The lock ends with the transaction.
  await tx.client.query("select pg_advisory_xact_lock(hashtext($1))", [
    `kestrel.lobby-carry:${tx.ws.id}:${lobbyistId}:${period.key}`,
  ]);
  const { rows } = await tx.client.query<{
    id: string;
    activity_on: string;
    client_id: string | null;
    expense_kind: LobbyExpenseKind;
    amount_cents: string;
    description: string | null;
  }>(
    `select a.id, a.activity_on::text, a.client_id, a.expense_kind, a.amount_cents::text, a.description
       from app.lobby_activity a
      where a.workspace_id = $1 and a.lobbyist_id = $2 and a.activity_on >= $3 and a.activity_on < $4
        and a.expense_kind = any($5::text[])
        and not exists (select 1 from app.lobby_activity b
                         where b.workspace_id = a.workspace_id and b.lobbyist_id = a.lobbyist_id
                           and b.activity_on >= $6 and b.activity_on < $7
                           and b.client_id is not distinct from a.client_id
                           and b.expense_kind = a.expense_kind and b.amount_cents = a.amount_cents
                           and b.description is not distinct from a.description)
      order by a.activity_on, a.created_at, a.id`,
    [tx.ws.id, lobbyistId, previous.start, previous.end, CARRIED_KINDS, period.start, period.end],
  );
  for (const r of rows) {
    const on = sameDayIn(r.activity_on, period);
    const added = await tx.client.query<{ id: string }>(
      `insert into app.lobby_activity
         (workspace_id, lobbyist_id, client_id, activity_on, expense_kind, amount_cents, description, created_by)
       values ($1, $2, $3, $4, $5, $6, $7, $8) returning id`,
      [tx.ws.id, lobbyistId, r.client_id, on, r.expense_kind, r.amount_cents, r.description, tx.ws.userId],
    );
    await tx.audit({
      action: "lobby_activity.added",
      targetType: "lobby_activity",
      targetId: added.rows[0]!.id,
      after: { activityOn: on, lobbyistId, clientId: r.client_id, kind: r.expense_kind, amount: Number(r.amount_cents), carriedFrom: r.id },
    });
  }
  return rows.length;
}
