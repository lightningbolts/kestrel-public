// Graded positions on a bill (K-88; decisions 0141 and 0143). A position is held per bill and
// client in app.positions, however many of the workspace's lists track the bill; a null client is
// the workspace's own position, and a bill and client with no row reads as monitor. Every change
// writes app.audit_log. The scale and its rules live in @kestrel/schema/positions.
import type { WorkspaceTx } from "@/lib/db";
import { DEFAULT_GRADE, isConditional, isGrade, type Grade } from "@kestrel/schema/positions";
import { formatDateTime } from "@/lib/format";
import { auditMany } from "@/lib/data/auditBatch";
import { OPEN_ITEMS } from "@/lib/data/openItems";

/**
 * The position held for an item's list client on the item's bill, joined to an item aliased
 * `wi`. Select `${POSITION_GRADE} as position` and `${REVIEW_DUE} as "reviewDue"` with it.
 */
export const POSITION_JOIN = `left join lateral (
       select p.id, p.grade, p.bill_version_id, p.set_at from app.positions p
        where p.workspace_id = wi.workspace_id and p.bill_id = wi.bill_id
          and p.client_id is not distinct from wi.client_id) pos on true`;

export const POSITION_GRADE = `coalesce(pos.grade, '${DEFAULT_GRADE}')`;

/**
 * A position is due for review when the bill has a newer live version than the one the position
 * was set against (decision 0141: flag it, never change it). Computed at read time (0143).
 */
function reviewDue(p: string, bill: string): string {
  return `(${p}.id is not null and exists (
       select 1 from core.bill_versions nv
        where nv.bill_id = ${bill} and nv.removed_at is null
          and nv.ordinal > coalesce((select ov.ordinal from core.bill_versions ov
                                      where ov.id = ${p}.bill_version_id), -1)))`;
}

export const REVIEW_DUE = reviewDue("pos", "wi.bill_id");

export type PositionFields = {
  grade: Grade;
  reason: string | null;
  condition: string | null;
  draftId: string | null;
  tags: string[];
  notes: string | null;
};

/** One holder's position on a bill: the workspace's own (clientId null) or a client's. */
export type BillPosition = PositionFields & {
  clientId: string | null;
  clientName: string | null;
  /** The workspace's lists that track the bill for this holder, by name. */
  lists: string[];
  setAt: string | null;
  setByName: string | null;
  reviewDue: boolean;
  /** The version the position was set against, so the review tag links to its comparison. */
  billVersionId?: string | null;
  /**
   * The client's guests today (K-912): a client's position is shown to every guest of that
   * client, now and later, so the editor names them. Zero for the workspace's own position.
   */
  guestCount?: number;
};

export const LIMITS = { reason: 280, condition: 2000, notes: 2000, tag: 40, tags: 12 } as const;

function clean(value: unknown): string | null {
  if (typeof value !== "string") return null;
  const v = value.trim();
  return v || null;
}

/** Tags are free words, comma separated, each once (decision 0143). */
export function parseTags(value: unknown): string[] {
  if (typeof value !== "string") return [];
  const seen = new Map<string, string>();
  for (const raw of value.split(",")) {
    const t = raw.trim().replace(/\s+/g, " ");
    if (t && !seen.has(t.toLowerCase())) seen.set(t.toLowerCase(), t);
  }
  return [...seen.values()];
}

export type FieldError = { field: "grade" | "reason" | "condition" | "notes" | "tags"; message: string };

const count = (n: number) => n.toLocaleString("en-US");

/**
 * Checks what an editor sent. Text over a limit is refused with a message for its field, never
 * cut short (decision 0143). A condition or a draft link belongs only to the two conditional
 * grades (decision 0141), so they are dropped for any other grade.
 */
export function parseFields(input: {
  grade: unknown;
  reason?: unknown;
  condition?: unknown;
  draftId?: unknown;
  tags?: unknown;
  notes?: unknown;
}): { fields: PositionFields } | { error: FieldError } {
  if (!isGrade(input.grade)) return { error: { field: "grade", message: "Choose a position." } };
  const conditional = isConditional(input.grade);
  const reason = clean(input.reason);
  const condition = conditional ? clean(input.condition) : null;
  const notes = clean(input.notes);
  const tags = parseTags(input.tags);
  const over = (field: FieldError["field"], label: string, max: number) => ({
    error: { field, message: `${label} can be up to ${count(max)} characters. Shorten it and save again.` },
  });
  if (reason && reason.length > LIMITS.reason) return over("reason", "Reason", LIMITS.reason);
  if (condition && condition.length > LIMITS.condition) return over("condition", "Condition", LIMITS.condition);
  if (notes && notes.length > LIMITS.notes) return over("notes", "Notes", LIMITS.notes);
  if (tags.length > LIMITS.tags) {
    return { error: { field: "tags", message: `Use up to ${LIMITS.tags} tags.` } };
  }
  if (tags.some((t) => t.length > LIMITS.tag)) {
    return { error: { field: "tags", message: `Each tag can be up to ${LIMITS.tag} characters.` } };
  }
  return {
    fields: {
      grade: input.grade,
      reason,
      condition,
      draftId: conditional ? clean(input.draftId) : null,
      tags,
      notes,
    },
  };
}

/** parseFields without the message: the fields, or null when anything is refused. */
export function readFields(input: Parameters<typeof parseFields>[0]): PositionFields | null {
  const r = parseFields(input);
  return "fields" in r ? r.fields : null;
}

/**
 * Every holder's position on a bill the workspace tracks: the client of each list that tracks it
 * (monitor until a position is set) and the client of each position already set, the workspace's
 * own first. Row-level security hides another client's items and positions from a guest.
 */
export async function billPositions(tx: WorkspaceTx, billId: string): Promise<BillPosition[]> {
  const { rows } = await tx.client.query<BillPosition>(
    `with tracked as (
       select wi.client_id, l.name from ${OPEN_ITEMS}
         join app.watchlists l on l.id = wi.watchlist_id
        where wi.workspace_id = $1 and wi.bill_id = $2),
     holders as (
       select client_id from tracked
       union
       select p.client_id from app.positions p
        where p.workspace_id = $1 and p.bill_id = $2 and exists (select 1 from tracked))
     select h.client_id as "clientId", c.name as "clientName",
            coalesce((select array_agg(distinct t.name) from tracked t
                       where t.client_id is not distinct from h.client_id), '{}') as lists,
            coalesce(p.grade, '${DEFAULT_GRADE}') as grade, p.reason, p.condition,
            p.draft_id as "draftId", coalesce(p.tags, '{}') as tags, p.notes,
            p.set_at::text as "setAt", u.name as "setByName", ${reviewDue("p", "$2::uuid")} as "reviewDue",
            p.bill_version_id as "billVersionId",
            (select count(*)::int from app.memberships m
              where m.workspace_id = $1 and m.role = 'guest' and h.client_id is not null
                and m.client_id = h.client_id) as "guestCount"
       from holders h
       left join app.positions p on p.workspace_id = $1 and p.bill_id = $2
                                and p.client_id is not distinct from h.client_id
       left join app.clients c on c.workspace_id = $1 and c.id = h.client_id
       left join app.users u on u.id = p.set_by
      order by h.client_id is not null, c.name`,
    [tx.ws.id, billId],
  );
  return rows;
}

type Stored = PositionFields & { id: string; billVersionId: string | null };

/** True when one of the workspace's open lists tracks the bill. Locks an item, so a removal waits. */
async function tracked(tx: WorkspaceTx, billId: string): Promise<boolean> {
  const { rows } = await tx.client.query(
    `select 1 from ${OPEN_ITEMS} where wi.workspace_id = $1 and wi.bill_id = $2 order by wi.id limit 1 for update of wi`,
    [tx.ws.id, billId],
  );
  return rows.length > 0;
}

/** The bill and list client of an item, or null when it is gone. */
export async function itemFor(tx: WorkspaceTx, itemId: string) {
  const { rows } = await tx.client.query<{ billId: string; clientId: string | null }>(
    `select bill_id as "billId", client_id as "clientId" from app.watchlist_items
      where workspace_id = $1 and id = $2`,
    [tx.ws.id, itemId],
  );
  return rows[0] ?? null;
}

async function latestVersion(tx: WorkspaceTx, billId: string): Promise<string | null> {
  const { rows } = await tx.client.query<{ id: string }>(
    `select id from core.bill_versions where bill_id = $1 and removed_at is null
      order by ordinal desc, id desc limit 1`,
    [billId],
  );
  return rows[0]?.id ?? null;
}

async function stored(tx: WorkspaceTx, billId: string, clientId: string | null): Promise<Stored | null> {
  const { rows } = await tx.client.query<Stored>(
    `select id, grade, reason, condition, draft_id as "draftId", tags, notes,
            bill_version_id as "billVersionId"
       from app.positions
      where workspace_id = $1 and bill_id = $2 and client_id is not distinct from $3`,
    [tx.ws.id, billId, clientId],
  );
  return rows[0] ?? null;
}

export function same(a: PositionFields, b: PositionFields): boolean {
  return (
    a.grade === b.grade &&
    a.reason === b.reason &&
    a.condition === b.condition &&
    a.draftId === b.draftId &&
    a.notes === b.notes &&
    a.tags.join("\u0000") === b.tags.join("\u0000")
  );
}

export function view(f: PositionFields) {
  return { grade: f.grade, reason: f.reason, condition: f.condition, draftId: f.draftId, tags: f.tags, notes: f.notes };
}

export type SetResult = "saved" | "unchanged" | "missing" | "bad_client" | "bad_draft" | "conflict";

/**
 * Who last set a holder's position, and when (K-912, decision 0813): the stamp an editor's form
 * carries back as `expectedUpdatedAt`, and the words of a refusal when another member saved first.
 */
export type PositionStamp = { setAt: string | null; setByName: string | null; grade: Grade };

export async function positionStamp(tx: WorkspaceTx, billId: string, clientId: string | null): Promise<PositionStamp> {
  const { rows } = await tx.client.query<PositionStamp>(
    `select p.set_at::text as "setAt", u.name as "setByName", p.grade
       from app.positions p left join app.users u on u.id = p.set_by
      where p.workspace_id = $1 and p.bill_id = $2 and p.client_id is not distinct from $3`,
    [tx.ws.id, billId, clientId],
  );
  return rows[0] ?? { setAt: null, setByName: null, grade: DEFAULT_GRADE };
}

/** A stamp as set_at::text writes it, read as a Date ("2026-12-21 09:10:00.1+00"). */
function stampDate(at: string): Date {
  return new Date(at.replace(" ", "T").replace(/([+-]\d\d)$/, "$1:00"));
}

/**
 * The calm words of a refused edit (K-912, decision 0813): who saved first, and when. The page
 * reloads its data with the refusal, so the editor sees their change and can save again over it.
 */
export function conflictMessage(stamp: PositionStamp, next?: string): string {
  const who = stamp.setByName ?? "Another member";
  const when = stamp.setAt ? ` ${formatDateTime(stampDate(stamp.setAt))}` : "";
  const advice = next ? `, or ${next}` : "";
  if (!stamp.setAt) return `${who} removed this position since you opened it. Reload to see the change${advice}.`;
  return `${who} updated this position${when}. Reload to see their change${advice}.`;
}

/**
 * The precondition of an edit (K-912): the stamp the editor's page showed, "" when it showed no
 * position, or undefined to skip the check (the assistant and the bot, which read and write in one
 * step). Locks the row, so a second save waits for the first and then compares with its stamp.
 */
async function stampMatches(tx: WorkspaceTx, billId: string, clientId: string | null, expected: string): Promise<boolean> {
  const { rows } = await tx.client.query<{ same: boolean }>(
    `select ($4 <> '' and p.set_at = nullif($4, '')::timestamptz) as same from app.positions p
      where p.workspace_id = $1 and p.bill_id = $2 and p.client_id is not distinct from $3
      for update`,
    [tx.ws.id, billId, clientId, expected],
  );
  // No row: a match only when the editor saw none.
  return rows.length ? rows[0]!.same : expected === "";
}

/** A stamp as set_at::text writes it ("2026-12-21 09:10:00.123456+00"), or "" for none. */
function validStamp(expected: string): boolean {
  return expected === "" || /^\d{4}-\d\d-\d\d[ T]\d\d:\d\d:\d\d(\.\d{1,6})?([+-]\d\d(:?\d\d){0,2}|Z)?$/.test(expected);
}

/**
 * Sets the position on a tracked bill for a holder: the workspace itself (clientId null) or one
 * of its current clients, whichever list tracks the bill. The position is stamped with the bill's
 * newest version, so it starts clear of the review flag. The caller checks the editor role.
 */
export async function setPosition(
  tx: WorkspaceTx,
  billId: string,
  clientId: string | null,
  fields: PositionFields,
  expectedUpdatedAt?: string,
): Promise<SetResult> {
  if (!(await tracked(tx, billId))) return "missing";
  // The tracked() lock above serializes two first saves on a bill, so "" (no position yet) holds too.
  if (expectedUpdatedAt !== undefined) {
    if (!validStamp(expectedUpdatedAt) || !(await stampMatches(tx, billId, clientId, expectedUpdatedAt))) return "conflict";
  }
  if (clientId) {
    const { rows } = await tx.client.query(
      "select 1 from app.clients where workspace_id = $1 and id = $2 and archived_at is null",
      [tx.ws.id, clientId],
    );
    if (!rows.length) return "bad_client";
  }
  if (fields.draftId) {
    const { rows } = await tx.client.query(
      `select 1 from app.amendment_drafts d join core.bill_versions v on v.id = d.bill_version_id
        where d.workspace_id = $1 and d.id = $2 and v.bill_id = $3`,
      [tx.ws.id, fields.draftId, billId],
    );
    if (!rows.length) return "bad_draft";
  }
  const old = await stored(tx, billId, clientId);
  if (old && same(old, fields)) return "unchanged";
  const version = await latestVersion(tx, billId);
  const { rows } = await tx.client.query<{ id: string }>(
    `insert into app.positions (workspace_id, bill_id, client_id, grade, reason, condition, draft_id,
                                tags, notes, bill_version_id, set_by, set_at)
     values ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, now())
     on conflict (workspace_id, bill_id, client_id) do update
        set grade = excluded.grade, reason = excluded.reason, condition = excluded.condition,
            draft_id = excluded.draft_id, tags = excluded.tags, notes = excluded.notes,
            bill_version_id = excluded.bill_version_id, set_by = excluded.set_by, set_at = now()
     returning id`,
    [
      tx.ws.id,
      billId,
      clientId,
      fields.grade,
      fields.reason,
      fields.condition,
      fields.draftId,
      fields.tags,
      fields.notes,
      version,
      tx.ws.userId,
    ],
  );
  await tx.audit({
    action: "position.changed",
    targetType: "position",
    targetId: rows[0]!.id,
    before: old ? view(old) : { grade: DEFAULT_GRADE },
    after: { ...view(fields), billId, clientId, billVersionId: version },
  });
  return "saved";
}

/**
 * The table's inline menu changes only the grade of the position the row shows, the one held for
 * the item's list client: the reason, tags, and notes stay, and a condition or draft link stays
 * only while the grade is still conditional. A nonconditional grade therefore clears the condition
 * and the draft link too, so `expectedUpdatedAt` is the stamp of the whole position the row showed
 * (K-912, decision 0813), as a full edit sends: any change another member saved since, a condition
 * or draft link as much as the grade, refuses it.
 */
export async function setGrade(tx: WorkspaceTx, itemId: string, grade: Grade, expectedUpdatedAt?: string): Promise<SetResult> {
  const item = await itemFor(tx, itemId);
  if (!item) return "missing";
  if (!(await tracked(tx, item.billId))) return "missing";
  if (expectedUpdatedAt !== undefined) {
    if (!validStamp(expectedUpdatedAt) || !(await stampMatches(tx, item.billId, item.clientId, expectedUpdatedAt))) {
      return "conflict";
    }
  }
  const old = await stored(tx, item.billId, item.clientId);
  const fields: PositionFields = {
    grade,
    reason: old?.reason ?? null,
    condition: isConditional(grade) ? (old?.condition ?? null) : null,
    draftId: isConditional(grade) ? (old?.draftId ?? null) : null,
    tags: old?.tags ?? [],
    notes: old?.notes ?? null,
  };
  return setPosition(tx, item.billId, item.clientId, fields);
}

/**
 * Marks a flagged position as reviewed against the bill's newest version; the grade stays. With
 * `expectedUpdatedAt` (K-912), a position another member changed since the page was read is left
 * alone and the answer is "conflict": the reviewer has not seen what they would be signing off.
 * With `seenVersionId` (K-932), the newest version the page showed, a newer one answers
 * "new_version".
 */
export async function markReviewed(
  tx: WorkspaceTx,
  billId: string,
  clientId: string | null,
  expectedUpdatedAt?: string,
  seenVersionId?: string,
): Promise<boolean | "conflict" | "new_version"> {
  if (expectedUpdatedAt !== undefined) {
    if (!validStamp(expectedUpdatedAt) || !(await stampMatches(tx, billId, clientId, expectedUpdatedAt))) {
      return (await stored(tx, billId, clientId)) ? "conflict" : false;
    }
  }
  const old = await stored(tx, billId, clientId);
  if (!old) return false;
  const version = await latestVersion(tx, billId);
  if (seenVersionId !== undefined && seenVersionId !== version) return "new_version";
  if (version === old.billVersionId) return true;
  await tx.client.query("update app.positions set bill_version_id = $3 where workspace_id = $1 and id = $2", [
    tx.ws.id,
    old.id,
    version,
  ]);
  await tx.audit({
    action: "position.reviewed",
    targetType: "position",
    targetId: old.id,
    before: { billVersionId: old.billVersionId },
    after: { billVersionId: version, grade: old.grade },
  });
  return true;
}

/** The grade held for a holder on a bill, for the audit row of a removal. */
export async function gradeFor(tx: WorkspaceTx, billId: string, clientId: string | null): Promise<Grade> {
  return (await stored(tx, billId, clientId))?.grade ?? DEFAULT_GRADE;
}

/**
 * After an item is removed: a position belongs to the bill, so it stays while any of the
 * workspace's lists, archived or not, still tracks the bill. When the last one lets the bill go,
 * the bill's positions in this workspace go too, each with an audit row (decision 0143).
 */
export async function dropUntrackedPositions(tx: WorkspaceTx, billId: string): Promise<void> {
  await dropUntrackedPositionsFor(tx, [billId]);
}

/**
 * dropUntrackedPositions for several bills at once: one delete and one audit insert (K-929). Each
 * audit row holds the whole position, so an undo can put it back (decision 0829); `undo` is the
 * removal's token (see removeItems).
 */
export async function dropUntrackedPositionsFor(tx: WorkspaceTx, billIds: readonly string[], undo?: string): Promise<number> {
  if (billIds.length === 0) return 0;
  const { rows } = await tx.client.query<{
    id: string;
    billId: string;
    clientId: string | null;
    grade: string;
    reason: string | null;
    condition: string | null;
    draftId: string | null;
    tags: string[];
    notes: string | null;
    billVersionId: string | null;
    setBy: string;
    setAt: string;
  }>(
    `delete from app.positions p
      where p.workspace_id = $1 and p.bill_id = any($2::uuid[])
        and not exists (select 1 from app.watchlist_items wi where wi.workspace_id = $1 and wi.bill_id = p.bill_id)
     returning p.id, p.bill_id as "billId", p.client_id as "clientId", p.grade, p.reason, p.condition,
               p.draft_id as "draftId", p.tags, p.notes, p.bill_version_id as "billVersionId",
               p.set_by as "setBy", p.set_at::text as "setAt"`,
    [tx.ws.id, billIds],
  );
  rows.sort((a, b) => (a.billId < b.billId ? -1 : a.billId > b.billId ? 1 : 0));
  await auditMany(
    tx,
    rows.map((r) => ({
      action: "position.removed",
      targetType: "position",
      targetId: r.id,
      before: {
        billId: r.billId,
        clientId: r.clientId,
        grade: r.grade,
        reason: r.reason,
        condition: r.condition,
        draftId: r.draftId,
        tags: r.tags,
        notes: r.notes,
        billVersionId: r.billVersionId,
        setBy: r.setBy,
        setAt: r.setAt,
        ...(undo ? { undo } : {}),
      },
    })),
  );
  return rows.length;
}
