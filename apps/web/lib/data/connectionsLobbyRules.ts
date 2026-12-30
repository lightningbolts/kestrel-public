// Lobbying, testimony, and rules in the connections explorer (K-943, decision 0844). Organizations,
// lobbyists or firms, rules (a rulemaking or one code section), and agencies as centers, and their
// edges to bills, statutes, and each other. Every read goes through an index (the plans are checked
// in test/k943-connections-plans.test.ts), runs under the explorer's 3 s statement timeout and its
// own savepoint, and ranks and caps each group with the exact count of the rest. Every edge names
// the record that proves it and links there. A federal or Washington disclosure names a bill, not a
// position on it, so there only testimony carries pro and con, and only for the organization's own
// sign-ins. A state whose reports state a position (SOURCE_STATES_POSITIONS) shows it as reported, and everything
// from a state other than Washington names the state (K-978, decision 0875).
import type { ClientBase } from "pg";
import { sharedRead } from "@/lib/cache";
import { BILL_PATH_SQL, withPublic } from "@/lib/data/public";
import { displayHeading, statutePath } from "@/lib/data/statutes";
import { naturalAgencyName, ruleAgencyPath, ruleFilingPath, rulePath } from "@/lib/data/rulesKinds";
import {
  US_ID,
  filerHref,
  filerKindLabel,
  orgHref,
  parseFilerKey,
  periodLabel,
  placeList,
  countNouns,
  placeOfId,
  positionWord,
  positionWords,
  statesPositions,
  type NamedPlace,
  type ReportedPosition,
} from "@/lib/data/lobbyingLabels";
import type {
  ConnectionEdge,
  ConnectionMore,
  ConnectionNode,
  ConnectionProof,
  EntityKind,
} from "@/lib/data/connections";
import { nameCase } from "@/lib/nameCase";

export type LobbyRuleKind = "organization" | "lobbyist" | "rule" | "agency";

export function isLobbyRuleKind(kind: EntityKind): kind is LobbyRuleKind {
  return kind === "organization" || kind === "lobbyist" || kind === "rule" || kind === "agency";
}

/** How many of each group a center draws; the rest are counted in `more`. */
export const LOBBY_RULE_QUOTAS = {
  lobbiedOrgs: 8,
  testifiedOrgs: 6,
  billLobbyists: 4,
  billRules: 6,
  orgBills: 10,
  orgTestified: 6,
  orgLobbyists: 6,
  orgAgencies: 6,
  filerBills: 10,
  filerClients: 8,
  agencyRules: 8,
  agencyOrgs: 8,
  ruleLinks: 8,
  statuteRules: 6,
} as const;

const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

// --- addresses: the rules pages' own helpers (K-941), so a link always names a page that exists ---

export const connectionRulePath = rulePath;
export const connectionFilingPath = ruleFilingPath;
export const connectionAgencyPath = ruleAgencyPath;

/** "Agriculture, Department of" reads "Department of Agriculture", as the rules pages print it. */
export const agencyDisplayName = naturalAgencyName;

const STAGE_WORDS: Record<string, string> = {
  preproposal: "preproposal",
  proposed: "proposed",
  supplemental: "supplemental proposal",
  expedited: "expedited",
  emergency: "emergency rule",
  final: "final rule",
  withdrawn: "withdrawn",
};

const SECTION_ACTION: Record<string, string> = {
  adds: "Adds this section",
  amends: "Amends this section",
  repeals: "Repeals this section",
  mentions: "Names this section",
};

function cut(text: string | null | undefined, max = 90): string {
  const clean = (text ?? "").replace(/\s+/g, " ").trim();
  return clean.length <= max ? clean : `${clean.slice(0, max - 1).trimEnd()}…`;
}

function plural(n: number, word: string, many = `${word}s`): string {
  return `${n} ${n === 1 ? word : many}`;
}

async function safe<T>(client: ClientBase, name: string, run: () => Promise<T[]>): Promise<T[]> {
  let saved = false;
  try {
    await client.query(`savepoint ${name}`);
    saved = true;
  } catch {
    // A direct caller outside a transaction block.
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

async function rows<T>(client: ClientBase, name: string, sql: string, params: unknown[]): Promise<T[]> {
  return safe(client, name, async () => (await client.query(sql, params)).rows as T[]);
}

/**
 * A read that must go through its indexes on every plan: with a row limit the planner can bet that
 * scanning a table until enough rows match is cheaper, and that bet flips with each statistics
 * sample. Sequential scans are off for this one statement only (SET LOCAL, set back right after).
 */
async function indexedRows<T>(client: ClientBase, name: string, sql: string, params: unknown[]): Promise<T[]> {
  return safe(client, name, async () => {
    await client.query("set local enable_seqscan = off");
    try {
      return (await client.query(sql, params)).rows as T[];
    } finally {
      await client.query("set local enable_seqscan = on");
    }
  });
}

/** Whether a table holds no row at all: the explorer says so instead of showing an empty map. */
async function tableEmpty(client: ClientBase, table: string): Promise<boolean> {
  const out = await rows<{ ok: boolean }>(client, "conn_empty", `select exists (select 1 from core.${table}) as ok`, []);
  return out[0]?.ok === false;
}

// --- nodes -------------------------------------------------------------------------------------

type BillRow = { billId: string; identifier: string; billTitle: string; abbr: string; path: string };
const BILL_COLS = `b.id as "billId", b.identifier, coalesce(b.short_title, b.title) as "billTitle", j.abbr, ${BILL_PATH_SQL} as path`;
const BILL_JOIN = `join core.bills b on b.id = x.bill_id and b.removed_at is null
       join core.jurisdictions j on j.id = b.jurisdiction_id
       join core.sessions s on s.id = b.session_id`;

function billNode(r: BillRow): ConnectionNode {
  return {
    key: `bill:${r.billId}`,
    id: r.billId,
    kind: "bill",
    label: `${r.abbr.toUpperCase()} ${r.identifier}`,
    sublabel: cut(r.billTitle, 85),
    href: r.path,
  };
}

function orgNode(id: string, name: string, sublabel = "Organization"): ConnectionNode {
  return { key: `organization:${id}`, id, kind: "organization", label: nameCase(name), sublabel, href: orgHref(id) };
}

/**
 * The states' names, by jurisdiction id and by abbreviation. They never change, so each is read once
 * in the life of the process, and a graph with only Washington and federal lobbying reads none.
 */
const stateNames = new Map<string, string>();
async function nameStates(client: ClientBase, ids: (string | null | undefined)[]): Promise<void> {
  const unknown = [...new Set(ids)].filter((id): id is string => Boolean(id) && !placeOfId(id!) && !stateNames.has(id!));
  if (unknown.length === 0) return;
  const found = await rows<{ id: string; abbr: string; name: string }>(
    client,
    "conn_states",
    `select id, abbr, name from core.jurisdictions where id = any($1::text[])`,
    [unknown],
  );
  for (const r of found) {
    stateNames.set(r.id, r.name);
    stateNames.set(r.abbr, r.name);
  }
}
/** ", Colorado" after words that would not say where; nothing for Washington and Congress. */
const inState = (jurisdictionId: string): string => (stateNames.has(jurisdictionId) ? `, ${stateNames.get(jurisdictionId)}` : "");

/** An organization's lobbying on a bill: the filings, the state, and the position its reports state. */
export function lobbiedEdge(
  r: { j: string; filingCount: number; lastPeriod: string; newest: NewestFiling; positions?: ReportedPosition[] },
  fallback: string,
): Omit<ConnectionEdge, "from" | "to"> {
  const place = stateNames.get(r.j);
  const noun = countNouns(r.j, "filing").one;
  // The newest position leads; more than one is said in full on the bill's page.
  const stated = r.positions ?? [];
  const words = stated.map((p) => positionWord(p.position));
  const only = stated.length === 1 ? stated[0]!.position : null;
  return {
    kind: "lobbied",
    label: `Lobbied${place ? ` in ${place}` : ""}: ${plural(r.filingCount, noun)}, latest ${periodWords(r.j, r.lastPeriod)}${words.length ? `. Reported as ${positionWords(stated)}` : ""}`,
    filingCount: r.filingCount,
    ...(noun === "filing" ? {} : { filingNoun: noun }),
    latest: periodWords(r.j, r.lastPeriod),
    ...(statesPositions(r.j) ? { placeStates: true } : {}),
    ...(r.newest?.url && r.newest.filer ? { filer: nameCase(r.newest.filer) } : {}),
    ...(words.length ? { stated: words[0], statedAll: positionWords(stated), position: only === "support" ? ("pro" as const) : only === "oppose" ? ("con" as const) : words.length > 1 ? ("mixed" as const) : ("other" as const) } : {}),
    proof: lobbyProof(r.newest, r.j, fallback),
  };
}

function lobbyistNode(key: string, name: string): ConnectionNode | null {
  const parsed = parseFilerKey(key);
  if (!parsed) return null;
  return { key: `lobbyist:${key}`, id: key, kind: "lobbyist", label: nameCase(name), sublabel: filerKindLabel(parsed.kind, parsed.abbr ? stateNames.get(parsed.abbr) : undefined, parsed.abbr), href: filerHref(key) };
}

type RulemakingRow = {
  rmId: string;
  rmKey: string;
  rmTitle: string | null;
  stage: string;
  agencyName: string | null;
  filingId: string | null;
  abbr: string;
  changedAt: string | null;
  /** The newest filing's source key, 'wa-wsr:26-24-057': its prefix names the adapter. */
  sourceKey: string | null;
};

function rulemakingNode(r: RulemakingRow): ConnectionNode {
  const stage = STAGE_WORDS[r.stage] ?? r.stage;
  const who = r.agencyName ? `${agencyDisplayName(r.agencyName)}, ` : "";
  return {
    key: `rule:${r.rmId}`,
    id: r.rmId,
    kind: "rule",
    ruleType: "rulemaking",
    label: `Rule ${r.rmKey}`,
    sublabel: cut(`${who}${r.rmTitle ?? "Rulemaking"} (${stage})`, 95),
    href: r.filingId ? connectionFilingPath(r.filingId) : "/rules",
  };
}

type SectionRow = { nodeId: string; cite: string; heading: string | null; abbr: string };
function sectionNode(r: SectionRow): ConnectionNode {
  return {
    key: `rule:${r.nodeId}`,
    id: r.nodeId,
    kind: "rule",
    ruleType: "section",
    label: r.cite,
    sublabel: cut(displayHeading(r.heading) ?? "Code section", 95),
    href: connectionRulePath(r.abbr, r.cite),
  };
}

function agencyNode(id: string, name: string, stateName: string | null): ConnectionNode {
  return {
    key: `agency:${id}`,
    id,
    kind: "agency",
    label: agencyDisplayName(name),
    sublabel: stateName ? `${stateName} agency` : "Agency",
    href: connectionAgencyPath(id),
  };
}

type StatuteRow = { statuteId: string; statuteCite: string; statuteHeading: string | null; statuteAbbr: string; slugPrefix: string | null };
const STATUTE_COLS = `n.id as "statuteId", n.cite as "statuteCite", n.heading as "statuteHeading", sj.abbr as "statuteAbbr", sc.slug_prefix as "slugPrefix"`;
const STATUTE_JOIN = `join core.jurisdictions sj on sj.id = n.jurisdiction_id
       left join core.statute_codes sc on sc.abbr = sj.abbr`;
function statuteNode(r: StatuteRow): ConnectionNode {
  return {
    key: `statute:${r.statuteId}`,
    id: r.statuteId,
    kind: "statute",
    label: r.statuteCite,
    sublabel: cut(displayHeading(r.statuteHeading) ?? "Statute section", 85),
    href: statutePath(r.statuteAbbr, r.statuteCite, r.slugPrefix ?? undefined),
  };
}

/**
 * An LDA filing that counts: a report or termination that is the newest posted for its report key
 * (registrant, client, year, period), exactly as the rollup's r_us keeps it (decision 0840). Read
 * through lda_filings_report. `f` is the filing's alias.
 */
const LDA_LATEST = `f.kind <> 'registration' and not exists (
         select 1 from core.lda_filings g
          where g.registrant_id = f.registrant_id and g.client_id = f.client_id
            and g.filing_year = f.filing_year and g.filing_period = f.filing_period
            and g.kind <> 'registration'
            and (g.posted_at, g.filing_uuid) > (f.posted_at, f.filing_uuid))`;

const filingProof = (filingId: string | null, number: string | null): ConnectionProof | undefined =>
  filingId ? { label: number ? `Filing ${number}` : "Rule filing", href: connectionFilingPath(filingId) } : undefined;

// The rulemaking columns and joins, given an alias `r` for core.rulemakings. The newest filing is
// read through rule_filings_rulemaking for each rulemaking shown.
const RM_COLS = `r.id as "rmId", r.key as "rmKey", r.title as "rmTitle", r.stage, ra.name as "agencyName",
       nf.id as "filingId", nf.document_number as "filingNumber", rj.abbr, r.changed_at::text as "changedAt",
       nf.source_key as "sourceKey"`;
const RM_JOIN = `join core.jurisdictions rj on rj.id = r.jurisdiction_id
       left join core.agencies ra on ra.id = r.agency_id
       left join lateral (
         select f.id, f.document_number, f.source_key from core.rule_filings f
          where f.rulemaking_id = r.id
          order by f.filed_on desc nulls last, f.document_number desc
          limit 1
       ) nf on true`;

// --- centers -----------------------------------------------------------------------------------

export async function loadLobbyRuleCenter(
  client: ClientBase,
  kind: LobbyRuleKind,
  id: string,
): Promise<ConnectionNode | null> {
  if (kind === "organization") {
    if (!UUID_RE.test(id)) return null;
    // A merged organization opens the one it was merged into, as its page does (decision 0840).
    let current = id;
    for (let hop = 0; hop < 5; hop++) {
      const { rows: found } = await client.query<{ id: string; name: string; mergedInto: string | null; reports: number | null; billCount: number | null; places: (NamedPlace & { id: string })[] | null }>(
        `select o.id, o.name, o.merged_into as "mergedInto", s.reports, s.bill_count as "billCount",
                (select jsonb_agg(jsonb_build_object('id', j.id, 'abbr', j.abbr, 'name', j.name))
                   from core.jurisdictions j where j.id = any(s.jurisdictions)) as places
           from core.orgs o
           left join core.lobby_org_summaries s on s.org_id = o.id
          where o.id = $1
          limit 1`,
        [current],
      );
      const r = found[0];
      if (!r) return null;
      if (r.mergedInto) {
        current = r.mergedInto;
        continue;
      }
      const where = r.places?.some((p) => !placeOfId(p.id)) ? ` in ${placeList(r.places)}` : "";
      const note = r.reports ? `Organization, ${plural(r.reports, countNouns((r.places ?? []).map((p) => p.id), "lobbying report").one)}${where}` : "Organization";
      return orgNode(r.id, r.name, note);
    }
    return null;
  }

  if (kind === "lobbyist") {
    if (!parseFilerKey(id)) return null;
    const { rows: found } = await client.query<{ key: string; name: string; reports: number; j: string }>(
      `select filer_key as key, name, reports, jurisdiction_id as j from core.lobby_filer_summaries where filer_key = $1 limit 1`,
      [id],
    );
    const r = found[0];
    if (!r) return null;
    await nameStates(client, [r.j]);
    const n = lobbyistNode(r.key, r.name)!;
    return { ...n, sublabel: `${n.sublabel}, ${plural(r.reports, countNouns(r.j, "report").one)}` };
  }

  if (kind === "agency") {
    if (!UUID_RE.test(id)) return null;
    const { rows: found } = await client.query<{ id: string; name: string; stateName: string | null; parent: string | null }>(
      `select a.id, a.name, j.name as "stateName", p.name as parent
         from core.agencies a
         join core.jurisdictions j on j.id = a.jurisdiction_id
         left join core.agencies p on p.id = a.parent_id
        where a.id = $1
        limit 1`,
      [id],
    );
    const r = found[0];
    if (!r) return null;
    const n = agencyNode(r.id, r.name, r.stateName);
    return r.parent ? { ...n, sublabel: `${n.sublabel}, under ${agencyDisplayName(r.parent)}` } : n;
  }

  // A rule: a rulemaking, a filing (which opens its rulemaking), or one code section.
  if (!UUID_RE.test(id)) return null;
  const rm = await client.query<RulemakingRow>(
    `select ${RM_COLS}
       from core.rulemakings r
       ${RM_JOIN}
      where r.id = coalesce((select f.rulemaking_id from core.rule_filings f where f.id = $1), $1)
      limit 1`,
    [id],
  );
  if (rm.rows[0]) return rulemakingNode(rm.rows[0]);
  const sec = await client.query<SectionRow>(
    `select n.id as "nodeId", n.cite, n.heading, j.abbr
       from core.rule_nodes n
       join core.rule_codes rc on rc.code = n.code
       join core.jurisdictions j on j.id = rc.jurisdiction_id
      where n.id = $1 and n.removed_at is null
      limit 1`,
    [id],
  );
  return sec.rows[0] ? sectionNode(sec.rows[0]) : null;
}

// --- edges -------------------------------------------------------------------------------------

type Add = (node: ConnectionNode, edge: Omit<ConnectionEdge, "from" | "to">) => void;
type Extra = {
  more: ConnectionMore[];
  notes: string[];
  noteLinks: { label: string; href: string }[];
  sources: { adapter: string; asOf: string | null }[];
};

function noteMore(extra: Extra, edge: ConnectionMore["edge"], kind: EntityKind, shown: number, total: number, label: string, stored = false) {
  if (total > shown) extra.more.push({ edge, kind, shown, total, label, ...(stored ? { stored: true as const } : {}) });
}

type NewestFiling = { start?: string; end?: string; filer?: string; key?: string; url?: string } | null;

function periodWords(jurisdictionId: string, start: string | null | undefined): string {
  const place = placeOfId(jurisdictionId);
  if (!place || !start) return start?.slice(0, 4) ?? "";
  return periodLabel(place, start);
}
/** The period, and the state's name when it is not Washington or Congress: "2026, Colorado". */
const placeWords = (jurisdictionId: string, start: string | null | undefined): string =>
  `${periodWords(jurisdictionId, start)}${inState(jurisdictionId)}`;

function lobbyProof(newest: NewestFiling, jurisdictionId: string, fallback: string): ConnectionProof {
  if (newest?.url) {
    const period = placeWords(jurisdictionId, newest.start ?? null);
    return { label: `${newest.filer ? nameCase(newest.filer) : "Lobbying"} report${period ? `, ${period}` : ""}`, href: newest.url };
  }
  return { label: `Lobbying reports${inState(jurisdictionId)}`, href: fallback };
}

/** "25 people supported it, 1 person opposed it": the people one organization signed in, by position. */
function peopleWords(pro: number, con: number, other: number): string {
  const one = (n: number, verb: string) => `${n} ${n === 1 ? "person" : "people"} ${verb}`;
  return [pro ? one(pro, "supported it") : "", con ? one(con, "opposed it") : "", other ? one(other, "took no position") : ""]
    .filter(Boolean)
    .join(", ");
}

/** A sign-in edge; the counts are people (people_count), never rows (rule 11 keeps them counts). */
function testimonyEdge(pro: number, con: number, other: number, proofHref: string): Omit<ConnectionEdge, "from" | "to"> {
  const position: ConnectionEdge["position"] =
    pro && !con && !other ? "pro" : con && !pro && !other ? "con" : !pro && !con ? "other" : "mixed";
  return {
    kind: "testified",
    label: `Signed in: ${peopleWords(pro, con, other)}`,
    counts: { pro, con, other },
    position,
    proof: { label: "Committee sign-in sheet", href: proofHref },
  };
}

async function lobbySources(client: ClientBase, extra: Extra, jurisdictions: Set<string>) {
  if (jurisdictions.size === 0) return;
  const found = await rows<{ adapter: string; readAt: string | null }>(
    client,
    "conn_lobby_sources",
    `select adapter, read_at::text as "readAt" from core.lobby_sources where jurisdiction_id = any($1::text[])`,
    [[...jurisdictions]],
  );
  for (const r of found) extra.sources.push({ adapter: r.adapter, asOf: r.readAt });
}

/** The register each shown rulemaking came from (its filing's source key prefix), newest change first. */
function ruleSources(extra: Extra, found: { sourceKey: string | null; changedAt: string | null }[]) {
  const newest = new Map<string, string | null>();
  for (const r of found) {
    const adapter = r.sourceKey?.split(":")[0];
    if (!adapter) continue;
    const prev = newest.get(adapter);
    if (prev === undefined || (r.changedAt && (!prev || r.changedAt > prev))) newest.set(adapter, r.changedAt);
  }
  for (const [adapter, asOf] of newest) {
    if (!extra.sources.some((x) => x.adapter === adapter)) extra.sources.push({ adapter, asOf });
  }
}

/**
 * For a bill with no stored row (K-976, decision 0873: the rollup has not filled the table yet, or
 * no report names the bill): the most organizations its read takes from the rollup, newest period
 * first, and the most LDA bill mentions it reads individual lobbyists from (K-977, decision 0874). H.R. 1 has 2,714
 * organizations and 14,439 mentions: unbounded, one graph read 109,000 blocks. Nearly every bill
 * is under both and is drawn exactly as before.
 */
export const BILL_ORGS_READ = 300;
export const BILL_MENTIONS_READ = 200;

type LobbiedRow = { orgId: string; name: string; j: string; filingCount: number; lastPeriod: string; newest: NewestFiling; positions?: ReportedPosition[] };
type FilerRow = { key: string; name: string; n: number; url: string | null; start: string | null; j: string; total: number };

/** A bill's organizations, firms, and lobbyists: public data, the same for every reader. */
type BillLobby = {
  orgs: LobbiedRow[];
  orgTotal: number;
  firms: FilerRow[];
  lobbyists: FilerRow[];
  /** Only from the bounded read: the bill's LDA mentions, counted up to one past the limit. */
  mentions?: number;
  sources: Extra["sources"];
};

/** A read that failed part way: what it did read is drawn once, and nothing is stored. */
class PartialBillLobby extends Error {
  constructor(readonly value: BillLobby) {
    super("a bill's lobbying was read only in part");
  }
}

async function readBillLobby(client: ClientBase, billId: string): Promise<BillLobby> {
  const q = LOBBY_RULE_QUOTAS;
  let failed = false;
  // rows() turns a failure into an empty list; this notes it, so that emptiness is never stored.
  // A caller outside a transaction fails its savepoint, which is not a failed read.
  const tracked = {
    query: async (sql: string, params?: unknown[]) => {
      try {
        return await client.query(sql, params);
      } catch (error) {
        failed ||= !sql.startsWith("savepoint ");
        throw error;
      }
    },
  } as unknown as ClientBase;

  // One read of at most BILL_ORGS_READ rollup rows, through lobby_org_bills_bill in its own order
  // (no sort): the organizations with the most filings among them, then the newest period, and the
  // firms from the same rows' filings. The organization total is a count on the same index.
  // Sequential scans off: the mention probe's limit invites one, and a big bill's mentions can sit
  // anywhere in the table.
  const main = await indexedRows<{ orgTotal: number; mentions: number; orgs: LobbiedRow[]; firms: FilerRow[] }>(
    tracked,
    "conn_bill_lobby",
    `with recent as materialized (
       select org_id, jurisdiction_id, filing_count, last_period, filings, positions
         from core.lobby_org_bills
        where bill_id = $1
        order by last_period desc, org_id
        limit $2
     ), top as (
       select org_id, jurisdiction_id, filing_count, last_period, filings->0 as newest, positions
         from recent
        order by filing_count desc, last_period desc, org_id
        limit $3
     ), k as (
       select f->>'key' as key, min(f->>'filer') as name, count(*)::int as n, max(f->>'start') as start,
              (array_agg(f->>'url' order by f->>'start' desc nulls last, f->>'url' desc nulls last))[1] as url, min(lob.jurisdiction_id) as j
         from recent lob cross join lateral jsonb_array_elements(lob.filings) f
        where f->>'key' is not null
        group by f->>'key'
     ), firms as (
       select key, name, n, url, start, j, (count(*) over ())::int as total from k
        order by n desc, start desc nulls last, key
        limit $4
     )
     select (select count(*)::int from core.lobby_org_bills where bill_id = $1) as "orgTotal",
            (select count(*)::int from (select 1 from core.lda_bill_mentions where bill_id = $1 limit $5) x) as mentions,
            coalesce((select jsonb_agg(jsonb_build_object('orgId', top.org_id, 'name', o.name, 'j', top.jurisdiction_id,
                        'filingCount', top.filing_count, 'lastPeriod', top.last_period::text, 'newest', top.newest, 'positions', top.positions)
                        order by top.filing_count desc, top.last_period desc, top.org_id)
                        from top join core.orgs o on o.id = top.org_id), '[]') as orgs,
            coalesce((select jsonb_agg(to_jsonb(firms) order by n desc, start desc nulls last, key) from firms), '[]') as firms`,
    [billId, BILL_ORGS_READ, q.lobbiedOrgs, q.billLobbyists, BILL_MENTIONS_READ + 1],
  );
  const { orgTotal = 0, mentions = 0, orgs = [], firms = [] } = main[0] ?? {};

  // Federal individual lobbyists: the rollup keys them apart (lda-lobbyist-*) from the filings it
  // keeps per bill, so they are read from the LDA tables, counting only each report's newest filing.
  // A bill with more mentions than the limit goes without them: that read is the whole cost.
  const lobbyists =
    mentions > 0 && mentions <= BILL_MENTIONS_READ
      ? await rows<FilerRow>(
          tracked,
          "conn_bill_lda_lobbyists",
          `with m as (
             select filing_uuid, ordinal from core.lda_bill_mentions where bill_id = $1
           ), k as (
             select al.lobbyist_id, count(distinct f.filing_uuid)::int as n, max(f.period_start)::text as start,
                    (array_agg(f.document_url order by f.posted_at desc, f.filing_uuid desc))[1] as url
               from m
               join core.lda_filings f on f.filing_uuid = m.filing_uuid and ${LDA_LATEST}
               join core.lda_activity_lobbyists al on al.filing_uuid = m.filing_uuid and al.ordinal = m.ordinal
              group by al.lobbyist_id
           )
           select 'lda-lobbyist-' || k.lobbyist_id as key, lb.name, k.n, k.url, k.start, $2::text as j,
                  (count(*) over ())::int as total
             from k join core.lda_lobbyists lb on lb.id = k.lobbyist_id
            order by k.n desc, k.start desc nulls last, key
            limit $3`,
          [billId, US_ID, q.billLobbyists],
        )
      : [];

  const jurisdictions = new Set(orgs.map((r) => r.j));
  if (lobbyists.length) jurisdictions.add(US_ID);
  const sources = jurisdictions.size
    ? await rows<{ adapter: string; asOf: string | null }>(
        tracked,
        "conn_lobby_sources",
        `select adapter, read_at::text as "asOf" from core.lobby_sources where jurisdiction_id = any($1::text[])`,
        [[...jurisdictions]],
      )
    : [];

  const value = { orgs, orgTotal, firms, lobbyists, mentions, sources };
  if (failed) throw new PartialBillLobby(value);
  return value;
}

/**
 * sharedRead's `on` for a read made while `client` is held: a miss reads on it, so no second
 * connection opens. A stale entry's refresh starts before the cached text is returned; `close`
 * waits for it, so it never shares the client with the caller's next query. A read asked for
 * after that takes its own connection.
 */
function onHeld(client: ClientBase) {
  let turn: Promise<unknown> = Promise.resolve();
  let closed = false;
  return {
    use<T>(read: (c: ClientBase) => Promise<T>): Promise<T> {
      if (closed) return withPublic(read);
      const run = turn.then(() => read(client));
      turn = run.catch(() => undefined);
      return run;
    },
    async close() {
      closed = true;
      await turn;
    },
  };
}

/** Clients whose graph is missing lobbying that could not be read: K-983 stores no such graph. */
const incomplete = new WeakSet<ClientBase>();
export const lobbyReadFailed = (client: ClientBase): boolean => incomplete.has(client);

/**
 * A bill's one stored row (K-976, decision 0873), read by primary key: the rollup ranks and counts
 * over every filing, so nothing is left out and nothing here grows with the filings.
 */
async function readStoredBillLobby(client: ClientBase, billId: string): Promise<BillLobby | null> {
  type Filer = { key: string; name: string; reports: number; start: string | null; url: string | null };
  const r = (await rows<{
    j: string;
    orgs: number;
    firms: number;
    lobbyists: number;
    topOrgs: { orgId: string; name: string; filings: number; last: string; start: string | null; filer: string | null; url: string | null; positions?: ReportedPosition[] }[];
    topFirms: Filer[];
    topLobbyists: Filer[];
    sources: BillLobby["sources"];
  }>(
    client,
    "conn_bill_summary",
    `select s.jurisdiction_id as j, s.orgs, s.firms, s.lobbyists, s.top_orgs as "topOrgs", s.top_firms as "topFirms",
            s.top_lobbyists as "topLobbyists",
            coalesce((select jsonb_agg(jsonb_build_object('adapter', ls.adapter, 'asOf', ls.read_at::text))
                        from core.lobby_sources ls where ls.jurisdiction_id = s.jurisdiction_id), '[]') as sources
       from core.lobby_bill_summaries s where s.bill_id = $1`,
    [billId],
  ))[0];
  if (!r) return null;
  const filers = (list: Filer[], total: number): FilerRow[] =>
    list.map((f) => ({ key: f.key, name: f.name, n: f.reports, url: f.url, start: f.start, j: r.j, total }));
  return {
    orgs: r.topOrgs.map((o) => ({
      orgId: o.orgId,
      name: o.name,
      j: r.j,
      filingCount: o.filings,
      lastPeriod: o.last,
      newest: { start: o.start ?? undefined, filer: o.filer ?? undefined, url: o.url ?? undefined },
      positions: o.positions,
    })),
    orgTotal: r.orgs,
    firms: filers(r.topFirms, r.firms),
    lobbyists: filers(r.topLobbyists, r.lobbyists),
    sources: r.sources,
  };
}

/**
 * A bill with no stored row: K-977's bounded read, in one shared entry per bill for the graph, the
 * path finder, and the bill page's panel. For a bill no report names it is a few index lookups.
 */
async function loadBoundedBillLobby(client: ClientBase, billId: string): Promise<BillLobby> {
  const on = onHeld(client);
  try {
    return await sharedRead(["bill-lobby-graph", billId], (c) => readBillLobby(c, billId), { on });
  } catch (error) {
    incomplete.add(client);
    if (error instanceof PartialBillLobby) return error.value;
    console.error("bill lobbying for connections failed", error);
    return { orgs: [], orgTotal: 0, firms: [], lobbyists: [], sources: [] };
  } finally {
    await on.close();
  }
}

async function billEdges(client: ClientBase, center: ConnectionNode, add: Add, extra: Extra) {
  const q = LOBBY_RULE_QUOTAS;
  const stored = await readStoredBillLobby(client, center.id);
  const lobby = stored ?? (await loadBoundedBillLobby(client, center.id));
  // Past a limit of the bounded read, the words say what was read; nothing here claims a rank or a
  // total over all. The stored row is over every filing.
  const recentOnly = !stored && lobby.orgTotal > BILL_ORGS_READ;
  const noLobbyists = !stored && (lobby.mentions ?? 0) > BILL_MENTIONS_READ;

  // Organizations whose reports name the bill, ranked by filings, then the newest period.
  await nameStates(client, [...lobby.orgs, ...lobby.firms].map((r) => r.j));
  for (const r of lobby.orgs) {
    add(orgNode(r.orgId, r.name), lobbiedEdge(r, orgHref(r.orgId)));
  }
  noteMore(
    extra,
    "lobbied",
    "organization",
    lobby.orgs.length,
    lobby.orgTotal,
    recentOnly ? "organizations that lobbied on it" : "organizations that lobbied on it, ranked by filings",
    Boolean(stored),
  );

  // Lobbyists and firms whose reports name the bill.
  const allFilers = [...lobby.firms, ...lobby.lobbyists]
    .sort((a, b) => b.n - a.n || (b.start ?? "").localeCompare(a.start ?? "") || a.key.localeCompare(b.key))
    .slice(0, q.billLobbyists);
  const filerTotal = (lobby.firms[0]?.total ?? 0) + (lobby.lobbyists[0]?.total ?? 0);
  let shownFilers = 0;
  for (const r of allFilers) {
    const n = lobbyistNode(r.key, r.name);
    if (!n) continue;
    shownFilers += 1;
    add(n, {
      kind: "lobbyist_bill",
      label: `Named it on ${plural(r.n, countNouns(r.j, "report").one)}`,
      proof: r.url ? { label: `${n.label} report, ${placeWords(r.j, r.start)}`, href: r.url } : { label: `Lobbying reports${inState(r.j)}`, href: n.href },
    });
  }
  // The firm count is unknown past the organization limit, so it gets no total.
  if (!recentOnly) {
    noteMore(extra, "lobbyist_bill", "lobbyist", shownFilers, filerTotal, noLobbyists ? "firms that named it" : "lobbyists and firms that named it");
  }

  if (recentOnly) {
    extra.notes.push(
      `On ${center.label}, the organizations and firms shown are the ones with the most filings among the ${BILL_ORGS_READ} that reported on it most recently, out of ${lobby.orgTotal.toLocaleString("en-US")}.`,
    );
  }
  if (noLobbyists) extra.notes.push(`Individual lobbyists are left out of ${center.label}'s own results because it has too many reports.`);
  if (recentOnly || noLobbyists) {
    extra.noteLinks.push({ label: `All organizations on the ${center.label} page`, href: `${center.href}#lobbying` });
  }
  // Organizations that signed in at its hearings, by their own sign-ins.
  const testified = await rows<{ orgId: string; name: string; pro: number; con: number; other: number; total: number }>(
    client,
    "conn_bill_testimony",
    `with t as (
       select org_id,
              sum(people_count) filter (where position = 'pro')::int as pro,
              sum(people_count) filter (where position = 'con')::int as con,
              sum(people_count) filter (where position = 'other')::int as other,
              sum(people_count)::int as people
         from core.testimony
        where bill_id = $1
        group by org_id
     ), top as (
       select t.*, count(*) over () as total from t order by people desc, org_id limit $2
     )
     select top.org_id as "orgId", o.name, coalesce(top.pro, 0) as pro, coalesce(top.con, 0) as con,
            coalesce(top.other, 0) as other, top.total::int as total
       from top join core.orgs o on o.id = top.org_id
      order by top.people desc, top.org_id`,
    [center.id, q.testifiedOrgs],
  );
  for (const r of testified) add(orgNode(r.orgId, r.name), testimonyEdge(r.pro, r.con, r.other, `${center.href}#hearings`));
  if (testified[0]) noteMore(extra, "testified", "organization", testified.length, testified[0].total, "organizations that signed in on it, ranked by people signed in");

  // Rulemakings whose filings name the bill as the law they carry out.
  const rules = await rows<RulemakingRow & { cited: string; citeId: string; citeNumber: string; total: number }>(
    client,
    "conn_bill_rules",
    `with x as (
       -- The newest filing of each rulemaking that cites the bill: it, not the rulemaking's newest
       -- filing, is the record that proves the link.
       select distinct on (f.rulemaking_id) f.rulemaking_id, fb.cited, f.id as cite_id, f.document_number as cite_number
         from core.rule_filing_bills fb
         join core.rule_filings f on f.id = fb.filing_id and f.rulemaking_id is not null
        where fb.bill_id = $1
        order by f.rulemaking_id, f.filed_on desc nulls last, f.document_number desc
     ), top as (
       select x.*, count(*) over () as total from x
     )
     select ${RM_COLS}, top.cited, top.cite_id as "citeId", top.cite_number as "citeNumber", top.total::int as total
       from top join core.rulemakings r on r.id = top.rulemaking_id
       ${RM_JOIN}
      order by r.stage_on desc nulls last, r.key
      limit $2`,
    [center.id, q.billRules],
  );
  for (const r of rules) {
    add(rulemakingNode(r), { kind: "rule_bill", label: `Rule follows from ${r.cited}`, proof: filingProof(r.citeId, r.citeNumber) });
  }
  if (rules[0]) noteMore(extra, "rule_bill", "rule", rules.length, rules[0].total, "rulemakings that follow from it");
  ruleSources(extra, rules);
  extra.sources.push(...lobby.sources);
}

async function organizationEdges(client: ClientBase, center: ConnectionNode, add: Add, extra: Extra) {
  const q = LOBBY_RULE_QUOTAS;
  const lobbyJ = new Set<string>();

  const bills = await rows<BillRow & { j: string; filingCount: number; lastPeriod: string; newest: NewestFiling; positions: ReportedPosition[]; total: number }>(
    client,
    "conn_org_bills",
    `with x as (
       -- The newest rows through lobby_org_bills_org, one bill lookup each, stopping at the limit.
       select lob.bill_id, lob.jurisdiction_id, lob.filing_count, lob.last_period, lob.filings->0 as newest, lob.positions
         from core.lobby_org_bills lob
         cross join lateral (
           select 1 from core.bills lb where lb.id = lob.bill_id and lb.removed_at is null offset 0
         ) live
        where lob.org_id = $1
        order by lob.last_period desc, lob.bill_id
        limit $2
     ), n as (
       -- Exact, from two indexes: all its bills, less the removed ones (bills_removed).
       select (select count(*) from core.lobby_org_bills where org_id = $1)
              - (select count(*) from core.lobby_org_bills lob join core.bills b on b.id = lob.bill_id
                  where lob.org_id = $1 and b.removed_at is not null) as total
     )
     select ${BILL_COLS}, x.jurisdiction_id as j, x.filing_count as "filingCount", x.last_period::text as "lastPeriod",
            x.newest, x.positions, n.total::int as total
       from n cross join x
       ${BILL_JOIN}
      order by x.last_period desc, x.bill_id`,
    [center.id, q.orgBills],
  );
  await nameStates(client, bills.map((r) => r.j));
  for (const r of bills) {
    lobbyJ.add(r.j);
    add(billNode(r), lobbiedEdge(r, center.href));
  }
  if (bills[0]) noteMore(extra, "lobbied", "bill", bills.length, bills[0].total, "bills its reports name, newest first");

  const testified = await rows<BillRow & { pro: number; con: number; other: number; total: number }>(
    client,
    "conn_org_testimony",
    `with t as (
       select bill_id,
              sum(people_count) filter (where position = 'pro')::int as pro,
              sum(people_count) filter (where position = 'con')::int as con,
              sum(people_count) filter (where position = 'other')::int as other,
              sum(people_count) as n
         from core.testimony
        where org_id = $1 and bill_id is not null
        group by bill_id
     ), x as (
       select t.*, count(*) over () as total
         from t join core.bills lb on lb.id = t.bill_id and lb.removed_at is null
        order by n desc, bill_id limit $2
     )
     select ${BILL_COLS}, coalesce(x.pro, 0) as pro, coalesce(x.con, 0) as con, coalesce(x.other, 0) as other,
            x.total::int as total
       from x
       ${BILL_JOIN}
      order by x.n desc, x.bill_id`,
    [center.id, q.orgTestified],
  );
  for (const r of testified) add(billNode(r), testimonyEdge(r.pro, r.con, r.other, `${r.path}#hearings`));
  if (testified[0]) noteMore(extra, "testified", "bill", testified.length, testified[0].total, "bills it signed in on, ranked by people signed in");

  // Its lobbyists and firms in its newest period of each jurisdiction, by amount.
  const periods = await rows<{ j: string; start: string; filers: { key: string; name: string; amount: number | null; low?: number }[] }>(
    client,
    "conn_org_filers",
    `select distinct on (jurisdiction_id) jurisdiction_id as j, period_start::text as start, filer_list as filers
       from core.lobby_org_periods
      where org_id = $1
      order by jurisdiction_id, period_start desc`,
    [center.id],
  );
  const summary = await rows<{ filings: NewestFiling[]; agencies: unknown }>(
    client,
    "conn_org_summary",
    `select filings from core.lobby_org_summaries where org_id = $1`,
    [center.id],
  );
  const filings = (summary[0]?.filings ?? []) as NewestFiling[];
  const hired = periods
    .flatMap((p) => (Array.isArray(p.filers) ? p.filers : []).map((f) => ({ ...f, j: p.j, start: p.start })))
    // Exact amounts first, then ranges by their low end: a range is never placed among exact ones.
    .sort((a, b) => (b.amount ?? -1) - (a.amount ?? -1) || (b.low ?? -1) - (a.low ?? -1) || a.name.localeCompare(b.name) || a.key.localeCompare(b.key));
  const paid = hired.some((f) => f.amount !== null || f.low !== undefined);
  await nameStates(client, hired.map((f) => f.j));
  let shownHired = 0;
  for (const f of hired) {
    if (shownHired >= q.orgLobbyists) break;
    lobbyJ.add(f.j);
    const n = lobbyistNode(f.key, f.name);
    if (!n) continue;
    shownHired += 1;
    const newest = filings.find((x) => x?.key === f.key) ?? null;
    add(n, {
      kind: "lobbyist_for",
      label: `Lobbied for it, ${placeWords(f.j, f.start)}`,
      proof: lobbyProof(newest, f.j, center.href),
    });
  }
  noteMore(extra, "lobbyist_for", "lobbyist", shownHired, hired.length, paid ? "lobbyists and firms in its newest periods, by amount" : "lobbyists and firms in its newest periods");

  // Federal agencies its LDA reports name, matched by name to the agencies the Register lists.
  const agencies = await rows<{ id: string; name: string; reports: number; total: number }>(
    client,
    "conn_org_agencies",
    `with k as materialized (
       -- The few names its row lists, each keyed once, then one unique-index lookup per key.
       select core.agency_name_key(e->>'name') as key, sum((e->>'reports')::int)::int as reports
         from core.lobby_org_summaries s
         cross join lateral jsonb_array_elements(s.agencies) e
        where s.org_id = $1 and e->>'j' = 'us'
        group by 1
     ), x as (
       select a.id, a.name, k.reports
         from k cross join lateral (
           select id, name from core.agencies where jurisdiction_id = $2 and normalized_name = k.key offset 0
         ) a
     )
     select x.*, (count(*) over ())::int as total from x order by reports desc, name limit $3`,
    [center.id, US_ID, q.orgAgencies],
  );
  for (const r of agencies) {
    lobbyJ.add(US_ID);
    add(agencyNode(r.id, r.name, "United States"), {
      kind: "agency_lobbied",
      label: `Named in ${plural(r.reports, "federal lobbying report")}`,
      proof: { label: "The organization's lobbying reports", href: center.href },
    });
  }
  if (agencies[0]) noteMore(extra, "agency_lobbied", "agency", agencies.length, agencies[0].total, "federal agencies it lobbied");

  if (bills.length + testified.length + hired.length + agencies.length === 0) {
    if (await tableEmpty(client, "lobby_org_bills")) {
      extra.notes.push("No lobbying rollups are stored yet, so this organization's lobbying cannot show.");
    }
  }
  await lobbySources(client, extra, lobbyJ);
}

type FilerProof = { billId: string; url: string; start: string | null };

/**
 * The newest report of a lobbyist or firm that names each bill (K-976). A busy bill has thousands of
 * organizations, so only the filer's own clients' rows are opened. A federal period is one quarter
 * and every report of it starts on the same day, so the first match in the bill's newest period is
 * the answer and the read stops there; a state's year holds many, so all of them are compared.
 */
async function filerProofs(client: ClientBase, key: string, bills: { id: string; last: string | null }[]): Promise<Map<string, FilerProof>> {
  const found = new Map<string, FilerProof>();
  const keep = (list: FilerProof[]) => list.forEach((p) => found.set(p.billId, p));
  const missing = () => bills.filter((b) => !found.has(b.id));
  const dated = bills.filter((b) => b.last);
  const args = [dated.map((b) => b.id), dated.map((b) => b.last)];

  // A federal lobbyist's filings are keyed by its firm in the rollup: read its own from LDA:
  // its firms' reports of the quarter, those it is on, and the newest posted that names each bill.
  // The client list names one firm per client, so a lobbyist who served one client through two firms
  // is on more reports that quarter than its listed firms filed: its row's count says so, and those
  // bills go to the read of every report it is on.
  const ldaId = /^lda-lobbyist-(\d+)$/.exec(key)?.[1];
  if (ldaId) {
    if (dated.length) {
      keep(await rows<FilerProof>(
        client,
        "conn_filer_lda_newest",
        `with want as (
           select * from unnest($1::uuid[], $2::date[]) as w(bill_id, last)
         ), firms as materialized (
           select distinct p.period_start, substr(c->>'viaKey', 16)::bigint as registrant_id
             from core.lobby_filer_periods p cross join lateral jsonb_array_elements(p.client_list) c
            where p.filer_key = $3 and p.period_start = any($2::date[]) and c->>'viaKey' ~ '^lda-registrant-[0-9]+$'
         ), q as materialized (
           -- Each report's newest filing, as LDA_LATEST picks it: every filing of a report is here.
           select f.*, row_number() over (partition by f.registrant_id, f.client_id, f.filing_period
                                          order by f.posted_at desc, f.filing_uuid desc) as nth
             from firms cross join lateral (
             select f.filing_uuid, f.registrant_id, f.client_id, f.filing_period, f.period_start, f.posted_at, f.document_url
               from core.lda_filings f
              where f.registrant_id = firms.registrant_id and f.period_start = firms.period_start
                and f.filing_year = extract(year from firms.period_start)::smallint
                and f.filing_period = any(case extract(month from firms.period_start)::int
                      when 1 then array['first_quarter', 'mid_year'] when 4 then array['second_quarter']
                      when 7 then array['third_quarter', 'year_end'] else array['fourth_quarter'] end)
                and f.kind <> 'registration'
             offset 0
           ) f
         ), mine as materialized (
           -- Each filing it is on, and the activities it is on there.
           select q.*, al.ordinals
             from q cross join lateral (
               select array_agg(ordinal) as ordinals from core.lda_activity_lobbyists
                where filing_uuid = q.filing_uuid and lobbyist_id = $4
             ) al
            where q.nth = 1 and al.ordinals is not null
         ), named as materialized (
           select mine.*, m.bill_id
             from mine cross join lateral (
               select distinct bill_id from core.lda_bill_mentions
                where filing_uuid = mine.filing_uuid and ordinal = any(mine.ordinals) and bill_id = any($1::uuid[])
             ) m
         ), whole as (
           select p.period_start from core.lobby_filer_periods p
            where p.filer_key = $3 and p.period_start = any($2::date[])
              and p.reports = (select count(*) from mine where mine.period_start = p.period_start)
         )
         select distinct on (w.bill_id) w.bill_id as "billId", n.document_url as url, n.period_start::text as start
           from named n join want w on w.bill_id = n.bill_id and w.last = n.period_start
           join whole on whole.period_start = w.last
          order by w.bill_id, n.posted_at desc, n.filing_uuid desc`,
        [...args, key, Number(ldaId)],
      ));
    }
    const rest = missing();
    if (rest.length) {
      keep(await rows<FilerProof>(
        client,
        "conn_filer_lda_proof",
        `select distinct on (m.bill_id) m.bill_id as "billId", f.document_url as url, f.period_start::text as start
           from core.lda_activity_lobbyists al
           join core.lda_bill_mentions m on m.filing_uuid = al.filing_uuid and m.ordinal = al.ordinal and m.bill_id = any($2::uuid[])
           join core.lda_filings f on f.filing_uuid = al.filing_uuid and ${LDA_LATEST}
          where al.lobbyist_id = $1
          order by m.bill_id, f.period_start desc, f.posted_at desc, f.filing_uuid desc`,
        [Number(ldaId), rest.map((b) => b.id)],
      ));
    }
    return found;
  }

  if (key.startsWith("lda-") && dated.length) {
    keep(await rows<FilerProof>(
      client,
      "conn_filer_newest",
      `with want as (
         select * from unnest($1::uuid[], $2::date[]) as w(bill_id, last)
       ), clients as materialized (
         select distinct p.period_start, (c->>'orgId')::uuid as org_id
           from core.lobby_filer_periods p cross join lateral jsonb_array_elements(p.client_list) c
          where p.filer_key = $3 and p.period_start = any($2::date[]) and c->>'orgId' is not null
       ), named as materialized (
         -- The bills' organizations of that period or later, from lobby_org_bills_bill alone.
         select w.bill_id, w.last, l.org_id
           from want w join core.lobby_org_bills l on l.bill_id = w.bill_id and l.last_period >= w.last
       )
       select w.bill_id as "billId", x.url, x.start
         from want w cross join lateral (
           select f->>'url' as url, f->>'start' as start
             from (select n.org_id from named n join clients c on c.org_id = n.org_id and c.period_start = n.last
                    where n.bill_id = w.bill_id order by n.org_id) n
             cross join lateral (
               select lob.filings from core.lobby_org_bills lob
                where lob.org_id = n.org_id and lob.bill_id = w.bill_id offset 0
             ) lob
             cross join lateral jsonb_array_elements(lob.filings) f
            where f->>'key' = $3 and f->>'url' is not null and f->>'start' = w.last::text
            limit 1
         ) x`,
      [...args, key],
    ));
  }
  const rest = missing();
  if (rest.length) {
    keep(await rows<FilerProof>(
      client,
      "conn_filer_proof",
      `with clients as materialized (
         select distinct (c->>'orgId')::uuid as org_id
           from core.lobby_filer_periods p cross join lateral jsonb_array_elements(p.client_list) c
          where p.filer_key = $2 and c->>'orgId' is not null
       ), named as materialized (
         select l.bill_id, l.org_id from core.lobby_org_bills l where l.bill_id = any($1::uuid[])
       )
       select distinct on (n.bill_id) n.bill_id as "billId", f->>'url' as url, f->>'start' as start
         from (select n.bill_id, n.org_id from named n join clients c on c.org_id = n.org_id) n
         cross join lateral (
           select lob.filings from core.lobby_org_bills lob
            where lob.org_id = n.org_id and lob.bill_id = n.bill_id offset 0
         ) lob
         cross join lateral jsonb_array_elements(lob.filings) f
        where f->>'key' = $2 and f->>'url' is not null
        order by n.bill_id, f->>'start' desc nulls last, f->>'url' desc`,
      [rest.map((b) => b.id), key],
    ));
  }
  return found;
}

async function lobbyistEdges(client: ClientBase, center: ConnectionNode, add: Add, extra: Extra) {
  const q = LOBBY_RULE_QUOTAS;
  const bills = await rows<BillRow & { reports: number; last: string | null; j: string; total: number }>(
    client,
    "conn_filer_bills",
    `with x as (
       -- bill_count is the exact number of bills; the bills list stops at 500 (BILLS_PER_FILER).
       -- The list is put in order first, so the bill lookups stop at the limit.
       select b.* from (
         select (e->>'billId')::uuid as bill_id, (e->>'reports')::int as reports, e->>'last' as last, ord,
                s.jurisdiction_id as j, s.bill_count as total
           from core.lobby_filer_summaries s
           cross join lateral jsonb_array_elements(s.bills) with ordinality as l(e, ord)
          where s.filer_key = $1
          order by ord
       ) b
         -- One primary-key lookup per bill; offset 0 keeps it a lookup.
         cross join lateral (
           select 1 from core.bills lb where lb.id = b.bill_id and lb.removed_at is null offset 0
         ) live
        order by b.ord
        limit $2
     )
     select ${BILL_COLS}, x.reports, x.last, x.j, x.total::int as total
       from x
       ${BILL_JOIN}
      order by x.ord`,
    [center.id, q.filerBills],
  );
  await nameStates(client, bills.map((r) => r.j));
  const proofBy = await filerProofs(client, center.id, bills.map((b) => ({ id: b.billId, last: b.last })));
  for (const r of bills) {
    const p = proofBy.get(r.billId);
    add(billNode(r), {
      kind: "lobbyist_bill",
      label: `Named it on ${plural(r.reports ?? 1, countNouns(r.j, "report").one)}`,
      proof: p ? { label: `${center.label} report, ${placeWords(r.j, p.start)}`, href: p.url } : { label: "Its lobbying reports", href: center.href },
    });
  }
  if (bills[0]) noteMore(extra, "lobbyist_bill", "bill", bills.length, bills[0].total, "bills its reports name, newest first");

  const latest = await rows<{ j: string; start: string; clients: { orgId?: string | null; name: string; amount?: number | null }[] }>(
    client,
    "conn_filer_clients",
    `select jurisdiction_id as j, period_start::text as start, client_list as clients
       from core.lobby_filer_periods
      where filer_key = $1
      order by period_start desc
      limit 1`,
    [center.id],
  );
  const period = latest[0];
  await nameStates(client, [period?.j]);
  const clients = (Array.isArray(period?.clients) ? period!.clients : []).filter((c) => c.orgId && UUID_RE.test(c.orgId));
  for (const c of clients.slice(0, q.filerClients)) {
    add(orgNode(c.orgId!, c.name), {
      kind: "lobbyist_for",
      label: `Client, ${placeWords(period!.j, period!.start)}`,
      proof: { label: "Its lobbying reports", href: center.href },
    });
  }
  noteMore(extra, "lobbyist_for", "organization", Math.min(clients.length, q.filerClients), clients.length, "clients in its newest period");

  const j = new Set<string>();
  if (period) j.add(period.j);
  if (bills[0]) j.add(bills[0].j);
  await lobbySources(client, extra, j);
}

async function agencyEdges(client: ClientBase, center: ConnectionNode, add: Add, extra: Extra) {
  const q = LOBBY_RULE_QUOTAS;
  const rules = await rows<RulemakingRow & { filingNumber: string | null; total: number }>(
    client,
    "conn_agency_rules",
    `with top as (
       select r0.id, count(*) over () as total
         from core.rulemakings r0
        where r0.agency_id = $1
        order by r0.stage_on desc nulls last, r0.key
        limit $2
     )
     select ${RM_COLS}, top.total::int as total
       from top join core.rulemakings r on r.id = top.id
       ${RM_JOIN}
      order by r.stage_on desc nulls last, r.key`,
    [center.id, q.agencyRules],
  );
  for (const r of rules) {
    add(rulemakingNode(r), { kind: "agency_rule", label: `Filed by it (${STAGE_WORDS[r.stage] ?? r.stage})`, proof: filingProof(r.filingId, r.filingNumber) });
  }
  if (rules[0]) noteMore(extra, "agency_rule", "rule", rules.length, rules[0].total, "rulemakings it filed, newest first");
  ruleSources(extra, rules);

  // A federal agency: the organizations whose LDA reports name it (GIN on the agency keys).
  const orgs = await rows<{ orgId: string; name: string; reports: number; total: number }>(
    client,
    "conn_agency_orgs",
    `with a as (
       select normalized_name as k from core.agencies where id = $1 and jurisdiction_id = $2
     ), named as materialized (
       select s.org_id, s.name, e.agency, e.n
         from a join core.lobby_org_summaries s on core.lobby_us_agency_keys(s.agencies) @> array[a.k]
         cross join lateral (
           select e->>'name' as agency, sum((e->>'reports')::int) as n
             from jsonb_array_elements(s.agencies) e where e->>'j' = 'us' group by 1
         ) e
     ), spelled as materialized (
       -- The disclosures spell a few hundred agency names: each is keyed once, not once per organization.
       select d.agency from (select distinct agency from named) d, a where core.agency_name_key(d.agency) = a.k
     ), hits as (
       select org_id, name, sum(n)::int as reports from named join spelled using (agency) group by org_id, name
     )
     select org_id as "orgId", name, reports, (count(*) over ())::int as total
       from hits order by reports desc, name, org_id limit $3`,
    [center.id, US_ID, q.agencyOrgs],
  );
  for (const r of orgs) {
    add(orgNode(r.orgId, r.name), {
      kind: "agency_lobbied",
      label: `Named in ${plural(r.reports, "federal lobbying report")}`,
      proof: { label: "The organization's lobbying reports", href: orgHref(r.orgId) },
    });
  }
  if (orgs[0]) noteMore(extra, "agency_lobbied", "organization", orgs.length, orgs[0].total, "organizations that lobbied it, by reports");
  if (orgs.length) await lobbySources(client, extra, new Set([US_ID]));

  if (rules.length === 0 && (await tableEmpty(client, "rulemakings"))) {
    extra.notes.push("No rule filings are stored yet, so this agency's rulemakings cannot show.");
  }
}

async function rulemakingEdges(client: ClientBase, center: ConnectionNode, add: Add, extra: Extra) {
  const cap = LOBBY_RULE_QUOTAS.ruleLinks;
  const head = await rows<RulemakingRow & { agencyId: string | null; stateName: string | null; filingNumber: string | null }>(
    client,
    "conn_rm_head",
    `select ${RM_COLS}, r.agency_id as "agencyId", rj.name as "stateName"
       from core.rulemakings r
       ${RM_JOIN}
      where r.id = $1`,
    [center.id],
  );
  const h = head[0];
  if (!h) return;
  ruleSources(extra, [h]);
  const proof = filingProof(h.filingId, h.filingNumber);
  if (h.agencyId && h.agencyName) {
    add(agencyNode(h.agencyId, h.agencyName, h.stateName), { kind: "agency_rule", label: "Filed it", proof });
  }

  const statutes = await rows<StatuteRow & { kind: string; filingId: string; filingNumber: string; total: number }>(
    client,
    "conn_rm_statutes",
    `with x as (
       select distinct on (fs.statute_node_id) fs.statute_node_id, fs.kind, f.id as filing_id, f.document_number
         from core.rule_filings f
         join core.rule_filing_statutes fs on fs.filing_id = f.id and fs.statute_node_id is not null
         -- Only live statutes count toward the quota and the total (a removed one is not drawn).
         join core.statute_nodes ln on ln.id = fs.statute_node_id and ln.removed_at is null
        where f.rulemaking_id = $1
        order by fs.statute_node_id, (fs.kind = 'authority') desc, f.filed_on desc nulls last
     ), top as (
       select x.*, count(*) over () as total from x order by (x.kind = 'authority') desc, x.statute_node_id limit $2
     )
     select ${STATUTE_COLS}, top.kind, top.filing_id as "filingId", top.document_number as "filingNumber", top.total::int as total
       from top
       join core.statute_nodes n on n.id = top.statute_node_id
       ${STATUTE_JOIN}
      order by (top.kind = 'authority') desc, n.cite`,
    [center.id, cap],
  );
  for (const r of statutes) {
    add(statuteNode(r), {
      kind: "rule_statute",
      label: r.kind === "authority" ? "Statutory authority for the rule" : "Law the rule carries out",
      proof: filingProof(r.filingId, r.filingNumber),
    });
  }
  if (statutes[0]) noteMore(extra, "rule_statute", "statute", statutes.length, statutes[0].total, "statutes it rests on");

  const bills = await rows<BillRow & { cited: string; filingId: string; filingNumber: string; total: number }>(
    client,
    "conn_rm_bills",
    `with x0 as (
       select distinct on (fb.bill_id) fb.bill_id, fb.cited, f.id as filing_id, f.document_number,
              lb.last_action_on, lb.identifier
         from core.rule_filings f
         join core.rule_filing_bills fb on fb.filing_id = f.id
         join core.bills lb on lb.id = fb.bill_id and lb.removed_at is null
        where f.rulemaking_id = $1
        order by fb.bill_id, f.filed_on desc nulls last
     ), x as (
       -- Live bills only, newest action first, then by number.
       select x0.*, count(*) over () as total from x0
        order by x0.last_action_on desc nulls last, x0.identifier, x0.bill_id limit $2
     )
     select ${BILL_COLS}, x.cited, x.filing_id as "filingId", x.document_number as "filingNumber", x.total::int as total
       from x
       ${BILL_JOIN}
      order by x.last_action_on desc nulls last, x.identifier, x.bill_id`,
    [center.id, cap],
  );
  for (const r of bills) {
    add(billNode(r), { kind: "rule_bill", label: `Rule follows from ${r.cited}`, proof: filingProof(r.filingId, r.filingNumber) });
  }
  if (bills[0]) noteMore(extra, "rule_bill", "bill", bills.length, bills[0].total, "bills it follows from");

  const sections = await rows<SectionRow & { action: string; filingId: string; filingNumber: string; total: number }>(
    client,
    "conn_rm_sections",
    `with x0 as (
       select distinct on (fsec.code, fsec.cite) fsec.code, fsec.cite, fsec.action, f.id as filing_id, f.document_number
         from core.rule_filings f
         join core.rule_filing_sections fsec on fsec.filing_id = f.id
         -- Only sections stored and live count toward the quota and the total.
         join core.rule_nodes ln on ln.code = fsec.code and ln.cite = fsec.cite and ln.removed_at is null
        where f.rulemaking_id = $1
        order by fsec.code, fsec.cite, f.filed_on desc nulls last
     ), x as (
       select x0.*, count(*) over () as total from x0 order by x0.code, x0.cite limit $2
     )
     select n.id as "nodeId", n.cite, n.heading, j.abbr, x.action, x.filing_id as "filingId",
            x.document_number as "filingNumber", x.total::int as total
       from x
       join core.rule_nodes n on n.code = x.code and n.cite = x.cite and n.removed_at is null
       join core.rule_codes rc on rc.code = n.code
       join core.jurisdictions j on j.id = rc.jurisdiction_id
      order by n.sort_key`,
    [center.id, cap],
  );
  for (const r of sections) {
    add(sectionNode(r), { kind: "rule_section", label: SECTION_ACTION[r.action] ?? "Names this section", proof: filingProof(r.filingId, r.filingNumber) });
  }
  if (sections[0]) noteMore(extra, "rule_section", "rule", sections.length, sections[0].total, "code sections it changes");
}

async function sectionEdges(client: ClientBase, center: ConnectionNode, add: Add, extra: Extra) {
  const cap = LOBBY_RULE_QUOTAS.ruleLinks;
  const rules = await rows<RulemakingRow & { action: string; filingNumber: string | null; actFilingId: string; actNumber: string; total: number }>(
    client,
    "conn_sec_rules",
    `with me as (
       select code, cite from core.rule_nodes where id = $1
     ), x0 as (
       select distinct on (f.rulemaking_id) f.rulemaking_id, fsec.action, f.id as filing_id, f.document_number, f.filed_on
         from me
         join core.rule_filing_sections fsec on fsec.code = me.code and fsec.cite = me.cite
         join core.rule_filings f on f.id = fsec.filing_id and f.rulemaking_id is not null
        order by f.rulemaking_id, f.filed_on desc nulls last
     ), x as (
       select x0.*, count(*) over () as total from x0 order by x0.filed_on desc nulls last, x0.rulemaking_id limit $2
     )
     select ${RM_COLS}, x.action, x.filing_id as "actFilingId", x.document_number as "actNumber", x.total::int as total
       from x join core.rulemakings r on r.id = x.rulemaking_id
       ${RM_JOIN}
      order by x.filed_on desc nulls last, r.key`,
    [center.id, cap],
  );
  for (const r of rules) {
    add(rulemakingNode(r), { kind: "rule_section", label: SECTION_ACTION[r.action] ?? "Names this section", proof: filingProof(r.actFilingId, r.actNumber) });
  }
  if (rules[0]) noteMore(extra, "rule_section", "rule", rules.length, rules[0].total, "rulemakings that change it, newest first");
  ruleSources(extra, rules);

  const statutes = await rows<StatuteRow & { kind: string; total: number }>(
    client,
    "conn_sec_statutes",
    `with me as (
       select code, cite from core.rule_nodes where id = $1
     ), x0 as (
       select distinct on (sr.statute_jurisdiction_id, sr.statute_cite) sr.statute_jurisdiction_id, sr.statute_cite, sr.kind
         from me join core.rule_statute_refs sr on sr.code = me.code and sr.cite = me.cite
         join core.statute_nodes ln on ln.jurisdiction_id = sr.statute_jurisdiction_id and ln.cite = sr.statute_cite and ln.removed_at is null
        order by sr.statute_jurisdiction_id, sr.statute_cite, (sr.kind = 'authority') desc
     ), x as (
       select x0.*, count(*) over () as total from x0 order by (x0.kind = 'authority') desc, x0.statute_cite limit $2
     )
     select ${STATUTE_COLS}, x.kind, x.total::int as total
       from x
       join core.statute_nodes n on n.jurisdiction_id = x.statute_jurisdiction_id and n.cite = x.statute_cite and n.removed_at is null
       ${STATUTE_JOIN}
      order by (x.kind = 'authority') desc, n.cite`,
    [center.id, cap],
  );
  for (const r of statutes) {
    add(statuteNode(r), {
      kind: "section_statute",
      label: r.kind === "authority" ? "Statutory authority for the section" : "Cited in the section",
      proof: { label: `${center.label} text`, href: center.href },
    });
  }
  if (statutes[0]) noteMore(extra, "section_statute", "statute", statutes.length, statutes[0].total, "statutes it rests on or cites");
  if (rules.length === 0 && statutes.length === 0 && (await tableEmpty(client, "rule_filing_sections"))) {
    extra.notes.push("No rule filings are stored yet, so the rulemakings that change this section cannot show.");
  }
}

async function statuteRuleEdges(client: ClientBase, center: ConnectionNode, add: Add, extra: Extra) {
  const cap = LOBBY_RULE_QUOTAS.statuteRules;
  const rules = await rows<RulemakingRow & { kind: string; actFilingId: string; actNumber: string; total: number }>(
    client,
    "conn_statute_rules",
    `with x0 as (
       select distinct on (f.rulemaking_id) f.rulemaking_id, fs.kind, f.id as filing_id, f.document_number, f.filed_on
         from core.rule_filing_statutes fs
         join core.rule_filings f on f.id = fs.filing_id and f.rulemaking_id is not null
        where fs.statute_node_id = $1
        order by f.rulemaking_id, (fs.kind = 'authority') desc, f.filed_on desc nulls last
     ), x as (
       select x0.*, count(*) over () as total from x0 order by x0.filed_on desc nulls last, x0.rulemaking_id limit $2
     )
     select ${RM_COLS}, x.kind, x.filing_id as "actFilingId", x.document_number as "actNumber", x.total::int as total
       from x join core.rulemakings r on r.id = x.rulemaking_id
       ${RM_JOIN}
      order by x.filed_on desc nulls last, r.key`,
    [center.id, cap],
  );
  for (const r of rules) {
    add(rulemakingNode(r), {
      kind: "rule_statute",
      label: r.kind === "authority" ? "Rule rests on this statute" : "Rule carries out this statute",
      proof: filingProof(r.actFilingId, r.actNumber),
    });
  }
  if (rules[0]) noteMore(extra, "rule_statute", "rule", rules.length, rules[0].total, "rulemakings that rest on it, newest first");
  ruleSources(extra, rules);

  const sections = await rows<SectionRow & { kind: string; total: number }>(
    client,
    "conn_statute_sections",
    `with me as (
       select jurisdiction_id, cite from core.statute_nodes where id = $1
     ), x0 as (
       select distinct on (sr.code, sr.cite) sr.code, sr.cite, sr.kind
         from me join core.rule_statute_refs sr on sr.statute_jurisdiction_id = me.jurisdiction_id and sr.statute_cite = me.cite
         join core.rule_nodes ln on ln.code = sr.code and ln.cite = sr.cite and ln.removed_at is null
        order by sr.code, sr.cite, (sr.kind = 'authority') desc
     ), x as (
       select x0.*, count(*) over () as total from x0 order by x0.code, x0.cite limit $2
     )
     select n.id as "nodeId", n.cite, n.heading, j.abbr, x.kind, x.total::int as total
       from x
       join core.rule_nodes n on n.code = x.code and n.cite = x.cite and n.removed_at is null
       join core.rule_codes rc on rc.code = n.code
       join core.jurisdictions j on j.id = rc.jurisdiction_id
      order by n.sort_key`,
    [center.id, cap],
  );
  for (const r of sections) {
    const n = sectionNode(r);
    add(n, {
      kind: "section_statute",
      label: r.kind === "authority" ? "Code section rests on this statute" : "Code section cites this statute",
      proof: { label: `${n.label} text`, href: n.href },
    });
  }
  if (sections[0]) noteMore(extra, "section_statute", "rule", sections.length, sections[0].total, "code sections that rest on or cite it");
}

/** Add lobbying, testimony, and rules edges for a center of any kind that has them. */
export async function addLobbyRuleEdges(client: ClientBase, center: ConnectionNode, add: Add, extra: Extra): Promise<void> {
  if (center.kind === "bill") return billEdges(client, center, add, extra);
  if (center.kind === "statute") return statuteRuleEdges(client, center, add, extra);
  if (center.kind === "organization") return organizationEdges(client, center, add, extra);
  if (center.kind === "lobbyist") return lobbyistEdges(client, center, add, extra);
  if (center.kind === "agency") return agencyEdges(client, center, add, extra);
  if (center.kind === "rule") {
    return center.ruleType === "section" ? sectionEdges(client, center, add, extra) : rulemakingEdges(client, center, add, extra);
  }
}

/**
 * A direct edge between two records read by key, for the path finder. Every group is ranked and
 * capped, so two records can each sit past the other's quota and still be linked: each pair of
 * kinds a K-943 edge joins is read here by its own index (decision 0844).
 */
export async function directLobbyRuleEdge(
  client: ClientBase,
  a: ConnectionNode,
  b: ConnectionNode,
): Promise<ConnectionEdge | null> {
  const found = await directBetween(client, a, b) ?? await directBetween(client, b, a);
  return found ? { ...found, from: a.key, to: b.key } : null;
}

const isRulemaking = (n: ConnectionNode) => n.kind === "rule" && n.ruleType !== "section";
const isSection = (n: ConnectionNode) => n.kind === "rule" && n.ruleType === "section";

/** The edge from `x` to `y` for one ordered pair of kinds, or null. */
async function directBetween(client: ClientBase, x: ConnectionNode, y: ConnectionNode): Promise<Omit<ConnectionEdge, "from" | "to"> | null> {
  if (x.kind === "bill" && y.kind === "organization") {
    const lob = await rows<{ j: string; filingCount: number; lastPeriod: string; newest: NewestFiling; positions: ReportedPosition[] }>(
      client,
      "conn_direct_lobby",
      `select jurisdiction_id as j, filing_count as "filingCount", last_period::text as "lastPeriod", filings->0 as newest, positions
         from core.lobby_org_bills where org_id = $1 and bill_id = $2`,
      [y.id, x.id],
    );
    const r = lob[0];
    if (r) {
      await nameStates(client, [r.j]);
      return lobbiedEdge(r, y.href);
    }
    const t = await rows<{ pro: number; con: number; other: number }>(
      client,
      "conn_direct_testimony",
      `select coalesce(sum(people_count) filter (where position = 'pro'), 0)::int as pro,
              coalesce(sum(people_count) filter (where position = 'con'), 0)::int as con,
              coalesce(sum(people_count) filter (where position = 'other'), 0)::int as other
         from core.testimony where bill_id = $2 and org_id = $1`,
      [y.id, x.id],
    );
    const c = t[0];
    return c && c.pro + c.con + c.other > 0 ? testimonyEdge(c.pro, c.con, c.other, `${x.href}#hearings`) : null;
  }

  if (x.kind === "bill" && isRulemaking(y)) {
    const r = (await rows<{ cited: string; id: string; num: string }>(
      client,
      "conn_direct_rule_bill",
      `select fb.cited, f.id, f.document_number as num
         from core.rule_filing_bills fb
         join core.rule_filings f on f.id = fb.filing_id and f.rulemaking_id = $2
        where fb.bill_id = $1
        order by f.filed_on desc nulls last, f.document_number desc
        limit 1`,
      [x.id, y.id],
    ))[0];
    return r ? { kind: "rule_bill", label: `Rule follows from ${r.cited}`, proof: filingProof(r.id, r.num) } : null;
  }

  if (x.kind === "bill" && y.kind === "lobbyist") {
    // The lobbyist's stored list says how many of its reports name the bill, as its own graph does
    // (K-976). Only a bill past the 500 the list holds is counted from the filings.
    const listed = (await rows<{ n: number | null; last: string | null; j: string; whole: boolean }>(
      client,
      "conn_direct_filer_listed",
      `select (e->>'reports')::int as n, e->>'last' as last, s.jurisdiction_id as j,
              s.bill_count <= jsonb_array_length(s.bills) as whole
         from core.lobby_filer_summaries s
         left join lateral jsonb_array_elements(s.bills) e on e->>'billId' = $2::text
        where s.filer_key = $1
        limit 1`,
      [y.id, x.id],
    ))[0];
    if (listed?.n) {
      await nameStates(client, [listed.j]);
      const p = (await filerProofs(client, y.id, [{ id: x.id, last: listed.last }])).get(x.id);
      return {
        kind: "lobbyist_bill",
        label: `Named it on ${plural(listed.n, countNouns(listed.j, "report").one)}`,
        proof: p ? { label: `${y.label} report, ${placeWords(listed.j, p.start)}`, href: p.url } : { label: "Its lobbying reports", href: y.href },
      };
    }
    if (listed?.whole) return null;
    const lda = /^lda-lobbyist-(\d+)$/.exec(y.id)?.[1];
    const r = (await rows<{ n: number; url: string | null; start: string | null; j: string }>(
      client,
      "conn_direct_lobbyist_bill",
      lda
        ? `select count(distinct f.filing_uuid)::int as n, max(f.period_start)::text as start, $3::text as j,
                  (array_agg(f.document_url order by f.posted_at desc, f.filing_uuid desc))[1] as url
             from core.lda_bill_mentions m
             join core.lda_activity_lobbyists al on al.filing_uuid = m.filing_uuid and al.ordinal = m.ordinal and al.lobbyist_id = $2::bigint
             join core.lda_filings f on f.filing_uuid = m.filing_uuid and ${LDA_LATEST}
            where m.bill_id = $1
           having count(*) > 0`
        : `select count(*)::int as n, max(e->>'start') as start, min(lob.jurisdiction_id) as j,
                  (array_agg(e->>'url' order by e->>'start' desc nulls last))[1] as url
             from core.lobby_org_bills lob cross join lateral jsonb_array_elements(lob.filings) e
            where lob.bill_id = $1 and e->>'key' = $2
           having count(*) > 0`,
      lda ? [x.id, lda, US_ID] : [x.id, y.id],
    ))[0];
    if (!r) return null;
    await nameStates(client, [r.j]);
    return {
      kind: "lobbyist_bill",
      label: `Named it on ${plural(r.n, countNouns(r.j, "report").one)}`,
      proof: r.url ? { label: `${y.label} report, ${placeWords(r.j, r.start)}`, href: r.url } : { label: "Its lobbying reports", href: y.href },
    };
  }

  if (y.kind === "agency" && isRulemaking(x)) {
    const r = (await rows<{ ok: boolean }>(
      client,
      "conn_direct_agency_rule",
      `select true as ok from core.rulemakings where id = $1 and agency_id = $2`,
      [x.id, y.id],
    ))[0];
    return r ? { kind: "agency_rule", label: "Filed it", proof: x.href.startsWith("/rules/filings/") ? { label: "Rule filing", href: x.href } : undefined } : null;
  }

  if (isRulemaking(x) && y.kind === "statute") {
    const r = (await rows<{ kind: string; id: string; num: string }>(
      client,
      "conn_direct_rule_statute",
      `select fs.kind, f.id, f.document_number as num
         from core.rule_filing_statutes fs
         join core.rule_filings f on f.id = fs.filing_id and f.rulemaking_id = $1
        where fs.statute_node_id = $2
        order by (fs.kind = 'authority') desc, f.filed_on desc nulls last
        limit 1`,
      [x.id, y.id],
    ))[0];
    if (!r) return null;
    return {
      kind: "rule_statute",
      label: r.kind === "authority" ? "Statutory authority for the rule" : "Law the rule carries out",
      proof: filingProof(r.id, r.num),
    };
  }

  if (isRulemaking(x) && isSection(y)) {
    const r = (await rows<{ action: string; id: string; num: string }>(
      client,
      "conn_direct_rule_section",
      `select fsec.action, f.id, f.document_number as num
         from core.rule_nodes n
         join core.rule_filing_sections fsec on fsec.code = n.code and fsec.cite = n.cite
         join core.rule_filings f on f.id = fsec.filing_id and f.rulemaking_id = $1
        where n.id = $2
        order by f.filed_on desc nulls last
        limit 1`,
      [x.id, y.id],
    ))[0];
    return r ? { kind: "rule_section", label: SECTION_ACTION[r.action] ?? "Names this section", proof: filingProof(r.id, r.num) } : null;
  }

  if (isSection(x) && y.kind === "statute") {
    const r = (await rows<{ kind: string }>(
      client,
      "conn_direct_section_statute",
      `select sr.kind
         from core.rule_nodes n
         join core.statute_nodes s on s.id = $2
         join core.rule_statute_refs sr on sr.code = n.code and sr.cite = n.cite
                                       and sr.statute_jurisdiction_id = s.jurisdiction_id and sr.statute_cite = s.cite
        where n.id = $1
        order by (sr.kind = 'authority') desc
        limit 1`,
      [x.id, y.id],
    ))[0];
    if (!r) return null;
    return {
      kind: "section_statute",
      label: r.kind === "authority" ? "Statutory authority for the section" : "Cited in the section",
      proof: { label: `${x.label} text`, href: x.href },
    };
  }

  if (x.kind === "organization" && y.kind === "lobbyist") {
    const r = (await rows<{ j: string; start: string }>(
      client,
      "conn_direct_org_lobbyist",
      `select jurisdiction_id as j, period_start::text as start
         from core.lobby_org_periods
        where org_id = $1 and filer_list @> jsonb_build_array(jsonb_build_object('key', $2::text))
        order by period_start desc
        limit 1`,
      [x.id, y.id],
    ))[0];
    return r ? { kind: "lobbyist_for", label: `Lobbied for it, ${placeWords(r.j, r.start)}`, proof: { label: "The organization's lobbying reports", href: x.href } } : null;
  }

  if (x.kind === "organization" && y.kind === "agency") {
    const r = (await rows<{ reports: number }>(
      client,
      "conn_direct_org_agency",
      `select sum((e->>'reports')::int)::int as reports
         from core.lobby_org_summaries s
         join core.agencies a on a.id = $2 and a.jurisdiction_id = $3
         cross join lateral jsonb_array_elements(s.agencies) e
        where s.org_id = $1 and e->>'j' = 'us' and core.agency_name_key(e->>'name') = a.normalized_name
       having count(*) > 0`,
      [x.id, y.id, US_ID],
    ))[0];
    return r ? { kind: "agency_lobbied", label: `Named in ${plural(r.reports, "federal lobbying report")}`, proof: { label: "The organization's lobbying reports", href: x.href } } : null;
  }
  return null;
}

// --- the picker's rules and agencies search --------------------------------------------------

export type RulePick = { kind: "rule" | "agency"; id: string; label: string; context: string };

/**
 * Rulemakings (through their filings' title trigram and search vector), code sections (by cite
 * prefix), and agencies (by name trigram, or by name prefix for two letters) for the explorer's
 * pickers. The global search does not hold rules yet (K-941 adds them), so the explorer asks here
 * as well.
 */
export async function searchRuleEntities(client: ClientBase, q: string): Promise<RulePick[]> {
  const text = q.trim().replace(/\s+/g, " ").slice(0, 100);
  if (text.length < 2) return [];
  const escaped = text.replace(/[\\%_]/g, (c) => `\\${c}`);
  // A substring needs a run of three letters or digits, or a trigram index has nothing to look up
  // and reads every entry. Shorter queries match the start of a name and whole words only.
  const substring = /[\p{L}\p{N}]{3}/u.test(text);
  const namePattern = substring ? `%${escaped}%` : `${escaped}%`;
  // Words for the search vector, letters and digits only: a word of three or more is a prefix
  // ("pub:*"); a shorter one must match a whole word, since a two-letter prefix matches too many
  // words for the index to be worth reading.
  const words = text.toLowerCase().split(/[^\p{L}\p{N}]+/u).filter(Boolean).slice(0, 8);
  let tsq = words.length ? words.map((w) => (w.length >= 3 ? `${w}:*` : w)).join(" & ") : null;
  if (tsq) {
    // A query of stopwords alone ("of") is empty and would match nothing; skip the read.
    const live = await rows<{ ok: boolean }>(client, "conn_pick_words", "select numnode(to_tsquery('english', $1)) > 0 as ok", [tsq]);
    if (!live[0]?.ok) tsq = null;
  }
  const out: RulePick[] = [];
  await rows(client, "conn_pick_timeout", "set local statement_timeout = '3s'", []);

  if (/\d/.test(text)) {
    const sections = await rows<SectionRow & { codeName: string }>(
      client,
      "conn_pick_sections",
      `select n.id as "nodeId", n.cite, n.heading, j.abbr, rc.name as "codeName"
         from core.rule_nodes n
         join core.rule_codes rc on rc.code = n.code
         join core.jurisdictions j on j.id = rc.jurisdiction_id
        where lower(n.cite) like $1 and n.removed_at is null and n.level = 'section'
        order by n.cite
        limit 4`,
      [`${text.toLowerCase().replace(/[\\%_]/g, (c) => `\\${c}`)}%`],
    );
    for (const s of sections) out.push({ kind: "rule", id: s.nodeId, label: s.cite, context: `${s.codeName}, code section` });
  }

  const rules = !substring && !tsq ? [] : await indexedRows<{ id: string; key: string; title: string | null; stateName: string }>(
    client,
    "conn_pick_rules",
    `with m as materialized (
       -- The matches first, through the title trigram and the search vector; then the newest.
       select rulemaking_id, published_on from core.rule_filings
        where (($1::text is not null and title ilike $1) or ($2::text is not null and search @@ to_tsquery('english', $2)))
        limit 400
     ), f as (
       select rulemaking_id from m where rulemaking_id is not null
        order by published_on desc nulls last
        limit 40
     )
     select distinct on (r.id) r.id, r.key, r.title, j.name as "stateName"
       from f join core.rulemakings r on r.id = f.rulemaking_id
       join core.jurisdictions j on j.id = r.jurisdiction_id
      order by r.id
      limit 4`,
    [substring ? namePattern : null, tsq],
  );
  for (const r of rules) out.push({ kind: "rule", id: r.id, label: `Rule ${r.key}${r.title ? ` ${cut(r.title, 60)}` : ""}`, context: `${r.stateName}, rulemaking` });

  const agencies = await rows<{ id: string; name: string; stateName: string }>(
    client,
    "conn_pick_agencies",
    `select a.id, a.name, j.name as "stateName"
       from core.agencies a join core.jurisdictions j on j.id = a.jurisdiction_id
      where ${substring ? "a.name ilike $1" : "lower(a.name) like $1"}
      order by length(a.name), a.name
      limit 4`,
    [substring ? namePattern : namePattern.toLowerCase()],
  );
  for (const a of agencies) out.push({ kind: "agency", id: a.id, label: agencyDisplayName(a.name), context: `${a.stateName}, agency` });
  return out;
}
