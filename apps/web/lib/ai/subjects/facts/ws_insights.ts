// Facts about one workspace's dashboard (K-729, decision 0709; builds on 0702, 0704, and 0706).
// The builder runs on every generate request (hit or miss) and the on-device input route, never on
// page render, inside the workspace transaction the route opened through inWorkspace(..., readOnly).
// It uses the dashboard page's own reads, so row-level security and the workspace and client
// filters both apply (rules 15, 16, and 25):
//
//   insights()        reads app.ws_pipeline and app.ws_panels, for every brief
//   pipelineTrends()  reads app.ws_pipeline_daily, only for the whole-dashboard brief
//   districtMembers() reads app.ws_district_figures, only for the districts part
//
// A guest's transaction carries their client, so their facts hold only that client's rows; the
// route also puts the client in the cache key, so a guest's brief never reuses the workspace-wide
// one (decision 0702). Every dashboard count links to the bills behind it on
// /w/<ws>/insights/bills. A bill's or roll call's own number (a mover's change, a roll call's Aye
// and Nay counts) links to that bill or roll call, as the dashboard page's own number does.
import { GRADES, gradeLabel } from "@kestrel/schema/positions";
import {
  ALL_MEASURES,
  ATTENTION_KEYS,
  ATTENTION_WORDS,
  defaultMap,
  districtMembers,
  figureHref,
  insights,
  INSIGHT_TITLES,
  moverPoints,
  newestComputedAt,
  pipelineTrends,
  sponsorsIn,
  TREND_GROUPS,
  votesIn,
  type DistrictMapRow,
  type DistrictMember,
  type FigureQuery,
  type Insights,
  type InsightPanel,
  type TeamView,
  type Trend,
  type TrendGroup,
  type TrendSide,
} from "@/lib/data/insights";
import { formatCount, formatDate, formatShare } from "@/lib/format";
import { WS_DISTRICT_COPY } from "@/lib/map/workspace-district-copy";
import { isStage, PIP_STAGES, stageLabel } from "@/lib/stages";
import type { FactsBuilder } from "../facts";
import type { SubjectFact } from "../presets";
import { assemble, clean, fact, newestIso } from "./util";

/** The most rows one part of the block names before it stops; `assemble` also caps the text. */
const MAX_CELLS = 12;
const MAX_STATES = 8;
const MAX_MOVERS = 6;
const MAX_WEEK = 8;
const MAX_CUTOFFS = 4;
const MAX_TRENDS = 8;
const MAX_VOTES = 5;
const MAX_SPONSORS = 5;
const MAX_ALLIES = 5;
const MAX_TEAM = 8;
const MAX_DISTRICTS = 5;

/** The trend's stage groups in the dashboard's words. */
const GROUP_WORDS: Record<TrendGroup, string> = {
  committee: "introduced or in committee",
  moving: "out of committee",
  passed: "passed both or sent to the executive",
  enacted: "enacted",
};

const SIDES = ["all", "support", "oppose"] as const satisfies readonly TrendSide[];

/** A panel the dashboard or its fiscal page writes; fiscal is not part of the dashboard rows. */
type Part = InsightPanel | "fiscal";

const VOTE_GROUP_WORDS = {
  our_way: "that went your way",
  against: "that went against your position",
  close: "that were close",
  splits: "where members split from their party",
} as const;

const TEAM_WORDS = { positions: "set a position on", notes: "wrote a note on", contacts: "logged a contact on" } as const;

type Ctx = {
  slug: string;
  /** A guest's client, or null for the workspace-wide answer. */
  client: string | null;
  view: Insights;
  /** The whole dashboard's trend; null for a single-panel brief, which never reads it. */
  trends: Record<TrendSide, Trend> | null;
  members: DistrictMember[];
  map: DistrictMapRow | null;
};

/** A figure's bills link, with the client filter the reader's page would carry. */
function billsHref(ctx: Ctx, q: FigureQuery): string {
  return figureHref(ctx.slug, { ...q, client: ctx.client });
}

function stageWords(stage: string): string {
  return isStage(stage) ? stageLabel(stage) : stage.replace(/_/g, " ");
}

function panelTitle(part: Part): string {
  return part === "fiscal" ? "Fiscal roll-up" : (INSIGHT_TITLES[part] ?? part);
}

/** The newest computed_at behind the facts: the page's one "Updated" time (K-600). */
export function factsAsOf(view: Insights): string | null {
  return newestIso(newestComputedAt(view.meta));
}

function pipelineFacts(ctx: Ctx, facts: SubjectFact[]): void {
  const { view } = ctx;
  facts.push(fact("pipeline", `Tracked bills: ${formatCount(view.billCount)}`, billsHref(ctx, { panel: "pipeline" })));
  const moved = new Set(view.pipeline.flatMap((c) => c.movedBillIds));
  facts.push(
    fact("pipeline", `Moved forward this week: ${formatCount(moved.size)}`, billsHref(ctx, { panel: "pipeline", moved: true })),
  );
  // The page's order (stage, then position), so the facts text, and the cache key hashed from it,
  // do not change when the dashboard job rewrites the same rows in another order.
  const stageRank = (stage: string) => {
    const i = (PIP_STAGES as readonly string[]).indexOf(stage);
    return i === -1 ? PIP_STAGES.length : i;
  };
  const positionRank = (position: string) => {
    const i = (GRADES as readonly string[]).indexOf(position);
    return i === -1 ? GRADES.length : i;
  };
  const cells = view.pipeline
    .filter((c) => c.billIds.length > 0)
    .sort(
      (a, b) =>
        stageRank(a.stage) - stageRank(b.stage) ||
        positionRank(a.position) - positionRank(b.position) ||
        a.stage.localeCompare(b.stage) ||
        a.position.localeCompare(b.position),
    );
  for (const c of cells.slice(0, MAX_CELLS)) {
    facts.push(
      fact(
        "pipeline",
        `${stageWords(c.stage)}, ${gradeLabel(c.position)}: ${formatCount(c.billIds.length)} bills`,
        billsHref(ctx, { panel: "pipeline", stage: c.stage, position: c.position }),
      ),
    );
  }
}

function attentionFacts(ctx: Ctx, facts: SubjectFact[]): void {
  for (const key of ATTENTION_KEYS) {
    const n = ctx.view.attention[key]?.length ?? 0;
    if (n === 0) continue;
    facts.push(
      fact("attention", `${ATTENTION_WORDS[key]}: ${formatCount(n)}`, billsHref(ctx, { panel: "attention", key })),
    );
  }
}

function cutoffFacts(ctx: Ctx, facts: SubjectFact[]): void {
  const { upcoming, missed } = ctx.view.cutoffs;
  for (const c of upcoming.slice(0, MAX_CUTOFFS)) {
    const date = formatDate(c.on);
    if (c.risk_bill_ids.length > 0) {
      facts.push(
        fact(
          "cutoff",
          `Cutoff ${clean(c.label)} (${date}), ${formatCount(c.days_left)} days left: ${formatCount(c.risk_bill_ids.length)} supported bills at risk`,
          billsHref(ctx, { panel: "cutoffs", cutoff: c.id, side: "risk" }),
        ),
      );
    }
    if (c.threat_bill_ids.length > 0) {
      facts.push(
        fact(
          "cutoff",
          `Cutoff ${clean(c.label)} (${date}): ${formatCount(c.threat_bill_ids.length)} opposed bills still alive`,
          billsHref(ctx, { panel: "cutoffs", cutoff: c.id, side: "threat" }),
        ),
      );
    }
  }
  if (missed.length > 0) {
    facts.push(
      fact(
        "cutoff",
        `Open bills past a cutoff of this session: ${formatCount(missed.length)}`,
        billsHref(ctx, { panel: "cutoffs", cutoff: "missed" }),
      ),
    );
  }
}

function weekFacts(ctx: Ctx, facts: SubjectFact[]): void {
  let shown = 0;
  for (const r of ctx.view.thisWeek) {
    if (shown >= MAX_WEEK) break;
    if (r.kind === "cutoff") {
      facts.push(
        fact(
          "this_week",
          `Cutoff ${clean(r.label)} on ${formatDate(r.on)}: ${formatCount(r.bill_ids.length)} open bills`,
          billsHref(ctx, { panel: "cutoff", on: r.on, label: r.label }),
        ),
      );
    } else {
      const day = r.day ?? r.at.slice(0, 10);
      const what = r.kind === "vote" ? "Possible committee vote" : "Public hearing";
      facts.push(
        fact(
          "this_week",
          `${what} on ${formatDate(day)}${r.committee ? `, ${clean(r.committee)}` : ""}: ${r.identifier}`,
          `/w/${ctx.slug}/bills/${r.bill_id}`,
        ),
      );
    }
    shown += 1;
  }
}

function scoreboardFacts(ctx: Ctx, facts: SubjectFact[]): void {
  // The fixed scale's order, so a rewrite of the same rows keeps the facts text identical.
  const rank = (position: string) => {
    const i = (GRADES as readonly string[]).indexOf(position);
    return i === -1 ? GRADES.length : i;
  };
  const rows = [...ctx.view.scoreboard]
    .filter((r) => r.bill_ids.length > 0)
    .sort((a, b) => rank(a.position) - rank(b.position) || a.position.localeCompare(b.position));
  for (const r of rows) {
    facts.push(
      fact(
        "scoreboard",
        `${gradeLabel(r.position)}: ${formatCount(r.bill_ids.length)} bills`,
        billsHref(ctx, { panel: "scoreboard", position: r.position }),
      ),
    );
    if (r.moved_bill_ids.length > 0) {
      facts.push(
        fact(
          "scoreboard",
          `${gradeLabel(r.position)} moved forward this week: ${formatCount(r.moved_bill_ids.length)} bills`,
          billsHref(ctx, { panel: "scoreboard", position: r.position, moved: true }),
        ),
      );
    }
  }
}

/** The days the trend covers, and its largest day-over-day changes for each side. */
function trendFacts(ctx: Ctx, facts: SubjectFact[]): void {
  const trends = ctx.trends;
  if (!trends) return;
  for (const side of SIDES) {
    const trend = trends[side];
    if (trend.days.length === 0) continue;
    const days = trend.days;
    const last = days[days.length - 1]!;
    const word = side === "all" ? "All positions" : side === "support" ? "Support" : "Oppose";
    facts.push(
      fact(
        "trend",
        `${word}, tracked bills on ${formatDate(last.day)}: ${formatCount(last.total)}`,
        billsHref(ctx, { panel: "trend", on: last.day, lean: side }),
      ),
    );
    // The largest changes between consecutive recorded days, in either direction.
    const moves: { day: string; group: TrendGroup | null; delta: number; before: number; after: number }[] = [];
    for (let i = 1; i < days.length; i += 1) {
      const prev = days[i - 1]!;
      const cur = days[i]!;
      if (cur.total !== prev.total) {
        moves.push({ day: cur.day, group: null, delta: cur.total - prev.total, before: prev.total, after: cur.total });
      }
      for (const g of TREND_GROUPS) {
        if (cur.counts[g] !== prev.counts[g]) {
          moves.push({
            day: cur.day,
            group: g,
            delta: cur.counts[g] - prev.counts[g],
            before: prev.counts[g],
            after: cur.counts[g],
          });
        }
      }
    }
    moves.sort((a, b) => Math.abs(b.delta) - Math.abs(a.delta) || a.day.localeCompare(b.day));
    for (const m of moves.slice(0, MAX_TRENDS)) {
      const what = m.group ? GROUP_WORDS[m.group] : "tracked bills";
      facts.push(
        fact(
          "trend",
          `${word}, ${formatDate(m.day)}: ${what} ${m.delta > 0 ? "+" : ""}${formatCount(m.delta)} from ${formatCount(
            m.before,
          )} to ${formatCount(m.after)}`,
          billsHref(ctx, { panel: "trend", on: m.day, bucket: m.group ?? undefined, lean: side }),
        ),
      );
    }
  }
  // The latest day's stage groups, so the brief can say where the bills stand.
  const latest = trends.all.days.at(-1);
  if (latest) {
    for (const g of TREND_GROUPS) {
      if (latest.counts[g] === 0) continue;
      facts.push(
        fact(
          "trend",
          `${GROUP_WORDS[g]} on ${formatDate(latest.day)}: ${formatCount(latest.counts[g])} bills`,
          billsHref(ctx, { panel: "trend", on: latest.day, bucket: g }),
        ),
      );
    }
  }
}

function moverFacts(ctx: Ctx, facts: SubjectFact[]): void {
  for (const m of ctx.view.movers.slice(0, MAX_MOVERS)) {
    const points = moverPoints(m.change);
    const words = points === 0 ? "unchanged" : `${points > 0 ? "up" : "down"} ${formatCount(Math.abs(points))} points`;
    facts.push(
      fact(
        "mover",
        `${m.identifier}, ${gradeLabel(m.position)}: odds ${formatShare(m.value)}, ${words} in 7 days`,
        `/w/${ctx.slug}/bills/${m.bill_id}`,
      ),
    );
  }
}

function stateFacts(ctx: Ctx, facts: SubjectFact[]): void {
  for (const s of ctx.view.states.slice(0, MAX_STATES)) {
    if (s.billIds.length === 0) continue;
    facts.push(
      fact(
        "state",
        `${clean(s.name)}: ${formatCount(s.billIds.length)} tracked bills`,
        billsHref(ctx, { panel: "state", state: s.abbr }),
      ),
    );
    if (s.movedBillIds.length > 0) {
      facts.push(
        fact(
          "state",
          `${clean(s.name)} moved forward this week: ${formatCount(s.movedBillIds.length)} bills`,
          billsHref(ctx, { panel: "state", state: s.abbr, moved: true }),
        ),
      );
    }
  }
}

function districtFacts(ctx: Ctx, facts: SubjectFact[]): void {
  if (!ctx.map) {
    facts.push(fact("districts", "No district map is recorded for this workspace."));
    return;
  }
  const map = ctx.map;
  facts.push(
    fact(
      "districts",
      `${WS_DISTRICT_COPY.layers[map.layer]} district map: ${formatCount(map.bill_ids.length)} tracked bills across ${formatCount(
        map.members,
      )} districts`,
      billsHref(ctx, { panel: "state", state: map.abbr }),
    ),
  );
  if (ctx.members.length === 0) {
    facts.push(fact("districts", "No member figures are recorded for this map."));
    return;
  }
  for (const measure of ALL_MEASURES) {
    const rows = [...ctx.members]
      .filter((m) => m.figures[measure].length > 0)
      .sort((a, b) => b.figures[measure].length - a.figures[measure].length || a.code.localeCompare(b.code));
    for (const m of rows.slice(0, MAX_DISTRICTS)) {
      facts.push(
        fact(
          "districts",
          `District ${m.code} (${clean(m.name)}), ${WS_DISTRICT_COPY.table[measure]}: ${formatCount(
            m.figures[measure].length,
          )} bills`,
          billsHref(ctx, { panel: "district", layer: map.layer, district: m.districtId, measure }),
        ),
      );
    }
  }
}

function voteFacts(ctx: Ctx, facts: SubjectFact[]): void {
  const groups = ["our_way", "against", "close", "splits"] as const;
  for (const group of groups) {
    const rows = votesIn(ctx.view.votes, group);
    if (rows.length === 0) continue;
    const bills = new Set(rows.map((r) => r.bill_id));
    facts.push(
      fact(
        "vote",
        `Roll calls ${VOTE_GROUP_WORDS[group]}: ${formatCount(rows.length)} roll calls on ${formatCount(bills.size)} bills`,
        billsHref(ctx, { panel: "votes", group }),
      ),
    );
  }
  for (const v of ctx.view.votes.slice(0, MAX_VOTES)) {
    facts.push(
      fact(
        "vote",
        `${v.identifier}, ${formatDate(v.voted_on)} (${clean(v.motion)}): ${formatCount(v.ayes)} Aye, ${formatCount(
          v.nays,
        )} Nay`,
        `/w/${ctx.slug}/votes/${v.vote_id}`,
      ),
    );
  }
}

function sponsorFacts(ctx: Ctx, facts: SubjectFact[]): void {
  const groups = ["minority_only", "majority_prime"] as const;
  for (const group of groups) {
    const rows = sponsorsIn(ctx.view.sponsors, group);
    if (rows.length === 0) continue;
    facts.push(
      fact(
        "sponsor",
        `Open supported bills with ${
          group === "minority_only" ? "only minority-party sponsors" : "a majority-party prime sponsor"
        }: ${formatCount(rows.length)}`,
        billsHref(ctx, { panel: "sponsors", group }),
      ),
    );
  }
  for (const r of ctx.view.sponsors.slice(0, MAX_SPONSORS)) {
    if (!r.prime) continue;
    facts.push(
      fact(
        "sponsor",
        `${r.identifier}: prime sponsor ${clean(r.prime.name)}${r.prime.party ? ` (${r.prime.party})` : ""}, ${formatCount(
          r.cosponsors,
        )} cosponsors`,
        `/w/${ctx.slug}/bills/${r.bill_id}`,
      ),
    );
  }
}

function teamFacts(ctx: Ctx, facts: SubjectFact[]): void {
  const team: TeamView | null = ctx.view.team;
  if (!team) {
    facts.push(fact("team", "The team panel is not recorded for this view."));
    return;
  }
  // Team members by name, so the facts text does not follow the job's row order.
  const members = [...team.members].sort((a, b) => a.name.localeCompare(b.name));
  for (const m of members.slice(0, MAX_TEAM)) {
    const counts = [
      ["positions", m.position_bill_ids.length],
      ["notes", m.note_bill_ids.length],
      ["contacts", Object.keys(m.contacts_by_bill).length],
    ] as const;
    for (const [what, n] of counts) {
      if (n === 0) continue;
      facts.push(
        fact(
          "team",
          `${clean(m.name)} ${TEAM_WORDS[what]}: ${formatCount(n)} bills`,
          billsHref(ctx, { panel: "team", member: m.user_id, what }),
        ),
      );
    }
  }
  if (team.unassigned.length > 0) {
    facts.push(
      fact(
        "team",
        `Tracked bills with no one assigned: ${formatCount(team.unassigned.length)}`,
        billsHref(ctx, { panel: "team", what: "unassigned" }),
      ),
    );
  }
}

function allyFacts(ctx: Ctx, facts: SubjectFact[]): void {
  // Most bills in common first, then by name: the panel's order, fixed for the facts text.
  const allies = [...ctx.view.allies].sort(
    (a, b) =>
      b.same_bill_ids.length + b.other_bill_ids.length - (a.same_bill_ids.length + a.other_bill_ids.length) ||
      a.name.localeCompare(b.name),
  );
  for (const a of allies.slice(0, MAX_ALLIES)) {
    if (a.same_bill_ids.length > 0) {
      facts.push(
        fact(
          "ally",
          `${clean(a.name)} signed in on the same side: ${formatCount(a.same_bill_ids.length)} bills`,
          billsHref(ctx, { panel: "allies", org: a.org_id, agree: "same" }),
        ),
      );
    }
    if (a.other_bill_ids.length > 0) {
      facts.push(
        fact(
          "ally",
          `${clean(a.name)} signed in on the other side: ${formatCount(a.other_bill_ids.length)} bills`,
          billsHref(ctx, { panel: "allies", org: a.org_id, agree: "other" }),
        ),
      );
    }
  }
}

function staleFacts(ctx: Ctx, facts: SubjectFact[]): void {
  // The dashboard's stale panel links each bill itself and has no count list on the bills page, so
  // every fact here is one bill with its own link (K-729). Longest stale first, then identifier,
  // so the facts text does not follow the job's row order.
  const stale = [...ctx.view.stale].sort(
    (a, b) => b.days - a.days || a.identifier.localeCompare(b.identifier),
  );
  for (const s of stale.slice(0, MAX_MOVERS)) {
    facts.push(
      fact(
        "stale",
        `${s.identifier} (${stageWords(s.stage)}): no action for ${formatCount(s.days)} days`,
        `/w/${ctx.slug}/bills/${s.bill_id}`,
      ),
    );
  }
}

/** The facts of one named panel. */
function partFacts(ctx: Ctx, part: Part): SubjectFact[] {
  const facts: SubjectFact[] = [fact("panel", `Panel: ${panelTitle(part)}`, `/w/${ctx.slug}/insights`)];
  switch (part) {
    case "pipeline":
      pipelineFacts(ctx, facts);
      break;
    case "this_week":
      weekFacts(ctx, facts);
      break;
    case "movers":
      moverFacts(ctx, facts);
      break;
    case "scoreboard":
      scoreboardFacts(ctx, facts);
      break;
    case "stale":
      staleFacts(ctx, facts);
      break;
    case "states":
      stateFacts(ctx, facts);
      break;
    case "fiscal":
      // The fiscal roll-up's figures are OFM amounts and its own notes page, not bills behind a
      // dashboard count. Say where it lives rather than pair an amount with a bill list it has no
      // number for (K-729).
      facts.push(
        fact(
          "fiscal",
          "The fiscal roll-up is on its own page and is not part of these facts.",
          `/w/${ctx.slug}/insights/fiscal`,
        ),
      );
      break;
    case "attention":
      attentionFacts(ctx, facts);
      break;
    case "cutoffs":
      cutoffFacts(ctx, facts);
      break;
    case "districts":
      districtFacts(ctx, facts);
      break;
    case "votes":
      voteFacts(ctx, facts);
      break;
    case "sponsors":
      sponsorFacts(ctx, facts);
      break;
    case "team":
      teamFacts(ctx, facts);
      break;
    case "allies":
      allyFacts(ctx, facts);
      break;
  }
  return facts;
}

/** The facts of the whole dashboard: what a weekly brief and "what moved" are written from. */
function wholeFacts(ctx: Ctx): SubjectFact[] {
  const facts: SubjectFact[] = [];
  pipelineFacts(ctx, facts);
  weekFacts(ctx, facts);
  cutoffFacts(ctx, facts);
  attentionFacts(ctx, facts);
  scoreboardFacts(ctx, facts);
  trendFacts(ctx, facts);
  moverFacts(ctx, facts);
  stateFacts(ctx, facts);
  return facts;
}

export const wsInsightsFacts: FactsBuilder = async (_client, subjectId, ctx) => {
  const ws = ctx.workspace;
  if (!ws || ws.id !== subjectId.split("/")[0]) return null;
  const part = ctx.ref.part as Part | null;
  const view = await insights(ws.tx);
  // Only the whole-dashboard brief reads the trend, and only the districts panel reads members.
  const trends = part === null ? await pipelineTrends(ws.tx, null, null) : null;
  const map = part === "districts" ? defaultMap(view.districts) : null;
  const members = map ? await districtMembers(ws.tx, null, map.layer, map.abbr) : [];
  const c: Ctx = { slug: ws.slug, client: ws.clientId, view, trends, members, map };
  const label = part ? `${ws.name}, ${panelTitle(part)}` : `${ws.name} dashboard`;
  const facts = part ? partFacts(c, part) : wholeFacts(c);
  return { label, asOf: factsAsOf(view), ...assemble(label, facts) };
};
