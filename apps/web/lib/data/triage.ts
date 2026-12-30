// What needs attention once nothing is new (K-917, decision 0818): the workspace home's calm
// caught-up line names outstanding work and deadlines apart from unread activity, and the alert
// settings name what the user's alerts do not cover.
//
// - Positions to review: each distinct holder (bill and client) whose position the REVIEW_DUE
//   predicate flags, by version ordinal and never by date (decision 0141). Counting the
//   workspace table's one row per bill would miss a second client's stale position.
// - Cutoffs: tracked open bills a session cutoff still binds that falls within CUTOFF_WARN_DAYS
//   days (design spec section 11, "Days left use --warn at 3 or fewer"), and bills a passed cutoff
//   of a live session still binds ("Likely dead under the ... cutoff"). The rules are a line-by-line
//   port of the worker's services/ingest/src/kestrel_ingest/insights/cutoffs.py (decision 0315),
//   and dates are the legislature's own (rule 7): today is read in the jurisdiction's zone.
// - Next hearing: the earliest hearing on a tracked bill that is not removed, cancelled, or held,
//   with the upcoming list's three-hour grace (lib/data/public.ts, upcomingHearings).
// - Alert coverage: tracked bills no active rule of the user's covers, the user's paused alerts,
//   and failed deliveries in the last seven days. Every read is the user's own under row-level
//   security (rules_own, deliveries_own) and also names the workspace (AGENTS.md rule 16).
import type { WorkspaceTx } from "@/lib/db";
import { REVIEW_DUE } from "@/lib/data/positions";
import { onClientList } from "@/lib/db/deliveries";

/** A cutoff this many days away or fewer is a warning (design spec section 11). */
export const CUTOFF_WARN_DAYS = 3;

/**
 * Today in the legislature's own zone (rule 7), as the lateral join `cutoffInputs` reads the
 * cutoffs with ($2 is the instant). The shared cutoff cases (K-929) run these exact pieces.
 */
export const CUTOFF_TODAY_SQL = "cross join lateral (select ($2::timestamptz at time zone j.timezone)::date as d) t";
/** Whole days from `t.d` to a cutoff's date: the `daysLeft` of a SessionCutoff. */
export const CUTOFF_DAYS_LEFT_SQL = "(c.cutoff_on - t.d)::int";
/** Rows per page of a triage or coverage list; the counts stay exact and a pager reaches the rest. */
export const TRIAGE_ROWS = 50;
/** Failed deliveries this recent count as delivery issues. */
export const DELIVERY_ISSUE_DAYS = 7;

// ---------------------------------------------------------------------------------------------
// Cutoff rules, as services/ingest/src/kestrel_ingest/insights/cutoffs.py.

const FORWARD = [
  "introduced",
  "in_committee",
  "passed_committee",
  "passed_origin",
  "in_second_chamber",
  "passed_both",
  "to_executive",
  "enacted",
] as const;
const CLOSED = new Set(["enacted", "vetoed", "dead"]);
const CLEARS_AT: Record<string, string> = {
  policy_committee_origin: "passed_committee",
  fiscal_committee_origin: "passed_origin",
  floor_origin: "passed_origin",
  policy_committee_opposite: "passed_both",
  fiscal_committee_opposite: "passed_both",
  floor_opposite: "passed_both",
  concurrence: "passed_both",
  sine_die: "passed_both",
};
const PASSAGE = ["committee-passage", "committee-passage-favorable"];
const REFERRAL = "referral-committee";

/** One committee action: the committee's chamber (null when unknown) and kind (policy, fiscal, ...). */
export type CommitteeStep = { chamber: string | null; kind: string };

/** One bill's stage and committee actions, as the cutoff rules need them. */
export type CutoffFacts = {
  stage: string;
  /** The origin chamber's id. */
  origin: string | null;
  passed: CommitteeStep[];
  referred: CommitteeStep[];
};

const rank = (stage: string) => (FORWARD as readonly string[]).indexOf(stage);

/** Whether a cutoff of this kind and chamber binds the bill at all. */
export function cutoffApplies(kind: string, chamber: string | null, f: CutoffFacts): boolean {
  if (CLOSED.has(f.stage) || !(kind in CLEARS_AT)) return false;
  if (kind.endsWith("_origin")) return chamber === null || f.origin === null || chamber === f.origin;
  if (kind.endsWith("_opposite")) return chamber === null || f.origin === null || chamber !== f.origin;
  return true;
}

/** The chambers a committee rule looks at: the cutoff's own, else origin (origin cutoffs) or any other. */
function chambersIn(chamber: string | null, f: CutoffFacts, kind: string): Set<string | null> {
  if (chamber !== null) return new Set([chamber]);
  if (kind.endsWith("_origin")) return new Set([f.origin]);
  return new Set([...f.passed, ...f.referred].map((s) => s.chamber).filter((c) => c !== f.origin));
}

/** Whether the bill is past the stage this cutoff demands. Call only when cutoffApplies is true. */
export function cutoffCleared(kind: string, chamber: string | null, f: CutoffFacts): boolean {
  if (rank(f.stage) >= rank(CLEARS_AT[kind]!)) return true;
  const where = chambersIn(chamber, f, kind);
  if (kind.startsWith("policy_committee")) {
    // A bill sent to a fiscal committee there is exempt from the policy cutoff.
    return f.passed.some((s) => where.has(s.chamber)) || f.referred.some((s) => where.has(s.chamber) && s.kind === "fiscal");
  }
  if (kind.startsWith("fiscal_committee")) {
    if (f.passed.some((s) => where.has(s.chamber) && s.kind === "fiscal")) return true;
    // Only bills in a fiscal committee face a fiscal cutoff.
    const passedHere = f.passed.some((s) => where.has(s.chamber));
    const sentToFiscal = f.referred.some((s) => where.has(s.chamber) && s.kind === "fiscal");
    return passedHere && !sentToFiscal;
  }
  return false;
}

/** The bill must still clear this cutoff's stage: it applies and is not yet cleared. */
export function cutoffBinds(kind: string, chamber: string | null, f: CutoffFacts): boolean {
  return cutoffApplies(kind, chamber, f) && !cutoffCleared(kind, chamber, f);
}

export type TrackedBill = { billId: string; identifier: string; title?: string; sessionId: string; inSession: boolean };

export type SessionCutoff = {
  /** The bill session it counts under: its own session, or the parent of a yearly child. */
  sessionId: string;
  kind: string;
  chamber: string | null;
  chamberName: string | null;
  on: string;
  label: string;
  exemptNote: string | null;
  /** The cutoff's date less today in the legislature's zone: negative once past. */
  daysLeft: number;
  /** The cutoff's own session covers today, so a missed one still kills a bill this session. */
  live: boolean;
};

export type CutoffBill = {
  billId: string;
  identifier: string;
  title?: string;
  on: string;
  label: string;
  chamberName: string | null;
  exemptNote: string | null;
  daysLeft: number;
};

/**
 * The bills near a cutoff (0 to CUTOFF_WARN_DAYS days left, the soonest per bill) and the bills
 * that missed one (the latest passed cutoff of a live session, per bill), as the worker's cutoffs
 * panel splits them (compute.py `_cutoff_panel`). A bill that already missed a cutoff is listed
 * once, as missed, and never again as near a later one it could face only if it had survived.
 */
export function cutoffTriage(
  bills: TrackedBill[],
  cutoffs: SessionCutoff[],
  facts: Map<string, CutoffFacts>,
): { near: CutoffBill[]; missed: CutoffBill[] } {
  const missed = new Map<string, CutoffBill>();
  const near = new Map<string, CutoffBill>();
  const row = (b: TrackedBill, c: SessionCutoff): CutoffBill => ({
    billId: b.billId,
    identifier: b.identifier,
    title: b.title,
    on: c.on,
    label: c.label,
    chamberName: c.chamberName,
    exemptNote: c.exemptNote,
    daysLeft: c.daysLeft,
  });
  const bound = (c: SessionCutoff) =>
    bills.filter((b) => b.sessionId === c.sessionId && facts.has(b.billId) && cutoffBinds(c.kind, c.chamber, facts.get(b.billId)!));
  for (const c of cutoffs) {
    if (c.daysLeft >= 0 || !c.live) continue;
    for (const b of bound(c)) {
      if (!b.inSession) continue;
      const prior = missed.get(b.billId);
      if (!prior || prior.on <= c.on) missed.set(b.billId, row(b, c));
    }
  }
  for (const c of cutoffs) {
    if (c.daysLeft < 0 || c.daysLeft > CUTOFF_WARN_DAYS) continue;
    for (const b of bound(c)) {
      if (missed.has(b.billId)) continue;
      const prior = near.get(b.billId);
      if (!prior || c.on < prior.on) near.set(b.billId, row(b, c));
    }
  }
  const order = (a: CutoffBill, b: CutoffBill) => a.on.localeCompare(b.on) || a.identifier.localeCompare(b.identifier);
  return { near: [...near.values()].sort(order), missed: [...missed.values()].sort(order) };
}

/** "Must clear by Friday, February 14 (2 days)": the label is the legislature's own wording. */
export function daysLeftText(days: number): string {
  if (days <= 0) return "today";
  return days === 1 ? "1 day" : `${days} days`;
}

// ---------------------------------------------------------------------------------------------
// Reads.

/** One holder's position due for review, with the versions its diff compares. */
export type StaleReview = {
  billId: string;
  identifier: string;
  title?: string;
  clientId: string | null;
  clientName: string | null;
  /** The version the position was set against, or null when it predates every version. */
  fromId: string | null;
  fromLabel: string | null;
  /** The bill's newest live version. */
  toId: string;
  toLabel: string;
  /** When the position was set, as set_at::text writes it: the stamp Mark position reviewed sends (K-912). */
  setAt: string;
};

/**
 * The distinct holders (bill and client) of a position on a tracked bill that REVIEW_DUE flags.
 * app.positions holds one row per bill and client (unique nulls not distinct), so each row is one
 * holder; the bill must still be on an open list, as the workspace table reads it. `billId` reads
 * one bill's holders only.
 */
export async function staleReviews(tx: WorkspaceTx, { billId = null }: { billId?: string | null } = {}): Promise<StaleReview[]> {
  const { rows } = await tx.client.query<StaleReview>(
    `select pos.bill_id as "billId", b.identifier, coalesce(b.short_title, b.title) as title,
            pos.client_id as "clientId", c.name as "clientName",
            ov.id as "fromId", ov.version_label as "fromLabel", nv.id as "toId", nv.version_label as "toLabel",
            pos.set_at::text as "setAt"
       from app.positions pos
       cross join lateral (select pos.bill_id) as wi(bill_id)
       join core.bills b on b.id = pos.bill_id and b.removed_at is null
       left join app.clients c on c.id = pos.client_id
       left join core.bill_versions ov on ov.id = pos.bill_version_id
       join lateral (select v.id, v.version_label from core.bill_versions v
                      where v.bill_id = pos.bill_id and v.removed_at is null
                      order by v.ordinal desc, v.id desc limit 1) nv on true
      where pos.workspace_id = $1
        and ($2::uuid is null or pos.bill_id = $2::uuid)
        and exists (select 1 from app.watchlist_items i
                      join app.watchlists l on l.id = i.watchlist_id and l.archived_at is null
                     where i.workspace_id = $1 and i.bill_id = pos.bill_id)
        and ${REVIEW_DUE}
      order by b.identifier, c.name nulls first, pos.client_id nulls first`,
    [tx.ws.id, billId],
  );
  const seen = new Set<string>();
  return rows.filter((r) => {
    const key = `${r.billId}:${r.clientId ?? ""}`;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

/**
 * The stale position a review link asks for (`review=<client id or "workspace">`), or null when
 * the reader cannot see that holder's position (row-level security), it is not due for review
 * any more, or the bill left the open lists. A client guest therefore gets only their own client's.
 */
export async function reviewFor(tx: WorkspaceTx, billId: string, asked: string | undefined): Promise<StaleReview | null> {
  if (!asked) return null;
  const holder = asked === "workspace" ? null : asked.toLowerCase();
  return (await staleReviews(tx, { billId })).find((r) => r.clientId === holder) ?? null;
}

/** The workspace bill page's comparison of a stale position's version to the newest one. */
export function reviewHref(slug: string, r: Pick<StaleReview, "billId" | "clientId" | "fromId" | "toId">): string {
  const q = new URLSearchParams({ tab: "text" });
  if (r.fromId && r.fromId !== r.toId) {
    q.set("from", r.fromId);
    q.set("to", r.toId);
  }
  q.set("review", r.clientId ?? "workspace");
  return `/w/${slug}/bills/${r.billId}?${q.toString()}#diff`;
}

/** The full lists behind the caught-up line's counts, each paged (/w/[ws]/attention). */
export const ATTENTION_LISTS = ["reviews", "near", "missed"] as const;
export type AttentionList = (typeof ATTENTION_LISTS)[number];

export function attentionHref(slug: string, list: AttentionList, page = 1): string {
  return `/w/${slug}/attention?show=${list}${page > 1 ? `&page=${page}` : ""}`;
}

/** A hearing is still ahead: not removed, cancelled, or held, and not started over 3 hours ago. */
export const HEARING_AHEAD_SQL = `h.removed_at is null and h.status not in ('cancelled', 'held')
        and h.starts_at >= $2::timestamptz - interval '3 hours'
        and (h.ends_at is null or h.ends_at > $2::timestamptz)`;

export type NextHearing = {
  hearingId: string;
  startsAt: Date;
  timeZone: string;
  committeeName: string | null;
  chamberName: string | null;
  billId: string;
  identifier: string;
};

/** The earliest hearing ahead with a tracked bill on its agenda, or null. */
export async function nextHearing(tx: WorkspaceTx, now: Date = new Date()): Promise<NextHearing | null> {
  const { rows } = await tx.client.query<NextHearing>(
    `select h.id as "hearingId", h.starts_at as "startsAt", j.timezone as "timeZone",
            cm.name as "committeeName", ch.name as "chamberName", b.id as "billId", b.identifier
       from core.hearing_items hi
       join core.hearings h on h.id = hi.hearing_id
       join core.bills b on b.id = hi.bill_id and b.removed_at is null
       join core.jurisdictions j on j.id = h.jurisdiction_id
       left join core.committees cm on cm.id = h.committee_id
       left join core.chambers ch on ch.id = h.chamber_id
      where hi.bill_id in (select i.bill_id from app.watchlist_items i
                             join app.watchlists l on l.id = i.watchlist_id and l.archived_at is null
                            where i.workspace_id = $1)
        and ${HEARING_AHEAD_SQL}
      order by h.starts_at, b.identifier, h.id
      limit 1`,
    [tx.ws.id, now],
  );
  return rows[0] ?? null;
}

/** Tracked open bills with the cutoffs of their sessions up to CUTOFF_WARN_DAYS ahead, and their facts. */
async function cutoffInputs(
  tx: WorkspaceTx,
  now: Date,
): Promise<{ bills: TrackedBill[]; cutoffs: SessionCutoff[]; facts: Map<string, CutoffFacts> }> {
  // In session as the worker reads it (compute.py `watched`, decision 0107): the bill's session
  // covers today, or a child does; a session with a dated regular child counts only through it.
  const { rows: tracked } = await tx.client.query<TrackedBill & { stage: string; origin: string | null }>(
    `select b.id as "billId", b.identifier, coalesce(b.short_title, b.title) as title, b.session_id as "sessionId",
            b.stage, b.origin_chamber_id as origin,
            exists (select 1 from core.sessions x where (x.id = s.id or x.parent_id = s.id)
                      and x.start_date <= t.today and (x.end_date is null or x.end_date >= t.today)
                      and not exists (select 1 from core.sessions c where c.parent_id = x.id
                                        and c.kind = 'regular' and c.start_date is not null)) as "inSession"
       from core.bills b
       join core.sessions s on s.id = b.session_id
       join core.jurisdictions j on j.id = s.jurisdiction_id
       cross join lateral (select ($2::timestamptz at time zone j.timezone)::date as today) t
      where b.removed_at is null and b.stage not in ('enacted', 'vetoed', 'dead')
        and b.id in (select i.bill_id from app.watchlist_items i
                       join app.watchlists l on l.id = i.watchlist_id and l.archived_at is null
                      where i.workspace_id = $1)
      order by b.identifier`,
    [tx.ws.id, now],
  );
  if (tracked.length === 0) return { bills: [], cutoffs: [], facts: new Map() };
  const sessions = [...new Set(tracked.map((b) => b.sessionId))];
  // A bill belongs to its biennium; a yearly regular session's cutoffs count under it (0135).
  const { rows: cutoffs } = await tx.client.query<SessionCutoff>(
    `select case when s.id = any($1::uuid[]) then s.id else s.parent_id end as "sessionId",
            c.kind, c.chamber_id as chamber, ch.name as "chamberName", c.cutoff_on::text as "on",
            c.label, c.exempt_note as "exemptNote", ${CUTOFF_DAYS_LEFT_SQL} as "daysLeft",
            (s.start_date <= t.d and (s.end_date is null or s.end_date >= t.d)) as live
       from core.session_cutoffs c
       join core.sessions s on s.id = c.session_id
       join core.jurisdictions j on j.id = s.jurisdiction_id
       left join core.chambers ch on ch.id = c.chamber_id
       ${CUTOFF_TODAY_SQL}
      where (s.id = any($1::uuid[]) or s.parent_id = any($1::uuid[]))
        and c.cutoff_on <= t.d + $3::int
      order by c.cutoff_on, c.kind`,
    [sessions, now, CUTOFF_WARN_DAYS],
  );
  const facts = new Map<string, CutoffFacts>(
    tracked.map((b) => [b.billId, { stage: b.stage, origin: b.origin, passed: [], referred: [] }]),
  );
  if (cutoffs.length > 0) {
    const { rows: steps } = await tx.client.query<{ billId: string; chamber: string | null; kind: string; isPassage: boolean; isReferral: boolean }>(
      `select a.bill_id as "billId", coalesce(a.chamber_id, c.chamber_id) as chamber, coalesce(c.kind, 'other') as kind,
              a.classification && $2::text[] as "isPassage", $3 = any(a.classification) as "isReferral"
         from core.bill_actions a left join core.committees c on c.id = a.committee_id
        where a.bill_id = any($1::uuid[]) and a.removed_at is null
          and (a.classification && $2::text[] or $3 = any(a.classification))`,
      [[...facts.keys()], PASSAGE, REFERRAL],
    );
    for (const s of steps) {
      const f = facts.get(s.billId);
      if (!f) continue;
      if (s.isPassage) f.passed.push({ chamber: s.chamber, kind: s.kind });
      if (s.isReferral) f.referred.push({ chamber: s.chamber, kind: s.kind });
    }
  }
  return {
    bills: tracked.map(({ billId, identifier, title, sessionId, inSession }) => ({ billId, identifier, title, sessionId, inSession })),
    cutoffs,
    facts,
  };
}

export type Triage = {
  reviews: StaleReview[];
  near: CutoffBill[];
  missed: CutoffBill[];
  hearing: NextHearing | null;
  asOf: Date;
};

/** Everything the caught-up line names, read inside the page's own transaction. */
export async function triageSummary(tx: WorkspaceTx, now: Date = new Date()): Promise<Triage> {
  const reviews = await staleReviews(tx);
  const inputs = await cutoffInputs(tx, now);
  const { near, missed } = cutoffTriage(inputs.bills, inputs.cutoffs, inputs.facts);
  const hearing = await nextHearing(tx, now);
  return { reviews, near, missed, hearing, asOf: now };
}

// ---------------------------------------------------------------------------------------------
// Alert coverage and delivery health.

/** The lists behind the coverage figures, each paged (/w/[ws]/alerts/coverage). */
export const COVERAGE_LISTS = ["uncovered", "paused", "issues"] as const;
export type CoverageList = (typeof COVERAGE_LISTS)[number];

export function coverageHref(slug: string, list: CoverageList, page = 1): string {
  return `/w/${slug}/alerts/coverage?show=${list}${page > 1 ? `&page=${page}` : ""}`;
}

export type CoverageBill = { billId: string; identifier: string; title: string };
export type DeliveryIssue = { id: string; billId: string; identifier: string; channel: string; createdAt: Date };

/**
 * Tracked bills that no active alert rule of the user's covers. A rule is active when it is not
 * paused and has event types (a channel taken off keeps its row with none). It covers a bill as
 * the dispatcher's scope_items does (alerts/match.py): by the bill, a list or client holding it,
 * or its legislature, and with min_priority only when an item in scope is at or above it. A
 * legislator-only follow rule and a topic rule are not movement coverage: they fire on a person's
 * or a topic's activity, not on the bill. A client guest's Slack rule never posts, so it covers
 * nothing. Row-level security narrows the items to the ones the user can read.
 */
export async function uncoveredBills(tx: WorkspaceTx): Promise<CoverageBill[]> {
  const { rows } = await tx.client.query<CoverageBill>(
    `with items as (
       select i.bill_id, i.watchlist_id, i.client_id, i.priority
         from app.watchlist_items i
         join app.watchlists l on l.id = i.watchlist_id and l.archived_at is null
        where i.workspace_id = $1),
     rules as (
       select r.scope, r.min_priority from app.alert_rules r
        where r.workspace_id = $1 and r.user_id = $2 and r.paused_at is null
          and cardinality(r.event_types) > 0 and not ($3::boolean and r.channel = 'slack')),
     covered as (
       select distinct i.bill_id from items i
         join core.bills b on b.id = i.bill_id
         join rules r on (
              jsonb_exists(coalesce(r.scope->'bills', '[]'), i.bill_id::text)
           or jsonb_exists(coalesce(r.scope->'watchlists', '[]'), i.watchlist_id::text)
           or (i.client_id is not null and jsonb_exists(coalesce(r.scope->'client', '[]'), i.client_id::text))
           or jsonb_exists(coalesce(r.scope->'jurisdictions', '[]'), b.jurisdiction_id)
           or exists (select 1 from core.jurisdictions j where j.id = b.jurisdiction_id
                        and jsonb_exists(coalesce(r.scope->'jurisdictions', '[]'), j.abbr)))
          and (r.min_priority is null or i.priority <= r.min_priority))
     select b.id as "billId", b.identifier, coalesce(b.short_title, b.title) as title
       from core.bills b
      where b.removed_at is null
        and b.id in (select bill_id from items)
        and b.id not in (select bill_id from covered)
      order by b.identifier, b.id`,
    [tx.ws.id, tx.ws.userId, tx.ws.role === "guest"],
  );
  return rows;
}

/** The user's own Slack rules that are paused with event types chosen (set under Slack). */
export async function pausedSlackRules(tx: WorkspaceTx): Promise<number> {
  const { rows } = await tx.client.query<{ n: number }>(
    `select count(*)::int as n from app.alert_rules r
      where r.workspace_id = $1 and r.user_id = $2 and r.channel = 'slack'
        and r.paused_at is not null and cardinality(r.event_types) > 0`,
    [tx.ws.id, tx.ws.userId],
  );
  return rows[0]?.n ?? 0;
}

/** One page of the user's failed deliveries; `page` is the page shown, the last when asked past the end. */
export type DeliveryIssues = { count: number; page: number; rows: DeliveryIssue[] };

/**
 * The user's failed deliveries in this workspace in the last DELIVERY_ISSUE_DAYS days, newest
 * first, TRIAGE_ROWS to a page. The count is the whole window's. A client guest sees only those on
 * bills they can read now (K-932): a delivery row outlives the membership that received it.
 */
export async function deliveryIssues(tx: WorkspaceTx, now: Date = new Date(), page = 1): Promise<DeliveryIssues> {
  const from = `from app.deliveries d
       join core.event_keys k on k.id = d.event_id
       join core.bills b on b.id = k.bill_id
      where d.workspace_id = $1 and d.user_id = $2 and d.status = 'failed'
        and d.created_at >= $3::timestamptz - make_interval(days => $4::int)
        and (not $5::boolean or ${onClientList("d", "$1", "$6::uuid")})`;
  const params = [tx.ws.id, tx.ws.userId, now, DELIVERY_ISSUE_DAYS, tx.ws.role === "guest", tx.ws.clientId];
  const total = await tx.client.query<{ n: number }>(`select count(*)::int as n ${from}`, params);
  const count = total.rows[0]?.n ?? 0;
  const shown = Math.min(Math.max(1, page), Math.max(1, Math.ceil(count / TRIAGE_ROWS)));
  if (count === 0) return { count, page: shown, rows: [] };
  const { rows } = await tx.client.query<DeliveryIssue>(
    `select d.id::text as id, k.bill_id as "billId", b.identifier, d.channel, d.created_at as "createdAt"
       ${from}
      order by d.created_at desc, d.id desc
      limit $7 offset $8`,
    [...params, TRIAGE_ROWS, (shown - 1) * TRIAGE_ROWS],
  );
  return { count, page: shown, rows };
}

/** An alert the user turned off with its choices kept, so one click turns it back on. */
export type PausedAlert<T> = { kind: "topic" | "list" | "bill" | "person"; id: string; name: string; setting: T };

/** Whether a saved setting is off with event types and channels still chosen. */
export function isPaused(s: { on: boolean; types?: string[]; events?: string[]; channels: string[] }, saved = true): boolean {
  const types = s.types ?? s.events ?? [];
  return saved && !s.on && types.length > 0 && s.channels.length > 0;
}

export type AlertCoverage = {
  uncovered: CoverageBill[];
  pausedSlack: number;
  issues: DeliveryIssues;
  asOf: Date;
};

/** The coverage figures' reads, inside the page's transaction. `issuesPage` pages the failed deliveries. */
export async function alertCoverage(tx: WorkspaceTx, now: Date = new Date(), issuesPage = 1): Promise<AlertCoverage> {
  return {
    uncovered: await uncoveredBills(tx),
    pausedSlack: await pausedSlackRules(tx),
    issues: await deliveryIssues(tx, now, issuesPage),
    asOf: now,
  };
}

/** A legislative date as the cutoff line says it: "Friday, February 14" (design spec section 11). */
export function cutoffDay(on: string, opts: { weekday?: boolean } = {}): string {
  const [y, m, d] = on.slice(0, 10).split("-").map(Number);
  return new Date(Date.UTC(y!, m! - 1, d!)).toLocaleDateString("en-US", {
    timeZone: "UTC",
    month: "long",
    day: "numeric",
    ...(opts.weekday ? { weekday: "long" } : {}),
  });
}

/** A hearing's start in its legislature's zone: "Tue, Jan 13, 1:30 PM PST". */
export function hearingWhen(at: Date | string, timeZone: string): string {
  return new Date(at).toLocaleString("en-US", {
    timeZone,
    weekday: "short",
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
    timeZoneName: "short",
  });
}
