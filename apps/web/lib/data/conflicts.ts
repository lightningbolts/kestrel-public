// Client conflict check (K-62; spec section 18, B1; decision 0158). A flag is two client
// positions in one workspace that take opposite sides (decision 0141), either on the
// same bill or on two linked bills: a companion (core.bill_relations) or a close match
// (core.bill_relations 'similar', core.related_bills). The two positions may belong to two clients
// or to one client on two linked bills. The workspace's own position (no client) is not a client's
// and never flags. Flags are computed when read, from the positions row-level security lets the
// reader see, so nothing is stored that can go stale. An admin acknowledges a flag by appending
// one app.audit_log row; the key names both positions and their grades, so a changed position
// is a new flag that needs a new acknowledgment.
import { uuidCursor } from "@/lib/paging";
import type { WorkspaceTx } from "@/lib/db";
import { GRADES, sideOf, type Grade } from "@kestrel/schema/positions";

export type ConflictKind = "same_bill" | "companion" | "close_match";

/** Why a pair is a conflict, in the words the design spec uses (design spec section 11). */
export const KIND_LABELS: Record<ConflictKind, string> = {
  same_bill: "Same bill",
  companion: "Companion bill",
  close_match: "Close match",
};

export const ACK_ACTION = "conflict.acknowledged";

export type ConflictSide = {
  positionId: string;
  billId: string;
  identifier: string;
  jurisdictionName: string;
  clientId: string;
  clientName: string;
  grade: Grade;
};

export type Conflict = {
  key: string;
  kind: ConflictKind;
  a: ConflictSide;
  b: ConflictSide;
  /** Null until an admin acknowledges it. Only owners and admins can read acknowledgments. */
  acknowledged: { at: string; byName: string | null } | null;
};

/** The grades that take a side; the others can never be half of a flag. */
const SIDED = GRADES.filter((g) => sideOf(g) !== null);

type PairRow = {
  a_id: string;
  a_bill: string;
  a_ident: string;
  a_juris: string;
  a_client: string;
  a_client_name: string;
  a_grade: Grade;
  b_id: string;
  b_bill: string;
  b_ident: string;
  b_juris: string;
  b_client: string;
  b_client_name: string;
  b_grade: Grade;
  kind: ConflictKind;
};

type Filter = { billId?: string; clientId?: string };

// Restrict the positions before expanding either link direction for a single acknowledgment.
const PAIRS = `with p as (
       select p.id, p.bill_id, p.client_id, p.grade, c.name as client_name, b.identifier, j.name as juris
         from app.positions p
         join app.clients c on c.id = p.client_id and c.workspace_id = p.workspace_id and c.archived_at is null
         join core.bills b on b.id = p.bill_id
         join core.jurisdictions j on j.id = b.jurisdiction_id
        where p.workspace_id = $1 and p.client_id is not null and p.grade = any($2::text[])
          and ($5::uuid[] is null or p.id = any($5::uuid[]))),
     links as (
       select bill_id as x, related_bill_id as y,
              case when kind = 'companion' then 'companion' else 'close_match' end as kind
         from core.bill_relations
        where kind in ('companion', 'similar') and related_bill_id is not null
          and bill_id in (select bill_id from p)
       union all
       select bill_id, related_bill_id, 'close_match' from core.related_bills
        where bill_id in (select bill_id from p)),
     pairs as (
       select p1.id as a, p2.id as b, 'same_bill' as kind
         from p p1 join p p2 on p2.bill_id = p1.bill_id and p2.client_id <> p1.client_id and p1.id < p2.id
       union all
       select p1.id, p2.id, l.kind
         from links l join p p1 on p1.bill_id = l.x join p p2 on p2.bill_id = l.y
        where l.x <> l.y),
     candidates as (
       select pa.id as a_id, pa.bill_id as a_bill, pa.identifier as a_ident, pa.juris as a_juris,
              pa.client_id as a_client, pa.client_name as a_client_name, pa.grade as a_grade,
              pb.id as b_id, pb.bill_id as b_bill, pb.identifier as b_ident, pb.juris as b_juris,
              pb.client_id as b_client, pb.client_name as b_client_name, pb.grade as b_grade,
              pairs.kind
         from pairs join p pa on pa.id = pairs.a join p pb on pb.id = pairs.b
        where ($3::uuid is null or $3 in (pa.bill_id, pb.bill_id))
          and ($4::uuid is null or $4 in (pa.client_id, pb.client_id)))`;

/** Raw pairs for the RLS boundary test, before the firm's guest exclusion. */
export async function candidatePairs(tx: WorkspaceTx, filter: Filter = {}) {
  const { rows } = await tx.client.query<PairRow>(
    `${PAIRS} select * from candidates`,
    [tx.ws.id, SIDED, filter.billId ?? null, filter.clientId ?? null, null],
  );
  return rows;
}

function side(r: PairRow, s: "a" | "b"): ConflictSide {
  return {
    positionId: r[`${s}_id`],
    billId: r[`${s}_bill`],
    identifier: r[`${s}_ident`],
    jurisdictionName: r[`${s}_juris`],
    clientId: r[`${s}_client`],
    clientName: r[`${s}_client_name`],
    grade: r[`${s}_grade`],
  };
}

/** The acknowledgment key: both positions with their grades, in a fixed order. */
export function conflictKey(a: Pick<ConflictSide, "positionId" | "grade">, b: Pick<ConflictSide, "positionId" | "grade">) {
  return [a, b]
    .map((s) => `${s.positionId}:${s.grade}`)
    .sort()
    .join("|");
}

const SUPPORT = GRADES.filter((g) => sideOf(g) === "support");

type FlagRow = PairRow & {
  key: string;
  supporting: boolean;
  at: Date | null;
  name: string | null;
  total: number;
  waiting: number;
};

function flag(r: FlagRow): Conflict {
  return {
    key: r.key,
    kind: r.kind,
    a: side(r, r.supporting ? "a" : "b"),
    b: side(r, r.supporting ? "b" : "a"),
    acknowledged: r.at ? { at: r.at.toISOString(), byName: r.name } : null,
  };
}

type Selection = Filter & { page?: number; pageSize?: number; key?: string; ids?: string[] };

async function readConflicts(tx: WorkspaceTx, selection: Selection) {
  if (tx.ws.role === "guest") return { rows: [], total: 0, waiting: 0 };
  const { billId, clientId, key, ids, page, pageSize } = selection;
  // UUID ordering matches conflictKey's string ordering. Only sided grades reach candidates.
  // The key also breaks ties when two linked bills have identical display names.
  const { rows } = await tx.client.query<FlagRow>(
    `${PAIRS},
     keyed as (
       select c.*, a_grade = any($6::text[]) as supporting,
              case when a_id < b_id then a_id || ':' || a_grade || '|' || b_id || ':' || b_grade
                   else b_id || ':' || b_grade || '|' || a_id || ':' || a_grade end as key
         from candidates c
        where (a_grade = any($6::text[])) <> (b_grade = any($6::text[]))),
     preferred as (
       select distinct on (key) *
         from keyed
        where ($7::text is null or key = $7)
        order by key, case kind when 'same_bill' then 0 when 'companion' then 1 else 2 end),
     acks as (
       select distinct on (target_id) target_id, at, actor_id
         from app.audit_log
        where workspace_id = $1 and $8::boolean and action = $9 and target_type = 'conflict'
          and ($7 is null or target_id = $7)
        order by target_id, at, id),
     flags as (
       select f.*, l.at, l.actor_id, case when supporting then a_ident else b_ident end as ident
         from preferred f left join acks l on l.target_id = f.key),
     counts as (
       select count(*)::int as total, count(*) filter (where at is null)::int as waiting from flags)
     select f.*, u.name, counts.*
       from flags f cross join counts left join app.users u on u.id = f.actor_id
      order by (f.at is not null),
        -- Compare numeric runs by digit count then value, so HB 2 precedes HB 10.
        array(select case when part[1] ~ '^[0-9]'
                          then lpad(length(ltrim(part[1], '0'))::text, 10, '0') || ltrim(part[1], '0')
                          else part[1] end
                from regexp_matches(ident, '[0-9]+|[^0-9]+', 'g') part) collate "en-x-icu",
        (case when supporting then a_client_name else b_client_name end) collate "en-x-icu",
        (case when supporting then b_client_name else a_client_name end) collate "en-x-icu", key
      limit $10::int
      offset (select greatest(0, least($11::int, (total - 1) / $10)) * $10 from counts)`,
    [tx.ws.id, SIDED, billId ?? null, clientId ?? null, ids ?? null, SUPPORT, key ?? null,
      tx.ws.canManage, ACK_ACTION, pageSize ?? null, Math.max(0, (page ?? 1) - 1)],
  );
  return { rows: rows.map(flag), total: rows[0]?.total ?? 0, waiting: rows[0]?.waiting ?? 0 };
}

/** The bill and client pages need every matching flag. */
export async function conflicts(tx: WorkspaceTx, filter: Filter = {}): Promise<Conflict[]> {
  return (await readConflicts(tx, filter)).rows;
}

/** Like slicePage, requests past the end return the last page. */
export function conflictsPage(tx: WorkspaceTx, page: number, pageSize: number) {
  return readConflicts(tx, { page, pageSize });
}

export type AckResult = "acknowledged" | "already" | "gone" | "not_admin";

/**
 * An admin acknowledges one flag. The flag must still stand (its key names the positions as
 * they are now), and each acknowledgment writes one app.audit_log row.
 */
export async function acknowledgeConflict(tx: WorkspaceTx, key: string): Promise<AckResult> {
  if (!tx.ws.canManage) return "not_admin";
  const [a, b] = key.split("|").map((part) => uuidCursor(part.split(":")[0]));
  if (!a || !b) return "gone";
  // Two admins at once: the second waits, then reads the first's row (K-932).
  await tx.client.query("select pg_advisory_xact_lock(hashtext($1 || $2 || $3))", ["kestrel.conflict-ack:", tx.ws.id, key]);
  const [flag] = (await readConflicts(tx, { key, ids: [a, b] })).rows;
  if (!flag) return "gone";
  if (flag.acknowledged) return "already";
  await tx.audit({
    action: ACK_ACTION,
    targetType: "conflict",
    targetId: key,
    after: {
      kind: flag.kind,
      sides: [flag.a, flag.b].map((s) => ({
        bill_id: s.billId,
        identifier: s.identifier,
        client_id: s.clientId,
        client: s.clientName,
        grade: s.grade,
      })),
    },
  });
  return "acknowledged";
}
