// The read-only MCP tools (decision 0157, point 4), including the free public data tools (K-730).
// Each one reads the tables the pages read,
// through lib/db: bill tools on a free call through the shared public cache (sharedRead) only,
// and on a paid call as the user (asUser); workspace tools through asUser and bindWorkspace, so
// row-level security and the workspace filter both apply (AGENTS.md rules 15 and 16). Every result
// carries `source` and `as_of`. Text from outside sources (bill text, action descriptions, event
// payloads) is returned only as data fields, never in a description (point 6).
import { policyDirections } from "@/lib/data/policyDirection";
import { OPEN_ITEMS } from "@/lib/data/openItems";
import type { ClientBase } from "pg";
import { asUser, bindWorkspace, NotFound, type TxOptions, type WorkspaceTx } from "@/lib/db";
import { billTag, personTag, voteTag } from "@/lib/cache";
import {
  BILL_PATH_SQL,
  billSearchSql,
  billSponsors,
  committeeById,
  pastHearings,
  runAsOfSql,
  upcomingHearings,
  type HearingRow,
} from "@/lib/data/public";
import { billDetail } from "@/lib/data/bills";
import { billVersions } from "@/lib/data/versions";
import { DEFAULT_TIME_ZONE } from "@/lib/format";
import { dashboard, CONGRESS_PANELS, STATE_PANELS, type PanelName } from "@/lib/data/dashboards";
import { scopeWeeks } from "@/lib/data/dashboardWeeks";
import { directoryPage, legislatures, searchQuery as directorySearch, type DirectoryQuery } from "@/lib/data/directory";
import { committeesFor, countSponsoredBills, memberById, recentVotes, sponsoredBills } from "@/lib/data/people";
import { voteRecord } from "@/lib/data/voteRecord";
import {
  insights as workspaceInsights,
  PANELS as WORKSPACE_PANELS,
  pipelineTrends,
  TREND_DAYS,
  TREND_SIDES,
  type InsightPanel,
  type Insights,
  type TrendSide,
} from "@/lib/data/insights";
import { BILL_TYPE_GROUPS, isBillTypeGroup, type BillTypeGroup } from "@/lib/map/billTypes";
import { BILL_TYPES, billTypeSlug } from "@/lib/bill-filters";
import { PIP_STAGES, isStage } from "@/lib/stages";
import { sitting } from "@/lib/data/roles";
import {
  billLookupBounded,
  compareVotes,
  countBillTotal,
  countBills,
  findBills,
  findLobbying,
  type LobbyRow,
  LOOKUP_GROUPS_CAP,
  LOOKUP_TOTAL_CAP,
  peopleByIds,
  voteSession,
  type BillCursor,
  type BillGroup,
  type BillLookupFilters,
} from "@/lib/data/lookups";
import {
  INSIGHT_PLANS,
  TEXT_CAP,
  WORKSPACE_PLANS,
  insightPlanError,
  isPaid,
  planError,
  type Tier,
  type ToolName,
} from "./tiers";
import {
  findAgencies,
  findOrganizations,
  findRules,
  getAgency,
  getOrganization,
  getRule,
  RULES_CAP,
} from "./ruleTools";
import { casedOrgs } from "@/lib/nameCase";

type KeyPart = string | number | boolean | null | undefined;

/** A shared, cached read of public data, the same for every reader (lib/cache.ts sharedRead). */
export type SharedRead = <T>(
  key: readonly KeyPart[],
  read: (client: ClientBase) => Promise<T>,
  options?: { tags?: readonly string[] },
) => Promise<T>;

export type ToolContext = {
  userId: string;
  tier: Tier;
  /** The site's origin, for Kestrel links in results and errors. */
  origin: string;
  shared: SharedRead;
  /** Tests run every transaction on one connection, like a pooled Hyperdrive connection. */
  tx?: TxOptions;
  /** Set by a free bill tool: true when the shared cache answered without a database read. */
  cached: boolean | null;
  /**
   * K-735: the assistant may read a client guest's own client rows through the same workspace
   * tools, because bindWorkspace and row-level security already scope that guest to their client.
   * MCP never sets it, so an MCP guest is still refused (decision 0157).
   */
  guestRead?: boolean;
};

/** An error the assistant should show the user: a plan, a cap, a guest, or a bad argument. */
export class ToolError extends Error {}

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** The search tool that returns the id a refused argument needs, or the plain fallback (K-797). */
function searchToolFor(name: string): string {
  return name === "bill_id" ? "search_bills" : name === "person_id" ? "search_people" : name === "list_id" ? "list_workspaces" : "a search tool";
}

function uuidArg(args: Record<string, unknown>, name: string, required = true): string | null {
  const v = args[name];
  if (v === undefined || v === null || v === "") {
    if (required) throw new ToolError(`${name} is required.`);
    return null;
  }
  if (typeof v !== "string" || !UUID.test(v)) {
    throw new ToolError(
      name === "list_id"
        ? "list_id must be the id list_workspaces returned, not a list's name. Call list_workspaces first, then use the list_id it returns."
        : `${name} must be the id a Kestrel tool returned, not a name or a number. Call ${searchToolFor(name)} with the bill number or name first, then use the id it returns.`,
    );
  }
  return v.toLowerCase();
}

function intArg(args: Record<string, unknown>, name: string, fallback: number, min: number, max: number): number {
  const v = args[name];
  if (v === undefined || v === null) return fallback;
  const n = typeof v === "number" ? v : Number(v);
  if (!Number.isInteger(n)) throw new ToolError(`${name} must be a whole number.`);
  return Math.min(max, Math.max(min, n));
}

function stringArg(args: Record<string, unknown>, name: string, required = false): string | null {
  const v = args[name];
  if (v === undefined || v === null || v === "") {
    if (required) throw new ToolError(`${name} is required.`);
    return null;
  }
  if (typeof v !== "string") throw new ToolError(`${name} must be text.`);
  return v;
}

const DATE = /^\d{4}-\d{2}-\d{2}$/;

/** A legislative date, YYYY-MM-DD, or null. */
function dateArg(args: Record<string, unknown>, name: string): string | null {
  const v = stringArg(args, name);
  if (v === null) return null;
  const s = v.trim();
  if (!DATE.test(s) || Number.isNaN(Date.parse(`${s}T00:00:00Z`))) {
    throw new ToolError(`${name} must be a date, such as 2027-02-01.`);
  }
  return s;
}

/** A two-letter legislature code, lower case, or null. */
function stateArg(args: Record<string, unknown>, name = "state"): string | null {
  const v = stringArg(args, name);
  if (v === null) return null;
  const s = v.trim().toLowerCase();
  if (!/^[a-z]{2}$/.test(s)) throw new ToolError(`${name} must be a two-letter code, such as wa.`);
  return s;
}

/** A required two-letter legislature code, lower case. */
function scopeArg(args: Record<string, unknown>, name = "scope"): string {
  const s = stateArg(args, name);
  if (!s) throw new ToolError(`${name} is required.`);
  return s;
}

function chamberArg(args: Record<string, unknown>): "lower" | "upper" | null {
  const v = stringArg(args, "chamber");
  if (v === null) return null;
  const s = v.trim().toLowerCase();
  if (s !== "lower" && s !== "upper") throw new ToolError("chamber must be lower or upper.");
  return s;
}

/** A district map key, such as wa-lower or us-lower-wa, lower case. */
function mapArg(args: Record<string, unknown>): string {
  const v = stringArg(args, "map", true)!.trim().toLowerCase();
  if (!/^[a-z0-9-]{1,40}$/.test(v)) throw new ToolError("map must be a district map key, such as wa-lower.");
  return v;
}

/** A district's code or id. */
function districtArg(args: Record<string, unknown>): string {
  const v = stringArg(args, "district", true)!.trim();
  if (!UUID.test(v) && !/^[A-Za-z0-9-]{1,20}$/.test(v)) {
    throw new ToolError("district must be a district code or id.");
  }
  return v;
}

function typeArg(args: Record<string, unknown>): BillTypeGroup {
  const v = stringArg(args, "type");
  if (v === null) return "all";
  const s = v.trim().toLowerCase();
  if (!isBillTypeGroup(s)) throw new ToolError("type must be one of the dashboard bill types.");
  return s;
}

const PANEL_NAMES: readonly string[] = [...new Set([...STATE_PANELS, ...CONGRESS_PANELS])];

function panelArg(args: Record<string, unknown>): PanelName | null {
  const v = stringArg(args, "panel");
  if (v === null) return null;
  const s = v.trim().toLowerCase();
  if (!PANEL_NAMES.includes(s)) throw new ToolError("panel must name a dashboard panel.");
  return s as PanelName;
}

function workspacePanelArg(args: Record<string, unknown>): InsightPanel | null {
  const v = stringArg(args, "panel");
  if (v === null) return null;
  const s = v.trim().toLowerCase();
  if (!(WORKSPACE_PANELS as readonly string[]).includes(s)) throw new ToolError("panel must name a workspace dashboard panel.");
  return s as InsightPanel;
}

function trendSideArg(args: Record<string, unknown>): TrendSide {
  const v = stringArg(args, "side");
  if (v === null) return "all";
  const s = v.trim().toLowerCase();
  if (!(TREND_SIDES as readonly string[]).includes(s)) throw new ToolError("side must be all, support, or oppose.");
  return s as TrendSide;
}

/**
 * Read public data for a tool. Free: the shared cache only, keyed by tool and arguments, so a
 * popular record costs one database read per cache window. Paid: a read-only transaction as the user.
 */
async function readBills<T>(
  ctx: ToolContext,
  key: readonly KeyPart[],
  tags: readonly string[],
  read: (client: ClientBase) => Promise<T>,
): Promise<T> {
  if (!isPaid(ctx.tier)) {
    let missed = false;
    const value = await ctx.shared(["mcp", ...key], (client) => {
      missed = true;
      return read(client);
    }, { tags });
    ctx.cached = !missed;
    return value;
  }
  return asUser(ctx.userId, (_db, client) => read(client), { ...ctx.tx, readOnly: true });
}

/**
 * When Kestrel last read a row's source: the latest successful run of the adapter that last wrote
 * it, as the bill pages show it (lib/data/bills.ts billDetail). The web role reads ingest.runs and
 * not ingest.raw_objects, so the official link comes from core (a version's url) or the Kestrel
 * page, which links the official record.
 */
// The run is read first, then its adapter's newest runs through runAsOfSql: joined in one
// subquery, the planner read every run of ingest.runs for each bill (K-430, decision 0500).
const runAsOf = (alias: string) =>
  `(select ${runAsOfSql("r.adapter", "r.jurisdiction_id")} from ingest.runs r where r.id = ${alias}.last_run_id)`;

const iso = (d: Date | string | null | undefined): string | null =>
  d ? (d instanceof Date ? d.toISOString() : new Date(d).toISOString()) : null;

function latest(dates: (Date | string | null | undefined)[]): string | null {
  const times = dates.filter(Boolean).map((d) => new Date(d as Date).getTime());
  return times.length ? new Date(Math.max(...times)).toISOString() : null;
}

/** Today's legislative date, YYYY-MM-DD, in the workspace's zone (Kestrel's default zone). */
function todayInZone(timeZone = DEFAULT_TIME_ZONE): string {
  return new Intl.DateTimeFormat("en-CA", {
    timeZone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(new Date());
}

/** The first day of a window that ends today and holds `days` calendar days. */
function windowStart(days: number): string {
  const d = new Date(`${todayInZone()}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() - (days - 1));
  return d.toISOString().slice(0, 10);
}

const POSITION_LABEL: Record<string, string> = {
  aye: "Aye",
  nay: "Nay",
  absent: "Absent",
  excused: "Excused",
  not_voting: "Not voting",
  present: "Present",
  other: "Other",
};

export const positionLabel = (p: string) => POSITION_LABEL[p] ?? p.replace(/_/g, " ").replace(/^./, (c) => c.toUpperCase());

/**
 * The spellings sources use for a reported count, as the position each one means. Stored counts
 * keep the source's own keys (most say yes and no, some yea), so they are read the way
 * lib/votes.ts reportedTally reads them (K-447).
 */
const COUNT_KEY: Record<string, string> = { yes: "aye", yea: "aye", no: "nay", "not voting": "not_voting" };

/** Reported counts with their keys as the site prints them: Aye and Nay, never Yes and No. */
export function counts(reported: Record<string, unknown> | null): Record<string, number> {
  const out: Record<string, number> = {};
  for (const [k, v] of Object.entries(reported ?? {})) {
    if (typeof v !== "number") continue;
    const key = positionLabel(COUNT_KEY[k.toLowerCase()] ?? k.toLowerCase());
    // The first spelling wins, as in reportedTally; no stored vote has two (checked 2026-12-04).
    if (!(key in out)) out[key] = v;
  }
  return out;
}

// ---------------------------------------------------------------------------------------------
// Bill tools

const SEARCH_CAP = 25;

async function searchBills(ctx: ToolContext, args: Record<string, unknown>) {
  const query = stringArg(args, "query", true)!.trim().slice(0, 200);
  if (!query) throw new ToolError("query is required.");
  const state = stringArg(args, "state")?.trim().toLowerCase() ?? null;
  if (state !== null && !/^[a-z]{2}$/.test(state)) throw new ToolError("state must be a two-letter code, such as wa.");
  const limit = intArg(args, "limit", 10, 1, SEARCH_CAP);
  const rows = await readBills(ctx, ["search_bills", query, state, limit], [], async (client) => {
    const params: unknown[] = [];
    const match = billSearchSql(query, state, params);
    let where = `b.removed_at is null and ${match}`;
    if (state) {
      params.push(state);
      where += ` and j.abbr = $${params.length}`;
    }
    params.push(limit);
    return (
      await client.query<{
        id: string; identifier: string; title: string; state: string; jurisdiction: string; session: string;
        stage: string; lastActionOn: string | null; lastAction: string | null; path: string;
        fetchedAt: Date | null; changedAt: Date;
      }>(
        `select b.id, b.identifier, coalesce(b.short_title, b.title) as title, j.abbr as state,
                j.name as jurisdiction, s.name as session, b.stage, b.last_action_on as "lastActionOn",
                (select a.description from core.bill_actions a where a.bill_id = b.id and a.removed_at is null
                    and a.acted_on <= b.last_action_on order by a.acted_on desc, a.ordinal desc limit 1) as "lastAction",
                ${BILL_PATH_SQL} as path, ${runAsOf("b")} as "fetchedAt", b.changed_at as "changedAt"
           from core.bills b
           join core.jurisdictions j on j.id = b.jurisdiction_id
           join core.sessions s on s.id = b.session_id
          where ${where}
          order by b.last_action_on desc nulls last, b.id
          limit $${params.length}`,
        params,
      )
    ).rows;
  });
  const q = new URLSearchParams({ q: query });
  if (state) q.set("state", state);
  return {
    source: `${ctx.origin}/bills?${q}`,
    as_of: latest(rows.map((r) => r.fetchedAt ?? r.changedAt)) ?? new Date().toISOString(),
    cap: SEARCH_CAP,
    bills: rows.map((r) => ({
      bill_id: r.id,
      identifier: r.identifier,
      title: r.title,
      state: r.state,
      jurisdiction: r.jurisdiction,
      session: r.session,
      stage: r.stage,
      last_action_on: r.lastActionOn,
      last_action: r.lastAction,
      url: `${ctx.origin}${r.path}`,
      source: `${ctx.origin}${r.path}`,
      as_of: iso(r.fetchedAt ?? r.changedAt),
    })),
  };
}

const ACTION_CAP = 50;

async function getBill(ctx: ToolContext, args: Record<string, unknown>) {
  const billId = uuidArg(args, "bill_id")!;
  const bill = await readBills(ctx, ["get_bill", billId], [billTag(billId)], async (client) => {
    const detail = await billDetail({ client }, billId);
    if (!detail) return null;
    const head = (
      await client.query<{ path: string; changedAt: Date }>(
        `select ${BILL_PATH_SQL} as path, b.changed_at as "changedAt"
           from core.bills b join core.jurisdictions j on j.id = b.jurisdiction_id
           join core.sessions s on s.id = b.session_id where b.id = $1`,
        [billId],
      )
    ).rows[0]!;
    const sponsors = await billSponsors(client, billId);
    const actions = (
      await client.query<{ actedOn: string; chamber: string | null; description: string }>(
        `select a.acted_on as "actedOn", ch.name as chamber, a.description
           from core.bill_actions a left join core.chambers ch on ch.id = a.chamber_id
          where a.bill_id = $1 and a.removed_at is null
          order by a.acted_on desc, a.ordinal desc limit $2`,
        [billId, ACTION_CAP],
      )
    ).rows;
    const versions = await billVersions({ client }, billId);
    const votes = (
      await client.query<{
        id: string; votedOn: string; chamber: string; committee: string | null; motion: string;
        result: string | null; reported: Record<string, unknown>;
      }>(
        `select v.id, v.voted_on as "votedOn", ch.name as chamber, cm.name as committee, v.motion, v.result,
                v.reported_counts as reported
           from core.votes v join core.chambers ch on ch.id = v.chamber_id
           left join core.committees cm on cm.id = v.committee_id
          where v.bill_id = $1 and v.removed_at is null and v.replaced_by is null and v.record_kind = 'roll_call'
          order by v.voted_on desc, v.voted_at desc nulls last, v.day_seq desc nulls last, v.id desc limit 50`,
        [billId],
      )
    ).rows;
    const policy = (await policyDirections(client, [billId])).get(billId);
    return { detail, head, sponsors, actions, versions, votes, policy };
  });
  if (!bill) throw new ToolError("No bill has that id.");
  const { detail, head, sponsors, actions, versions, votes } = bill;
  return {
    source: `${ctx.origin}${head.path}`,
    as_of: iso(detail.asOf ?? head.changedAt),
    adapter: detail.adapter,
    // Only when a reading exists, so get_bill is unchanged until paid summaries run (decision 0764).
    ...(bill.policy ? { policy_direction: bill.policy } : {}),
    bill_id: detail.id,
    identifier: detail.identifier,
    title: detail.title,
    short_title: detail.shortTitle,
    description: detail.description,
    state: detail.abbr,
    jurisdiction: detail.jurisdictionName,
    session: detail.sessionName,
    stage: detail.stage,
    introduced_on: detail.introducedOn,
    last_action_on: detail.lastActionOn,
    url: `${ctx.origin}${head.path}`,
    sponsors: sponsors.map((s) => ({ name: s.name, party: s.party, district: s.district, kind: s.kind })),
    actions_cap: ACTION_CAP,
    actions: actions.map((a) => ({ acted_on: a.actedOn, chamber: a.chamber, description: a.description })),
    versions: versions.map((v) => ({
      version_id: v.id,
      label: v.label,
      date: v.versionDate,
      url: v.url,
      has_text: v.hasText,
    })),
    roll_calls: votes.map((v) => ({
      vote_id: v.id,
      voted_on: v.votedOn,
      chamber: v.chamber,
      committee: v.committee,
      motion: v.motion,
      result: v.result,
      counts: counts(v.reported),
    })),
  };
}

async function getBillText(ctx: ToolContext, args: Record<string, unknown>) {
  const billId = uuidArg(args, "bill_id")!;
  const versionArg = uuidArg(args, "version_id", false);
  const cap = TEXT_CAP[isPaid(ctx.tier) ? "paid" : "free"];
  const start = intArg(args, "start", 0, 0, 50_000_000);
  const length = intArg(args, "max_chars", cap, 1, cap);
  const got = await readBills(ctx, ["get_bill_text", billId, versionArg, start, length], [billTag(billId)], async (client) => {
    const version = (
      await client.query<{ id: string; label: string; url: string; fetchedAt: Date | null; total: number | null }>(
        `select v.id, v.version_label as label, v.url, ${runAsOf("v")} as "fetchedAt",
                (select max(x.char_end) from core.bill_version_sections x where x.version_id = v.id) as total
           from core.bill_versions v
          where v.bill_id = $1 and v.removed_at is null
            and ($2::uuid is null or v.id = $2::uuid)
            and ($2::uuid is not null or exists (select 1 from core.bill_version_sections x where x.version_id = v.id))
          order by v.ordinal desc limit 1`,
        [billId, versionArg],
      )
    ).rows[0];
    if (!version) return null;
    // A page that starts in a gap no section holds (a third of versions open with one, the printed
    // title block; 1,609 with more than 20,000 characters) starts at the next section instead, so
    // an assistant never pages through empty text (K-457). Nothing stored is skipped.
    const next = (
      await client.query<{ at: number | null }>(
        `select min(char_start) as at from core.bill_version_sections where version_id = $1 and char_end > $2`,
        [version.id, start],
      )
    ).rows[0]?.at;
    const from = Math.max(start, next ?? start);
    const sections = (
      await client.query<{ heading: string; body: string; charStart: number; charEnd: number }>(
        `select heading, body, char_start as "charStart", char_end as "charEnd"
           from core.bill_version_sections
          where version_id = $1 and char_end > $2 and char_start < $3
          order by char_start`,
        [version.id, from, from + length],
      )
    ).rows;
    return { version, sections, from };
  });
  if (!got) throw new ToolError(versionArg ? "That version is not on this bill." : "No text is stored for this bill yet.");
  const { version, sections, from } = got;
  const total = version.total ?? 0;
  const end = Math.min(total, from + length);
  const text = sliceText(sections, from, end);
  return {
    source: version.url,
    as_of: iso(version.fetchedAt) ?? new Date().toISOString(),
    bill_id: billId,
    version_id: version.id,
    version_label: version.label,
    cap,
    start: from,
    end,
    total_chars: total,
    next_start: end < total ? end : null,
    sections: sections.map((s) => s.heading),
    text,
  };
}

/**
 * The clean text in [start, end), read by its own character offsets (char_start and char_end), so
 * a page continues exactly where the last one stopped. A section body may drop the newline at the
 * end of its range; a gap up to the next section, or to the end, reads as newlines, at most two
 * (a blank line). The text before a version's first section (its printed title block, which
 * no section holds) is a gap of hundreds of characters in a third of versions: it reads as
 * nothing at the very start, not as a screen of empty lines (K-454).
 */
export function sliceText(sections: readonly { charStart: number; charEnd: number; body: string }[], start: number, end: number): string {
  let text = "";
  let pos = start;
  const gap = (n: number) => (text === "" && start === 0 ? "" : "\n".repeat(Math.min(n, 2)));
  for (const s of sections) {
    if (pos >= end) break;
    const from = Math.min(Math.max(s.charStart, pos), end);
    if (from > pos) text += gap(from - pos);
    pos = from;
    const bodyEnd = Math.min(s.charStart + s.body.length, s.charEnd, end);
    if (pos < bodyEnd) {
      text += s.body.slice(pos - s.charStart, bodyEnd - s.charStart);
      pos = bodyEnd;
    }
  }
  if (pos < end) text += gap(end - pos);
  return text;
}

async function getVote(ctx: ToolContext, args: Record<string, unknown>) {
  const voteId = uuidArg(args, "vote_id")!;
  const got = await readBills(ctx, ["get_vote", voteId], [voteTag(voteId)], async (client) => {
    const vote = (
      await client.query<{
        id: string; billId: string | null; identifier: string | null; votedOn: string; chamber: string;
        committee: string | null; motion: string; result: string | null; recordKind: string;
        reported: Record<string, unknown>; fetchedAt: Date | null;
      }>(
        `select v.id, v.bill_id as "billId", b.identifier, v.voted_on as "votedOn", ch.name as chamber,
                cm.name as committee, v.motion, v.result, v.record_kind as "recordKind",
                v.reported_counts as reported, ${runAsOf("v")} as "fetchedAt"
           from core.votes v
           join core.chambers ch on ch.id = v.chamber_id
           left join core.committees cm on cm.id = v.committee_id
           left join core.bills b on b.id = v.bill_id
          where v.id = $1 and v.removed_at is null`,
        [voteId],
      )
    ).rows[0];
    if (!vote) return null;
    const casts = (
      await client.query<{ name: string; party: string | null; district: string | null; position: string }>(
        `select coalesce(p.full_name, c.name_raw) as name, c.party_at_vote as party,
                c.district_at_vote as district, c.position
           from core.vote_casts c left join core.people p on p.id = c.person_id
          where c.vote_id = $1 order by coalesce(p.sort_name, c.name_raw)`,
        [voteId],
      )
    ).rows;
    return { vote, casts };
  });
  if (!got) throw new ToolError("No vote has that id.");
  const { vote, casts } = got;
  return {
    source: `${ctx.origin}/votes/${vote.id}`,
    as_of: iso(vote.fetchedAt) ?? new Date().toISOString(),
    vote_id: vote.id,
    bill_id: vote.billId,
    identifier: vote.identifier,
    voted_on: vote.votedOn,
    chamber: vote.chamber,
    committee: vote.committee,
    motion: vote.motion,
    result: vote.result,
    record_kind: vote.recordKind,
    counts: counts(vote.reported),
    url: `${ctx.origin}/votes/${vote.id}`,
    members: casts.map((c) => ({ name: c.name, party: c.party, district: c.district, position: positionLabel(c.position) })),
  };
}

// ---------------------------------------------------------------------------------------------
// Public data tools (free): people, committees, hearings, dashboards, trends, districts, and the
// saved answers Kestrel keeps. Free calls read through the shared cache, paid calls as the user,
// exactly like the bill tools.

/** One hearing as a tool result: the agenda's bills are untrusted data, never words in an error. */
function hearingOut(origin: string, h: HearingRow) {
  return {
    hearing_id: h.id,
    day: h.day,
    time: h.time,
    starts_at: iso(h.startsAt),
    kind: h.kind ?? null,
    committee_id: h.committeeId,
    committee: h.committeeName,
    chamber: h.chamberName,
    location: h.location,
    status: h.status,
    agenda_url: h.agendaUrl,
    state: h.abbr,
    url: `${origin}/hearings`,
    items: h.items.map((item) => ({
      bill_id: item.billId,
      identifier: item.identifier,
      title: item.title,
      kind: item.kind,
      description: item.description,
      url: item.path ? `${origin}${item.path}` : null,
    })),
  };
}

type FigureRecord = { id: string; value: number; bills: number };

/** A stored figure map, with its numbers as numbers (the dashboard job writes JSON). */
function figuresOf(value: unknown): Record<string, FigureRecord> {
  const out: Record<string, FigureRecord> = {};
  if (!value || typeof value !== "object") return out;
  for (const [key, raw] of Object.entries(value as Record<string, unknown>)) {
    if (!raw || typeof raw !== "object") continue;
    const f = raw as Record<string, unknown>;
    out[key] = { id: String(f.id ?? ""), value: Number(f.value ?? 0), bills: Number(f.bills ?? 0) };
  }
  return out;
}

const SEARCH_PEOPLE_CAP = 25;

async function searchPeople(ctx: ToolContext, args: Record<string, unknown>) {
  const raw = stringArg(args, "query", true)!.trim().slice(0, 200);
  const query = directorySearch(raw);
  if (!query) throw new ToolError("query is required.");
  const state = stateArg(args);
  const chamber = chamberArg(args);
  const limit = intArg(args, "limit", 10, 1, SEARCH_PEOPLE_CAP);
  // A name with no state or chamber: the directory page reads every legislature and runs past the
  // 2 s statement timeout, so the name index answers instead (K-807). Sitting members come first;
  // former members show only when no sitting member matches.
  if (!state && !chamber && !/\d/.test(raw)) {
    const found = await findPeople(ctx, { query: raw, limit: SEARCH_PEOPLE_CAP });
    const sitting = found.people.filter((p) => p.current);
    const people = (sitting.length ? sitting : found.people).slice(0, limit);
    // The same keys, in the same order, as the directory path below (test/k735-routes.test.ts).
    return { source: `${ctx.origin}/people?${new URLSearchParams({ q: query })}`, as_of: found.as_of, cap: SEARCH_PEOPLE_CAP, total: people.length, people };
  }
  const filter: DirectoryQuery = {
    leg: state ? [state] : [],
    chamber: chamber ?? "all",
    party: "all",
    status: "current",
    committee: [],
    sort: "name",
    q: query,
    page: 1,
  };
  // The page's own key (people/(index)/page.tsx), so the tool and the page share one cache entry.
  const all = await ctx.shared(["directory-legislatures"], (client) => legislatures(client));
  const page = await readBills(ctx, ["search_people", query, state, chamber, limit], [], (client) =>
    directoryPage(client, filter, limit, all),
  );
  const params = new URLSearchParams({ q: query });
  if (state) params.set("leg", state);
  if (chamber) params.set("chamber", chamber);
  return {
    source: `${ctx.origin}/people?${params}`,
    as_of: latest([page.activityAsOf, ...page.sources.map((s) => s.asOf)]) ?? new Date().toISOString(),
    cap: SEARCH_PEOPLE_CAP,
    total: page.total,
    people: page.rows.map((r) => ({
      person_id: r.personId,
      name: r.name,
      party: r.party,
      chamber: r.chamberName,
      state: r.abbr,
      legislature: r.legislature,
      district: r.district,
      title: r.title,
      current: r.current,
      url: `${ctx.origin}/people/${r.personId}`,
    })),
  };
}

const PERSON_BILLS_CAP = 25;
const PERSON_VOTES_CAP = 20;

async function getPerson(ctx: ToolContext, args: Record<string, unknown>) {
  const personId = uuidArg(args, "person_id")!;
  const got = await readBills(ctx, ["get_person", personId], [personTag(personId)], async (client) => {
    const person = await memberById(client, personId);
    if (!person) return null;
    const committees = (await committeesFor(client, [personId])).get(personId) ?? [];
    const bills = await sponsoredBills(client, personId, PERSON_BILLS_CAP);
    const billTotal = await countSponsoredBills(client, personId);
    const votes = await recentVotes(client, [personId], PERSON_VOTES_CAP);
    return { person, committees, bills, billTotal, votes };
  });
  if (!got) throw new ToolError("No person has that id.");
  const { person, committees, bills, billTotal, votes } = got;
  return {
    source: `${ctx.origin}/people/${personId}`,
    as_of: iso(person.asOf) ?? new Date().toISOString(),
    person_id: person.personId,
    name: person.name,
    party: person.party,
    chamber: person.chamberName,
    state: person.jurisdictionAbbr ?? null,
    jurisdiction: person.jurisdictionName ?? null,
    district: person.district,
    seat: person.seatLabel,
    title: person.title,
    since: person.since,
    current: person.current,
    upcoming: person.upcoming,
    end_date: person.endDate,
    image_url: person.imageUrl,
    contact: person.contact,
    links: person.links,
    url: `${ctx.origin}/people/${personId}`,
    committees: committees.map((c) => ({
      committee_id: c.committeeId,
      name: c.name,
      role: c.role,
      chamber: c.chamberName,
      url: `${ctx.origin}/committees/${c.committeeId}`,
    })),
    cap: { bills: PERSON_BILLS_CAP, votes: PERSON_VOTES_CAP },
    bills_cap: PERSON_BILLS_CAP,
    bills_total: billTotal,
    bills: bills.map((b) => ({
      bill_id: b.billId,
      identifier: b.identifier,
      title: b.title,
      stage: b.stage,
      last_action_on: b.lastActionOn,
      state: b.abbr,
      url: `${ctx.origin}${b.path}`,
    })),
    votes_cap: PERSON_VOTES_CAP,
    votes: votes.map((v) => ({
      vote_id: v.voteId,
      voted_on: v.votedOn,
      motion: v.motion,
      position: positionLabel(v.position),
      result: v.result,
      bill_id: v.billId,
      identifier: v.billIdentifier,
      url: `${ctx.origin}/votes/${v.voteId}`,
      bill_url: v.billPath ? `${ctx.origin}${v.billPath}` : null,
    })),
  };
}

const PERSON_VOTES_PAGE_CAP = 100;

async function getPersonVotes(ctx: ToolContext, args: Record<string, unknown>) {
  const personId = uuidArg(args, "person_id")!;
  const session = uuidArg(args, "session", false);
  const cursor = uuidArg(args, "cursor", false);
  const limit = intArg(args, "limit", 40, 1, PERSON_VOTES_PAGE_CAP);
  const got = await readBills(
    ctx,
    ["get_person_votes", personId, session, cursor, limit],
    [personTag(personId)],
    async (client) => {
      const exists = (
        await client.query<{ ok: boolean }>("select exists (select 1 from core.people p where p.id = $1) as ok", [personId])
      ).rows[0]?.ok;
      if (!exists) return null;
      return voteRecord(client, personId, { session, filter: "all", q: "", before: cursor }, limit);
    },
  );
  if (!got) throw new ToolError("No person has that id.");
  return {
    source: `${ctx.origin}/people/${personId}`,
    as_of: latest(got.sources.map((s) => s.asOf)) ?? new Date().toISOString(),
    person_id: personId,
    session: got.session,
    sessions: got.sessions,
    stats: got.stats,
    cap: PERSON_VOTES_PAGE_CAP,
    more: got.more,
    cursor: got.older,
    votes: got.rows.map((r) => ({
      vote_id: r.voteId,
      voted_on: r.votedOn,
      motion: r.motion,
      result: r.result,
      position: positionLabel(r.position),
      counts: counts({ aye: r.aye, nay: r.nay }),
      bill_identifier: r.billIdentifier,
      bill_title: r.billTitle,
      url: `${ctx.origin}/votes/${r.voteId}`,
      bill_url: r.billPath ? `${ctx.origin}${r.billPath}` : null,
    })),
  };
}

const COMMITTEE_HEARINGS_CAP = 25;

/**
 * Legislators by name across every legislature, for the assistant (K-807). search_people with no
 * state reads the whole directory page and runs past the 2 s statement timeout; this is the global
 * search's name lookup (pg_trgm), returned in search_people's shape. Not an MCP tool.
 */
export async function findPeople(ctx: ToolContext, args: Record<string, unknown>) {
  const query = stringArg(args, "query", true)!.trim().replace(/\s+/g, " ").slice(0, 120);
  if (!query) throw new ToolError("query is required.");
  const limit = intArg(args, "limit", 10, 1, SEARCH_PEOPLE_CAP);
  const like = `%${query.replace(/[%_\\]/g, (m) => `\\${m}`)}%`;
  const rows = await readBills(ctx, ["find_people", query, limit], [], async (client) => {
    const cond = query.length >= 3 ? "p.full_name ilike $2 or $1 <% p.full_name" : "p.full_name ilike $2";
    const { rows: found } = await client.query<{
      id: string; name: string; party: string | null; chamber: string | null; abbr: string | null;
      legislature: string | null; district: string | null; title: string | null; current: boolean | null;
    }>(
      `with matched as (
         select p.id, p.full_name, p.sort_name from core.people p
          where ${cond}
          order by p.full_name ilike $2 desc, word_similarity($1, p.full_name) desc, p.sort_name
          limit 40
       )
       select p.id, p.full_name as name, r.party, r.chamber, r.abbr, r.legislature, r.district, r.title, r.current
         from matched p
         left join lateral (
           select pr.party, ch.name as chamber, j.abbr, j.name as legislature, d.code as district,
                  ch.member_title as title, ${sitting("pr", "j.timezone")} as current
             from core.person_roles pr
             join core.chambers ch on ch.id = pr.chamber_id
             join core.jurisdictions j on j.id = ch.jurisdiction_id
             left join core.districts d on d.id = pr.district_id
            where pr.person_id = p.id
            order by ${sitting("pr", "j.timezone")} desc, pr.start_date desc
            limit 1) r on true
        order by p.full_name ilike $2 desc, word_similarity($1, p.full_name) desc, r.current desc nulls last, p.sort_name
        limit $3`,
      [query, like, limit],
    );
    return found;
  });
  return {
    source: `${ctx.origin}/search?q=${encodeURIComponent(query)}`,
    as_of: new Date().toISOString(),
    total: rows.length,
    people: rows.map((r) => ({
      person_id: r.id, name: r.name, party: r.party, chamber: r.chamber, state: r.abbr?.toUpperCase() ?? null,
      legislature: r.legislature, district: r.district, title: r.title, current: r.current === true,
      url: `${ctx.origin}/people/${r.id}`,
    })),
  };
}

/**
 * Committees by name, for the assistant's committee lookup (K-807). Not an MCP tool: the assistant
 * resolves a committee named in place of an id with it, the way K-803 resolves bills and people.
 * "House Finance" reads as the Finance committee of the lower chamber.
 */
export async function findCommittees(ctx: ToolContext, args: Record<string, unknown>) {
  let name = stringArg(args, "query", true)!.trim().replace(/\s+/g, " ").slice(0, 120);
  const state = stateArg(args);
  let chamber: string | null = null;
  const lead = /^(house|assembly|senate)\b\s*/i.exec(name);
  if (lead) { chamber = lead[1]!.toLowerCase() === "senate" ? "upper" : "lower"; name = name.slice(lead[0].length); }
  name = name.replace(/\bcommittee\b|\bcommittee on\b|^on\s+/gi, " ").replace(/\s+/g, " ").trim();
  if (!name) throw new ToolError("query must name a committee.");
  const rows = await readBills(ctx, ["find_committees", name, state, chamber], [], async (client) => {
    const { rows: found } = await client.query<{ id: string; name: string; chamber: string | null; abbr: string; active: boolean }>(
      `select c.id, c.name, ch.name as chamber, j.abbr, c.active
         from core.committees c
         join core.jurisdictions j on j.id = c.jurisdiction_id
         left join core.chambers ch on ch.id = c.chamber_id
        where (c.name ilike $1 or $2 <% c.name)
          and ($3::text is null or j.abbr = $3)
          and ($4::text is null or ch.kind = $4)
        order by c.active desc, c.name ilike $5 desc, word_similarity($2, c.name) desc, c.name
        limit 10`,
      [`%${name.replace(/[%_\\]/g, (m) => `\\${m}`)}%`, name, state, chamber, name],
    );
    return found;
  });
  return {
    committees: rows.map((r) => ({
      committee_id: r.id, name: r.name, chamber: r.chamber, state: r.abbr.toUpperCase(), active: r.active,
    })),
  };
}

async function getCommittee(ctx: ToolContext, args: Record<string, unknown>) {
  const committeeId = uuidArg(args, "committee_id")!;
  const got = await readBills(ctx, ["get_committee", committeeId], [], async (client) => {
    const committee = await committeeById(client, committeeId);
    if (!committee) return null;
    const upcoming = (await upcomingHearings(client, { committeeId, days: 180 })).slice(0, COMMITTEE_HEARINGS_CAP);
    const past = await pastHearings(client, { committeeId, limit: COMMITTEE_HEARINGS_CAP });
    return { committee, upcoming, past };
  });
  if (!got) throw new ToolError("No committee has that id.");
  const { committee, upcoming, past } = got;
  return {
    source: `${ctx.origin}/committees/${committeeId}`,
    as_of:
      latest([committee.asOf, ...upcoming.map((h) => h.asOf), ...past.map((h) => h.asOf)]) ?? new Date().toISOString(),
    committee: {
      committee_id: committee.id,
      name: committee.name,
      chamber: committee.chamberName,
      state: committee.abbr,
      jurisdiction: committee.jurisdictionName,
      kind: committee.kind,
      classification: committee.classification,
      active: committee.active,
      parent_id: committee.parentId,
      parent_name: committee.parentName,
      session: committee.sessionName,
      url: `${ctx.origin}/committees/${committee.id}`,
      members: committee.members.map((m) => ({
        person_id: m.personId,
        name: m.name,
        role: m.role,
        party: m.party,
        district: m.district,
        url: `${ctx.origin}/people/${m.personId}`,
      })),
    },
    cap: COMMITTEE_HEARINGS_CAP,
    hearings_cap: COMMITTEE_HEARINGS_CAP,
    upcoming: upcoming.map((h) => hearingOut(ctx.origin, h)),
    past: past.map((h) => hearingOut(ctx.origin, h)),
  };
}

const HEARINGS_CAP = 50;
const DAY_MS = 86_400_000;

async function getHearings(ctx: ToolContext, args: Record<string, unknown>) {
  const state = stateArg(args);
  const committeeId = uuidArg(args, "committee_id", false);
  const from = dateArg(args, "from");
  const to = dateArg(args, "to");
  const limit = intArg(args, "limit", 20, 1, HEARINGS_CAP);
  const today = new Date().toISOString().slice(0, 10);
  const pastOnly = to !== null && to < today;
  if (from !== null && to !== null && to < from) throw new ToolError("to must be on or after from.");
  const rows = await readBills(
    ctx,
    ["get_hearings", state, committeeId, from, to, limit, pastOnly],
    [],
    async (client) => {
      if (pastOnly) {
        return pastHearings(client, { abbr: state, committeeId, fromDay: from, toDay: to, limit });
      }
      let days = 14;
      if (to) {
        const start = Date.parse(`${from ?? today}T00:00:00Z`);
        days = Math.max(1, Math.round((Date.parse(`${to}T00:00:00Z`) - start) / DAY_MS) + 1);
      }
      return (await upcomingHearings(client, { abbr: state, committeeId, fromDay: from, days, limit })).slice(0, limit);
    },
  );
  const params = new URLSearchParams();
  if (state) params.set("state", state);
  if (committeeId) params.set("committee", committeeId);
  if (from) params.set("from", from);
  if (to) params.set("to", to);
  return {
    source: `${ctx.origin}/hearings${params.size ? `?${params}` : ""}`,
    as_of: latest(rows.map((h) => h.asOf)) ?? new Date().toISOString(),
    cap: HEARINGS_CAP,
    hearings: rows.map((h) => hearingOut(ctx.origin, h)),
  };
}

async function getDashboard(ctx: ToolContext, args: Record<string, unknown>) {
  const scope = scopeArg(args);
  const type = typeArg(args);
  const panel = panelArg(args);
  const got = await readBills(
    ctx,
    ["get_dashboard", scope, type],
    [],
    (client) => dashboard(client, scope, type),
  );
  if (!got) throw new ToolError("No dashboard has that scope.");
  const selected = panel ? got.panels.filter((p) => p.name === panel) : got.panels;
  if (panel && selected.length === 0) throw new ToolError("This dashboard has no such panel.");
  return {
    source: `${ctx.origin}/dashboards/${scope}${type === "all" ? "" : `?type=${type}`}`,
    as_of: latest(selected.map((p) => p.panel?.computedAt ?? null)) ?? new Date().toISOString(),
    scope,
    title: got.title,
    type,
    cap: 1,
    jurisdiction: got.jurisdiction,
    loaded: got.loaded,
    chambers: got.chambers,
    maps: got.maps.map((m) => ({
      key: m.key,
      name: m.name,
      chamber_id: m.chamberId,
      url: `${ctx.origin}/dashboards/districts/${m.key}`,
    })),
    panels: selected.map(({ name, panel: p }) =>
      p
        ? {
            name,
            panel: {
              scope: p.scope,
              panel: p.panel,
              session_id: p.sessionId,
              session: p.sessionName,
              computed_at: iso(p.computedAt),
              sources: p.sources,
              facts: p.facts,
              figures: p.figures.map((f) => ({
                id: f.id,
                chamber_id: f.chamberId,
                group: f.grp,
                label: f.label,
                measure: f.measure,
                value: f.value,
                kind: f.kind,
              })),
            },
          }
        : { name, panel: null },
    ),
  };
}

const TRENDS_CAP = 104;

async function getTrends(ctx: ToolContext, args: Record<string, unknown>) {
  const scope = scopeArg(args);
  const type = typeArg(args);
  const weeks = intArg(args, "weeks", TRENDS_CAP, 1, TRENDS_CAP);
  // One scope's rows, from the primary key (scope, bill_type, week): one cache entry per scope,
  // type, and window, never one entry that holds every legislature (decision 0687, rule 25).
  const series = await readBills(ctx, ["get_trends", scope, type, weeks], [], (client) =>
    scopeWeeks(client, scope, type, weeks),
  );
  if (!series) throw new ToolError("No trends have that scope.");
  const start = Date.parse(`${series.first}T00:00:00Z`);
  const byWeek = new Map(series.rows.map((r) => [r.week, r]));
  const rows = Array.from({ length: weeks }, (_, i) => {
    const week = new Date(start + i * 7 * DAY_MS).toISOString().slice(0, 10);
    const r = byWeek.get(week);
    return {
      week,
      introduced: r?.introduced ?? 0,
      enacted: r?.enacted ?? 0,
      introduced_enacted: r?.introduced_enacted ?? 0,
      actions: r?.actions ?? 0,
      acted: r?.acted ?? 0,
    };
  });
  const computed = iso(series.computedAt);
  return {
    source: `${ctx.origin}/dashboards/${scope}`,
    as_of: computed ?? new Date().toISOString(),
    scope,
    type,
    cap: TRENDS_CAP,
    first: series.first,
    weeks: rows.length,
    computed_at: computed,
    session_start: series.sessionStart,
    series: rows,
  };
}

const DISTRICT_CAP = 1;

async function getDistrict(ctx: ToolContext, args: Record<string, unknown>) {
  const map = mapArg(args);
  const district = districtArg(args);
  const byId = UUID.test(district);
  const row = await readBills(ctx, ["get_district", map, district], [], async (client) => {
    const { rows } = await client.query<{
      map: string;
      districtId: string;
      code: string;
      name: string;
      seats: number;
      members: unknown;
      bbox: unknown;
      figures: unknown;
      typeFigures: unknown;
      mapName: string;
      computedAt: Date;
      abbr: string;
      jurisdiction: string;
    }>(
      `select s.map_key as map, s.district_id as "districtId", s.code, s.name, s.seats, s.members, s.bbox,
              s.figures, s.type_figures as "typeFigures", m.name as "mapName", m.computed_at as "computedAt",
              j.abbr, j.name as jurisdiction
         from ml.district_shapes s
         join ml.district_maps m on m.map_key = s.map_key
         join core.jurisdictions j on j.id = m.jurisdiction_id
        where s.map_key = $1 and ${byId ? "s.district_id = $2::uuid" : "s.code = $2"}
        limit 1`,
      [map, district],
    );
    return rows[0] ?? null;
  });
  if (!row) throw new ToolError("No district has that code on this map.");
  return {
    source: `${ctx.origin}/dashboards/districts/${map}`,
    as_of: iso(row.computedAt) ?? new Date().toISOString(),
    cap: DISTRICT_CAP,
    map,
    map_name: row.mapName,
    state: row.abbr,
    jurisdiction: row.jurisdiction,
    district: {
      district_id: row.districtId,
      code: row.code,
      name: row.name,
      seats: row.seats,
      members: row.members,
      bbox: row.bbox,
      figures: figuresOf(row.figures),
      type_figures: row.typeFigures,
    },
  };
}

const AI_ANSWERS_CAP = 10;

/** The subject kinds K-725 would have stored; only bill versions have saved answers on main. */
const ANSWER_KINDS = new Set(["person", "committee", "vote", "dashboard", "trend", "district_map"]);

async function getAiAnswers(ctx: ToolContext, args: Record<string, unknown>) {
  const subject = stringArg(args, "subject", true)!.trim();
  const parsed = /^([a-z_]+):(.+)$/.exec(subject);
  if (!parsed) {
    throw new ToolError("subject must be bill_version:<version_id> or a kind and id, such as person:<id>.");
  }
  const [, kind, id] = parsed;
  if (kind !== "bill_version") {
    if (ANSWER_KINDS.has(kind!)) throw new ToolError(`Saved answers about ${kind} are not stored yet.`);
    throw new ToolError("subject must name a bill version, such as bill_version:<version_id>.");
  }
  if (!UUID.test(id!)) throw new ToolError("subject must name a bill version, such as bill_version:<version_id>.");
  const versionId = id!.toLowerCase();
  const got = await readBills(ctx, ["get_ai_answers", versionId], [], async (client) => {
    const head = (
      await client.query<{ path: string; versionId: string; url: string }>(
        `select ${BILL_PATH_SQL} as path, v.id as "versionId", v.url
           from core.bill_versions v
           join core.bills b on b.id = v.bill_id
           join core.jurisdictions j on j.id = b.jurisdiction_id
           join core.sessions s on s.id = b.session_id
          where v.id = $1 and v.removed_at is null and b.removed_at is null`,
        [versionId],
      )
    ).rows[0];
    if (!head) return null;
    const answers = (
      await client.query<{
        model: string;
        provider: string;
        presetVersion: string;
        compareVersionId: string | null;
        task: string;
        audience: string;
        length: string;
        format: string;
        language: string;
        checks: unknown;
        createdAt: Date;
        body: string;
      }>(
        `select o.model, o.provider, o.preset_version as "presetVersion",
                o.compare_version_id as "compareVersionId", o.task, o.audience, o.length,
                o.format, o.language, o.checks, o.created_at as "createdAt", o.body
           from app.ai_outputs o
          where o.version_id = $1 and o.status = 'done' and o.visibility = 'public'
          order by o.created_at desc
          limit $2`,
        [versionId, AI_ANSWERS_CAP],
      )
    ).rows;
    return { head, answers };
  });
  if (!got) throw new ToolError("No bill version has that id.");
  return {
    source: got.head.url,
    as_of: latest(got.answers.map((a) => a.createdAt)) ?? new Date().toISOString(),
    url: `${ctx.origin}${got.head.path}/text?version=${versionId}`,
    cap: AI_ANSWERS_CAP,
    subject,
    answers: got.answers.map((a) => ({
      model: a.model,
      provider: a.provider,
      preset_version: a.presetVersion,
      compare_version_id: a.compareVersionId,
      task: a.task,
      audience: a.audience,
      length: a.length,
      format: a.format,
      language: a.language,
      checks: a.checks,
      created_at: iso(a.createdAt),
      body: a.body,
    })),
  };
}

// ---------------------------------------------------------------------------------------------
// Workspace tools (Advocate and up)

/** Refuse a guest, and a workspace whose plan the workspace tools do not cover. */
function checkWorkspace(tx: WorkspaceTx, ctx: ToolContext, plans: readonly Tier[] = WORKSPACE_PLANS): void {
  if (tx.ws.role === "guest" && !ctx.guestRead) {
    throw new ToolError("Client guests cannot read a workspace through an assistant. Ask the workspace's admin for the client's reports.");
  }
  if (!plans.includes(tx.ws.plan)) {
    throw new ToolError(plans === INSIGHT_PLANS ? insightPlanError(ctx.origin) : planError("workspace", ctx.tier, ctx.origin));
  }
}

/** Run `fn` in the workspace named by the `workspace` argument, after the plan and role checks. */
async function inMcpWorkspace<T>(
  ctx: ToolContext,
  args: Record<string, unknown>,
  fn: (tx: WorkspaceTx) => Promise<T>,
  plans: readonly Tier[] = WORKSPACE_PLANS,
): Promise<T> {
  const slug = stringArg(args, "workspace", true)!;
  try {
    return await asUser(
      ctx.userId,
      async (db, client) => {
        const tx = await bindWorkspace(db, client, ctx.userId, slug);
        checkWorkspace(tx, ctx, plans);
        return fn(tx);
      },
      { ...ctx.tx, readOnly: true },
    );
  } catch (error) {
    if (error instanceof NotFound) throw new ToolError("You are not a member of a workspace with that name. list_workspaces names yours.");
    throw error;
  }
}

async function listWorkspaces(ctx: ToolContext) {
  return asUser(
    ctx.userId,
    async (db, client) => {
      const { rows } = await client.query<{ slug: string }>(
        `select w.slug::text as slug from app.memberships m join app.workspaces w on w.id = m.workspace_id
          where m.user_id = $1 and w.deleted_at is null order by w.name`,
        [ctx.userId],
      );
      const usable = [];
      const closed = [];
      for (const { slug } of rows) {
        const tx = await bindWorkspace(db, client, ctx.userId, slug);
        if (tx.ws.role === "guest") continue;
        if (!WORKSPACE_PLANS.includes(tx.ws.plan)) {
          closed.push({ workspace: tx.ws.slug, name: tx.ws.name, plan: tx.ws.plan });
          continue;
        }
        const lists = (
          await tx.client.query<{ id: string; name: string; client: string | null; bills: number }>(
            `select l.id, l.name, c.name as client,
                    (select count(*)::int from ${OPEN_ITEMS} where wi.watchlist_id = l.id and wi.workspace_id = $1) as bills
               from app.watchlists l left join app.clients c on c.id = l.client_id
              where l.workspace_id = $1 and l.archived_at is null
              order by l.name limit 500`,
            [tx.ws.id],
          )
        ).rows;
        usable.push({
          workspace: tx.ws.slug,
          name: tx.ws.name,
          plan: tx.ws.plan,
          role: tx.ws.role,
          url: `${ctx.origin}/w/${tx.ws.slug}`,
          lists: lists.map((l) => ({ list_id: l.id, name: l.name, client: l.client, bills: l.bills })),
        });
      }
      return {
        source: `${ctx.origin}/w`,
        as_of: new Date().toISOString(),
        workspaces: usable,
        ...(closed.length
          ? { not_open_to_assistants: closed, note: planError("workspace", ctx.tier, ctx.origin) }
          : {}),
      };
    },
    { ...ctx.tx, readOnly: true },
  );
}

const LIST_CAP = 200;

async function getList(ctx: ToolContext, args: Record<string, unknown>) {
  const listId = uuidArg(args, "list_id")!;
  return inMcpWorkspace(ctx, args, async (tx) => {
    const list = (
      await tx.client.query<{ id: string; name: string; client: string | null }>(
        `select l.id, l.name, c.name as client from app.watchlists l left join app.clients c on c.id = l.client_id
          where l.workspace_id = $1 and l.id = $2 and l.archived_at is null`,
        [tx.ws.id, listId],
      )
    ).rows[0];
    if (!list) throw new ToolError("This workspace has no open list with that id.");
    const bills = (
      await tx.client.query<{
        billId: string; identifier: string; title: string; state: string; stage: string;
        lastActionOn: string | null; lastAction: string | null; path: string; asOf: Date | null; total: number;
      }>(
        `select b.id as "billId", b.identifier, coalesce(b.short_title, b.title) as title, j.abbr as state, b.stage,
                b.last_action_on as "lastActionOn",
                (select a.description from core.bill_actions a where a.bill_id = b.id and a.removed_at is null
                    and a.acted_on <= b.last_action_on order by a.acted_on desc, a.ordinal desc limit 1) as "lastAction",
                ${BILL_PATH_SQL} as path, coalesce(${runAsOf("b")}, b.changed_at) as "asOf",
                count(*) over ()::int as total
           from ${OPEN_ITEMS}
           join core.bills b on b.id = wi.bill_id
           join core.jurisdictions j on j.id = b.jurisdiction_id
           join core.sessions s on s.id = b.session_id
          where wi.workspace_id = $1 and wi.watchlist_id = $2 and b.removed_at is null
          order by b.last_action_on desc nulls last, b.identifier
          limit $3`,
        [tx.ws.id, listId, LIST_CAP],
      )
    ).rows;
    return {
      source: `${ctx.origin}/w/${tx.ws.slug}/lists/${list.id}`,
      as_of: latest(bills.map((b) => b.asOf)) ?? new Date().toISOString(),
      workspace: tx.ws.slug,
      list_id: list.id,
      name: list.name,
      client: list.client,
      cap: LIST_CAP,
      total_bills: bills[0]?.total ?? 0,
      bills: bills.map((b) => ({
        bill_id: b.billId,
        identifier: b.identifier,
        title: b.title,
        state: b.state,
        stage: b.stage,
        last_action_on: b.lastActionOn,
        last_action: b.lastAction,
        url: `${ctx.origin}${b.path}`,
      })),
    };
  });
}

const EVENT_CAP = 100;
const EVENT_DAYS = 30;

async function recentEvents(ctx: ToolContext, args: Record<string, unknown>) {
  const listId = uuidArg(args, "list_id", false);
  const sinceArg = stringArg(args, "since");
  const now = Date.now();
  const floor = now - EVENT_DAYS * 86_400_000;
  let since = now - 7 * 86_400_000;
  if (sinceArg) {
    const t = Date.parse(sinceArg);
    if (Number.isNaN(t)) throw new ToolError("since must be a date, such as 2027-02-01.");
    since = t;
  }
  since = Math.max(since, floor);
  const limit = intArg(args, "limit", EVENT_CAP, 1, EVENT_CAP);
  return inMcpWorkspace(ctx, args, async (tx) => {
    const events = (
      await tx.client.query<{
        eventId: string; type: string; occurredOn: string | null; detectedAt: Date; payload: unknown;
        billId: string; identifier: string; title: string; state: string; path: string;
      }>(
        `with tracked as (
           select distinct wi.bill_id from ${OPEN_ITEMS}
            where wi.workspace_id = $1 and ($2::uuid is null or wi.watchlist_id = $2::uuid))
         select e.event_id::text as "eventId", e.type, e.occurred_on as "occurredOn", e.detected_at as "detectedAt",
                e.payload, b.id as "billId", b.identifier, coalesce(b.short_title, b.title) as title, j.abbr as state,
                ${BILL_PATH_SQL} as path
           from tracked t
           join core.bill_events e on e.bill_id = t.bill_id
           join core.bills b on b.id = t.bill_id
           join core.jurisdictions j on j.id = b.jurisdiction_id
           join core.sessions s on s.id = b.session_id
          where e.detected_at >= $3
          order by e.detected_at desc, e.event_id desc
          limit $4`,
        [tx.ws.id, listId, new Date(since), limit],
      )
    ).rows;
    return {
      source: listId ? `${ctx.origin}/w/${tx.ws.slug}/lists/${listId}` : `${ctx.origin}/w/${tx.ws.slug}`,
      as_of: latest(events.map((e) => e.detectedAt)) ?? new Date().toISOString(),
      workspace: tx.ws.slug,
      since: new Date(since).toISOString(),
      cap: EVENT_CAP,
      days_back_cap: EVENT_DAYS,
      events: events.map((e) => ({
        event_id: e.eventId,
        type: e.type,
        occurred_on: e.occurredOn,
        detected_at: iso(e.detectedAt),
        bill_id: e.billId,
        identifier: e.identifier,
        title: e.title,
        state: e.state,
        url: `${ctx.origin}${e.path}`,
        details: casedOrgs(e.payload),
      })),
    };
  });
}

// ---------------------------------------------------------------------------------------------
// Workspace insight tools (Team and Firm, K-732). They read the same precomputed rows the
// dashboard page reads, inside the workspace transaction, so row-level security and the workspace
// filter both apply. A guest is refused before any read, as every workspace tool does.

/** One workspace panel's rows, from the same view the dashboard page renders. */
function workspacePanelRows(view: Insights, panel: InsightPanel): unknown {
  switch (panel) {
    case "pipeline":
      return view.pipeline;
    case "this_week":
      return view.thisWeek;
    case "movers":
      return view.movers;
    case "scoreboard":
      return view.scoreboard;
    case "stale":
      return view.stale;
    case "states":
      return view.states;
    case "attention":
      return view.attention;
    case "cutoffs":
      return view.cutoffs;
    case "districts":
      return view.districts;
    case "votes":
      return view.votes;
    case "sponsors":
      return view.sponsors;
    case "team":
      return view.team;
    case "allies":
      return view.allies;
  }
}

/** Rows a panel may return in one call. A panel with more says so with `truncated` and `total`. */
const WORKSPACE_ROW_CAP = 50;

/**
 * Cap a panel's rows at the row cap and report how many it held. Most panels are one array; an
 * object panel (`attention`, `cutoffs`, `team`) caps each list inside it.
 */
function workspacePanelPage(rows: unknown): { rows: unknown; total: number; truncated: boolean } {
  if (Array.isArray(rows)) {
    return {
      rows: rows.slice(0, WORKSPACE_ROW_CAP),
      total: rows.length,
      truncated: rows.length > WORKSPACE_ROW_CAP,
    };
  }
  if (rows !== null && typeof rows === "object") {
    let total = 0;
    let truncated = false;
    const out: Record<string, unknown> = {};
    for (const [key, value] of Object.entries(rows)) {
      if (Array.isArray(value)) {
        total += value.length;
        truncated ||= value.length > WORKSPACE_ROW_CAP;
        out[key] = value.slice(0, WORKSPACE_ROW_CAP);
      } else {
        out[key] = value;
      }
    }
    return { rows: out, total, truncated };
  }
  return { rows, total: 0, truncated: false };
}

function workspaceMeta(meta: Insights["meta"][InsightPanel]) {
  return {
    sources: meta.sources,
    computed_at: iso(meta.computedAt),
    time_zone: meta.timeZone ?? null,
  };
}

async function getWorkspaceInsights(ctx: ToolContext, args: Record<string, unknown>) {
  const asked = workspacePanelArg(args);
  return inMcpWorkspace(
    ctx,
    args,
    async (tx) => {
      const view = await workspaceInsights(tx);
      const names = asked ? [asked] : [...WORKSPACE_PANELS];
      const asOf = latest(names.map((name) => view.meta[name].computedAt)) ?? new Date().toISOString();
      return {
        source: `${ctx.origin}/w/${tx.ws.slug}/insights`,
        as_of: asOf,
        workspace: tx.ws.slug,
        workspace_name: tx.ws.name,
        workspace_url: `${ctx.origin}/w/${tx.ws.slug}`,
        panel: asked ?? "all",
        cap: WORKSPACE_ROW_CAP,
        bill_count: view.billCount,
        legislatures: view.legislatures,
        panels: names.map((name) => {
          const page = workspacePanelPage(workspacePanelRows(view, name));
          return {
            name,
            meta: workspaceMeta(view.meta[name]),
            rows: page.rows,
            total: page.total,
            truncated: page.truncated,
          };
        }),
      };
    },
    INSIGHT_PLANS,
  );
}

async function getWorkspaceTrends(ctx: ToolContext, args: Record<string, unknown>) {
  const side = trendSideArg(args);
  const days = intArg(args, "days", TREND_DAYS, 1, TREND_DAYS);
  const cutoff = windowStart(days);
  return inMcpWorkspace(
    ctx,
    args,
    async (tx) => {
      const trends = await pipelineTrends(tx, null, null);
      const trend = trends[side];
      // The daily rows hold only days with a nonzero count for this side, so take the calendar
      // window, not the last `days` rows, which could reach back months (K-732 review).
      const series = trend.days.filter((d) => d.day >= cutoff);
      const computed = iso(trend.computedAt);
      return {
        source: `${ctx.origin}/w/${tx.ws.slug}/insights`,
        as_of: computed ?? new Date().toISOString(),
        workspace: tx.ws.slug,
        workspace_name: tx.ws.name,
        workspace_url: `${ctx.origin}/w/${tx.ws.slug}`,
        side,
        cap: TREND_DAYS,
        days: series.length,
        bill_count_120d: trend.billCount,
        computed_at: computed,
        series: series.map((d) => ({ day: d.day, total: d.total, counts: d.counts })),
      };
    },
    INSIGHT_PLANS,
  );
}

// ---------------------------------------------------------------------------------------------
// Precise public lookup tools (K-734). The database filters and counts; the model never does.

const FIND_BILLS_CAP = 50;
const COMPARE_VOTES_CAP = 50;
const LOBBYING_CAP = 50;

/** The stored stage names, and the plan's wider names mapped onto them exactly. */
const STAGE_ALIASES: Record<string, readonly string[]> = {
  introduced: ["introduced"],
  in_committee: ["in_committee"],
  passed_committee: ["passed_committee"],
  passed_one_chamber: ["passed_origin", "in_second_chamber"],
  passed_1_chamber: ["passed_origin", "in_second_chamber"],
  passed_origin: ["passed_origin"],
  in_second_chamber: ["in_second_chamber"],
  passed_both: ["passed_both", "to_executive"],
  to_executive: ["to_executive"],
  enacted: ["enacted"],
  vetoed: ["vetoed"],
  dead: ["dead"],
};

/** The classification values each dashboard bill-type group stands for (lib/map/billTypes.ts). */
const TYPE_CLASSIFICATIONS: Record<BillTypeGroup, readonly string[]> = {
  all: [],
  bills: ["bill"],
  resolutions: [
    "resolution",
    "joint resolution",
    "concurrent resolution",
    "memorial",
    "joint memorial",
    "concurrent memorial",
  ],
  "joint-resolutions": ["joint resolution"],
  "concurrent-resolutions": ["concurrent resolution"],
  "simple-resolutions": ["resolution"],
  memorials: ["memorial", "joint memorial", "concurrent memorial"],
};

/** A stage name, exact or one of the plan's wider names, as the stored stage values it means. */
function stageFilterArg(args: Record<string, unknown>): string[] | null {
  const v = stringArg(args, "stage");
  if (v === null) return null;
  const s = v.trim().toLowerCase().replace(/[\s-]+/g, "_");
  const alias = STAGE_ALIASES[s];
  if (alias) return [...alias];
  if (isStage(s)) return [s];
  // COPY: Neon
  throw new ToolError(
    "stage must be introduced, in_committee, passed_committee, passed_one_chamber (or passed_1_chamber), passed_origin, in_second_chamber, passed_both, to_executive, enacted, vetoed, or dead.",
  );
}

/** Up to ten legislature codes from `states` (or one from `state`), lower case and deduped. */
function statesArg(args: Record<string, unknown>): string[] {
  const raw = args.states ?? args.state;
  if (raw === undefined || raw === null || raw === "") return [];
  const list = Array.isArray(raw) ? raw : typeof raw === "string" ? raw.split(",") : null;
  // COPY: Neon
  if (!list) throw new ToolError("states must be a list of two-letter codes.");
  const out: string[] = [];
  for (const item of list) {
    // COPY: Neon
    if (typeof item !== "string") throw new ToolError("states must be a list of two-letter codes.");
    const s = item.trim().toLowerCase();
    // COPY: Neon
    if (!/^[a-z]{2}$/.test(s)) throw new ToolError("states must be two-letter codes, such as wa.");
    if (!out.includes(s)) out.push(s);
  }
  // COPY: Neon
  if (out.length > 10) throw new ToolError("states accepts at most 10 legislatures.");
  return out;
}

/** A dashboard bill type (classification) or one source bill type such as HB. */
function billTypeFilterArg(args: Record<string, unknown>): { classifications: string[] | null; billType: string | null } {
  const v = stringArg(args, "type");
  if (v === null) return { classifications: null, billType: null };
  const s = v.trim();
  const group = s.toLowerCase();
  if (isBillTypeGroup(group)) {
    const values = TYPE_CLASSIFICATIONS[group];
    return { classifications: values.length ? [...values] : null, billType: null };
  }
  if (/^[A-Za-z][A-Za-z0-9]{0,19}$/.test(s)) return { classifications: null, billType: s.toUpperCase() };
  // COPY: Neon
  throw new ToolError("type must be a dashboard bill type or a source bill type such as HB.");
}

function checkRange(from: string | null, to: string | null, name: string): void {
  // COPY: Neon
  if (from !== null && to !== null && to < from) throw new ToolError(`${name}_to must be on or after ${name}_from.`);
}

/** The validated filters shared by find_bills and count_bills. */
function billLookupFilters(args: Record<string, unknown>): BillLookupFilters {
  const introducedFrom = dateArg(args, "introduced_from");
  const introducedTo = dateArg(args, "introduced_to");
  checkRange(introducedFrom, introducedTo, "introduced");
  const lastActionFrom = dateArg(args, "last_action_from");
  const lastActionTo = dateArg(args, "last_action_to");
  checkRange(lastActionFrom, lastActionTo, "last_action");
  const type = billTypeFilterArg(args);
  const query = stringArg(args, "query")?.trim().slice(0, 200) || null;
  return {
    sponsor: uuidArg(args, "sponsor", false),
    stages: stageFilterArg(args),
    committee: uuidArg(args, "committee", false),
    introducedFrom,
    introducedTo,
    lastActionFrom,
    lastActionTo,
    classifications: type.classifications,
    billType: type.billType,
    states: statesArg(args),
    query,
  };
}

/** The opaque keyset cursor: the last bill's order key, encoded for the next call. */
function encodeBillCursor(row: { lastActionOn: string | null; identifier: string; id: string }): string {
  return encodeURIComponent(JSON.stringify({ d: row.lastActionOn, i: row.identifier, id: row.id }));
}

function cursorArg(args: Record<string, unknown>): BillCursor | null {
  const raw = stringArg(args, "cursor");
  if (raw === null) return null;
  let value: unknown;
  try {
    value = JSON.parse(decodeURIComponent(raw));
  } catch {
    // COPY: Neon
    throw new ToolError("cursor is not a cursor from find_bills.");
  }
  // COPY: Neon
  if (!value || typeof value !== "object") throw new ToolError("cursor is not a cursor from find_bills.");
  const v = value as Record<string, unknown>;
  const date = v.d === null || v.d === undefined ? null : v.d;
  if (
    date !== null &&
    (typeof date !== "string" || !DATE.test(date) || Number.isNaN(Date.parse(`${date}T00:00:00Z`)))
  ) {
    // COPY: Neon
    throw new ToolError("cursor is not a cursor from find_bills.");
  }
  // COPY: Neon
  if (typeof v.i !== "string" || v.i.length === 0 || v.i.length > 200) throw new ToolError("cursor is not a cursor from find_bills.");
  // COPY: Neon
  if (typeof v.id !== "string" || !UUID.test(v.id)) throw new ToolError("cursor is not a cursor from find_bills.");
  return { date, identifier: v.i, id: v.id.toLowerCase() };
}

/** The pipeline stages /bills accepts in its `stage` parameter. */
const LIST_STAGES: readonly string[] = PIP_STAGES;

/**
 * The bill list's address for the filters, so every result names the page behind it. /bills reads
 * repeated `state` values, type slugs, and a sponsor with a role; it has no committee, date-range,
 * or source-bill-type filter. When a lookup filter has no /bills form, the link carries the rest
 * and `note` says plainly which filters it cannot show.
 */
function billLookupSource(origin: string, f: BillLookupFilters): { url: string; note: string | null } {
  const q = new URLSearchParams();
  const omitted: string[] = [];
  if (f.query) q.set("q", f.query);
  if (f.states.length) q.set("state", f.states.join(","));
  if (f.stages?.length) {
    const stages = f.stages.filter((s) => LIST_STAGES.includes(s));
    if (stages.length === f.stages.length) q.set("stage", stages.join(","));
    else omitted.push("stage");
  }
  if (f.classifications?.length) {
    const types = f.classifications.flatMap((value) => {
      const found = BILL_TYPES.find((t) => t.value === value);
      return found ? [billTypeSlug(found.value)] : [];
    });
    if (types.length === f.classifications.length) q.set("type", types.join(","));
    else omitted.push("bill type");
  }
  if (f.billType) omitted.push("source bill type");
  if (f.sponsor) {
    q.set("sponsor", f.sponsor);
    q.set("role", "any");
  }
  if (f.committee) omitted.push("committee");
  if (f.introducedFrom || f.introducedTo) omitted.push("introduced date");
  // /bills calls its last-action range `from` and `to`.
  if (f.lastActionFrom) q.set("from", f.lastActionFrom);
  if (f.lastActionTo) q.set("to", f.lastActionTo);
  // COPY: Neon
  const note = omitted.length
    ? `The /bills page cannot filter by ${omitted.join(", ")}, so this link shows the other filters.`
    : null;
  return { url: `${origin}/bills${q.size ? `?${q}` : ""}`, note };
}

/** True for a PostgreSQL statement timeout (SQLSTATE 57014). */
function isStatementTimeout(error: unknown): boolean {
  return (
    typeof error === "object" &&
    error !== null &&
    "code" in error &&
    (error as { code?: unknown }).code === "57014"
  );
}

/** Turn a statement timeout into a tool error that asks for a narrower question. */
async function lookupRead<T>(read: () => Promise<T>): Promise<T> {
  try {
    return await read();
  } catch (error) {
    if (!isStatementTimeout(error)) throw error;
    // COPY: Neon
    throw new ToolError("That question needs a narrower filter, such as a state or a date range, to answer in time.");
  }
}

async function findBillsTool(ctx: ToolContext, args: Record<string, unknown>) {
  const filters = billLookupFilters(args);
  const cursor = cursorArg(args);
  const limit = intArg(args, "limit", FIND_BILLS_CAP, 1, FIND_BILLS_CAP);
  const got = await lookupRead(() =>
    readBills(
      ctx,
      ["find_bills", JSON.stringify(filters), cursor?.date ?? null, cursor?.identifier ?? null, cursor?.id ?? null, limit],
      [],
      async (client) => {
        const rows = await findBills(client, filters, cursor, limit);
        const total = await countBillTotal(client, filters);
        return { rows, total };
      },
    ),
  );
  const last = got.rows[got.rows.length - 1];
  const source = billLookupSource(ctx.origin, filters);
  return {
    source: source.url,
    source_note: source.note,
    as_of: latest(got.rows.map((r) => r.changedAt)),
    cap: FIND_BILLS_CAP,
    total: got.total.total,
    total_capped: got.total.capped,
    total_cap: LOOKUP_TOTAL_CAP,
    cursor: last && got.rows.length === limit ? encodeBillCursor(last) : null,
    bills: got.rows.map((r) => ({
      bill_id: r.id,
      identifier: r.identifier,
      title: r.title,
      state: r.state,
      jurisdiction: r.jurisdiction,
      session: r.session,
      stage: r.stage,
      bill_type: r.billType,
      introduced_on: r.introducedOn,
      last_action_on: r.lastActionOn,
      last_action: r.lastAction,
      url: `${ctx.origin}${r.path}`,
      source: `${ctx.origin}${r.path}`,
      as_of: iso(r.changedAt),
    })),
  };
}

const GROUP_BY = ["stage", "state", "committee", "sponsor_party", "month"] as const;

function groupByArg(args: Record<string, unknown>): (typeof GROUP_BY)[number] {
  const v = stringArg(args, "group_by", true)!.trim().toLowerCase();
  if (!(GROUP_BY as readonly string[]).includes(v)) {
    // COPY: Neon
    throw new ToolError("group_by must be stage, state, committee, sponsor_party, or month.");
  }
  return v as (typeof GROUP_BY)[number];
}

async function countBillsTool(ctx: ToolContext, args: Record<string, unknown>) {
  const filters = billLookupFilters(args);
  const groupBy = groupByArg(args);
  if ((groupBy === "committee" || groupBy === "sponsor_party") && !billLookupBounded(filters)) {
    // COPY: Neon
    throw new ToolError(
      "Add a bounding filter to count by committee or sponsor party: states, an introduced date range, or a last-action date range.",
    );
  }
  const got = await lookupRead(() =>
    readBills(ctx, ["count_bills", JSON.stringify(filters), groupBy], [], (client) =>
      countBills(client, filters, groupBy as BillGroup["groupBy"]),
    ),
  );
  const source = billLookupSource(ctx.origin, filters);
  return {
    source: source.url,
    source_note: source.note,
    as_of: iso(got.changedAt),
    group_by: groupBy,
    cap: LOOKUP_GROUPS_CAP,
    total_bills: got.total,
    groups_capped: got.groupsCapped,
    groups: got.groups.map((g) => ({
      key: g.key,
      label: g.label,
      committee_id: g.committeeId,
      count: g.count,
    })),
  };
}

async function compareVotesTool(ctx: ToolContext, args: Record<string, unknown>) {
  const personId = uuidArg(args, "person_id")!;
  const otherPersonId = uuidArg(args, "compare_with", false);
  const sessionId = uuidArg(args, "session")!;
  if (otherPersonId === personId) throw new ToolError("compare_with must be another person.");
  const limit = intArg(args, "limit", COMPARE_VOTES_CAP, 1, COMPARE_VOTES_CAP);
  const ids = otherPersonId ? [personId, otherPersonId] : [personId];
  const got = await lookupRead(() =>
    readBills(ctx, ["compare_votes", personId, otherPersonId, sessionId, limit], [], async (client) => {
      const session = await voteSession(client, sessionId);
      if (!session) return { missing: "session" as const };
      const people = await peopleByIds(client, ids);
      if (people.length !== ids.length) return { missing: "person" as const };
      const comparison = await compareVotes(client, { personId, otherPersonId, sessionId, limit }, { session, people });
      if (!comparison) return { missing: "person" as const };
      return { comparison };
    }),
  );
  if ("missing" in got) {
    throw new ToolError(got.missing === "session" ? "No session has that id." : "No person has that id.");
  }
  const c = got.comparison;
  return {
    source: `${ctx.origin}/people/${c.people[0]!.id}`,
    as_of: iso(c.asOf),
    mode: otherPersonId ? "two_people" : "party_majority",
    party: c.party,
    session: { session_id: c.session.id, name: c.session.name, identifier: c.session.identifier },
    people: c.people.map((p) => ({ person_id: p.id, name: p.name, url: `${ctx.origin}/people/${p.id}` })),
    cap: COMPARE_VOTES_CAP,
    // COPY: Neon
    rule:
      "Only Aye and Nay are compared. Excused and every other roll-call position are counted in other_positions, and committee report signatures in signatures. A vote with no party majority (a tie, or an independent) is counted in no_party_majority.",
    summary: {
      shared: c.summary.shared,
      compared: c.summary.compared,
      agreed: c.summary.agreed,
      disagreed: c.summary.disagreed,
      withParty: c.summary.withParty,
      broke: c.summary.broke,
      eligible: c.summary.eligible,
      no_party_majority: c.summary.noPartyMajority,
    },
    other_positions: c.otherPositions.map((o) => ({
      person_id: o.personId,
      position: positionLabel(o.position),
      count: o.count,
    })),
    signatures: c.signatures.map((s) => ({ person_id: s.personId, count: s.count })),
    roll_calls: c.rollCalls.map((r) => ({
      vote_id: r.voteId,
      voted_on: r.votedOn,
      motion: r.motion,
      result: r.result,
      bill_id: r.billId,
      identifier: r.identifier,
      position: positionLabel(r.position),
      other_position: r.otherPosition === null ? null : positionLabel(r.otherPosition),
      party_majority: r.partyMajority === null ? null : positionLabel(r.partyMajority),
      url: `${ctx.origin}/votes/${r.voteId}`,
    })),
  };
}

function issueArg(args: Record<string, unknown>): string | null {
  const v = stringArg(args, "issue");
  if (v === null) return null;
  const s = v.trim().toUpperCase();
  // COPY: Neon
  if (!/^[A-Z0-9]{1,8}$/.test(s)) throw new ToolError("issue must be an LDA issue code, such as HOU.");
  return s;
}

function nameFilterArg(args: Record<string, unknown>, name: string): string | null {
  const v = stringArg(args, name);
  if (v === null) return null;
  const s = v.trim().slice(0, 200);
  return s || null;
}

async function findLobbyingTool(ctx: ToolContext, args: Record<string, unknown>) {
  const billId = uuidArg(args, "bill_id", false);
  const client = nameFilterArg(args, "client");
  const filer = nameFilterArg(args, "filer");
  // COPY: Neon
  if (client && !UUID.test(client) && client.length < 3) {
    throw new ToolError("client must be at least 3 characters, or an organization id.");
  }
  // COPY: Neon
  if (filer && filer.length < 3) throw new ToolError("filer must be at least 3 characters.");
  const issue = issueArg(args);
  const periodFrom = dateArg(args, "period_from");
  const periodTo = dateArg(args, "period_to");
  checkRange(periodFrom, periodTo, "period");
  const limit = intArg(args, "limit", LOBBYING_CAP, 1, LOBBYING_CAP);
  const filters = { client, filer, billId, issue, periodFrom, periodTo };
  const rows = await lookupRead(() =>
    readBills(ctx, ["find_lobbying", JSON.stringify(filters), limit], [], (db) =>
      findLobbying(db, filters, limit + 1),
    ),
  );
  const shown = rows.slice(0, limit);
  const amount = (v: string | null) => (v === null ? null : Number(v));
  const filingUrl = (r: (typeof shown)[number]) => r.documentUrl ?? r.sourceUrl;
  return {
    source: shown.map(filingUrl).find((u): u is string => Boolean(u)) ?? `${ctx.origin}/`,
    as_of:
      latest(
        shown.flatMap((r) => [r.changedAt, r.postedAt]),
      ) ?? new Date().toISOString(),
    cap: LOBBYING_CAP,
    truncated: rows.length > limit,
    filings: shown.map((r) => {
      const url = filingUrl(r);
      const amounts: Record<string, number | null> = {
        compensation: amount(r.compensation),
        expenses: amount(r.expenses),
      };
      if (r.subLobbyistPayments !== null) amounts.sub_lobbyist_payments = amount(r.subLobbyistPayments);
      if (r.income !== null) amounts.income = amount(r.income);
      // A range stays two figures (decision 0861); a null high end beside a low one is "or more".
      if (r.compensationLow !== null) {
        amounts.compensation_low = amount(r.compensationLow);
        amounts.compensation_high = amount(r.compensationHigh);
      }
      const given = Object.values(amounts).some((v) => v !== null);
      return {
        filing_id: r.id,
        report_id: r.reportId,
        lda_filing_id: r.filingUuid,
        filing_type: r.filingType,
        state: r.state,
        jurisdiction: r.jurisdiction,
        client: r.client,
        organization_id: r.orgId,
        filer: r.filer,
        period: { start: r.periodStart, end: r.periodEnd },
        amounts,
        ...(given ? {} : { amounts_note: "This report gives no amount." }),
        ...(r.passedThrough ? { already_counted: "This pay is from a lobbying firm and is already in that firm's own reports." } : {}),
        ...billsOf(r.positions),
        subjects: r.subjects,
        issues: r.issues,
        source: url,
        url,
        as_of: iso(r.postedAt ?? r.changedAt),
      };
    }),
  };
}

/** A filing's bills: under `positions` only those it states a position on, so that a source that
 * states none (SOURCE_STATES_POSITIONS) never seems to; the others are `bills_named` (K-1110). */
export function billsOf(list: LobbyRow["positions"]) {
  const bill = (p: LobbyRow["positions"][number]) => ({ bill: `${p.type} ${p.number}`, session: p.session });
  const stated = (list ?? []).filter((p) => p.position);
  const named = (list ?? []).filter((p) => !p.position);
  return {
    ...(stated.length ? { positions: stated.map((p) => ({ ...bill(p), position: p.position, as_written: p.as_written })) } : {}),
    ...(named.length ? { bills_named: named.map(bill) } : {}),
  };
}

// ---------------------------------------------------------------------------------------------
// Rules, agencies, and organizations (K-944, decision 0845)

async function findRulesTool(ctx: ToolContext, args: Record<string, unknown>) {
  const search = {
    query: nameFilterArg(args, "query"),
    state: stateArg(args),
    openComments: args.open_comments === true,
    limit: intArg(args, "limit", 10, 1, RULES_CAP),
  };
  const found = await readBills(ctx, ["find_rules", JSON.stringify(search)], [], (db) => findRules(db, search));
  return {
    source: `${ctx.origin}/rules`,
    as_of: found.asOf,
    cap: RULES_CAP,
    truncated: found.truncated,
    rules: found.rows.map((r) => ({ ...r, url: `${ctx.origin}/rules/filings/${r.rule_id}` })),
  };
}

async function getRuleTool(ctx: ToolContext, args: Record<string, unknown>) {
  const id = uuidArg(args, "rule_id", false);
  const number = nameFilterArg(args, "document_number");
  const state = stateArg(args);
  if (!id && !number) throw new ToolError("Give a rule_id from find_rules, or a document_number.");
  const found = await readBills(ctx, ["get_rule", id, number, state], [], (db) => getRule(db, id, number, state));
  if (!found) throw new ToolError("Kestrel has no rule filing by that id or number. Call find_rules.");
  const { asOf: read, ...rest } = found;
  return { source: `${ctx.origin}/rules/filings/${found.filing.rule_id}`, as_of: read, ...rest };
}

async function getOrganizationTool(ctx: ToolContext, args: Record<string, unknown>) {
  let id = uuidArg(args, "organization_id", false);
  if (!id) {
    const name = nameFilterArg(args, "name");
    if (!name || name.length < 3) throw new ToolError("Give an organization_id, or a name of at least 3 characters.");
    const matches = await readBills(ctx, ["find_organizations", name], [], (db) => findOrganizations(db, name));
    if (matches.length !== 1) {
      return { source: `${ctx.origin}/lobbying`, as_of: new Date().toISOString(), matches };
    }
    id = matches[0]!.organization_id;
  }
  const found = await readBills(ctx, ["get_organization", id], [], (db) => getOrganization(db, id!));
  if (!found) throw new ToolError("Kestrel has no organization with that id.");
  const { asOf: read, ...rest } = found;
  return { source: `${ctx.origin}/lobbying/orgs/${found.organization_id}`, as_of: read, ...rest };
}

async function getAgencyTool(ctx: ToolContext, args: Record<string, unknown>) {
  let id = uuidArg(args, "agency_id", false);
  if (!id) {
    const name = nameFilterArg(args, "name");
    const state = stateArg(args);
    if (!name || name.length < 3) throw new ToolError("Give an agency_id, or a name of at least 3 characters.");
    const matches = await readBills(ctx, ["find_agencies", name, state], [], (db) => findAgencies(db, name, state));
    if (matches.length !== 1) return { source: `${ctx.origin}/rules`, as_of: new Date().toISOString(), matches };
    id = matches[0]!.agency_id;
  }
  const found = await readBills(ctx, ["get_agency", id], [], (db) => getAgency(db, id!));
  if (!found) throw new ToolError("Kestrel has no agency with that id.");
  const { asOf: read, ...rest } = found;
  return { source: `${ctx.origin}/rules/agencies/${found.agency_id}`, as_of: read, ...rest };
}

// ---------------------------------------------------------------------------------------------
// The tool list

type JsonSchema = Record<string, unknown>;

export type ToolDef = {
  name: ToolName;
  title: string;
  description: string;
  inputSchema: JsonSchema;
  annotations: { readOnlyHint: true; openWorldHint: false; idempotentHint: true };
  run: (ctx: ToolContext, args: Record<string, unknown>) => Promise<{ source: string; as_of: string | null } & Record<string, unknown>>;
};

const READ_ONLY = { readOnlyHint: true, openWorldHint: false, idempotentHint: true } as const;
const PAID_NOTE =
  " Kestrel's paid plans add list_workspaces, get_list, and recent_events, which read the user's own lists and the events on their bills.";
const obj = (properties: Record<string, JsonSchema>, required: string[] = []): JsonSchema => ({
  type: "object",
  properties,
  ...(required.length ? { required } : {}),
  additionalProperties: false,
});
const billId = { type: "string", description: "A bill_id from search_bills." };
const workspace = { type: "string", description: "A workspace name (its web address) from list_workspaces." };

export const TOOLS: readonly ToolDef[] = [
  {
    name: "search_bills",
    title: "Search bills",
    description:
      `Find state and federal bills by words or a bill number (such as "HB 1234"), newest action first. Returns up to 25 bills with their jurisdiction, session, title, stage, and last action, and a bill_id for the other tools.${PAID_NOTE}`,
    inputSchema: obj(
      {
        query: { type: "string", description: "Words or a bill number." },
        state: { type: "string", description: "Two-letter code of one legislature, such as wa. Optional." },
        limit: { type: "integer", minimum: 1, maximum: SEARCH_CAP, description: "How many bills, up to 25. Default 10." },
      },
      ["query"],
    ),
    annotations: READ_ONLY,
    run: searchBills,
  },
  {
    name: "get_bill",
    title: "Get a bill",
    description:
      "One bill: status, sponsors, the latest 50 actions, its versions, and its roll calls with Aye and Nay counts, with the official source link.",
    inputSchema: obj({ bill_id: billId }, ["bill_id"]),
    annotations: READ_ONLY,
    run: getBill,
  },
  {
    name: "get_bill_text",
    title: "Read a bill's text",
    description:
      "The text of one version of a bill (the newest with text unless version_id is given), from character `start`. Returns up to 20,000 characters a call on a paid plan and 5,000 on the free plan; next_start continues. A start inside a stretch no section holds moves to the next section, and the result's start says where the page begins.",
    inputSchema: obj(
      {
        bill_id: billId,
        version_id: { type: "string", description: "A version_id from get_bill. Optional." },
        start: { type: "integer", minimum: 0, description: "Character to start at. Default 0." },
        max_chars: { type: "integer", minimum: 1, maximum: TEXT_CAP.paid, description: "Characters to return, up to the plan's cap." },
      },
      ["bill_id"],
    ),
    annotations: READ_ONLY,
    run: getBillText,
  },
  {
    name: "get_vote",
    title: "Get a roll call",
    description: "One roll call, member by member, with party, district, and position (Aye, Nay, Excused, and so on).",
    inputSchema: obj({ vote_id: { type: "string", description: "A vote_id from get_bill." } }, ["vote_id"]),
    annotations: READ_ONLY,
    run: getVote,
  },
  // COPY: Neon
  {
    name: "search_people",
    title: "Search people",
    description:
      "Find sitting legislators by name, district, or committee, up to 25 people, with a person_id for the other tools. Free.",
    inputSchema: obj(
      {
        query: { type: "string", description: "Words or a name." },
        state: { type: "string", description: "Two-letter code of one legislature, such as wa. Optional." },
        chamber: { type: "string", enum: ["lower", "upper"], description: "House (lower) or Senate (upper). Optional." },
        limit: { type: "integer", minimum: 1, maximum: SEARCH_PEOPLE_CAP, description: "How many people, up to 25. Default 10." },
      },
      ["query"],
    ),
    annotations: READ_ONLY,
    run: searchPeople,
  },
  // COPY: Neon
  {
    name: "get_person",
    title: "Get a person",
    description:
      "One legislator: seat, contact links, committees, the latest 25 bills they sponsored, and the latest 20 votes. Free.",
    inputSchema: obj({ person_id: { type: "string", description: "A person_id from search_people." } }, ["person_id"]),
    annotations: READ_ONLY,
    run: getPerson,
  },
  // COPY: Neon
  {
    name: "get_person_votes",
    title: "Get a person's votes",
    description:
      "One legislator's roll call votes, newest first, up to 100 a call, with a cursor for older pages. Free.",
    inputSchema: obj(
      {
        person_id: { type: "string", description: "A person_id from search_people." },
        session: { type: "string", description: "A session id from get_person_votes' sessions. Optional." },
        cursor: { type: "string", description: "The cursor from the previous page. Optional." },
        limit: { type: "integer", minimum: 1, maximum: PERSON_VOTES_PAGE_CAP, description: "How many votes, up to 100. Default 40." },
      },
      ["person_id"],
    ),
    annotations: READ_ONLY,
    run: getPersonVotes,
  },
  // COPY: Neon
  {
    name: "get_committee",
    title: "Get a committee",
    description: "One committee: its members, its next hearings, and its latest 25 past hearings. Free.",
    inputSchema: obj(
      { committee_id: { type: "string", description: "A committee_id from get_person." } },
      ["committee_id"],
    ),
    annotations: READ_ONLY,
    run: getCommittee,
  },
  // COPY: Neon
  {
    name: "get_hearings",
    title: "Get hearings",
    description: "Hearings by legislature, committee, and date, up to 50 a call, with each agenda's bills. Free.",
    inputSchema: obj({
      state: { type: "string", description: "Two-letter code of one legislature, such as wa. Optional." },
      committee_id: { type: "string", description: "Only this committee's hearings. Optional." },
      from: { type: "string", description: "A date, YYYY-MM-DD. Optional." },
      to: { type: "string", description: "A date, YYYY-MM-DD. A date already past lists past hearings. Optional." },
      limit: { type: "integer", minimum: 1, maximum: HEARINGS_CAP, description: "How many hearings, up to 50. Default 20." },
    }),
    annotations: READ_ONLY,
    run: getHearings,
  },
  // COPY: Neon
  {
    name: "get_dashboard",
    title: "Get a dashboard",
    description:
      "One legislature's dashboard for one bill type: every panel's figures and their sources. One legislature and one bill type a call. Free.",
    inputSchema: obj(
      {
        scope: { type: "string", description: "A two-letter legislature code, such as wa." },
        type: { type: "string", enum: [...BILL_TYPE_GROUPS], description: "A dashboard bill type. Default all." },
        panel: { type: "string", enum: PANEL_NAMES, description: "Only this panel. Optional." },
      },
      ["scope"],
    ),
    annotations: READ_ONLY,
    run: getDashboard,
  },
  // COPY: Neon
  {
    name: "get_trends",
    title: "Get trends",
    description: "A legislature's weekly bill counts for one bill type, up to 104 weeks, newest last. Free.",
    inputSchema: obj(
      {
        scope: { type: "string", description: "A two-letter legislature code, such as wa." },
        type: { type: "string", enum: [...BILL_TYPE_GROUPS], description: "A dashboard bill type. Default all." },
        weeks: { type: "integer", minimum: 1, maximum: TRENDS_CAP, description: "How many weeks back, up to 104. Default 104." },
      },
      ["scope"],
    ),
    annotations: READ_ONLY,
    run: getTrends,
  },
  // COPY: Neon
  {
    name: "get_district",
    title: "Get a district",
    description: "One district on a district map, with its current members and its figures. One district a call. Free.",
    inputSchema: obj(
      {
        map: { type: "string", description: "A district map key, such as wa-lower." },
        district: { type: "string", description: "A district code, such as 43, or its id." },
      },
      ["map", "district"],
    ),
    annotations: READ_ONLY,
    run: getDistrict,
  },
  // COPY: Neon
  {
    name: "get_ai_answers",
    title: "Get saved AI answers",
    description: "The public saved AI answers for a bill version, up to 10, newest first. Free.",
    inputSchema: obj(
      { subject: { type: "string", description: "bill_version:<version_id> for a bill version's saved answers." } },
      ["subject"],
    ),
    annotations: READ_ONLY,
    run: getAiAnswers,
  },
  {
    name: "list_workspaces",
    title: "List my workspaces",
    description:
      "The user's Kestrel workspaces on the Advocate, Team, or Firm plan, and the lists in each with their bill counts. Advocate and up.",
    inputSchema: obj({}),
    annotations: READ_ONLY,
    run: (ctx) => listWorkspaces(ctx),
  },
  {
    name: "get_list",
    title: "Get a list",
    description: "The bills on one list, up to 200, with each bill's stage and last action. Advocate and up.",
    inputSchema: obj({ workspace, list_id: { type: "string", description: "A list_id from list_workspaces." } }, ["workspace", "list_id"]),
    annotations: READ_ONLY,
    run: getList,
  },
  {
    name: "recent_events",
    title: "Recent events on my bills",
    description:
      "What happened to the bills on a workspace's lists (new actions, votes, versions, hearings) since a date, newest first. Up to 100 events and 30 days back. Advocate and up.",
    inputSchema: obj(
      {
        workspace,
        list_id: { type: "string", description: "Only this list's bills. Optional." },
        since: { type: "string", description: "A date such as 2027-02-01. Default 7 days ago; at most 30 days back." },
        limit: { type: "integer", minimum: 1, maximum: EVENT_CAP, description: "Up to 100. Default 100." },
      },
      ["workspace"],
    ),
    annotations: READ_ONLY,
    run: recentEvents,
  },
  // COPY: Neon
  {
    name: "get_workspace_insights",
    title: "Get workspace insights",
    description:
      "One Team or Firm workspace's dashboard: its pipeline, this week, cutoffs, positions, districts, votes, sponsors, team, and allies, each with its sources and as-of time. One panel or all. Team and Firm.",
    inputSchema: obj(
      {
        workspace,
        panel: { type: "string", enum: [...WORKSPACE_PANELS], description: "Only this panel. Optional." },
      },
      ["workspace"],
    ),
    annotations: READ_ONLY,
    run: getWorkspaceInsights,
  },
  // COPY: Neon
  {
    name: "get_workspace_trends",
    title: "Get workspace trends",
    description:
      "A Team or Firm workspace's tracked bills by day, by stage group and position, up to 120 days. Team and Firm.",
    inputSchema: obj(
      {
        workspace,
        side: { type: "string", enum: [...TREND_SIDES], description: "All bills, support, or oppose. Default all." },
        days: { type: "integer", minimum: 1, maximum: TREND_DAYS, description: "How many days back, up to 120. Default 120." },
      },
      ["workspace"],
    ),
    annotations: READ_ONLY,
    run: getWorkspaceTrends,
  },
  // COPY: Neon
  {
    name: "find_bills",
    title: "Find bills",
    description:
      "Find bills by sponsor, stage, committee, introduced or last-action date, bill type, up to 10 states, and words, newest action first. Returns up to 50 bills, a stable cursor for the next page, and the matching total (capped at 10,000). Free.",
    inputSchema: obj({
      sponsor: { type: "string", description: "A person_id from search_people: a live sponsor of the bill. Optional." },
      stage: {
        type: "string",
        description:
          "introduced, in_committee, passed_committee, passed_one_chamber (or passed_1_chamber), passed_origin, in_second_chamber, passed_both, to_executive, enacted, vetoed, or dead. passed_one_chamber means passed_origin or in_second_chamber; passed_both means passed_both or to_executive. Optional.",
      },
      committee: { type: "string", description: "A committee_id: a committee that acted on, voted on, or sponsored the bill. Optional." },
      introduced_from: { type: "string", description: "A date, YYYY-MM-DD. Optional." },
      introduced_to: { type: "string", description: "A date, YYYY-MM-DD. Optional." },
      last_action_from: { type: "string", description: "A date, YYYY-MM-DD. Optional." },
      last_action_to: { type: "string", description: "A date, YYYY-MM-DD. Optional." },
      type: { type: "string", description: "A dashboard bill type, or a source bill type such as HB. Optional." },
      states: {
        type: "array",
        items: { type: "string" },
        maxItems: 10,
        description: "Up to 10 two-letter legislature codes, such as wa. Optional.",
      },
      query: { type: "string", description: "Words or a bill number to search for. Optional." },
      cursor: { type: "string", description: "The cursor from the previous page. Optional." },
      limit: { type: "integer", minimum: 1, maximum: FIND_BILLS_CAP, description: "How many bills, up to 50. Default 50." },
    }),
    annotations: READ_ONLY,
    run: findBillsTool,
  },
  // COPY: Neon
  {
    name: "count_bills",
    title: "Count bills",
    description:
      "Count bills with the same filters as find_bills, grouped by stage, state, committee, sponsor party, or introduction month. Returns exact counts. Free.",
    inputSchema: obj(
      {
        sponsor: { type: "string", description: "A person_id from search_people: a live sponsor of the bill. Optional." },
        stage: {
          type: "string",
          description:
            "introduced, in_committee, passed_committee, passed_one_chamber (or passed_1_chamber), passed_origin, in_second_chamber, passed_both, to_executive, enacted, vetoed, or dead. passed_one_chamber means passed_origin or in_second_chamber; passed_both means passed_both or to_executive. Optional.",
        },
        committee: { type: "string", description: "A committee_id. Optional." },
        introduced_from: { type: "string", description: "A date, YYYY-MM-DD. Optional." },
        introduced_to: { type: "string", description: "A date, YYYY-MM-DD. Optional." },
        last_action_from: { type: "string", description: "A date, YYYY-MM-DD. Optional." },
        last_action_to: { type: "string", description: "A date, YYYY-MM-DD. Optional." },
        type: { type: "string", description: "A dashboard bill type, or a source bill type such as HB. Optional." },
        states: {
          type: "array",
          items: { type: "string" },
          maxItems: 10,
          description: "Up to 10 two-letter legislature codes, such as wa. Optional.",
        },
        query: { type: "string", description: "Words or a bill number to search for. Optional." },
        group_by: {
          type: "string",
          enum: [...GROUP_BY],
          description: "How to group the counts.",
        },
      },
      ["group_by"],
    ),
    annotations: READ_ONLY,
    run: countBillsTool,
  },
  // COPY: Neon
  {
    name: "compare_votes",
    title: "Compare votes",
    description:
      "Compare two legislators' Aye and Nay votes in one session, or one legislator with their party's majority. Returns agreement counts and up to 50 disagreements or breaks from party. Excused and other positions, and committee signatures, are counted apart. Free.",
    inputSchema: obj(
      {
        person_id: { type: "string", description: "A person_id from search_people." },
        compare_with: { type: "string", description: "A second person_id to compare with. Leave out for the party-majority comparison." },
        session: { type: "string", description: "A session_id from get_person_votes' sessions." },
        limit: { type: "integer", minimum: 1, maximum: COMPARE_VOTES_CAP, description: "How many roll calls to list, up to 50. Default 50." },
      },
      ["person_id", "session"],
    ),
    annotations: READ_ONLY,
    run: compareVotesTool,
  },
  // COPY: Neon
  {
    name: "find_lobbying",
    title: "Find lobbying filings",
    description:
      "Find stored lobbying filings (Washington PDC, federal LD-2, and the other states Kestrel holds) by client, filer or firm, bill, LDA issue code, and period. Returns up to 50 filings with amounts as filed (some states give a pay range or no amount), positions where the report states one, and the official source link. Free.",
    inputSchema: obj({
      client: { type: "string", description: "Words in the client's published name, or an organization id. Optional." },
      filer: { type: "string", description: "Words in the filer's or firm's published name. Optional." },
      bill_id: { type: "string", description: "A bill_id from find_bills or search_bills. Optional." },
      issue: { type: "string", description: "An LDA issue code, such as HOU. Optional." },
      period_from: { type: "string", description: "A date, YYYY-MM-DD. Optional." },
      period_to: { type: "string", description: "A date, YYYY-MM-DD. Optional." },
      limit: { type: "integer", minimum: 1, maximum: LOBBYING_CAP, description: "How many filings, up to 50. Default 50." },
    }),
    annotations: READ_ONLY,
    run: findLobbyingTool,
  },
  {
    name: "find_rules",
    title: "Find agency rules",
    description:
      "Find Washington State Register and Federal Register rule filings by words or document number, state (wa or us), or open comment period. Returns up to 25 filings with dates and the official link. Free.",
    inputSchema: obj({
      query: { type: "string", description: "Words in the title or summary, or a document number. Optional." },
      state: { type: "string", description: "wa or us. Optional." },
      open_comments: { type: "boolean", description: "Only filings whose comment period is open. Optional." },
      limit: { type: "integer", minimum: 1, maximum: RULES_CAP, description: "How many filings, up to 25. Default 10." },
    }),
    annotations: READ_ONLY,
    run: findRulesTool,
  },
  {
    name: "get_rule",
    title: "Read a rule filing",
    description:
      "One rule filing with its rulemaking's filings, rule hearings, code sections, statutes, and linked bills. Free.",
    inputSchema: obj({
      rule_id: { type: "string", description: "A rule_id from find_rules. Optional when document_number is given." },
      document_number: { type: "string", description: "A register document number. Optional." },
      state: { type: "string", description: "wa or us, to narrow a document number. Optional." },
    }),
    annotations: READ_ONLY,
    run: getRuleTool,
  },
  {
    name: "get_organization",
    title: "Read an organization",
    description:
      "An organization's lobbying record: reported spending by place and period (up to 25; a range has a low and a high end, and places are never added together) and the bills its reports name (up to 25). A null count of bills is unknown, not 0: bills_note says why. A name that matches several returns them to choose from. Free.",
    inputSchema: obj({
      organization_id: { type: "string", description: "An organization id. Optional when name is given." },
      name: { type: "string", description: "Words in the organization's name. Optional." },
    }),
    annotations: READ_ONLY,
    run: getOrganizationTool,
  },
  {
    name: "get_agency",
    title: "Read an agency",
    description:
      "A rulemaking agency with its open comment periods (up to 25) and newest filings (up to 15). A name that matches several returns them to choose from. Free.",
    inputSchema: obj({
      agency_id: { type: "string", description: "An agency_id from find_rules. Optional when name is given." },
      name: { type: "string", description: "Words in the agency's name. Optional." },
      state: { type: "string", description: "wa or us. Optional." },
    }),
    annotations: READ_ONLY,
    run: getAgencyTool,
  },
];

export const TOOL_BY_NAME = new Map<string, ToolDef>(TOOLS.map((t) => [t.name, t]));
