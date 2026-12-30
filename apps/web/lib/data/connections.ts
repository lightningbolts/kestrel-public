// Universal Connections Graph & Shortest-Path Finder (K-884, decision 0787).
// Connects Bills, Legislators, Committees, and Statutes using strictly indexed public core reads,
// with optional read-only workspace position overlays via inWorkspace (AGENTS.md rules 15, 16, 25).
// K-943 (decision 0844) adds organizations, lobbyists, rules, and agencies: their reads live in
// lib/data/connectionsLobbyRules.ts and are called from here. K-958 (decision 0860) adds votes, read
// in lib/data/connectionVotes.ts.
import { STRONG_ANSWER } from "@/lib/connections/questions";
import type { ClientBase } from "pg";
import { BILL_PATH_SQL } from "@/lib/data/public";
import { displayHeading, statutePath } from "@/lib/data/statutes";
import { partyKey, partySuffix } from "@/lib/party";
import { stageLabel, type Stage } from "@/lib/stages";
import { NotFound } from "@/lib/db";
import { billGraphOverlay } from "@/lib/data/billGraphOverlay";
import {
  addLobbyRuleEdges,
  directLobbyRuleEdge,
  isLobbyRuleKind,
  loadLobbyRuleCenter,
} from "@/lib/data/connectionsLobbyRules";
import { mapPart } from "@/lib/connections/graphView";
import { addVoteEdges, directCastEdge, type VoteExtra } from "@/lib/data/connectionVotes";

export type EntityKind =
  | "bill"
  | "person"
  | "committee"
  | "statute"
  | "organization"
  | "lobbyist"
  | "rule"
  | "agency";

/** Every kind the explorer can center on, in its legend order. */
export const ENTITY_KINDS: readonly EntityKind[] = [
  "bill",
  "person",
  "committee",
  "statute",
  "organization",
  "lobbyist",
  "rule",
  "agency",
];

export type ConnectionEdgeKind =
  | "similar"
  | "policy_same"
  | "policy_opposing"
  | "companion"
  | "statute"
  | "sponsor"
  | "cosponsor_overlap"
  | "committee_member"
  // K-943: lobbying and testimony
  | "lobbied" // organization lobbied on bill (LDA or PDC reports name it)
  | "testified" // organization signed in on bill (position counts)
  | "lobbyist_for" // organization hired lobbyist or firm
  | "lobbyist_bill" // lobbyist or firm named the bill on a report
  | "agency_lobbied" // organization lobbied a federal agency
  // K-943: rules
  | "agency_rule" // agency filed the rulemaking
  | "rule_statute" // rulemaking rests on (authority) or implements a statute
  | "rule_bill" // rulemaking follows from a bill
  | "rule_section" // rulemaking adds, amends, or repeals a code section
  | "section_statute" // code section rests on or cites a statute
  // K-958: votes
  | "votes_with" // two legislators, by how often they voted the same way on contested roll calls
  | "vote_break" // legislator voted against their party's majority on a bill
  | "voted"; // legislator's own Aye or Nay on a bill (the path finder)

export type ConnectionNode = {
  key: string; // `${kind}:${id}`
  id: string;
  kind: EntityKind;
  label: string;
  sublabel: string;
  href: string;
  party?: "dem" | "rep" | "ind";
  direction?: "expands" | "restricts" | "mixed" | "neutral" | null;
  topic?: string | null;
  position?: "support" | "oppose" | "neutral" | null;
  /** A rule node is a rulemaking (its filings) or one code section (K-943). */
  ruleType?: "rulemaking" | "section";
};

/** The record that proves an edge, and where a reader can see it (K-943). */
export type ConnectionProof = { label: string; href: string };

export type ConnectionEdge = {
  from: string;
  to: string;
  kind: ConnectionEdgeKind;
  label: string;
  similarity?: number;
  sharedCount?: number;
  detail?: string;
  /** The record that proves this edge (a filing, a sign-in sheet, a code section). */
  proof?: ConnectionProof;
  /** Lobbying: how many filings name the bill. */
  filingCount?: number;
  /** Lobbying: what the filings are called, where not filings (Iowa's declarations). */
  filingNoun?: string;
  /** Lobbying: the lobbyist or firm that filed the proof, as filed (K-1029). */
  filer?: string;
  /** Lobbying: the newest period that names the bill, in the place's words ("2026", "Q3 2025") (K-1029). */
  latest?: string;
  /** Testimony: the organization's own sign-ins by position (organizations only; rule 11). */
  counts?: { pro: number; con: number; other: number };
  /** Testimony: pro or con when every sign-in took that side, else mixed or other. */
  position?: "pro" | "con" | "mixed" | "other";
  /** Lobbying: the position a state's reports state on the bill ("Supporting"), when they state one (K-978). */
  stated?: string;
  /** Lobbying: the place's reports can state positions (SOURCE_STATES_POSITIONS, K-1110). */
  placeStates?: boolean;
  /** Lobbying: every position the reports state, newest first ("supporting and opposing, earlier monitoring") (K-1029). */
  statedAll?: string;
  /** Votes together: `same` of `compared` contested roll calls (K-958). */
  agreement?: { same: number; compared: number };
  /** The member's own vote on the bill, for a vote edge (K-958). */
  side?: "aye" | "nay";
  /** Each vote where the member broke with their party, newest first, when there is more than one (K-1031). */
  votes?: { label: string; href: string }[];
  /** Past the map's quota: the table lists it and the map counts it (K-1031). */
  tableOnly?: true;
};

/** A ranked, capped group of a center's edges: `total` is exact, `shown` were drawn (K-943). */
export type ConnectionMore = {
  edge: ConnectionEdgeKind;
  kind: EntityKind;
  shown: number;
  total: number;
  /** Plain words for the group, e.g. "organizations that lobbied on it, ranked by filings". */
  label: string;
  /** The total is a stored count (lobby_bill_summaries), not counted when read (K-1029). */
  stored?: true;
  /** The key and label of the record whose group this is ("it" in the label). */
  center?: string;
  subject?: string;
};

export type ConnectionsGraph = {
  center: ConnectionNode;
  nodes: ConnectionNode[];
  edges: ConnectionEdge[];
  asOf: string;
  /** Whether the center record has any cross-state connections stored (drives the Scope control). */
  scopeAvailable?: boolean;
  /** Groups the loader ranked and capped, with the exact count left out (K-943). */
  more?: ConnectionMore[];
  /** Plain notes, such as a table that holds nothing yet (K-943). */
  notes?: string[];
  /** Where a note's reader goes for more, such as a busy bill's own page (K-977). */
  noteLinks?: { label: string; href: string }[];
  /** The sources behind lobbying and rules edges, with their read times (K-943). */
  sources?: { adapter: string; asOf: string | null }[];
  /** Plain sentences on votes: why none show, or that nobody broke with their party (K-958). */
  voteNotes?: string[];
  /** The bill's deciding floor votes, newest first, for everyone who voted on each (K-958, K-1031). */
  rollCalls?: { label: string; href: string }[];
  /** The bill's floor roll calls the map leaves out (K-1031). */
  otherVotes?: OtherVotes;
};

/** "13 amendment votes and 31 procedural votes", and the bill's list of every vote. */
export type OtherVotes = { text: string; href: string };

/** The cross-jurisdiction scope of the explorer: this state only, or all states. */
export type Scope = "state" | "all";

/** Parse a `scope` query value. `null`/`undefined` default to "state"; a bogus value returns null. */
export function parseScope(value: string | null | undefined): Scope | null {
  if (value == null) return "state";
  if (value === "state" || value === "all") return value;
  return null;
}

export type ConnectionPathStep = {
  node: ConnectionNode;
  via?: ConnectionEdge;
  /** Further direct links between the same two records, such as a sponsor's own vote (K-958). */
  also?: ConnectionEdge[];
};

export type ConnectionPathResult = {
  from: ConnectionNode;
  to: ConnectionNode;
  found: boolean;
  steps: ConnectionPathStep[];
  graph: ConnectionsGraph;
};

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

export function entityKey(kind: EntityKind, id: string): string {
  return `${kind}:${id}`;
}

export function isEntityKind(value: string | null | undefined): value is EntityKind {
  return (ENTITY_KINDS as readonly (string | null | undefined)[]).includes(value);
}

function cut(text: string | null | undefined, max = 110): string {
  const clean = (text ?? "").replace(/\s+/g, " ").trim();
  return clean.length <= max ? clean : `${clean.slice(0, max - 1).trimEnd()}…`;
}

async function safeQuery<T>(client: ClientBase, name: string, run: () => Promise<T[]>): Promise<T[]> {
  let saved = false;
  try {
    await client.query(`savepoint ${name}`);
    saved = true;
  } catch {
    // Direct test callers may invoke outside a transaction block.
  }
  try {
    const out = await run();
    if (saved) await client.query(`release savepoint ${name}`);
    return out;
  } catch {
    if (saved) await client.query(`rollback to savepoint ${name}`).catch(() => undefined);
    return [];
  }
}

async function loadCenterNode(client: ClientBase, kind: EntityKind, id: string): Promise<ConnectionNode | null> {
  if (isLobbyRuleKind(kind)) return loadLobbyRuleCenter(client, kind, id);
  if (kind === "bill") {
    if (!UUID_RE.test(id)) return null;
    const { rows } = await client.query<{
      id: string;
      identifier: string;
      title: string;
      stage: Stage;
      abbr: string;
      path: string;
      direction: ConnectionNode["direction"];
      topic: string | null;
    }>(
      `select b.id, b.identifier, coalesce(b.short_title, b.title) as title, b.stage, j.abbr,
              ${BILL_PATH_SQL} as path,
              pd.direction, pd.topic
         from core.bills b
         join core.jurisdictions j on j.id = b.jurisdiction_id
         join core.sessions s on s.id = b.session_id
         left join lateral (
           select direction, topic from core.policy_directions
            where bill_id = b.id order by created_at desc limit 1
         ) pd on true
        where b.id = $1 and b.removed_at is null
        limit 1`,
      [id],
    );
    const r = rows[0];
    if (!r) return null;
    const dirNote = r.direction ? `, ${r.direction}` : "";
    return {
      key: entityKey("bill", r.id),
      id: r.id,
      kind: "bill",
      label: `${r.abbr.toUpperCase()} ${r.identifier}`,
      sublabel: `${cut(r.title, 90)} (${stageLabel(r.stage)}${dirNote})`,
      href: r.path,
      direction: r.direction ?? null,
      topic: r.topic ?? null,
    };
  }

  if (kind === "person") {
    if (!UUID_RE.test(id)) return null;
    const { rows } = await client.query<{
      id: string;
      fullName: string;
      party: string | null;
      district: string | null;
      stateName: string | null;
    }>(
      // A legislator with no stored seat takes the party of their newest cast, as a bill's map
      // does. Both come with the one read of the person.
      `select p.id, p.full_name as "fullName",
              coalesce(r.party, (select c.party_at_vote from core.vote_casts c join core.votes v on v.id = c.vote_id
                                  where c.person_id = p.id and c.party_at_vote is not null
                                  order by v.voted_on desc, v.id desc limit 1)) as party,
              r.district, r."stateName"
         from core.people p
         left join lateral (
           select pr.party, d.code as district, j.name as "stateName"
             from core.person_roles pr
             join core.chambers ch on ch.id = pr.chamber_id
             left join core.jurisdictions j on j.id = ch.jurisdiction_id
             left join core.districts d on d.id = pr.district_id
            where pr.person_id = p.id
            order by pr.end_date desc nulls first, pr.start_date desc nulls last
            limit 1
         ) r on true
        where p.id = $1
        limit 1`,
      [id],
    );
    const r = rows[0];
    if (!r) return null;
    const suffix = partySuffix(r.party, r.district);
    return {
      key: entityKey("person", r.id),
      id: r.id,
      kind: "person",
      label: r.fullName,
      sublabel: [suffix, r.stateName].filter(Boolean).join(", ") || "Legislator",
      href: `/people/${r.id}`,
      party: partyKey(r.party),
    };
  }

  if (kind === "committee") {
    if (!UUID_RE.test(id)) return null;
    const { rows } = await client.query<{ id: string; name: string; stateName: string }>(
      `select c.id, c.name, j.name as "stateName"
         from core.committees c
         join core.jurisdictions j on j.id = c.jurisdiction_id
        where c.id = $1
        limit 1`,
      [id],
    );
    const r = rows[0];
    if (!r) return null;
    return {
      key: entityKey("committee", r.id),
      id: r.id,
      kind: "committee",
      label: r.name,
      sublabel: `${r.stateName} committee`,
      href: `/committees/${r.id}`,
    };
  }

  if (kind === "statute") {
    const byId = UUID_RE.test(id);
    const colon = !byId ? id.indexOf(":") : -1;
    if (!byId && colon <= 0) return null;
    const { rows } = await client.query<{
      id: string;
      cite: string;
      heading: string | null;
      abbr: string;
      slugPrefix: string | null;
    }>(
      byId
        ? `select n.id, n.cite, n.heading, j.abbr, sc.slug_prefix as "slugPrefix"
             from core.statute_nodes n
             join core.jurisdictions j on j.id = n.jurisdiction_id
             left join core.statute_codes sc on sc.abbr = j.abbr
            where n.id = $1 and n.removed_at is null
            limit 1`
        : `select n.id, n.cite, n.heading, j.abbr, sc.slug_prefix as "slugPrefix"
             from core.statute_nodes n
             join core.jurisdictions j on j.id = n.jurisdiction_id
             left join core.statute_codes sc on sc.abbr = j.abbr
            where j.abbr = $1 and n.cite = $2 and n.removed_at is null
            limit 1`,
      byId ? [id] : [id.slice(0, colon).toLowerCase(), id.slice(colon + 1)],
    );
    const r = rows[0];
    if (!r) return null;
    return {
      key: entityKey("statute", r.id),
      id: r.id,
      kind: "statute",
      label: r.cite,
      sublabel: cut(displayHeading(r.heading) ?? "Statute section", 95),
      href: statutePath(r.abbr, r.cite, r.slugPrefix ?? undefined),
    };
  }

  return null;
}

/**
 * Whether the center record has cross-state connections stored, so the API can report
 * `scopeAvailable` and the explorer can hide (not disable) the Scope control when there is nothing
 * for `scope=all` to add. Reads run under the same 3 s statement timeout via `safeQuery`.
 */
async function hasCrossState(client: ClientBase, kind: EntityKind, id: string): Promise<boolean> {
  // Lobbying and rules connect within their own jurisdiction's records: no Scope control.
  if (isLobbyRuleKind(kind)) return false;
  const rows = await safeQuery(client, "conn_scope", async () => {
    if (kind === "bill") {
      const { rows } = await client.query<{ ok: boolean }>(
        `select exists (
           select 1 from core.related_bills rb
            where rb.bill_id = $1 and rb.same_jurisdiction = false and rb.similarity >= 0.5
         ) as ok`,
        [id],
      );
      return rows;
    }
    if (kind === "person") {
      const { rows } = await client.query<{ ok: boolean }>(
        `select exists (
           select 1 from core.bill_sponsors bs
             join core.related_bills rb on rb.bill_id = bs.bill_id
            where bs.person_id = $1 and bs.removed_on is null
              and rb.same_jurisdiction = false and rb.similarity >= 0.5
         ) as ok`,
        [id],
      );
      return rows;
    }
    if (kind === "committee") {
      const { rows } = await client.query<{ ok: boolean }>(
        `select exists (
           select 1 from core.hearings h
             join core.hearing_items hi on hi.hearing_id = h.id and hi.bill_id is not null
             join core.related_bills rb on rb.bill_id = hi.bill_id
            where h.committee_id = $1 and h.removed_at is null
              and rb.same_jurisdiction = false and rb.similarity >= 0.5
         ) as ok`,
        [id],
      );
      return rows;
    }
    const { rows } = await client.query<{ ok: boolean }>(
      `select exists (
         select 1 from core.statute_nodes n
           join core.statute_references sr
             on sr.jurisdiction_id = n.jurisdiction_id and sr.from_cite = n.cite
          where n.id = $1 and sr.to_jurisdiction_id <> n.jurisdiction_id
       ) as ok`,
      [id],
    );
    return rows;
  });
  return rows[0]?.ok === true;
}

export async function loadConnectionsGraph(
  client: ClientBase,
  kind: EntityKind,
  id: string,
  scope: Scope = "state",
  /** `lobbyRulesOnly`: only the lobbying, testimony, and rules groups (the bill page's panel, K-943). */
  opts: { lobbyRulesOnly?: boolean } = {},
): Promise<ConnectionsGraph | null> {
  await safeQuery(client, "conn_timeout", async () => {
    await client.query("set local statement_timeout = '3s'");
    return [];
  });
  const center = await loadCenterNode(client, kind, id);
  if (!center) return null;

  const scopeAvailable = opts.lobbyRulesOnly ? false : await hasCrossState(client, kind, center.id);

  const nodeMap = new Map<string, ConnectionNode>([[center.key, center]]);
  const edges: ConnectionEdge[] = [];
  const edgeKeys = new Set<string>();

  const add = (node: ConnectionNode, edge: Omit<ConnectionEdge, "from" | "to">, from = center.key) => {
    if (node.key === from) return;
    if (!nodeMap.has(node.key)) nodeMap.set(node.key, node);
    const ek = `${from}|${node.key}|${edge.kind}`;
    if (edgeKeys.has(ek)) return;
    edgeKeys.add(ek);
    edges.push({ from, to: node.key, ...edge });
  };
  const extra: VoteExtra & { notes: string[]; noteLinks: { label: string; href: string }[] } = {
    more: [],
    notes: [],
    noteLinks: [],
    sources: [],
    voteNotes: [],
  };

  if (opts.lobbyRulesOnly) {
    // Only the K-943 groups below.
  } else if (kind === "bill") {
    // 1. Similar bills (with similarity % and policy direction comparison). Same-state and
    // other-state matches have their own quota so the (always fewer) cross-state ones are never
    // crowded out by same-state ones (K-892, decision 0795). `scope=state` shows only same-state.
    const addSimilar = (r: {
      id: string;
      identifier: string;
      title: string;
      abbr: string;
      path: string;
      similarity: number;
      direction: ConnectionNode["direction"];
      topic: string | null;
    }, otherState: boolean) => {
      const pct = Math.round(r.similarity * 100);
      const opposing =
        center.direction &&
        r.direction &&
        ((center.direction === "expands" && r.direction === "restricts") ||
          (center.direction === "restricts" && r.direction === "expands"));
      const sameDir =
        center.direction &&
        r.direction &&
        center.direction === r.direction &&
        (center.direction === "expands" || center.direction === "restricts");
      const edgeKind: ConnectionEdgeKind = opposing ? "policy_opposing" : sameDir ? "policy_same" : "similar";
      const scope = otherState ? "Other state" : "Similar";
      const dirText = opposing ? ", opposing direction" : sameDir ? `, both ${r.direction}` : "";
      add(
        {
          key: entityKey("bill", r.id),
          id: r.id,
          kind: "bill",
          label: `${r.abbr.toUpperCase()} ${r.identifier}`,
          sublabel: cut(r.title, 85),
          href: r.path,
          direction: r.direction ?? null,
          topic: r.topic ?? null,
        },
        { kind: edgeKind, label: `${scope}, ${pct}%${dirText}`, similarity: r.similarity },
      );
    };

    const related = await safeQuery(client, "conn_related", async () => {
      const { rows } = await client.query<{
        id: string;
        identifier: string;
        title: string;
        abbr: string;
        stage: Stage;
        path: string;
        similarity: number;
        direction: ConnectionNode["direction"];
        topic: string | null;
      }>(
        `select b.id, b.identifier, coalesce(b.short_title, b.title) as title, j.abbr, b.stage,
                ${BILL_PATH_SQL} as path, rb.similarity,
                pd.direction, pd.topic
           from core.related_bills rb
           join core.bills b on b.id = rb.related_bill_id and b.removed_at is null
           join core.jurisdictions j on j.id = b.jurisdiction_id
           join core.sessions s on s.id = b.session_id
           left join lateral (
             select direction, topic from core.policy_directions
              where bill_id = b.id order by created_at desc limit 1
           ) pd on true
          where rb.bill_id = $1 and rb.similarity >= ${SIMILAR_ENOUGH} and rb.same_jurisdiction = true
          order by rb.similarity desc
          limit 10`,
        [id],
      );
      return rows;
    });
    for (const r of related) addSimilar(r, false);

    if (scope === "all") {
      const otherState = await safeQuery(client, "conn_related_other", async () => {
        const { rows } = await client.query<{
          id: string;
          identifier: string;
          title: string;
          abbr: string;
          stage: Stage;
          path: string;
          similarity: number;
          direction: ConnectionNode["direction"];
          topic: string | null;
        }>(
          `select b.id, b.identifier, coalesce(b.short_title, b.title) as title, j.abbr, b.stage,
                  ${BILL_PATH_SQL} as path, rb.similarity,
                  pd.direction, pd.topic
             from core.related_bills rb
             join core.bills b on b.id = rb.related_bill_id and b.removed_at is null
             join core.jurisdictions j on j.id = b.jurisdiction_id
             join core.sessions s on s.id = b.session_id
             left join lateral (
               select direction, topic from core.policy_directions
                where bill_id = b.id order by created_at desc limit 1
             ) pd on true
            where rb.bill_id = $1 and rb.similarity >= 0.5 and rb.same_jurisdiction = false
            order by rb.similarity desc
            limit 8`,
          [id],
        );
        return rows;
      });
      for (const r of otherState) addSimilar(r, true);
    }

    // 1b. Explicit bill relations (companions, replaces, prior sessions)
    const relations = await safeQuery(client, "conn_relations", async () => {
      const { rows } = await client.query<{
        id: string;
        identifier: string;
        title: string;
        abbr: string;
        path: string;
        kind: string;
        direction: ConnectionNode["direction"];
      }>(
        `select distinct on (b.id) b.id, b.identifier, coalesce(b.short_title, b.title) as title,
                j.abbr, ${BILL_PATH_SQL} as path, rel.kind, pd.direction
           from (
             select related_bill_id as other_id, kind from core.bill_relations
              where bill_id = $1 and related_bill_id is not null
             union all
             select bill_id as other_id, kind from core.bill_relations
              where related_bill_id = $1
           ) rel
           join core.bills b on b.id = rel.other_id and b.removed_at is null
           join core.jurisdictions j on j.id = b.jurisdiction_id
           join core.sessions s on s.id = b.session_id
           left join lateral (
             select direction from core.policy_directions
              where bill_id = b.id order by created_at desc limit 1
           ) pd on true
          order by b.id
          limit 8`,
        [id],
      );
      return rows;
    });
    const relLabel: Record<string, string> = {
      companion: "Companion bill",
      replaces: "Replaces",
      replaced_by: "Replaced by",
      prior_session: "Prior session",
      similar: "Related bill",
      other: "Related bill",
    };
    for (const r of relations) {
      add(
        {
          key: entityKey("bill", r.id),
          id: r.id,
          kind: "bill",
          label: `${r.abbr.toUpperCase()} ${r.identifier}`,
          sublabel: cut(r.title, 85),
          href: r.path,
          direction: r.direction ?? null,
        },
        { kind: "companion", label: relLabel[r.kind] ?? "Related bill" },
      );
    }

    // 2. Sponsors & cosponsors
    const sponsors = await safeQuery(client, "conn_sponsors", async () => {
      const { rows } = await client.query<{
        id: string;
        fullName: string;
        kind: string;
        party: string | null;
        district: string | null;
      }>(
        `select p.id, p.full_name as "fullName", bs.kind, r.party, r.district
           from core.bill_sponsors bs
           join core.people p on p.id = bs.person_id
           left join lateral (
             select pr.party, d.code as district
               from core.person_roles pr
               left join core.districts d on d.id = pr.district_id
              where pr.person_id = p.id
              order by pr.end_date desc nulls first, pr.start_date desc nulls last
              limit 1
           ) r on true
          where bs.bill_id = $1 and bs.person_id is not null and bs.removed_on is null
          order by bs.ordinal asc
          limit 10`,
        [id],
      );
      return rows;
    });
    for (const r of sponsors) {
      const suffix = partySuffix(r.party, r.district);
      add(
        {
          key: entityKey("person", r.id),
          id: r.id,
          kind: "person",
          label: r.fullName,
          sublabel: suffix || "Legislator",
          href: `/people/${r.id}`,
          party: partyKey(r.party),
        },
        { kind: "sponsor", label: r.kind === "primary" ? "Primary sponsor" : "Cosponsor" },
      );
    }

    // 3. Statutes amended / repealed / added
    const statutes = await safeQuery(client, "conn_statutes", async () => {
      const { rows } = await client.query<{
        id: string;
        cite: string;
        heading: string | null;
        kind: string;
        abbr: string;
        slugPrefix: string | null;
      }>(
        `select distinct on (n.id) n.id, n.cite, n.heading, sbl.kind, j.abbr, sc.slug_prefix as "slugPrefix"
           from core.statute_bill_links sbl
           join core.statute_nodes n
             on n.jurisdiction_id = sbl.jurisdiction_id and n.cite = sbl.cite and n.removed_at is null
           join core.jurisdictions j on j.id = n.jurisdiction_id
           left join core.statute_codes sc on sc.abbr = j.abbr
          where sbl.bill_id = $1
          order by n.id, sbl.kind
          limit 10`,
        [id],
      );
      return rows;
    });
    for (const r of statutes) {
      const verb = r.kind.charAt(0).toUpperCase() + r.kind.slice(1);
      add(
        {
          key: entityKey("statute", r.id),
          id: r.id,
          kind: "statute",
          label: r.cite,
          sublabel: cut(displayHeading(r.heading) ?? "Statute section", 85),
          href: statutePath(r.abbr, r.cite, r.slugPrefix ?? undefined),
        },
        { kind: "statute", label: `${verb} statute` },
      );
    }
  } else if (kind === "person") {
    // 1. Sponsored bills
    const sponsored = await safeQuery(client, "conn_person_bills", async () => {
      const { rows } = await client.query<{
        id: string;
        identifier: string;
        title: string;
        abbr: string;
        kind: string;
        path: string;
        direction: ConnectionNode["direction"];
      }>(
        `select b.id, b.identifier, coalesce(b.short_title, b.title) as title, j.abbr, bs.kind,
                ${BILL_PATH_SQL} as path, pd.direction
           from core.bill_sponsors bs
           join core.bills b on b.id = bs.bill_id and b.removed_at is null
           join core.jurisdictions j on j.id = b.jurisdiction_id
           join core.sessions s on s.id = b.session_id
           left join lateral (
             select direction from core.policy_directions
              where bill_id = b.id order by created_at desc limit 1
           ) pd on true
          where bs.person_id = $1 and bs.removed_on is null
          order by b.last_action_on desc nulls last
          limit 10`,
        [id],
      );
      return rows;
    });
    for (const r of sponsored) {
      add(
        {
          key: entityKey("bill", r.id),
          id: r.id,
          kind: "bill",
          label: `${r.abbr.toUpperCase()} ${r.identifier}`,
          sublabel: cut(r.title, 85),
          href: r.path,
          direction: r.direction ?? null,
        },
        { kind: "sponsor", label: r.kind === "primary" ? "Primary sponsor" : "Cosponsor" },
      );
    }

    // 2. Top co-sponsoring legislators (shared bills overlap)
    const cosponsors = await safeQuery(client, "conn_person_overlap", async () => {
      const { rows } = await client.query<{
        id: string;
        fullName: string;
        party: string | null;
        district: string | null;
        shared: number;
      }>(
        `with mine as (
           select bill_id from core.bill_sponsors where person_id = $1 and removed_on is null limit 120
         )
         select p.id, p.full_name as "fullName", r.party, r.district, count(*)::int as shared
           from mine m
           join core.bill_sponsors bs on bs.bill_id = m.bill_id and bs.person_id is not null and bs.removed_on is null and bs.person_id <> $1
           join core.people p on p.id = bs.person_id
           left join lateral (
             select pr.party, d.code as district
               from core.person_roles pr
               left join core.districts d on d.id = pr.district_id
              where pr.person_id = p.id
              order by pr.end_date desc nulls first, pr.start_date desc nulls last
              limit 1
           ) r on true
          group by p.id, p.full_name, r.party, r.district
          order by shared desc, p.full_name
          limit 8`,
        [id],
      );
      return rows;
    });
    for (const r of cosponsors) {
      add(
        {
          key: entityKey("person", r.id),
          id: r.id,
          kind: "person",
          label: r.fullName,
          sublabel: partySuffix(r.party, r.district) || "Legislator",
          href: `/people/${r.id}`,
          party: partyKey(r.party),
        },
        {
          kind: "cosponsor_overlap",
          label: `${r.shared} shared ${r.shared === 1 ? "bill" : "bills"}`,
          sharedCount: r.shared,
        },
      );
    }

    // 2b. Cross-state legislators who sponsor bills similar to this legislator's bills (K-892,
    // decision 0795): each cross-state related_bills pair between one of this legislator's bills and
    // an other-state bill counts once toward the other bill's sponsors.
    if (scope === "all") {
      const crossState = await safeQuery(client, "conn_person_cross", async () => {
        const { rows } = await client.query<{
          id: string;
          fullName: string;
          party: string | null;
          district: string | null;
          shared: number;
        }>(
          `with mine as (
             select distinct bill_id from core.bill_sponsors where person_id = $1 and removed_on is null limit 120
           )
           select p.id, p.full_name as "fullName", r.party, r.district, count(*)::int as shared
             from mine m
             join core.related_bills rb on rb.bill_id = m.bill_id and rb.same_jurisdiction = false and rb.similarity >= 0.5
             join core.bill_sponsors bs on bs.bill_id = rb.related_bill_id and bs.person_id is not null and bs.removed_on is null and bs.person_id <> $1
             join core.people p on p.id = bs.person_id
             left join lateral (
               select pr.party, d.code as district
                 from core.person_roles pr
                 left join core.districts d on d.id = pr.district_id
                where pr.person_id = p.id
                order by pr.end_date desc nulls first, pr.start_date desc nulls last
                limit 1
             ) r on true
            group by p.id, p.full_name, r.party, r.district
            order by shared desc, p.full_name
            limit 8`,
          [id],
        );
        return rows;
      });
      for (const r of crossState) {
        add(
          {
            key: entityKey("person", r.id),
            id: r.id,
            kind: "person",
            label: r.fullName,
            sublabel: partySuffix(r.party, r.district) || "Legislator",
            href: `/people/${r.id}`,
            party: partyKey(r.party),
          },
          {
            kind: "cosponsor_overlap",
            label: `${r.shared} similar ${r.shared === 1 ? "bill" : "bills"}`,
            sharedCount: r.shared,
          },
        );
      }
    }

    // 3. Committees
    const committees = await safeQuery(client, "conn_person_comms", async () => {
      const { rows } = await client.query<{ id: string; name: string; role: string; stateName: string }>(
        `select distinct on (c.id) c.id, c.name, cm.role, j.name as "stateName"
           from core.committee_members cm
           join core.committees c on c.id = cm.committee_id
           join core.jurisdictions j on j.id = c.jurisdiction_id
          where cm.person_id = $1
          order by c.id, cm.start_date desc nulls last
          limit 8`,
        [id],
      );
      return rows;
    });
    for (const r of committees) {
      const role = r.role.replace("_", " ");
      add(
        {
          key: entityKey("committee", r.id),
          id: r.id,
          kind: "committee",
          label: r.name,
          sublabel: `${r.stateName} committee`,
          href: `/committees/${r.id}`,
        },
        { kind: "committee_member", label: role.charAt(0).toUpperCase() + role.slice(1) },
      );
    }
  } else if (kind === "committee") {
    // 1. Committee members
    const members = await safeQuery(client, "conn_comm_members", async () => {
      const { rows } = await client.query<{
        id: string;
        fullName: string;
        role: string;
        party: string | null;
        district: string | null;
      }>(
        `select distinct on (p.id) p.id, p.full_name as "fullName", cm.role, r.party, r.district
           from core.committee_members cm
           join core.people p on p.id = cm.person_id
           left join lateral (
             select pr.party, d.code as district
               from core.person_roles pr
               left join core.districts d on d.id = pr.district_id
              where pr.person_id = p.id
              order by pr.end_date desc nulls first, pr.start_date desc nulls last
              limit 1
           ) r on true
          where cm.committee_id = $1
          order by p.id, cm.start_date desc nulls last
          limit 14`,
        [id],
      );
      return rows;
    });
    for (const r of members) {
      const role = r.role.replace("_", " ");
      add(
        {
          key: entityKey("person", r.id),
          id: r.id,
          kind: "person",
          label: r.fullName,
          sublabel: partySuffix(r.party, r.district) || "Legislator",
          href: `/people/${r.id}`,
          party: partyKey(r.party),
        },
        { kind: "committee_member", label: role.charAt(0).toUpperCase() + role.slice(1) },
      );
    }

    // 2. Cross-state committees that heard bills similar to bills this committee heard (K-892,
    // decision 0795). A cross-state related_bills pair (one of this committee's heard bills and an
    // other-state bill) counts once toward the other-state committee that heard the other bill.
    if (scope === "all") {
      const crossState = await safeQuery(client, "conn_comm_cross", async () => {
        const { rows } = await client.query<{ id: string; name: string; stateName: string; shared: number }>(
          `with heard as (
             select distinct hi.bill_id
               from core.hearings h
               join core.hearing_items hi on hi.hearing_id = h.id and hi.bill_id is not null
              where h.committee_id = $1 and h.removed_at is null
           )
           select c.id, c.name, j.name as "stateName",
                  count(distinct (heard.bill_id, rb.related_bill_id))::int as shared
             from heard
             join core.related_bills rb on rb.bill_id = heard.bill_id and rb.same_jurisdiction = false and rb.similarity >= 0.5
             join core.hearing_items hi2 on hi2.bill_id = rb.related_bill_id
             join core.hearings h2 on h2.id = hi2.hearing_id and h2.committee_id is not null and h2.committee_id <> $1 and h2.removed_at is null
             join core.committees c on c.id = h2.committee_id
             join core.jurisdictions j on j.id = c.jurisdiction_id
            group by c.id, c.name, j.name
            order by shared desc, c.name
            limit 6`,
          [id],
        );
        return rows;
      });
      for (const r of crossState) {
        add(
          {
            key: entityKey("committee", r.id),
            id: r.id,
            kind: "committee",
            label: r.name,
            sublabel: `${r.stateName} committee`,
            href: `/committees/${r.id}`,
          },
          {
            kind: "cosponsor_overlap",
            label: `${r.shared} similar ${r.shared === 1 ? "bill" : "bills"}`,
            sharedCount: r.shared,
          },
        );
      }
    }
  } else if (kind === "statute") {
    // 1. Bills amending / repealing / adding this statute
    const bills = await safeQuery(client, "conn_statute_bills", async () => {
      const { rows } = await client.query<{
        id: string;
        identifier: string;
        title: string;
        abbr: string;
        kind: string;
        path: string;
        direction: ConnectionNode["direction"];
      }>(
        `select distinct on (b.id) b.id, b.identifier, coalesce(b.short_title, b.title) as title, j.abbr, sbl.kind,
                ${BILL_PATH_SQL} as path, pd.direction
           from core.statute_nodes n
           join core.statute_bill_links sbl on sbl.jurisdiction_id = n.jurisdiction_id and sbl.cite = n.cite
           join core.bills b on b.id = sbl.bill_id and b.removed_at is null
           join core.jurisdictions j on j.id = b.jurisdiction_id
           join core.sessions s on s.id = b.session_id
           left join lateral (
             select direction from core.policy_directions
              where bill_id = b.id order by created_at desc limit 1
           ) pd on true
          where n.id = $1
          order by b.id, b.last_action_on desc nulls last
          limit 12`,
        [center.id],
      );
      return rows;
    });
    for (const r of bills) {
      const verb = r.kind.charAt(0).toUpperCase() + r.kind.slice(1);
      add(
        {
          key: entityKey("bill", r.id),
          id: r.id,
          kind: "bill",
          label: `${r.abbr.toUpperCase()} ${r.identifier}`,
          sublabel: cut(r.title, 85),
          href: r.path,
          direction: r.direction ?? null,
        },
        { kind: "statute", label: `${verb} this section` },
      );
    }

    // 2. Cross-referenced statutes. `scope=state` shows only same-jurisdiction references; `all`
    // adds references to other jurisdictions' statutes (e.g. U.S.C.) with their own quota (K-892).
    const refs = await safeQuery(client, "conn_statute_refs", async () => {
      const { rows } = await client.query<{
        id: string;
        cite: string;
        heading: string | null;
        kind: string;
        abbr: string;
        slugPrefix: string | null;
      }>(
        `select distinct on (n2.id) n2.id, n2.cite, n2.heading, sr.kind, j.abbr, sc.slug_prefix as "slugPrefix"
           from core.statute_nodes n1
           join core.statute_references sr
             on sr.jurisdiction_id = n1.jurisdiction_id and sr.from_cite = n1.cite
           join core.statute_nodes n2
             on n2.jurisdiction_id = sr.to_jurisdiction_id and n2.cite = sr.to_cite and n2.removed_at is null
           join core.jurisdictions j on j.id = n2.jurisdiction_id
           left join core.statute_codes sc on sc.abbr = j.abbr
          where n1.id = $1 and sr.to_jurisdiction_id = n1.jurisdiction_id
          order by n2.id
          limit 10`,
        [center.id],
      );
      return rows;
    });
    for (const r of refs) {
      add(
        {
          key: entityKey("statute", r.id),
          id: r.id,
          kind: "statute",
          label: r.cite,
          sublabel: cut(displayHeading(r.heading) ?? "Statute section", 85),
          href: statutePath(r.abbr, r.cite, r.slugPrefix ?? undefined),
        },
        { kind: "statute", label: r.kind === "see_also" ? "See also" : "Cites" },
      );
    }

    if (scope === "all") {
      const crossRefs = await safeQuery(client, "conn_statute_cross_refs", async () => {
        const { rows } = await client.query<{
          id: string;
          cite: string;
          heading: string | null;
          kind: string;
          abbr: string;
          slugPrefix: string | null;
        }>(
          `select distinct on (n2.id) n2.id, n2.cite, n2.heading, sr.kind, j.abbr, sc.slug_prefix as "slugPrefix"
             from core.statute_nodes n1
             join core.statute_references sr
               on sr.jurisdiction_id = n1.jurisdiction_id and sr.from_cite = n1.cite
             join core.statute_nodes n2
               on n2.jurisdiction_id = sr.to_jurisdiction_id and n2.cite = sr.to_cite and n2.removed_at is null
             join core.jurisdictions j on j.id = n2.jurisdiction_id
             left join core.statute_codes sc on sc.abbr = j.abbr
            where n1.id = $1 and sr.to_jurisdiction_id <> n1.jurisdiction_id
            order by n2.id
            limit 10`,
          [center.id],
        );
        return rows;
      });
      for (const r of crossRefs) {
        add(
          {
            key: entityKey("statute", r.id),
            id: r.id,
            kind: "statute",
            label: r.cite,
            sublabel: cut(displayHeading(r.heading) ?? "Statute section", 85),
            href: statutePath(r.abbr, r.cite, r.slugPrefix ?? undefined),
          },
          { kind: "statute", label: r.kind === "see_also" ? "See also" : "Cites" },
        );
      }
    }
  }

  // Lobbying, testimony, and rules for every kind that has them (K-943).
  await addLobbyRuleEdges(client, center, add, extra);
  if (!opts.lobbyRulesOnly) await addVoteEdges(client, center, add, extra);
  for (const m of extra.more) {
    m.center = center.key;
    m.subject = center.label;
  }

  return {
    center,
    nodes: [...nodeMap.values()],
    edges,
    asOf: new Date().toISOString(),
    scopeAvailable,
    ...(extra.more.length ? { more: extra.more } : {}),
    ...(extra.notes.length ? { notes: extra.notes } : {}),
    ...(extra.noteLinks.length ? { noteLinks: extra.noteLinks } : {}),
    ...(extra.sources.length ? { sources: extra.sources } : {}),
    ...(extra.voteNotes.length ? { voteNotes: extra.voteNotes } : {}),
    ...(extra.rollCalls ? { rollCalls: extra.rollCalls } : {}),
    ...(extra.otherVotes ? { otherVotes: extra.otherVotes } : {}),
  };
}

/** The least similarity a related bill needs to be drawn, and to count for the opening bill (K-1035). */
const SIMILAR_ENOUGH = 0.5;

/**
 * The sort of the `bills_list_latest` index, word for word, so the pick reads a few index entries.
 * `last_action_on desc nulls last` matches no index and sorted every bill on each load (K-947).
 */
export const LATEST_BILL_ORDER = "coalesce(b.last_action_on, '-infinity'::date) desc, b.identifier, b.id";

/**
 * Default "Big Web" when a reader opens /connections directly without picking an entity first (K-886).
 * Picks a recently active bill that has both sponsors and statute links (or similar bills) using
 * indexed reads, then expands its 1-hop neighborhood plus a bounded 2nd-hop ring from its primary
 * sponsor and top similar bill so /connections opens immediately to a live interactive web.
 */
export async function loadFeaturedConnectionsGraph(client: ClientBase): Promise<ConnectionsGraph | null> {
  // The newest bill of the last 60 days whose map shows something: the newest bill of all is often a
  // new one with a single link, so the page opened on two dots (K-1012). A related bill of its own
  // state counts, since that is the map's first scope, and only one as similar as the map draws: a
  // count of every related bill chose one with fewer than three on its map, and the page opened on
  // two names (K-1035). It stops at the first match.
  const rich = await safeQuery(client, "conn_featured_rich", async () => {
    const { rows } = await client.query<{ id: string }>(
      `select b.id
         from core.bills b
        where b.removed_at is null and coalesce(b.last_action_on, '-infinity'::date) >= current_date - 60
          and exists (select 1 from core.bill_sponsors bs where bs.bill_id = b.id and bs.person_id is not null and bs.removed_on is null)
          and exists (select 1 from core.statute_bill_links sbl where sbl.bill_id = b.id)
          and exists (select 1 from core.related_bills r join core.bills o on o.id = r.related_bill_id and o.removed_at is null
                       where r.bill_id = b.id and r.same_jurisdiction and r.similarity >= ${SIMILAR_ENOUGH}
                       offset ${STRONG_ANSWER - 1} limit 1)
        order by ${LATEST_BILL_ORDER}
        limit 1`,
    );
    return rows;
  });
  const picked = rich.length > 0 ? rich : await safeQuery(client, "conn_featured_pick", async () => {
    const { rows } = await client.query<{ id: string }>(
      `select b.id
         from core.bills b
        where b.removed_at is null
          and exists (select 1 from core.bill_sponsors bs where bs.bill_id = b.id and bs.person_id is not null and bs.removed_on is null)
          and exists (select 1 from core.statute_bill_links sbl where sbl.bill_id = b.id)
        order by ${LATEST_BILL_ORDER}
        limit 1`,
    );
    return rows;
  });
  let billId = picked[0]?.id ?? null;
  if (!billId) {
    const fallback = await safeQuery(client, "conn_featured_fallback", async () => {
      const { rows } = await client.query<{ id: string }>(
        `select b.id from core.bills b
          where b.removed_at is null
          order by ${LATEST_BILL_ORDER}
          limit 1`,
      );
      return rows;
    });
    billId = fallback[0]?.id ?? null;
  }
  if (!billId) return null;

  const base = await loadConnectionsGraph(client, "bill", billId);
  if (!base) return null;

  // Bounded 2nd-hop expansion: expand the primary sponsor and top similar bill (up to 6 edges each)
  const nodeMap = new Map<string, ConnectionNode>(base.nodes.map((n) => [n.key, n]));
  const edges = [...base.edges];
  const edgeKeys = new Set<string>(edges.map((e) => `${e.from}|${e.to}|${e.kind}`));

  const inTableOnly = base.nodes.length - mapPart(base).nodes.length;

  const seeds: { kind: EntityKind; id: string }[] = [];
  const firstSponsor = base.edges.find((e) => e.kind === "sponsor");
  if (firstSponsor) {
    const n = nodeMap.get(firstSponsor.to);
    if (n) seeds.push({ kind: n.kind, id: n.id });
  }
  const firstSimilar = base.edges.find((e) => e.kind === "similar" || e.kind === "policy_same" || e.kind === "policy_opposing");
  if (firstSimilar) {
    const n = nodeMap.get(firstSimilar.to);
    if (n) seeds.push({ kind: n.kind, id: n.id });
  }

  for (const seed of seeds) {
    const sub = await loadConnectionsGraph(client, seed.kind, seed.id);
    if (!sub) continue;
    let added = 0;
    for (const e of sub.edges) {
      if (added >= 6 || nodeMap.size - inTableOnly >= 36) break;
      if (e.tableOnly) continue;
      const target = sub.nodes.find((n) => n.key === e.to);
      if (!target || target.key === base.center.key) continue;
      const ek = `${e.from}|${e.to}|${e.kind}`;
      if (edgeKeys.has(ek)) continue;
      if (!nodeMap.has(target.key)) nodeMap.set(target.key, target);
      edgeKeys.add(ek);
      edges.push(e);
      added++;
    }
  }

  return {
    center: base.center,
    nodes: [...nodeMap.values()],
    edges,
    asOf: base.asOf,
    ...(base.more ? { more: base.more } : {}),
    ...(base.sources ? { sources: base.sources } : {}),
    ...(base.voteNotes ? { voteNotes: base.voteNotes } : {}),
    ...(base.rollCalls ? { rollCalls: base.rollCalls } : {}),
    ...(base.otherVotes ? { otherVotes: base.otherVotes } : {}),
    // A busy bill's caveat (it is the only note with a link) stays with its records (K-977).
    ...(base.noteLinks ? { notes: base.notes, noteLinks: base.noteLinks } : {}),
  };
}

/** Overlay signed-in workspace bill positions onto a connections graph (read-only RLS + workspace_id). */
export async function overlayWorkspacePositions(
  userId: string | null,
  slug: string | null,
  graph: ConnectionsGraph,
): Promise<ConnectionsGraph> {
  if (!userId || !slug) return graph;
  const billIds = graph.nodes.filter((n) => n.kind === "bill").map((n) => n.id);
  if (billIds.length === 0) return graph;
  try {
    const overlay = await billGraphOverlay(userId, slug, billIds);
    const toPos = (billId: string): ConnectionNode["position"] => {
      const side = overlay.positions[billId];
      if (side === "support" || side === "oppose") return side;
      if (side === "none") return "neutral";
      return null;
    };
    return {
      ...graph,
      center: graph.center.kind === "bill" ? { ...graph.center, position: toPos(graph.center.id) } : graph.center,
      nodes: graph.nodes.map((n) => (n.kind === "bill" ? { ...n, position: toPos(n.id) } : n)),
    };
  } catch (error) {
    if (error instanceof NotFound) return graph;
    return graph;
  }
}

/** A link on a traced path is drawn, whatever the two neighborhoods' quotas left to the table. */
function drawnEdge(edge: ConnectionEdge): ConnectionEdge {
  const { tableOnly, ...rest } = edge;
  return tableOnly ? rest : edge;
}

/**
 * Bounded 2-hop bidirectional shortest-path finder between any two entities (Bill, Person, Committee, Statute).
 * Uses each entity's indexed 1-hop neighborhood so it stays fast and well under the 3s timeout.
 */
export async function findConnectionPath(
  client: ClientBase,
  from: { kind: EntityKind; id: string },
  to: { kind: EntityKind; id: string },
  scope: Scope = "state",
): Promise<ConnectionPathResult | null> {
  // Run sequentially on the single pg ClientBase so SAVEPOINTs never collide on the same transaction.
  const gFrom = await loadConnectionsGraph(client, from.kind, from.id, scope);
  const gTo = await loadConnectionsGraph(client, to.kind, to.id, scope);
  if (!gFrom || !gTo) return null;

  // Same node
  if (gFrom.center.key === gTo.center.key) {
    return { from: gFrom.center, to: gTo.center, found: true, steps: [{ node: gFrom.center }], graph: gFrom };
  }

  const nodeMap = new Map<string, ConnectionNode>();
  for (const n of [...gFrom.nodes, ...gTo.nodes]) nodeMap.set(n.key, n);

  // 1-hop direct link (check both directions in case one side's neighborhood was capped). A busy
  // bill ranks and caps its organizations, so the pair is also read directly by key (K-943).
  const directFwd = gFrom.edges.find((e) => e.to === gTo.center.key || e.from === gTo.center.key);
  const directRev = !directFwd
    ? gTo.edges.find((e) => e.to === gFrom.center.key || e.from === gFrom.center.key)
    : undefined;
  const directKey = !directFwd && !directRev ? await directLobbyRuleEdge(client, gFrom.center, gTo.center) : null;
  const stored: ConnectionEdge | undefined =
    (directFwd ? { ...directFwd, from: gFrom.center.key, to: gTo.center.key } : undefined) ??
    (directRev ? { ...directRev, from: gFrom.center.key, to: gTo.center.key } : undefined) ??
    directKey ??
    undefined;
  // A legislator and a bill: their own vote on it, read by key, beside a sponsorship (K-958). It
  // says all a party-break edge says, so it stands in for one.
  const cast = await directCastEdge(client, gFrom.center, gTo.center);
  const direct = cast && (!stored || stored.kind === "vote_break") ? cast : stored && drawnEdge(stored);
  const also = cast && direct && direct !== cast ? [cast] : [];
  if (direct) {
    return {
      from: gFrom.center,
      to: gTo.center,
      found: true,
      steps: [{ node: gFrom.center }, { node: gTo.center, via: direct, ...(also.length ? { also } : {}) }],
      graph: {
        center: gFrom.center,
        nodes: [gFrom.center, gTo.center],
        edges: [direct, ...also],
        asOf: gFrom.asOf,
        scopeAvailable: gFrom.scopeAvailable,
      },
    };
  }

  // 2-hop shared neighbor (From -> Mid -> To)
  const toByNode = new Map<string, ConnectionEdge>();
  for (const e of gTo.edges) toByNode.set(e.to, e);
  for (const e1 of gFrom.edges) {
    const e2 = toByNode.get(e1.to);
    if (e2) {
      const mid = nodeMap.get(e1.to)!;
      const first = drawnEdge(e1);
      const reversed: ConnectionEdge = { ...drawnEdge(e2), from: mid.key, to: gTo.center.key };
      return {
        from: gFrom.center,
        to: gTo.center,
        found: true,
        steps: [
          { node: gFrom.center },
          { node: mid, via: first },
          { node: gTo.center, via: reversed },
        ],
        graph: {
          center: gFrom.center,
          nodes: [gFrom.center, mid, gTo.center],
          edges: [first, reversed],
          asOf: gFrom.asOf,
          scopeAvailable: gFrom.scopeAvailable,
        },
      };
    }
  }

  // No direct or 2-hop connection found: return combined neighborhoods so the reader can explore.
  const combinedEdges = [...gFrom.edges, ...gTo.edges];
  const noteLinks = [...(gFrom.noteLinks ?? []), ...(gTo.noteLinks ?? [])];
  // A busy bill's caveat (it is the only note with a link) stays with its records (K-977).
  const notes = [gFrom, gTo].flatMap((g) => (g.noteLinks ? (g.notes ?? []) : []));
  return {
    from: gFrom.center,
    to: gTo.center,
    found: false,
    steps: [],
    graph: {
      center: gFrom.center,
      nodes: [...nodeMap.values()],
      edges: combinedEdges,
      ...(noteLinks.length ? { notes, noteLinks } : {}),
      asOf: gFrom.asOf,
      scopeAvailable: gFrom.scopeAvailable,
    },
  };
}
