// Workspace dashboards (spec section 7, "Workspace dashboard"; K-16, docs/decisions/0021).
//
// Every panel reads precomputed rows: app.ws_pipeline and app.ws_panels, which the insights job
// on the worker server rewrites every 10 minutes (AGENTS.md rule 25). Opening the page runs only
// key lookups. The job writes one set of rows per client (a null client for bills without one);
// the whole-workspace view merges them, counting each bill once.
//
// Both checks apply (rules 15 and 16): row-level security (app.can_read limits a guest to their
// client) and an explicit workspace filter, plus the guest's client in the query itself. A guest's
// rows keep only the bills on their client's lists, the bills they can open (decision 0147).
import type { WorkspaceTx } from "@/lib/db";
import { ACROSS_LEGISLATURES_ZONE } from "@/lib/format";
import { OPEN_ITEMS } from "@/lib/data/openItems";

export const PANELS = [
  "pipeline",
  "this_week",
  "movers",
  "scoreboard",
  "stale",
  "states",
  "attention",
  "cutoffs",
  "districts",
  "votes",
  "sponsors",
  "team",
  "allies",
] as const;
export type InsightPanel = (typeof PANELS)[number];

// Placeholder titles for the K-238 and K-239 panels until Neon's words arrive (decision 0315).
export const INSIGHT_TITLES: Record<InsightPanel, string> = {
  pipeline: "Pipeline",
  this_week: "This week",
  movers: "Movers",
  scoreboard: "Position scoreboard",
  stale: "Stale bills",
  states: "Tracked bills by state",
  attention: "Needs attention",
  cutoffs: "Cutoffs",
  districts: "Your bills by district",
  // Placeholders for the K-240 panels until Neon's words arrive (decision 0316).
  votes: "Recorded votes",
  sponsors: "Sponsor strength",
  // Placeholder for the K-242 panel until Neon's words arrive (decision 0318).
  team: "Team this week",
  // Placeholder for the K-244 panel until Neon's words arrive (decision 0321).
  allies: "Allies and opponents",
};

/** The panels a dashboard with nothing in them says in one line each (K-1063, decision 0927). */
export const QUIET_WORDS = {
  cutoffs: "No cutoffs in the next 14 days for tracked bills.",
  this_week: "Nothing scheduled for tracked bills.",
  votes: "No recorded votes on tracked bills in the last 7 days.",
  sponsors: "No open bills you support.",
  allies: "No organizations have signed in at committee hearings on these bills yet.",
  stale: "No stale bills.",
} as const;
export type QuietPanel = keyof typeof QUIET_WORDS;

/** The panels with no rows, in the page's order. */
export function quietPanels(
  view: Pick<Insights, "cutoffs" | "thisWeek" | "votes" | "sponsors" | "allies" | "stale">,
): QuietPanel[] {
  const empty: Record<QuietPanel, boolean> = {
    cutoffs: view.cutoffs.upcoming.length === 0 && view.cutoffs.missed.length === 0,
    this_week: view.thisWeek.length === 0,
    votes: view.votes.length === 0,
    sponsors: view.sponsors.length === 0,
    allies: view.allies.length === 0,
    stale: view.stale.length === 0,
  };
  return (Object.keys(QUIET_WORDS) as QuietPanel[]).filter((p) => empty[p]);
}

/** Every source behind several panels, each once at its newest time. */
export function sourcesOf(metas: readonly PanelMeta[]): Source[] {
  return mergeSources(metas.map((m) => m.sources));
}

/** The needs-attention counts, in the order the panel lists them (decision 0315). */
export const ATTENTION_KEYS = ["cutoff_risk", "hearings", "votes", "review", "no_position"] as const;
export type AttentionKey = (typeof ATTENTION_KEYS)[number];

/** The words each attention key carries, shared by the panel and the AI facts (K-729). */
export const ATTENTION_WORDS: Record<AttentionKey, string> = {
  cutoff_risk: "Bills you support facing a cutoff",
  hearings: "Bills on a hearing",
  votes: "Bills voted on",
  review: "Positions to review",
  no_position: "Bills with no position",
};

export type Source = { adapter: string | null; asOf: string | null };

/** The holder a precomputed row belongs to: the workspace itself, or one of its clients (K-600). */
export type HolderFields = { clientId?: string | null; clientName?: string | null };

export type PipelineCell = {
  stage: string;
  position: string;
  billIds: string[];
  movedBillIds: string[];
};

/** Who signed in on a hearing item (Washington CSI): organizations by position, and the people
 * signing in for themselves as counts only (AGENTS.md rule 11). */
export type Testimony = {
  orgs: Record<"pro" | "con" | "other", number>;
  org_names: Record<"pro" | "con" | "other", string[]>;
  people: Record<"pro" | "con" | "other", number>;
};

export type HearingRow = HolderFields & {
  kind: "hearing" | "vote";
  at: string;
  /** The hearing's date in its legislature's zone, and that zone (K-238; older rows lack them). */
  day?: string;
  tz?: string;
  abbr?: string;
  legislature?: string;
  status: string | null;
  location: string | null;
  committee: string | null;
  agenda_url?: string | null;
  item_id?: string;
  testimony?: Testimony;
  bill_id: string;
  identifier: string;
  title: string;
  position: string;
};

/** A cutoff row a job before K-238 wrote into this week; kept readable until the job reruns. */
export type LegacyCutoffRow = { kind: "cutoff"; on: string; label: string; url: string | null; bill_ids: string[] };

export type WeekRow = HearingRow | LegacyCutoffRow;

/** A cutoff in the next 14 days and the open tracked bills it still binds, by side (decision 0315). */
export type UpcomingCutoff = HolderFields & {
  kind: "upcoming";
  id: string;
  cutoff_kind: string;
  chamber: string | null;
  chamber_name: string | null;
  on: string;
  label: string;
  exempt_note: string | null;
  url: string | null;
  days_left: number;
  abbr: string;
  legislature: string;
  /** Support grades: these die at the cutoff unless they move. */
  risk_bill_ids: string[];
  /** Oppose grades: these are still alive until the cutoff. */
  threat_bill_ids: string[];
  other_bill_ids: string[];
};

/** An open tracked bill that a passed cutoff of the current session still binds. */
export type MissedCutoff = HolderFields & {
  kind: "missed";
  bill_id: string;
  identifier: string;
  title: string;
  position: string;
  on: string;
  label: string;
  exempt_note: string | null;
  url: string | null;
  abbr: string;
  cutoff_kind: string;
};

/** One district map's index row: a layer and state with figures (K-239). */
export type DistrictMapRow = HolderFields & {
  layer: "congress" | "upper" | "lower";
  abbr: string;
  bill_ids: string[];
  members: number;
  bbox: number[] | null;
  /** Casts with no linked person on the graded bills this map covers, as a total and by bill. */
  unlinked_casts: number;
  unlinked_by_bill?: Record<string, number>;
};

export type MoverRow = HolderFields & {
  bill_id: string;
  identifier: string;
  title: string;
  position: string;
  value: number;
  change: number;
  as_of: string;
};

/** A mover's 7-day change in whole percentage points, as the table prints it. */
export function moverPoints(change: number): number {
  const p = Math.round(change * 100);
  return p === 0 ? 0 : p;
}

/** One row per bill, the 10 largest changes first, leaving out a change that rounds to 0 points
 * ("Up 0 points" says nothing; UI test 2026-11-25, N-07). */
export function topMovers(rows: MoverRow[]): MoverRow[] {
  const movers = new Map<string, MoverRow>();
  for (const r of rows) if (!movers.has(r.bill_id)) movers.set(r.bill_id, r);
  return [...movers.values()]
    .filter((m) => moverPoints(m.change) !== 0)
    .sort((a, b) => Math.abs(b.change) - Math.abs(a.change))
    .slice(0, 10);
}

export type ScoreRow = HolderFields & { position: string; bill_ids: string[]; moved_bill_ids: string[] };

export type StaleRow = HolderFields & {
  bill_id: string;
  identifier: string;
  title: string;
  position: string;
  stage: string;
  last_action_on: string;
  days: number;
};

/** One legislature and position, as the insights job stores it (decision 0145). */
type StatePositionRow = HolderFields & {
  abbr: string;
  name: string;
  position: string;
  bill_ids: string[];
  moved_bill_ids: string[];
  /** Tracked bills on a hearing agenda in the next 14 days, and changing the code (K-594); absent
   * in rows written before it. */
  hearing_bill_ids?: string[];
  code_bill_ids?: string[];
};

/** One legislature on the workspace map: every client merged, each bill counted once. */
export type StateRow = {
  /** A state's postal code in lower case, or "us" for Congress. */
  abbr: string;
  name: string;
  billIds: string[];
  movedBillIds: string[];
  /** The bills under each position the workspace or a client holds. */
  byPosition: Record<string, string[]>;
  /** The map's law overlays (K-594, decision 0622): undefined until the job writes them. */
  hearingBillIds?: string[];
  codeBillIds?: string[];
};

/** Merges the job's rows (one per client, legislature and position) into one row per legislature. */
export function mergeStates(rows: StatePositionRow[]): StateRow[] {
  const out = new Map<string, StateRow>();
  for (const r of rows) {
    const s = out.get(r.abbr) ?? { abbr: r.abbr, name: r.name, billIds: [], movedBillIds: [], byPosition: {} };
    s.billIds = uniq([...s.billIds, ...(r.bill_ids ?? [])]);
    s.movedBillIds = uniq([...s.movedBillIds, ...(r.moved_bill_ids ?? [])]);
    s.byPosition[r.position] = uniq([...(s.byPosition[r.position] ?? []), ...(r.bill_ids ?? [])]);
    if (r.hearing_bill_ids) s.hearingBillIds = uniq([...(s.hearingBillIds ?? []), ...r.hearing_bill_ids]);
    if (r.code_bill_ids) s.codeBillIds = uniq([...(s.codeBillIds ?? []), ...r.code_bill_ids]);
    out.set(r.abbr, s);
  }
  // Congress first, as on the public dashboards, then the states by name.
  return [...out.values()].sort((a, b) => (a.abbr === "us" ? -1 : b.abbr === "us" ? 1 : a.name.localeCompare(b.name)));
}

/** A member who voted against their party's majority on a roll call (K-240). */
export type VoteSplit = { person_id: string; name: string | null; party: string; position: "aye" | "nay" };

/** One roll call on a tracked bill in the last 7 days, for one holder's position (decision 0316). */
export type VoteRow = HolderFields & {
  vote_id: string;
  bill_id: string;
  identifier: string;
  title: string;
  position: string;
  abbr: string;
  chamber: string | null;
  /** The committee's name, or null for a floor vote. */
  committee: string | null;
  voted_on: string;
  vote_order?: number;
  motion: string;
  motion_kind: string;
  direction: number | null;
  result: "pass" | "fail" | null;
  ayes: number;
  nays: number;
  margin: number;
  close: boolean;
  /** Whether the result went the holder's way; null when they take no side or it is unknown. */
  our_way: boolean | null;
  split_count: number;
  splits: VoteSplit[];
};
export const VOTE_GROUPS = ["our_way", "against", "close", "splits"] as const;
export type VoteGroup = (typeof VOTE_GROUPS)[number];

export type SponsorPrime = {
  person_id: string;
  name: string;
  party: string | null;
  majority: boolean | null;
  /** Bills this member is prime sponsor of in the session, and how many passed their origin. */
  sponsored: number;
  passed: number;
};

/** One open bill a holder supports, with the strength of its sponsors (decision 0316). */
export type SponsorRow = HolderFields & {
  bill_id: string;
  identifier: string;
  title: string;
  position: string;
  stage: string;
  abbr: string;
  chamber: string | null;
  majority_party: string | null;
  prime: SponsorPrime | null;
  cosponsors: number;
  majority_cosponsors: number;
  /** Every sponsor with a known party sits in the minority. */
  minority_only: boolean;
};
export const SPONSOR_GROUPS = ["minority_only", "majority_prime"] as const;
export type SponsorGroup = (typeof SPONSOR_GROUPS)[number];

/** One member's last 7 days, as the job wrote it (decision 0318). Members only, never guests. */
export type TeamMemberRow = {
  kind: "member";
  user_id: string;
  name: string;
  role: string;
  position_bill_ids: string[];
  note_bill_ids: string[];
  contacts_by_bill: Record<string, number>;
  /** Contacts logged on no tracked bill. */
  contacts_other: number;
};
export type TeamView = {
  members: (TeamMemberRow & { contacts: number })[];
  /** Tracked bills no list item assigns to anyone. */
  unassigned: string[];
};
export const TEAM_MEASURES = ["positions", "notes", "contacts", "unassigned"] as const;
export type TeamMeasure = (typeof TEAM_MEASURES)[number];

export type PanelMeta = {
  sources: Source[];
  computedAt: Date | null;
  /** The zone for the panel's times: its bills' legislature's, or Washington's when they span
   * several (decision 0114). */
  timeZone?: string;
};

/** The newest time any panel was computed: the page's one "Updated" time (K-600, K-729). */
export function newestComputedAt(meta: Record<InsightPanel, PanelMeta>): Date | null {
  return Object.values(meta).reduce<Date | null>(
    (last, m) => (!m.computedAt ? last : !last || m.computedAt > last ? m.computedAt : last),
    null,
  );
}

/** One organization that signed in on the viewer's supported or opposed bills (K-244): the bills
 * where it took the holder's side and the bills where it took the other. Organizations only
 * (AGENTS.md rule 11). In the whole-workspace view a bill two clients hold on opposite sides
 * counts on both sides. */
export type AllyRow = HolderFields & {
  org_id: string;
  name: string;
  same_bill_ids: string[];
  other_bill_ids: string[];
  /** "WA HB 1000" by bill id, for the bills listed in place of a percentage. */
  identifier_by_bill: Record<string, string>;
};

/** Below this many bills behind a row, the panel lists the bills instead of a percentage. */
export const ALLY_MIN_BILLS = 20;
/** Organizations the panel shows, most bills in common first. */
export const ALLY_ROWS = 15;
export const ALLY_SIDES = ["same", "other"] as const;
export type AllySide = (typeof ALLY_SIDES)[number];

export type Insights = {
  pipeline: PipelineCell[];
  thisWeek: WeekRow[];
  attention: Record<AttentionKey, string[]>;
  cutoffs: { upcoming: UpcomingCutoff[]; missed: MissedCutoff[] };
  districts: DistrictMapRow[];
  votes: VoteRow[];
  sponsors: SponsorRow[];
  /** The team panel, or null for a guest or a one-client view (the job writes it on the
   * workspace's own row only). */
  team: TeamView | null;
  allies: AllyRow[];
  /** Every legislature the workspace (or the guest's client) tracks, for the filter. */
  legislatures: { abbr: string; name: string }[];
  /** The legislature filter in force, or null for all. */
  legislature: string | null;
  movers: MoverRow[];
  scoreboard: ScoreRow[];
  stale: StaleRow[];
  states: StateRow[];
  meta: Record<InsightPanel, PanelMeta>;
  /** Distinct bills behind the view. */
  billCount: number;
};

const UUID = /^[0-9a-f-]{36}$/i;

const uniq = (ids: string[]) => [...new Set(ids)].sort();

/** The client scope for a query: a guest always gets their own client. */
function scope(tx: WorkspaceTx, clientId: string | null, params: unknown[], col = "client_id"): string {
  const client = tx.ws.role === "guest" ? tx.ws.clientId : clientId;
  if (!client) return "";
  params.push(client);
  return ` and ${col} = $${params.length}`;
}

function mergeSources(lists: Source[][]): Source[] {
  const newest = new Map<string, string | null>();
  for (const list of lists) {
    for (const s of list) {
      const key = s.adapter ?? "";
      const prev = newest.get(key);
      if (prev === undefined || (s.asOf && (!prev || s.asOf > prev))) newest.set(key, s.asOf);
    }
  }
  return [...newest].map(([adapter, asOf]) => ({ adapter: adapter || null, asOf }));
}


/** The bills a client guest can open: those on their client's lists, as billRows and the bill
 * page find them under row-level security. Null for a firm member, who sees every holder's rows. */
async function guestBills(tx: WorkspaceTx): Promise<Set<string> | null> {
  if (tx.ws.role !== "guest") return null;
  if (!tx.ws.clientId) return new Set();
  const { rows } = await tx.client.query<{ bill_id: string }>(
    `select distinct wi.bill_id from ${OPEN_ITEMS} where wi.workspace_id = $1 and wi.client_id = $2`,
    [tx.ws.id, tx.ws.clientId],
  );
  return new Set(rows.map((r) => r.bill_id));
}

/** A precomputed row cut to the bills in `keep`, or null when none of its bills is left. The job
 * counts a client's position on a bill another list tracks (decision 0143); a guest cannot open
 * that bill, so their counts leave it out (decision 0147). The legislature filter (decision 0315)
 * cuts the same way. Works on any panel's row shape: a `bill_id`, and any number of arrays whose
 * key ends in `bill_ids`, and any map of counts by bill whose key ends in `_by_bill`. A row whose arrays
 * all start empty (a date-only cutoff) is kept, unless a legislature filter is on and the row names
 * another legislature in `abbr`. */
export function visibleRow<T>(row: T, keep: Set<string> | null, legislature: string | null = null): T | null {
  if (!keep) return row;
  const r = row as Record<string, unknown>;
  if (typeof r.bill_id === "string" && !keep.has(r.bill_id)) return null;
  const out: Record<string, unknown> = { ...r };
  let before = 0;
  let after = 0;
  for (const [k, v] of Object.entries(r)) {
    if (!k.endsWith("bill_ids") || !Array.isArray(v)) continue;
    const ids = (v as string[]).filter((id) => keep.has(id));
    before += v.length;
    after += ids.length;
    out[k] = ids;
  }
  for (const [k, v] of Object.entries(r)) {
    if (!k.endsWith("_by_bill") || !v || typeof v !== "object" || Array.isArray(v)) continue;
    out[k] = Object.fromEntries(Object.entries(v as Record<string, number>).filter(([id]) => keep.has(id)));
  }
  if (before > 0 && after === 0) return null;
  if (before === 0 && legislature && typeof r.abbr === "string" && r.abbr !== legislature) return null;
  return out as T;
}

/** The two-letter code of a legislature filter, or null. */
export function legislatureParam(raw: string | undefined | null): string | null {
  return raw && /^[a-z]{2}$/.test(raw) ? raw : null;
}

/** The workspace's tracked bills in one legislature, intersected with a guest's bills. */
async function legislatureBills(tx: WorkspaceTx, abbr: string, guest: Set<string> | null): Promise<Set<string>> {
  const { rows } = await tx.client.query<{ bill_id: string }>(
    `select distinct wi.bill_id from ${OPEN_ITEMS}
       join core.bills b on b.id = wi.bill_id
       join core.jurisdictions j on j.id = b.jurisdiction_id
      where wi.workspace_id = $1 and j.abbr = $2 and j.kind in ('federal', 'state', 'territory', 'district')`,
    [tx.ws.id, abbr],
  );
  const ids = rows.map((r) => r.bill_id);
  return new Set(guest ? ids.filter((id) => guest.has(id)) : ids);
}

function visibleRows<T>(rows: T[], keep: Set<string> | null, legislature: string | null = null): T[] {
  if (!keep) return rows;
  return rows.flatMap((r) => {
    const v = visibleRow(r, keep, legislature);
    return v ? [v] : [];
  });
}

export async function insights(
  tx: WorkspaceTx,
  clientId: string | null = null,
  legislature: string | null = null,
): Promise<Insights> {
  if (clientId && !UUID.test(clientId)) clientId = null;
  legislature = legislatureParam(legislature);
  const guest = await guestBills(tx);
  const keep = legislature ? await legislatureBills(tx, legislature, guest) : guest;
  const p1: unknown[] = [tx.ws.id];
  // Three independent reads, sent together (K-1063).
  const pipeRead = tx.client.query<{ stage: string; position: string; bill_ids: string[]; moved_bill_ids: string[] }>(
    `select stage, position, bill_ids, moved_bill_ids from app.ws_pipeline where workspace_id = $1${scope(tx, clientId, p1)}`,
    p1,
  );
  const p2: unknown[] = [tx.ws.id];
  const panelsRead = tx.client.query<{
    panel: InsightPanel;
    rows: unknown[];
    sources: { adapter: string | null; as_of: string | null }[];
    computed_at: Date;
    clientId: string | null;
  }>(
    // The fiscal roll-up has its own page and reader (lib/data/fiscalRollup.ts).
    `select panel, rows, sources, computed_at, client_id as "clientId" from app.ws_panels
      where workspace_id = $1 and panel <> 'fiscal'${scope(tx, clientId, p2)}`,
    p2,
  );
  // The holder names, so a position from a client says whose it is (K-600, audit W2).
  const namesRead = tx.client.query<{ id: string; name: string }>(
    "select id, name from app.clients where workspace_id = $1 and archived_at is null",
    [tx.ws.id],
  );
  const [pipe, panels, names] = await Promise.all([pipeRead, panelsRead, namesRead]);
  const cells = new Map<string, PipelineCell>();
  for (const r of visibleRows(pipe.rows, keep)) {
    const key = `${r.stage}|${r.position}`;
    const c = cells.get(key) ?? { stage: r.stage, position: r.position, billIds: [], movedBillIds: [] };
    c.billIds = uniq([...c.billIds, ...(r.bill_ids ?? [])]);
    c.movedBillIds = uniq([...c.movedBillIds, ...(r.moved_bill_ids ?? [])]);
    cells.set(key, c);
  }

  const clientNames = new Map(names.rows.map((c) => [c.id, c.name]));

  const meta = Object.fromEntries(PANELS.map((p) => [p, { sources: [], computedAt: null, timeZone: ACROSS_LEGISLATURES_ZONE }])) as unknown as Record<
    InsightPanel,
    PanelMeta
  >;
  const srcLists: Record<string, Source[][]> = {};
  const rows: Record<string, unknown[]> = {};
  // The legislature menu lists every legislature the viewer's bills are in, whatever the filter.
  const legislatures = new Map<string, string>();
  for (const r of panels.rows) {
    (srcLists[r.panel] ??= []).push((r.sources ?? []).map((s) => ({ adapter: s.adapter, asOf: s.as_of })));
    const holder: HolderFields = {
      clientId: r.clientId,
      clientName: r.clientId ? clientNames.get(r.clientId) ?? null : null,
    };
    const panelRows = (r.rows ?? []).map((row) =>
      row && typeof row === "object" ? { ...(row as Record<string, unknown>), ...holder } : row,
    );
    const kept = visibleRows(panelRows, keep, legislature);
    (rows[r.panel] ??= []).push(...kept);
    if (r.panel === "states") {
      for (const s of visibleRows(panelRows as StatePositionRow[], guest)) legislatures.set(s.abbr, s.name);
    }
    const m = meta[r.panel];
    if (m && (!m.computedAt || new Date(r.computed_at) < m.computedAt)) m.computedAt = new Date(r.computed_at);
  }
  for (const p of PANELS) meta[p].sources = mergeSources(srcLists[p] ?? []);

  // This week: one hearing row per bill and hearing; cutoffs merged by date and label.
  const week: WeekRow[] = [];
  const seen = new Set<string>();
  // A job before K-238 wrote cutoffs here; its next run moves them to the cutoffs panel.
  const legacyCutoffs = new Map<string, LegacyCutoffRow>();
  for (const r of (rows.this_week ?? []) as WeekRow[]) {
    if (r.kind === "cutoff") {
      const key = `${r.on}|${r.label}`;
      const c = legacyCutoffs.get(key);
      if (c) c.bill_ids = uniq([...c.bill_ids, ...r.bill_ids]);
      else {
        const copy = { ...r, bill_ids: uniq(r.bill_ids) };
        legacyCutoffs.set(key, copy);
        week.push(copy);
      }
    } else {
      const key = `${r.bill_id}|${r.at}|${r.committee}`;
      if (!seen.has(key)) {
        seen.add(key);
        week.push(r);
      }
    }
  }
  week.sort((a, b) => (a.kind === "cutoff" ? a.on : a.at).localeCompare(b.kind === "cutoff" ? b.on : b.at));

  const score = new Map<string, ScoreRow>();
  for (const r of (rows.scoreboard ?? []) as ScoreRow[]) {
    const s = score.get(r.position) ?? { position: r.position, bill_ids: [], moved_bill_ids: [] };
    s.bill_ids = uniq([...s.bill_ids, ...r.bill_ids]);
    s.moved_bill_ids = uniq([...s.moved_bill_ids, ...r.moved_bill_ids]);
    score.set(r.position, s);
  }

  const stale = new Map<string, StaleRow>();
  for (const r of (rows.stale ?? []) as StaleRow[]) if (!stale.has(r.bill_id)) stale.set(r.bill_id, r);

  const movers = topMovers((rows.movers ?? []) as MoverRow[]);
  const states = mergeStates((rows.states ?? []) as StatePositionRow[]);

  // Needs attention: one list per key, every client merged.
  const attention = Object.fromEntries(ATTENTION_KEYS.map((k) => [k, [] as string[]])) as Record<AttentionKey, string[]>;
  for (const r of (rows.attention ?? []) as { key: string; bill_ids: string[] }[]) {
    if ((ATTENTION_KEYS as readonly string[]).includes(r.key)) {
      const k = r.key as AttentionKey;
      attention[k] = uniq([...attention[k], ...(r.bill_ids ?? [])]);
    }
  }

  // Cutoffs: one row per cutoff with every client's bills, and one missed row per bill and position.
  const upcoming = new Map<string, UpcomingCutoff>();
  const missed = new Map<string, MissedCutoff>();
  for (const r of (rows.cutoffs ?? []) as (UpcomingCutoff | MissedCutoff)[]) {
    if (r.kind === "upcoming") {
      const c = upcoming.get(r.id);
      if (!c) upcoming.set(r.id, { ...r });
      else {
        c.risk_bill_ids = uniq([...c.risk_bill_ids, ...r.risk_bill_ids]);
        c.threat_bill_ids = uniq([...c.threat_bill_ids, ...r.threat_bill_ids]);
        c.other_bill_ids = uniq([...c.other_bill_ids, ...r.other_bill_ids]);
      }
    } else if (r.kind === "missed") {
      const key = `${r.bill_id}|${r.position}`;
      const prev = missed.get(key);
      if (!prev || prev.on < r.on) missed.set(key, r);
    }
  }
  const cutoffs = {
    upcoming: [...upcoming.values()].sort((a, b) => a.on.localeCompare(b.on) || a.abbr.localeCompare(b.abbr)),
    missed: [...missed.values()].sort((a, b) => a.on.localeCompare(b.on) || a.identifier.localeCompare(b.identifier)),
  };

  // District maps: one row per layer and state, every client merged (K-239).
  const maps = new Map<string, DistrictMapRow>();
  for (const r of (rows.districts ?? []) as DistrictMapRow[]) {
    const key = `${r.layer}|${r.abbr}`;
    const m = maps.get(key);
    const byBill = r.unlinked_by_bill ? { ...r.unlinked_by_bill } : undefined;
    if (!m) maps.set(key, { ...r, bill_ids: uniq(r.bill_ids ?? []), unlinked_by_bill: byBill });
    else {
      m.bill_ids = uniq([...m.bill_ids, ...(r.bill_ids ?? [])]);
      m.members = Math.max(m.members, r.members);
      if (byBill) m.unlinked_by_bill = { ...m.unlinked_by_bill, ...byBill };
      // A row written before the count was kept by bill has only its total.
      else m.unlinked_casts = Math.max(m.unlinked_casts, r.unlinked_casts ?? 0);
    }
  }
  // Each bill's unlinked casts counted once, already cut to the viewer's bills by visibleRow.
  for (const m of maps.values()) {
    if (m.unlinked_by_bill) m.unlinked_casts = Object.values(m.unlinked_by_bill).reduce((a, b) => a + b, 0);
  }
  const districts = [...maps.values()].sort(
    (a, b) => LAYER_ORDER.indexOf(a.layer) - LAYER_ORDER.indexOf(b.layer) || a.abbr.localeCompare(b.abbr),
  );

  // Votes and sponsors: one row per vote (or bill) and position, every client merged (K-240).
  const voteRows = new Map<string, VoteRow>();
  for (const r of (rows.votes ?? []) as VoteRow[]) voteRows.set(`${r.vote_id}|${r.position}`, r);
  const votes = [...voteRows.values()].sort(
    (a, b) =>
      b.voted_on.localeCompare(a.voted_on) ||
      (a.vote_order ?? Infinity) - (b.vote_order ?? Infinity) ||
      a.identifier.localeCompare(b.identifier),
  );
  const sponsorRows = new Map<string, SponsorRow>();
  for (const r of (rows.sponsors ?? []) as SponsorRow[]) sponsorRows.set(`${r.bill_id}|${r.position}`, r);
  const sponsors = [...sponsorRows.values()].sort(
    (a, b) =>
      Number(b.minority_only) - Number(a.minority_only) ||
      a.abbr.localeCompare(b.abbr) ||
      a.identifier.localeCompare(b.identifier),
  );

  // Team: read from the raw rows, so a member stays listed when a filter empties their bills.
  let team: TeamView | null = null;
  if (tx.ws.role !== "guest" && !clientId) {
    const raw = panels.rows.find((r) => r.panel === "team" && r.rows);
    if (raw) {
      const cut = (ids: string[] | undefined) => uniq((ids ?? []).filter((id) => !keep || keep.has(id)));
      const out: TeamView = { members: [], unassigned: [] };
      for (const r of raw.rows as ({ kind: "member" } & TeamMemberRow | { kind: "unassigned"; bill_ids: string[] })[]) {
        if (r.kind === "unassigned") out.unassigned = cut(r.bill_ids);
        else if (r.kind === "member") {
          const byBill = Object.fromEntries(
            Object.entries(r.contacts_by_bill ?? {}).filter(([id]) => !keep || keep.has(id)),
          );
          const other = r.contacts_other ?? 0;
          out.members.push({
            ...r,
            position_bill_ids: cut(r.position_bill_ids),
            note_bill_ids: cut(r.note_bill_ids),
            contacts_by_bill: byBill,
            contacts_other: other,
            contacts: Object.values(byBill).reduce((a, b) => a + b, 0) + other,
          });
        }
      }
      team = out;
    }
  }

  // Allies and opponents: one row per organization, every client merged (K-244).
  const allyRows = new Map<string, AllyRow>();
  for (const r of (rows.allies ?? []) as AllyRow[]) {
    const a = allyRows.get(r.org_id);
    if (!a) allyRows.set(r.org_id, { ...r, identifier_by_bill: { ...r.identifier_by_bill } });
    else {
      a.same_bill_ids = uniq([...a.same_bill_ids, ...r.same_bill_ids]);
      a.other_bill_ids = uniq([...a.other_bill_ids, ...r.other_bill_ids]);
      a.identifier_by_bill = { ...a.identifier_by_bill, ...r.identifier_by_bill };
    }
  }
  const allies = [...allyRows.values()].sort(
    (a, b) =>
      b.same_bill_ids.length + b.other_bill_ids.length - (a.same_bill_ids.length + a.other_bill_ids.length) ||
      a.name.localeCompare(b.name),
  );

  // Each panel's times are in the zone of the bills it cites: one legislature's own, or Washington's
  // when they span several (decision 0114). Movers cites only its predicted bills, not the pipeline.
  const cited: Record<InsightPanel, Set<string>> = {
    pipeline: new Set([...cells.values()].flatMap((c) => c.billIds)),
    this_week: new Set(week.flatMap((r) => (r.kind === "cutoff" ? r.bill_ids : [r.bill_id]))),
    movers: new Set(movers.map((m) => m.bill_id)),
    scoreboard: new Set([...score.values()].flatMap((r) => r.bill_ids)),
    stale: new Set(stale.keys()),
    states: new Set(states.flatMap((r) => r.billIds)),
    attention: new Set(Object.values(attention).flat()),
    cutoffs: new Set([
      ...cutoffs.upcoming.flatMap((c) => [...c.risk_bill_ids, ...c.threat_bill_ids, ...c.other_bill_ids]),
      ...cutoffs.missed.map((m) => m.bill_id),
    ]),
    districts: new Set(districts.flatMap((d) => d.bill_ids)),
    votes: new Set(votes.map((v) => v.bill_id)),
    sponsors: new Set(sponsors.map((r) => r.bill_id)),
    team: new Set(
      team
        ? [
            ...team.unassigned,
            ...team.members.flatMap((m) => [...m.position_bill_ids, ...m.note_bill_ids, ...Object.keys(m.contacts_by_bill)]),
          ]
        : [],
    ),
    allies: new Set(allies.flatMap((a) => [...a.same_bill_ids, ...a.other_bill_ids])),
  };
  return {
    pipeline: [...cells.values()],
    thisWeek: week,
    attention,
    cutoffs,
    districts,
    votes,
    sponsors,
    team,
    allies,
    legislatures: [...legislatures]
      .map(([abbr, name]) => ({ abbr, name }))
      .sort((a, b) => (a.abbr === "us" ? -1 : b.abbr === "us" ? 1 : a.name.localeCompare(b.name))),
    legislature,
    movers,
    scoreboard: [...score.values()].sort((a, b) => a.position.localeCompare(b.position)),
    stale: [...stale.values()].sort((a, b) => b.days - a.days),
    states,
    meta,
    billCount: cited.pipeline.size,
  };
}

/** What a number on the dashboard stands for, as URL parameters for the bills page. */
export type FigureQuery = {
  panel:
    | "pipeline"
    | "scoreboard"
    | "cutoff"
    | "state"
    | "attention"
    | "cutoffs"
    | "district"
    | "votes"
    | "sponsors"
    | "team"
    | "trend"
    | "allies";
  /** For the votes and sponsors panels: which rows (all when absent). */
  group?: VoteGroup | SponsorGroup;
  /** For the state panel and the district map: the state's code. */
  state?: string;
  /** For the attention panel: which count. */
  key?: AttentionKey;
  /** For the cutoffs panel: the cutoff (or "missed") and which side's bills. */
  cutoff?: string;
  side?: "risk" | "threat" | "other";
  /** For the district map: the layer, the district, the member (optional), and the measure. */
  layer?: DistrictMapRow["layer"];
  district?: string;
  person?: string;
  measure?: DistrictMeasure;
  /** For the team panel: the member (absent for unassigned) and which count. */
  member?: string;
  what?: TeamMeasure;
  /** For the pipeline trend: the stage group (all when absent) and the side. `on` is the day. */
  bucket?: TrendGroup;
  lean?: TrendSide;
  /** For the allies panel: the organization and which side's bills. */
  org?: string;
  agree?: AllySide;
  /** The legislature filter the number was read under. */
  j?: string | null;
  stage?: string;
  position?: string;
  moved?: boolean;
  /** For the state panel (K-594): its tracked bills on a hearing agenda soon, or changing the code. */
  law?: StateLaw;
  on?: string;
  label?: string;
  client?: string | null;
  /** The map's time slider (K-475): only the bills introduced from `from` to `to` (YYYY-MM-DD). */
  from?: string;
  to?: string;
};

/** The map's law overlays a state number may stand for (K-594). */
export const STATE_LAWS = ["hearings", "code"] as const;
export type StateLaw = (typeof STATE_LAWS)[number];

export function figureHref(slug: string, q: FigureQuery): string {
  const u = new URLSearchParams();
  u.set("panel", q.panel);
  if (q.stage) u.set("stage", q.stage);
  if (q.position) u.set("position", q.position);
  if (q.moved) u.set("moved", "1");
  if (q.law) u.set("law", q.law);
  if (q.on) u.set("on", q.on);
  if (q.label) u.set("label", q.label);
  if (q.state) u.set("state", q.state);
  if (q.key) u.set("key", q.key);
  if (q.group) u.set("group", q.group);
  if (q.cutoff) u.set("cutoff", q.cutoff);
  if (q.side) u.set("side", q.side);
  if (q.layer) u.set("layer", q.layer);
  if (q.district) u.set("district", q.district);
  if (q.person) u.set("person", q.person);
  if (q.measure) u.set("measure", q.measure);
  if (q.member) u.set("member", q.member);
  if (q.what) u.set("what", q.what);
  if (q.bucket) u.set("bucket", q.bucket);
  if (q.lean && q.lean !== "all") u.set("lean", q.lean);
  if (q.org) u.set("org", q.org);
  if (q.agree) u.set("agree", q.agree);
  if (q.client) u.set("client", q.client);
  if (q.j) u.set("j", q.j);
  if (q.from && q.to) {
    u.set("from", q.from);
    u.set("to", q.to);
  }
  return `/w/${slug}/insights/bills?${u.toString()}`;
}

/** The bill ids behind one dashboard number, read from the same precomputed rows. */
export function billsBehind(data: Insights, q: FigureQuery): string[] {
  if (q.panel === "pipeline") {
    const cells = data.pipeline.filter(
      (c) => (!q.stage || c.stage === q.stage) && (!q.position || c.position === q.position),
    );
    return uniq(cells.flatMap((c) => (q.moved ? c.movedBillIds : c.billIds)));
  }
  if (q.panel === "scoreboard") {
    const s = data.scoreboard.find((r) => r.position === q.position);
    return s ? (q.moved ? s.moved_bill_ids : s.bill_ids) : [];
  }
  if (q.panel === "state") {
    const s = data.states.find((r) => r.abbr === q.state);
    if (!s) return [];
    // The map's overlays (K-594) and its support or oppose counts, each every grade on that side.
    if (q.law === "hearings") return s.hearingBillIds ?? [];
    if (q.law === "code") return s.codeBillIds ?? [];
    if (q.lean && q.lean !== "all") {
      const ids = uniq(SIDE_GRADES[q.lean].flatMap((g) => s.byPosition[g] ?? []));
      return q.moved ? ids.filter((id) => s.movedBillIds.includes(id)) : ids;
    }
    if (q.position) {
      const ids = s.byPosition[q.position] ?? [];
      return q.moved ? ids.filter((id) => s.movedBillIds.includes(id)) : ids;
    }
    return q.moved ? s.movedBillIds : s.billIds;
  }
  if (q.panel === "attention") return q.key ? (data.attention[q.key] ?? []) : [];
  if (q.panel === "cutoffs") {
    if (q.cutoff === "missed") return uniq(data.cutoffs.missed.map((m) => m.bill_id));
    const c = data.cutoffs.upcoming.find((r) => r.id === q.cutoff);
    if (!c) return [];
    if (q.side === "risk") return c.risk_bill_ids;
    if (q.side === "threat") return c.threat_bill_ids;
    if (q.side === "other") return c.other_bill_ids;
    return uniq([...c.risk_bill_ids, ...c.threat_bill_ids, ...c.other_bill_ids]);
  }
  if (q.panel === "district" || q.panel === "trend") return []; // read with districtBills or trendBills
  if (q.panel === "team") return teamBills(data.team, q);
  if (q.panel === "allies") {
    const a = data.allies.find((r) => r.org_id === q.org);
    if (!a) return [];
    if (q.agree === "same") return a.same_bill_ids;
    if (q.agree === "other") return a.other_bill_ids;
    return uniq([...a.same_bill_ids, ...a.other_bill_ids]);
  }
  if (q.panel === "votes") return uniq(votesIn(data.votes, q.group as VoteGroup | undefined).map((v) => v.bill_id));
  if (q.panel === "sponsors") {
    return uniq(sponsorsIn(data.sponsors, q.group as SponsorGroup | undefined).map((r) => r.bill_id));
  }
  const c = data.thisWeek.find((r) => r.kind === "cutoff" && r.on === q.on && r.label === q.label);
  return c && c.kind === "cutoff" ? c.bill_ids : [];
}

/** The bills behind one team number. */
export function teamBills(team: TeamView | null, q: FigureQuery): string[] {
  if (!team) return [];
  if (q.what === "unassigned") return team.unassigned;
  const m = team.members.find((x) => x.user_id === q.member);
  if (!m) return [];
  if (q.what === "positions") return m.position_bill_ids;
  if (q.what === "notes") return m.note_bill_ids;
  if (q.what === "contacts") return uniq(Object.keys(m.contacts_by_bill));
  return [];
}

/** The roll calls in one group of the votes panel. */
export function votesIn(rows: VoteRow[], group?: VoteGroup): VoteRow[] {
  if (group === "our_way") return rows.filter((v) => v.our_way === true);
  if (group === "against") return rows.filter((v) => v.our_way === false);
  if (group === "close") return rows.filter((v) => v.close);
  if (group === "splits") return rows.filter((v) => v.split_count > 0);
  return rows;
}

/** The bills in one group of the sponsors panel. */
export function sponsorsIn(rows: SponsorRow[], group?: SponsorGroup): SponsorRow[] {
  if (group === "minority_only") return rows.filter((r) => r.minority_only);
  if (group === "majority_prime") return rows.filter((r) => r.prime?.majority === true);
  return rows;
}

// -- the district map (K-239, decision 0315) ---------------------------------------------------

const LAYER_ORDER: DistrictMapRow["layer"][] = ["congress", "upper", "lower"];
export const DISTRICT_MEASURES = ["sponsored", "gatekeeper", "with_us", "against_us"] as const;
export type DistrictMeasure = (typeof DISTRICT_MEASURES)[number] | "prime" | "chair";
export const ALL_MEASURES = ["sponsored", "prime", "gatekeeper", "chair", "with_us", "against_us"] as const;

/** One member's figures on one district map, every client merged and cut to the viewer's bills. */
export type DistrictMember = {
  districtId: string;
  code: string;
  districtName: string;
  personId: string;
  name: string;
  party: string | null;
  figures: Record<(typeof ALL_MEASURES)[number], string[]>;
};

/** The map that opens first: the workspace's legislature with the most tracked bills (K-600, W13). */
export function defaultMap(rows: DistrictMapRow[]): DistrictMapRow | null {
  return (
    [...rows].sort(
      (a, b) => b.bill_ids.length - a.bill_ids.length || b.members - a.members || a.abbr.localeCompare(b.abbr),
    )[0] ?? null
  );
}

export function isDistrictLayer(s: string | undefined): s is DistrictMapRow["layer"] {
  return s === "congress" || s === "upper" || s === "lower";
}

/** The members on one map (a layer and a state) with their figures, from app.ws_district_figures.
 * Both checks apply: row-level security and the workspace and client filters (rules 15 and 16). */
export async function districtMembers(
  tx: WorkspaceTx,
  clientId: string | null,
  layer: DistrictMapRow["layer"],
  abbr: string,
  legislature: string | null = null,
): Promise<DistrictMember[]> {
  if (clientId && !UUID.test(clientId)) clientId = null;
  if (!/^[a-z]{2}$/.test(abbr)) return [];
  const guest = await guestBills(tx);
  const lj = legislatureParam(legislature);
  const keep = lj ? await legislatureBills(tx, lj, guest) : guest;
  const params: unknown[] = [tx.ws.id, layer, abbr];
  const { rows } = await tx.client.query<
    { district_id: string; person_id: string; code: string; district_name: string; name: string; party: string | null } & Record<
      (typeof ALL_MEASURES)[number],
      string[]
    >
  >(
    `select f.district_id, f.person_id, d.code, d.name as district_name, p.full_name as name, r.party,
            f.sponsored, f.prime, f.gatekeeper, f.chair, f.with_us, f.against_us
       from app.ws_district_figures f
       join core.districts d on d.id = f.district_id
       join core.people p on p.id = f.person_id
       left join lateral (select r.party from core.person_roles r
                           where r.person_id = f.person_id and r.district_id = f.district_id
                           order by r.start_date desc limit 1) r on true
      where f.workspace_id = $1 and f.layer = $2 and f.abbr = $3${scope(tx, clientId, params, "f.client_id")}`,
    params,
  );
  const out = new Map<string, DistrictMember>();
  for (const r of rows) {
    const key = `${r.district_id}|${r.person_id}`;
    const m: DistrictMember = out.get(key) ?? {
      districtId: r.district_id,
      code: r.code,
      districtName: r.district_name,
      personId: r.person_id,
      name: r.name,
      party: r.party,
      figures: Object.fromEntries(ALL_MEASURES.map((k) => [k, [] as string[]])) as DistrictMember["figures"],
    };
    for (const k of ALL_MEASURES) m.figures[k] = uniq([...m.figures[k], ...(r[k] ?? []).filter((id) => !keep || keep.has(id))]);
    out.set(key, m);
  }
  return [...out.values()]
    .filter((m) => ALL_MEASURES.some((k) => m.figures[k].length > 0))
    .sort((a, b) => a.code.localeCompare(b.code, undefined, { numeric: true }) || a.name.localeCompare(b.name));
}

/** A district's figure for a measure: the distinct bills across its members. */
export function districtFigure(members: DistrictMember[], districtId: string, measure: DistrictMeasure): string[] {
  return uniq(members.filter((m) => m.districtId === districtId).flatMap((m) => m.figures[measure]));
}

/** The bills behind a district map number. */
/** The bills behind one district figure, from that map's members as `districtMembers` read them. */
export function districtBills(members: DistrictMember[], q: FigureQuery): string[] {
  if (!isDistrictLayer(q.layer) || !q.state || !q.district || !q.measure) return [];
  if (q.person) return members.find((m) => m.districtId === q.district && m.personId === q.person)?.figures[q.measure] ?? [];
  return districtFigure(members, q.district, q.measure);
}

export type BehindRow = {
  billId: string;
  identifier: string;
  title: string;
  stage: string;
  /** The bill's legislature, for its stage words ("To the President" for Congress). */
  abbr: string;
  lastActionOn: string | null;
};

/** The bills for a list of ids already drawn from the workspace's own rows. */
/**
 * The day each of these tracked bills was introduced (K-475): the workspace map's time slider counts
 * them in the browser. One read by primary key of the workspace's own tracked bills, so the page
 * stays light (rule 25). A bill with no introduced date is left out.
 */
export async function introducedDays(tx: WorkspaceTx, ids: string[]): Promise<Map<string, string>> {
  const clean = [...new Set(ids.filter((id) => UUID.test(id)))];
  if (clean.length === 0) return new Map();
  const { rows } = await tx.client.query<{ id: string; on: string }>(
    `select b.id, to_char(b.introduced_on, 'YYYY-MM-DD') as on
       from core.bills b
      where b.id = any($1::uuid[]) and b.introduced_on is not null
        and exists (select 1 from ${OPEN_ITEMS} where wi.workspace_id = $2 and wi.bill_id = b.id)`,
    [clean, tx.ws.id],
  );
  return new Map(rows.map((r) => [r.id, r.on]));
}

export async function billRows(tx: WorkspaceTx, ids: string[]): Promise<BehindRow[]> {
  const clean = ids.filter((id) => UUID.test(id)).slice(0, 2000);
  if (clean.length === 0) return [];
  const { rows } = await tx.client.query<BehindRow>(
    `select b.id as "billId", b.identifier, coalesce(b.short_title, b.title) as title, b.stage,
            (select j.abbr from core.jurisdictions j where j.id = b.jurisdiction_id) as abbr,
            to_char(b.last_action_on, 'YYYY-MM-DD') as "lastActionOn"
       from core.bills b
      where b.id = any($1::uuid[])
        and exists (select 1 from ${OPEN_ITEMS} where wi.workspace_id = $2 and wi.bill_id = b.id)
      order by b.identifier`,
    [clean, tx.ws.id],
  );
  return rows;
}

// -- pipeline over time (K-242, decision 0318) -------------------------------------------------

/** The stage groups the trend stacks, earliest first. Vetoed and dead bills leave the trend. */
export const TREND_GROUPS = ["committee", "moving", "passed", "enacted"] as const;
export type TrendGroup = (typeof TREND_GROUPS)[number];
export const TREND_STAGES: Record<TrendGroup, readonly string[]> = {
  committee: ["introduced", "in_committee"],
  moving: ["passed_committee", "passed_origin", "in_second_chamber"],
  passed: ["passed_both", "to_executive"],
  enacted: ["enacted"],
};
export const TREND_SIDES = ["all", "support", "oppose"] as const;
export type TrendSide = (typeof TREND_SIDES)[number];
const SIDE_GRADES: Record<Exclude<TrendSide, "all">, string[]> = {
  support: ["strong_support", "support", "support_if_amended"],
  oppose: ["oppose_unless_amended", "oppose", "strong_oppose"],
};
/** How far back the trend reads: about one session's worth of days. */
export const TREND_DAYS = 120;

export type TrendDay = { day: string; total: number; counts: Record<TrendGroup, number> };
export type Trend = {
  days: TrendDay[];
  /** Distinct bills behind the whole trend, for the 20-bill chart rule. */
  billCount: number;
  computedAt: Date | null;
};

/** The filter shared by the trend and the bills behind it: both checks (rules 15 and 16), the
 * guest's bills, the legislature filter, and the side. Returns the where clause. */
async function trendWhere(
  tx: WorkspaceTx,
  clientId: string | null,
  legislature: string | null,
  side: TrendSide,
  params: unknown[],
): Promise<string> {
  if (clientId && !UUID.test(clientId)) clientId = null;
  const lj = legislatureParam(legislature);
  const guest = await guestBills(tx);
  const keep = lj ? await legislatureBills(tx, lj, guest) : guest;
  params.push(tx.ws.id);
  let where = `d.workspace_id = $${params.length}${scope(tx, clientId, params, "d.client_id")}`;
  if (side !== "all") {
    params.push(SIDE_GRADES[side]);
    where += ` and d.position = any($${params.length}::text[])`;
  }
  if (keep) {
    params.push([...keep]);
    where += ` and x.id = any($${params.length}::uuid[])`;
  }
  return where;
}

const GROUP_SQL = `(case ${TREND_GROUPS.map(
  (g) => `when d.stage in (${TREND_STAGES[g].map((s) => `'${s}'`).join(", ")}) then '${g}'`,
).join(" ")} end)`;

/** Daily distinct bills by stage group, from app.ws_pipeline_daily, in one grouped read. */
export async function pipelineTrend(
  tx: WorkspaceTx,
  clientId: string | null,
  legislature: string | null,
  side: TrendSide = "all",
): Promise<Trend> {
  return (await pipelineTrends(tx, clientId, legislature))[side];
}

/** All three positions in one grouped read, so the dashboard switches between them with no second
 * trip to the server. */
export async function pipelineTrends(
  tx: WorkspaceTx,
  clientId: string | null,
  legislature: string | null,
): Promise<Record<TrendSide, Trend>> {
  const params: unknown[] = [];
  const where = await trendWhere(tx, clientId, legislature, "all", params);
  params.push(SIDE_GRADES.support, SIDE_GRADES.oppose);
  const sup = `d.position = any($${params.length - 1}::text[])`;
  const opp = `d.position = any($${params.length}::text[])`;
  params.push(TREND_DAYS);
  const { rows } = await tx.client.query<{
    day: string | null;
    grp: TrendGroup | null;
    n_all: number;
    n_support: number;
    n_oppose: number;
    at: Date | null;
  }>(
    `select to_char(d.day, 'YYYY-MM-DD') as day, ${GROUP_SQL} as grp,
            count(distinct x.id)::int as n_all,
            (count(distinct x.id) filter (where ${sup}))::int as n_support,
            (count(distinct x.id) filter (where ${opp}))::int as n_oppose,
            max(d.computed_at) as at
       from app.ws_pipeline_daily d cross join lateral unnest(d.bill_ids) as x(id)
      where ${where} and d.day > (now() at time zone 'America/Los_Angeles')::date - $${params.length}::int
        and ${GROUP_SQL} is not null
      group by grouping sets ((d.day, ${GROUP_SQL}), (d.day), ())`,
    params,
  );
  const out = {} as Record<TrendSide, Trend>;
  for (const side of TREND_SIDES) {
    const byDay = new Map<string, TrendDay>();
    let billCount = 0;
    let computedAt: Date | null = null;
    for (const r of rows) {
      const n = side === "all" ? r.n_all : side === "support" ? r.n_support : r.n_oppose;
      if (r.day === null) {
        billCount = n;
        computedAt = r.at ? new Date(r.at) : null;
        continue;
      }
      if (n === 0) continue;
      const d =
        byDay.get(r.day) ??
        ({ day: r.day, total: 0, counts: Object.fromEntries(TREND_GROUPS.map((g) => [g, 0])) } as TrendDay);
      if (r.grp === null) d.total = n;
      else d.counts[r.grp] = n;
      byDay.set(r.day, d);
    }
    out[side] = { days: [...byDay.values()].sort((a, b) => a.day.localeCompare(b.day)), billCount, computedAt };
  }
  return out;
}

/** The bills behind one trend number: one day, one stage group (or all), one side. */
export async function trendBills(tx: WorkspaceTx, q: FigureQuery): Promise<string[]> {
  if (!q.on || !/^\d{4}-\d{2}-\d{2}$/.test(q.on)) return [];
  const params: unknown[] = [];
  const where = await trendWhere(tx, q.client ?? null, q.j ?? null, q.lean ?? "all", params);
  params.push(q.on);
  let sql = `select distinct x.id::text as id
       from app.ws_pipeline_daily d cross join lateral unnest(d.bill_ids) as x(id)
      where ${where} and d.day = $${params.length}::date`;
  if (q.bucket) {
    params.push(TREND_STAGES[q.bucket]);
    sql += ` and d.stage = any($${params.length}::text[])`;
  } else sql += ` and ${GROUP_SQL} is not null`;
  const { rows } = await tx.client.query<{ id: string }>(sql, params);
  return uniq(rows.map((r) => r.id));
}

/** The days the trend shows: every day up to a month, then one a week ending on the latest. */
export function trendSample(days: TrendDay[]): TrendDay[] {
  if (days.length <= 31) return days;
  const out: TrendDay[] = [];
  for (let i = days.length - 1; i >= 0; i -= 7) {
    const d = days[i];
    if (d) out.unshift(d);
  }
  return out;
}
