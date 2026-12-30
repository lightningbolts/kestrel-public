// Bill connections graph data (K-576, decision 0612): reads one bill's precomputed links from
// core.bill_relations and core.related_bills in both directions, using indexed lookups only
// (AGENTS.md rule 25). Removed bills and null related_bill_id rows are skipped.
import { policyMatches } from "@/lib/data/policyDirection";
import type { PolicyMatch } from "@/lib/policyDirection";
import { POLICY_MATCHES_SQL } from "@/lib/data/machineText";
import { BILL_PATH_SQL } from "@/lib/data/public";

export type BillGraphEdgeKind =
  | "companion"
  | "prior_session"
  | "replaces"
  | "policy"
  | "similar_state"
  | "similar_other_state";

export type BillGraphNode = {
  id: string;
  identifier: string;
  title: string;
  abbr: string;
  session: string;
  sessionName: string;
  path: string;
};

export type BillGraphEdge = {
  from: string;
  to: string;
  kind: BillGraphEdgeKind;
  similarity?: number;
  policyMatch?: PolicyMatch;
};

export type BillGraphData = {
  centerId: string;
  nodes: BillGraphNode[];
  edges: BillGraphEdge[];
  policyAt?: string;
  /** Latest computed_at across returned core.related_bills rows, as ISO string, or null. */
  relatedAt: string | null;
  hasRelations: boolean;
  hasRelated: boolean;
};

export type GraphQueryClient = {
  query<T = Record<string, unknown>>(sql: string, params?: unknown[]): Promise<{ rows: T[] }>;
};

export const SIMILAR_MIN_SCORE = 0.5;
export const SIMILAR_PER_BILL_CAP = 5;
const MAX_TITLE_CHARS = 140;

function cutTitle(title: string | null | undefined): string {
  const clean = (title ?? "").replace(/\s+/g, " ").trim();
  if (clean.length <= MAX_TITLE_CHARS) return clean;
  return `${clean.slice(0, MAX_TITLE_CHARS - 1).trimEnd()}…`;
}

type BillRow = {
  id: string;
  identifier: string;
  title: string;
  abbr: string;
  session: string;
  sessionName: string;
  path: string;
};

type RelationRow = {
  otherId: string | null;
  identifier: string | null;
  title: string | null;
  abbr: string | null;
  session: string | null;
  sessionName: string | null;
  path: string | null;
  kind: string;
  direction: "out" | "in";
};

type RelatedRow = {
  policy?: boolean;
  otherId: string | null;
  identifier: string | null;
  title: string | null;
  abbr: string | null;
  session: string | null;
  sessionName: string | null;
  path: string | null;
  sameJurisdiction: boolean;
  rank: number;
  similarity: number;
  computedAt: Date | string;
};

function toNode(row: {
  id: string;
  identifier: string;
  title: string | null;
  abbr: string;
  session: string;
  sessionName: string;
  path: string;
}): BillGraphNode {
  return {
    id: row.id,
    identifier: row.identifier,
    title: cutTitle(row.title),
    abbr: row.abbr,
    session: row.session,
    sessionName: row.sessionName,
    path: row.path,
  };
}

/**
 * One ring of connections around `billId`: companions, prior-session bills, replacements, and the
 * top 5 text-similar bills (similarity >= 0.5), read in both directions. Returns null when the
 * center bill does not exist or has been removed.
 */
export async function billGraph(client: GraphQueryClient, billId: string): Promise<BillGraphData | null> {
  const centerRes = await client.query<BillRow>(
    `select b.id, b.identifier, coalesce(b.short_title, b.title) as title,
            j.abbr, s.identifier as session, s.name as "sessionName",
            ${BILL_PATH_SQL} as path
       from core.bills b
       join core.jurisdictions j on j.id = b.jurisdiction_id
       join core.sessions s on s.id = b.session_id
      where b.id = $1 and b.removed_at is null`,
    [billId],
  );
  const centerRow = centerRes.rows[0];
  if (!centerRow) return null;

  const center = toNode(centerRow);

  const [relRes, simRes] = await Promise.all([
    client.query<RelationRow>(
      `select b.id as "otherId", b.identifier, coalesce(b.short_title, b.title) as title,
              j.abbr, s.identifier as session, s.name as "sessionName",
              ${BILL_PATH_SQL} as path, r.kind, 'out' as direction
         from core.bill_relations r
         join core.bills b on b.id = r.related_bill_id and b.removed_at is null
         join core.jurisdictions j on j.id = b.jurisdiction_id
         join core.sessions s on s.id = b.session_id
        where r.bill_id = $1 and r.related_bill_id is not null and r.related_bill_id <> $1
       union all
       select b.id as "otherId", b.identifier, coalesce(b.short_title, b.title) as title,
              j.abbr, s.identifier as session, s.name as "sessionName",
              ${BILL_PATH_SQL} as path, r.kind, 'in' as direction
         from core.bill_relations r
         join core.bills b on b.id = r.bill_id and b.removed_at is null
         join core.jurisdictions j on j.id = b.jurisdiction_id
         join core.sessions s on s.id = b.session_id
        where r.related_bill_id = $1 and r.bill_id <> $1`,
      [billId],
    ),
    client.query<RelatedRow>(
      `select b.id as "otherId", b.identifier, coalesce(b.short_title, b.title) as title,
              j.abbr, s.identifier as session, s.name as "sessionName",
              ${BILL_PATH_SQL} as path, r.same_jurisdiction as "sameJurisdiction",
              r.rank, r.similarity, r.computed_at as "computedAt", false as policy
         from core.related_bills r
         join core.bills b on b.id = r.related_bill_id and b.removed_at is null
         join core.jurisdictions j on j.id = b.jurisdiction_id
         join core.sessions s on s.id = b.session_id
        where r.bill_id = $1 and r.similarity >= $2 and r.rank <= $3
       union all
       select b.id as "otherId", b.identifier, coalesce(b.short_title, b.title) as title,
              j.abbr, s.identifier as session, s.name as "sessionName",
              ${BILL_PATH_SQL} as path, r.same_jurisdiction as "sameJurisdiction",
              r.rank, r.similarity, r.computed_at as "computedAt", false
         from core.related_bills r
         join core.bills b on b.id = r.bill_id and b.removed_at is null
         join core.jurisdictions j on j.id = b.jurisdiction_id
         join core.sessions s on s.id = b.session_id
        where r.related_bill_id = $1 and r.similarity >= $2 and r.rank <= $3
       union all
       (select b.id, b.identifier, coalesce(b.short_title, b.title),
               j.abbr, s.identifier, s.name, ${BILL_PATH_SQL}, p.same_jurisdiction,
               p.rank, p.similarity, p.computed_at, true
          from (${POLICY_MATCHES_SQL}) p
          join core.bills b on b.id = p.related_bill_id and b.removed_at is null
          join core.jurisdictions j on j.id = b.jurisdiction_id
          join core.sessions s on s.id = b.session_id
         order by p.similarity desc, b.id limit $3)`,
      [billId, SIMILAR_MIN_SCORE, SIMILAR_PER_BILL_CAP],
    ),
  ]);

  const nodesById = new Map<string, BillGraphNode>([[center.id, center]]);
  const edges: BillGraphEdge[] = [];
  const seenEdges = new Set<string>();
  let hasRelations = false;
  let hasRelated = false;
  let latestRelated: Date | null = null;

  const addEdge = (edge: BillGraphEdge) => {
    const pair = edge.from < edge.to ? `${edge.from}|${edge.to}` : `${edge.to}|${edge.from}`;
    const key = `${pair}|${edge.kind}`;
    if (seenEdges.has(key)) return;
    seenEdges.add(key);
    edges.push(edge);
  };

  for (const row of relRes.rows) {
    if (!row.otherId || !row.identifier || !row.abbr || !row.session || !row.path || row.otherId === billId) continue;
    let edge: BillGraphEdge | null = null;
    if (row.kind === "companion") {
      edge = { from: billId, to: row.otherId, kind: "companion" };
    } else if (row.kind === "prior_session") {
      edge =
        row.direction === "out"
          ? { from: billId, to: row.otherId, kind: "prior_session" }
          : { from: row.otherId, to: billId, kind: "prior_session" };
    } else if (row.kind === "replaces") {
      edge =
        row.direction === "out"
          ? { from: billId, to: row.otherId, kind: "replaces" }
          : { from: row.otherId, to: billId, kind: "replaces" };
    } else if (row.kind === "replaced_by") {
      edge =
        row.direction === "out"
          ? { from: row.otherId, to: billId, kind: "replaces" }
          : { from: billId, to: row.otherId, kind: "replaces" };
    } else if (row.kind === "similar") {
      const kind: BillGraphEdgeKind = row.abbr === center.abbr ? "similar_state" : "similar_other_state";
      edge = { from: billId, to: row.otherId, kind };
    }
    if (!edge) continue;
    hasRelations = true;
    if (!nodesById.has(row.otherId)) {
      nodesById.set(
        row.otherId,
        toNode({
          id: row.otherId,
          identifier: row.identifier,
          title: row.title,
          abbr: row.abbr,
          session: row.session,
          sessionName: row.sessionName ?? row.session,
          path: row.path,
        }),
      );
    }
    addEdge(edge);
  }

  // Deduplicate similar rows by other bill id (keeping lowest rank, then highest similarity),
  // filter similarity >= 0.5, and cap to top 5 per bill so each ring stays readable.
  const bestSimilar = new Map<
    string,
    {
      row: RelatedRow;
      rank: number;
      similarity: number;
      computedAt: Date;
    }
  >();

  let policyAt: string | undefined;
  for (const row of simRes.rows) {
    if (!row.otherId || !row.identifier || !row.abbr || !row.session || !row.path || row.otherId === billId) continue;
    const similarity = Number(row.similarity);
    const rank = Number(row.rank);
    if (!Number.isFinite(similarity) || similarity < SIMILAR_MIN_SCORE) continue;
    const computedAt = row.computedAt instanceof Date ? row.computedAt : new Date(row.computedAt);
    if (row.policy) {
      const stamp = computedAt.toISOString();
      if (!policyAt || stamp > policyAt) policyAt = stamp;
      nodesById.set(row.otherId, toNode({
        id: row.otherId,
        identifier: row.identifier,
        title: row.title,
        abbr: row.abbr,
        session: row.session,
        sessionName: row.sessionName ?? row.session,
        path: row.path,
      }));
      addEdge({ from: billId, to: row.otherId, kind: "policy" });
      continue;
    }
    const prev = bestSimilar.get(row.otherId);
    if (!prev || rank < prev.rank || (rank === prev.rank && similarity > prev.similarity)) {
      bestSimilar.set(row.otherId, { row, rank, similarity, computedAt });
    }
  }

  const topSimilar = [...bestSimilar.values()]
    .sort((a, b) => a.rank - b.rank || b.similarity - a.similarity)
    .slice(0, SIMILAR_PER_BILL_CAP);

  for (const item of topSimilar) {
    const { row, similarity, computedAt } = item;
    const otherId = row.otherId!;
    hasRelated = true;
    if (!latestRelated || computedAt > latestRelated) latestRelated = computedAt;
    if (!nodesById.has(otherId)) {
      nodesById.set(
        otherId,
        toNode({
          id: otherId,
          identifier: row.identifier!,
          title: row.title,
          abbr: row.abbr!,
          session: row.session!,
          sessionName: row.sessionName ?? row.session!,
          path: row.path!,
        }),
      );
    }
    const kind: BillGraphEdgeKind = row.sameJurisdiction ? "similar_state" : "similar_other_state";
    addEdge({ from: billId, to: otherId, kind, similarity });
  }

  const matches = await policyMatches(client, billId, [...nodesById.keys()].filter((id) => id !== billId));
  for (const edge of edges) {
    const match = matches.get(edge.from === billId ? edge.to : edge.from);
    if (match) edge.policyMatch = match;
  }

  return {
    centerId: center.id,
    nodes: [...nodesById.values()],
    edges,
    policyAt,
    relatedAt: latestRelated ? latestRelated.toISOString() : null,
    hasRelations,
    hasRelated,
  };
}
