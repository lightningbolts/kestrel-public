// Reads for the public dashboards (K-11 and K-51, spec section 7). Every dashboard reads the rows that
// the dashboard job (services/ml, kestrel_ml.dashboards) precomputes in `ml`, so opening a page
// runs no heavy query (AGENTS.md rule 25): each query here reads one panel's rows by key, or one
// page of the bills behind one number. docs/decisions/0016-k11-public-dashboards.md and
// docs/decisions/0061-legislature-dashboards.md
import type { ClientBase } from "pg";
import { DISTRICT_MEASURES, districtParty, isLayer, readReasons, readStateReasons, type StateReason, type DistrictDatum, type Layer, type LayerData, type MapDatum } from "@/lib/map/modes";
import { BILL_PATH_SQL, latestRead, liveReads } from "@/lib/data/public";
import type { LayerPart } from "@/lib/map/layerParts";
import { factsBillTypes, factsForType, type BillTypeGroup } from "@/lib/map/billTypes";
import { behindAmong, type BehindSource } from "@/lib/sources";
import type { Stage } from "@/lib/stages";
import { kept } from "@/lib/kept";

/** A dashboard's panels in page order. Congress always has party unity; a state has it once its
 * floor roll calls are loaded (the job writes the panel only then). The summary panel heads the
 * page and feeds the national map. */
export const STATE_PANELS = [
  "summary",
  "makeup",
  "pace",
  "topics",
  "bottlenecks",
  "passage_time",
  "sponsors",
  "sponsor_success",
  "bipartisan",
  "committees",
] as const;
export const CONGRESS_PANELS = [...STATE_PANELS, "unity"] as const;

/** Legislature kinds with a dashboard: Congress, states, D.C., and territories. */
export const LEGISLATURE_KINDS = ["federal", "state", "district", "territory"] as const;

export type PanelName =
  | "makeup"
  | "pace"
  | "topics"
  | "sponsors"
  | "committees"
  | "unity"
  | "bottlenecks"
  | "passage_time"
  | "sponsor_success"
  | "bipartisan"
  | "district_map"
  | "summary";

/** A dashboard address is a jurisdiction abbreviation ('wa', 'us'). */
export function isScope(s: string): boolean {
  return /^[a-z]{2}$/.test(s);
}

export type Figure = {
  id: string;
  chamberId: string | null;
  grp: string;
  label: string;
  measure:
    | "seats"
    | "delegates"
    | "introduced"
    | "passed"
    | "bills"
    | "sponsored"
    | "unity"
    | "unity_votes"
    | "enacted"
    | "enactment_rate"
    | "acted_7d"
    | "actions_per_week"
    // K-59 (decision 0070)
    | "median_days"
    | "multi_sponsor"
    | "bipartisan_share"
    | "top_topic"
    | "share_change"
    | "referred"
    | "reported"
    | "reported_share"
    | "waiting"
    | "passed_share"
    // K-27 (decision 0082)
    | "missed_rate"
    | "cosponsor_bipartisan"
    | "polsby_popper"
    | "residents_per_seat";
  value: number;
  /** "bills" when the number links to bills, "members" when it links to members. */
  kind: "bills" | "members";
  ord: number;
};

export type Source = { adapter: string | null; asOf: string | null };

export type Panel = {
  scope: string;
  panel: PanelName;
  jurisdictionId: string;
  sessionId: string | null;
  sessionName: string | null;
  /** The session's public identifier ('2025'), for links into /bills. */
  sessionIdentifier: string | null;
  computedAt: Date;
  sources: Source[];
  facts: Record<string, unknown>;
  figures: Figure[];
  /** The legislature's zone, for the panel's times (decision 0114). */
  timeZone: string;
};

export type Chamber = { id: string; name: string; kind: string };

export { figureHref } from "@/lib/figureHref";

const PANEL_COLS = `p.scope, p.panel, p.jurisdiction_id as "jurisdictionId", p.session_id as "sessionId",
  s.name as "sessionName", s.identifier as "sessionIdentifier", p.computed_at as "computedAt", p.sources, p.facts,
  (select j.timezone from core.jurisdictions j where j.id = p.jurisdiction_id) as "timeZone"`;

const FIGURE_COLS = `f.id, f.chamber_id as "chamberId", f.grp, f.label, f.measure, f.value,
  case when f.bill_ids is null then 'members' else 'bills' end as kind, f.ord`;

/** The measures that count seats, votes, people, or shapes, not bills: the same in every bill-type
 * group, so the job writes them only under "All" (K-453, decision 0509). */
export const UNTYPED_MEASURES = [
  "seats",
  "delegates",
  "unity",
  "unity_votes",
  "missed_rate",
  "polsby_popper",
  "residents_per_seat",
] as const;

export type StoredPanels = { panels: Omit<Panel, "figures">[]; figures: (Figure & { panel: string })[] };

/** The panels' rows, and with `withFigures` every figure on them, as the job stored them. */
async function readPanels(client: ClientBase, scope: string, names: readonly string[], type: BillTypeGroup, withFigures: boolean): Promise<StoredPanels> {
  const ps = await client.query<Omit<Panel, "figures">>(
    `select ${PANEL_COLS} from ml.dashboard_panels p left join core.sessions s on s.id = p.session_id
      where p.scope = $1 and p.panel = any($2::text[])`,
    [scope, names],
  );
  if (!withFigures) return { panels: ps.rows, figures: [] };
  const fs =
    type === "all"
      ? await client.query<Figure & { panel: string }>(
          `select f.panel, ${FIGURE_COLS} from ml.dashboard_figures f
            where f.scope = $1 and f.panel = any($2::text[]) order by f.panel, f.ord`,
          [scope, names],
        )
      : await client.query<Figure & { panel: string }>(
          `select f.panel, ${FIGURE_COLS} from ml.dashboard_figures f
            where f.scope = $1 and f.panel = any($2::text[]) and f.measure = any($4::text[])
           union all
           select f.panel, ${FIGURE_COLS} from ml.dashboard_type_figures f
            where f.scope = $1 and f.panel = any($2::text[]) and f.bill_type = $3
           order by panel, ord`,
          [scope, names, type, UNTYPED_MEASURES],
        );
  return { panels: ps.rows, figures: fs.rows };
}

/** The oldest counted rows served. A count time covers all of them but a district's kind (base or
 * floterial), which changes only when a legislature's districts are loaded again. */
const COUNTED_MAX_AGE = 24 * 60 * 60;

/** One legislature's panels, with each figure counted for the bill-type group `type` (K-453): the
 * group's own rows (ml.dashboard_type_figures) and the "All" rows that count no bills, and the
 * panel's facts swapped for the group's. The rows are kept until the job counts again (K-1052):
 * a page that opens between two counts is sent only each panel's count time. */
async function panels(
  client: ClientBase,
  scope: string,
  names: readonly string[],
  type: BillTypeGroup = "all",
): Promise<Map<string, Panel>> {
  const counted = () => client
    .query<{ version: string | null }>(
      // The count time, and the names shown beside the counts, which no count moves.
      `select string_agg(row(p.panel, p.computed_at, s.name, s.identifier, j.timezone)::text, ',' order by p.panel) as version
         from ml.dashboard_panels p
         left join core.sessions s on s.id = p.session_id
         left join core.jurisdictions j on j.id = p.jurisdiction_id
        where p.scope = $1 and p.panel = any($2::text[])`,
      [scope, names],
    )
    .then(({ rows }) => rows[0]?.version ?? "");
  const stored = await kept(["panels", scope, names.join(","), type], {
    version: counted,
    maxAge: COUNTED_MAX_AGE,
    read: () => readPanels(client, scope, names, type, true),
    // Not counted yet: nothing to keep.
    keep: (value) => value.panels.length > 0,
  });
  return citedPanels(client, stored, type);
}

/** Stored panels by name, each with the sources and as-of times it shows now. */
async function citedPanels(client: ClientBase, { panels: rows, figures }: StoredPanels, type: BillTypeGroup): Promise<Map<string, Panel>> {
  // A panel whose bills and members came from no finished run (a load still running, or a
  // backfill) cites the legislature's newest live read that finished by the time it was counted,
  // instead of no source (UI test 2026-11-25). A read that finished later is not behind the count.
  const reads = new Map<string, Source[]>();
  for (const p of rows.filter((p) => !p.sources?.length)) {
    const key = `${p.jurisdictionId} ${p.computedAt?.toISOString() ?? ""}`;
    if (reads.has(key)) continue;
    const read = await latestRead(client, p.jurisdictionId, { before: p.computedAt });
    reads.set(key, read ? [{ adapter: read.adapter, asOf: read.asOf.toISOString() }] : []);
  }
  const cited = rows.map((p) => {
    const key = `${p.jurisdictionId} ${p.computedAt?.toISOString() ?? ""}`;
    return { ...p, sources: p.sources?.length ? p.sources : (reads.get(key) ?? []) };
  });
  // A feed checked since the count that found nothing new dates the panel by that check, in one
  // query for every panel of the page (K-425, decision 0483).
  const out = new Map<string, Panel>();
  for (const p of await liveReads(client, cited, (p) => p.jurisdictionId)) {
    out.set(p.panel, { ...p, facts: factsForType(p.facts ?? {}, type), figures: [] });
  }
  for (const f of figures) {
    const { panel, ...fig } = f;
    out.get(panel)?.figures.push({ ...fig, value: Number(fig.value) });
  }
  return out;
}

export type Dashboard = {
  scope: string;
  title: string;
  jurisdiction: { id: string; name: string; abbr: string };
  /** False when nothing is loaded for the legislature yet: the page says so. */
  loaded: boolean;
  chambers: Chamber[];
  /** Every panel in page order; a panel the job has not written yet is null. */
  panels: { name: PanelName; panel: Panel | null }[];
  maps: MapLink[];
};

export type MapLink = { key: string; name: string; chamberId: string };

/** One legislature's dashboard, or null when no legislature has that abbreviation. Every bill
 * figure counts the bill-type group `type` (K-453). */
export async function dashboard(client: ClientBase, scope: string, type: BillTypeGroup = "all"): Promise<Dashboard | null> {
  const j = await client.query<{ id: string; name: string; abbr: string; title: string }>(
    `select id, name, abbr, legislature_name as title from core.jurisdictions
      where abbr = $1 and kind = any($2::text[])`,
    [scope, LEGISLATURE_KINDS],
  );
  const row = j.rows[0];
  if (!row) return null;
  const { title, ...jurisdiction } = row;
  const chambers = (
    await client.query<Chamber>(
      `select id, name, kind from core.chambers where jurisdiction_id = $1
        order by case kind when 'lower' then 0 when 'upper' then 1 else 2 end, id`,
      [jurisdiction.id],
    )
  ).rows;
  const all = [...CONGRESS_PANELS] as string[];
  const byName = await panels(client, scope, all, type);
  const names: readonly PanelName[] =
    scope === "us" ? CONGRESS_PANELS : byName.has("unity") ? [...STATE_PANELS, "unity"] : STATE_PANELS;
  // The job writes only a summary for a legislature with no session and no members loaded.
  const loaded = scope === "us" || byName.has("makeup") || (byName.get("summary")?.facts.loaded as boolean) === true;
  const maps = await mapLinks(client, scope);
  return {
    scope,
    title,
    jurisdiction,
    loaded,
    chambers,
    panels: (loaded ? names : (["summary"] as const)).map((name) => ({ name, panel: byName.get(name) ?? null })),
    maps,
  };
}

/** One legislature's line on the national map and its table. */
export type Legislature = {
  abbr: string;
  name: string;
  title: string;
  kind: string;
  sessionName: string | null;
  computedAt: Date | null;
  sources: Source[];
  /** The legislature's zone, for its row's and panel's times (decision 0114). */
  timeZone: string;
  /** The summary panel's sources past their freshness target, each with its own last good read
   * (ingest.adapter_health, as of the last refresh). Only sources the panel cites count. */
  notCurrent: BehindSource[];
  /** Why the summary has no figure for a mode that can be blank (K-182, facts.reasons). */
  reasons: Partial<Record<SummaryMeasure, StateReason>>;
  /** The summary figures by measure, and the bills behind each (facts.billCounts). */
  figures: Partial<Record<SummaryMeasure, Figure & { bills: number }>>;
  /** Every chamber, with seats by party from the makeup panel (the Legislators mode). */
  chambers: LegislatureChamber[];
  /** When the makeup panel was counted and its sources: the Legislators mode cites these. */
  makeup: { computedAt: Date; sources: Source[]; notCurrent: BehindSource[] } | null;
  /** Residents per seat by chamber kind (the Representation mode), once population is loaded. */
  representation: Partial<Record<"lower" | "upper" | "unicameral", Figure>>;
  /** The state's U.S. senators serving today (the U.S. Senate mode), by seat class. */
  senators: Senator[];
  /** The bill-type groups the legislature has this session (summary facts.billTypes, K-453). */
  billTypes?: string[];
};

export type Senator = { id: string; name: string; party: string; seat: string; source: Source };

export type LegislatureChamber = { id: string; name: string; majority: string | null; seats: Figure[] };

export const SUMMARY_MEASURES = [
  "introduced",
  "enacted",
  "enactment_rate",
  "acted_7d",
  "actions_per_week",
  "median_days",
  "multi_sponsor",
  "bipartisan_share",
  "top_topic",
] as const;
export type SummaryMeasure = (typeof SUMMARY_MEASURES)[number];

type NationalRow = {
  abbr: string;
  name: string;
  title: string;
  kind: string;
  sessionName: string | null;
  computedAt: string | null;
  sources: Source[] | null;
  facts: Record<string, unknown> | null;
  timeZone: string;
};
type NationalMakeup = {
  scope: string;
  control: Record<string, { name: string; majority: string | null }> | null;
  computedAt: string;
  sources: Source[] | null;
};
/** ml.national_legislatures(): the reads behind the national table, as JSON (decision 0278). */
export type National = {
  rows: NationalRow[];
  figures: (Figure & { scope: string })[];
  chambers: { abbr: string; id: string; name: string }[];
  makeup: NationalMakeup[];
  seats: (Figure & { scope: string })[];
  senators: (Senator & { abbr: string })[];
};

/**
 * The national table's reads: the row kestrel_ml.dashboards stores each hour (ml.dashboard_national,
 * K-188), else the same function read live, so a database the job has not run on yet still shows
 * every legislature. One read either way.
 */
async function national(client: ClientBase): Promise<National> {
  const stored = await client.query<{ payload: National }>(`select payload from ml.dashboard_national where id`);
  if (stored.rows[0]) return stored.rows[0].payload;
  const live = await client.query<{ payload: National }>(`select ml.national_legislatures() as payload`);
  return live.rows[0]!.payload;
}

/**
 * The national reads as one bill-type group counts them (K-453): the group's summary figures
 * (`typed`, from ml.dashboard_type_figures) in place of every bill figure, the figures that count
 * no bills (residents per seat) kept, and each line's facts swapped for the group's, so the bills
 * behind each figure, and so the 20-bill rule, are the group's.
 */
export function nationalForType(n: National, typed: (Figure & { scope: string })[], type: BillTypeGroup): National {
  if (type === "all") return n;
  return {
    ...n,
    figures: [...n.figures.filter((f) => (UNTYPED_MEASURES as readonly string[]).includes(f.measure)), ...typed],
    rows: n.rows.map((r) => ({ ...r, facts: factsForType(r.facts ?? {}, type) })),
  };
}

const asDate = (iso: string | null): Date | null => (iso === null ? null : new Date(iso));

/** The behind sources a line cites (behindAmong), less any whose cited read is newer than the
 * last good read the health check saw: a feed moved to a later check is current again (K-425). */
function stillBehind(behind: readonly BehindSource[] | null | undefined, cited: readonly Source[]): BehindSource[] {
  return behindAmong(behind, cited).filter(
    (b) =>
      !cited.some(
        (c) => c.adapter === b.adapter && c.asOf && (!b.lastSuccess || new Date(c.asOf).getTime() > new Date(b.lastSuccess).getTime()),
      ),
  );
}

/** Every legislature, with its summary panel: one read of a precomputed row (rule 25). States,
 * D.C., and territories by name; Congress is returned apart. */
export async function legislatures(
  client: ClientBase,
  type: BillTypeGroup = "all",
): Promise<{ states: Legislature[]; congress: Legislature | null }> {
  let stored = await national(client);
  // A bill-type group other than "All" (K-453): one indexed read of the group's summary figures.
  if (type !== "all") {
    const typed = await client.query<Figure & { scope: string }>(
      `select f.scope, ${FIGURE_COLS} from ml.dashboard_type_figures f
        where f.panel = 'summary' and f.bill_type = $1`,
      [type],
    );
    stored = nationalForType(stored, typed.rows, type);
  }
  // Each summary and makeup line's feeds, moved to their newest check that found nothing new: one
  // query for every legislature (K-425, decision 0483).
  const counted = await liveReads<{ abbr: string; computedAt: string | null; sources: Source[] }>(
    client,
    [
      ...stored.rows.map((r) => ({ ...r, sources: r.sources ?? [] })),
      ...stored.makeup.map((m) => ({ ...m, abbr: m.scope, sources: m.sources ?? [] })),
    ],
    (r) => r.abbr,
  );
  return legislaturesFrom({
    ...stored,
    rows: stored.rows.map((r, i) => ({ ...r, sources: counted[i]!.sources })),
    makeup: stored.makeup.map((m, i) => ({ ...m, sources: counted[stored.rows.length + i]!.sources })),
  });
}

/** Every legislature's line from the national reads, as legislatures() returns them. */
export function legislaturesFrom(n: National): { states: Legislature[]; congress: Legislature | null } {
  const rows = n.rows;
  // Every chamber each legislature has (not joint committees' chambers), with its seats by party
  // (not the all-members row) and majority from the makeup panel. A chamber with no roster loaded
  // stays in the list with no seats, so one loaded chamber is never read as the whole legislature.
  const makeupBy = new Map(n.makeup.map((m) => [m.scope, { ...m, computedAt: new Date(m.computedAt) }]));
  const chambersBy = new Map<string, LegislatureChamber[]>();
  for (const c of n.chambers) {
    const control = makeupBy.get(c.abbr)?.control?.[c.id];
    const list = chambersBy.get(c.abbr) ?? [];
    list.push({
      id: c.id,
      name: c.name,
      majority: control?.majority ?? null,
      seats: n.seats
        .filter((f) => f.scope === c.abbr && f.chamberId === c.id)
        .map((f) => ({ id: f.id, chamberId: f.chamberId, grp: f.grp, label: f.label, measure: f.measure, value: Number(f.value), kind: f.kind, ord: f.ord })),
    });
    chambersBy.set(c.abbr, list);
  }
  // Each state's U.S. senators serving today. Senate roles have no district; the seat label
  // ("WA, Class 1") carries the state. docs/decisions/0099-map-borders-full-screen-senate.md
  const senatorsBy = new Map<string, Senator[]>();
  for (const { abbr, ...x } of n.senators) senatorsBy.set(abbr, [...(senatorsBy.get(abbr) ?? []), x]);
  const byScope = new Map<string, Legislature["figures"]>();
  const counts = new Map(rows.map((r) => [r.abbr, (r.facts?.billCounts ?? {}) as Record<string, number>]));
  const repBy = new Map<string, Legislature["representation"]>();
  for (const { scope, ...f } of n.figures) {
    if (f.measure === "residents_per_seat") {
      const r = repBy.get(scope) ?? {};
      r[f.grp as "lower" | "upper" | "unicameral"] = { ...f, value: Number(f.value) };
      repBy.set(scope, r);
      continue;
    }
    const m = byScope.get(scope) ?? {};
    m[f.measure as SummaryMeasure] = { ...f, value: Number(f.value), bills: Number(counts.get(scope)?.[`|${f.measure}`] ?? 0) };
    byScope.set(scope, m);
  }
  const out = rows.map((r): Legislature => {
    // Sources behind for the legislature; each line counts only the ones it cites (F-26).
    const behind = (r.facts?.notCurrent ?? []) as BehindSource[];
    const m = makeupBy.get(r.abbr);
    return {
      abbr: r.abbr,
      name: r.name,
      title: r.title,
      kind: r.kind,
      sessionName: r.sessionName,
      reasons: readStateReasons(r.facts?.reasons),
      computedAt: asDate(r.computedAt),
      sources: r.sources ?? [],
      timeZone: r.timeZone,
      notCurrent: stillBehind(behind, r.sources ?? []),
      figures: byScope.get(r.abbr) ?? {},
      chambers: chambersBy.get(r.abbr) ?? [],
      makeup: m
        ? { computedAt: m.computedAt, sources: m.sources ?? [], notCurrent: stillBehind(behind, m.sources ?? []) }
        : null,
      representation: repBy.get(r.abbr) ?? {},
      senators: senatorsBy.get(r.abbr) ?? [],
      billTypes: factsBillTypes(r.facts),
    };
  });
  return { states: out.filter((l) => l.kind !== "federal"), congress: out.find((l) => l.kind === "federal") ?? null };
}

export type LegislatureName = { abbr: string; name: string; kind: string };

/**
 * Every legislature's abbreviation, name, and kind, for a menu or a label (K-325, decision 0398):
 * the same rows legislatures() returns, read from the stored national row without its figures, so
 * one dashboard's page does not load every legislature's panels to name them. A database the job
 * has not run on yet falls back to the live read, as legislatures() does.
 */
export async function legislatureNames(client: ClientBase): Promise<{ states: LegislatureName[]; congress: LegislatureName | null }> {
  const stored = await client.query<{ found: boolean; rows: LegislatureName[] | null }>(
    `select true as found,
            (select coalesce(jsonb_agg(jsonb_build_object('abbr', r->>'abbr', 'name', r->>'name', 'kind', r->>'kind')
                                       order by ord), '[]'::jsonb)
               from jsonb_array_elements(n.payload->'rows') with ordinality as x(r, ord)) as rows
       from ml.dashboard_national n where n.id`,
  );
  const rows: LegislatureName[] = stored.rows[0]
    ? (stored.rows[0].rows ?? [])
    : (await client.query<{ payload: National }>(`select ml.national_legislatures() as payload`)).rows[0]!.payload.rows.map(
        ({ abbr, name, kind }) => ({ abbr, name, kind }),
      );
  return { states: rows.filter((l) => l.kind !== "federal"), congress: rows.find((l) => l.kind === "federal") ?? null };
}

/** District maps for a dashboard: Washington's own chambers and its U.S. House districts, or every
 * state's U.S. House districts for Congress. */
export async function mapLinks(client: ClientBase, scope: string): Promise<MapLink[]> {
  const { rows } = await client.query<MapLink>(
    `select m.map_key as key, m.name, m.chamber_id as "chamberId"
       from ml.district_maps m join core.jurisdictions j on j.id = m.jurisdiction_id
      where ($1 = 'us' and m.chamber_id = 'us-lower') or ($1 <> 'us' and j.abbr = $1)
      order by m.chamber_id = 'us-lower', m.name`,
    [scope],
  );
  return rows;
}

/** Every district map, with its state and chamber kind for the national district layers. */
export type MapEntry = MapLink & { abbr: string; layer: "congress" | "upper" | "lower" | "unicameral" };

export async function allMaps(client: ClientBase): Promise<MapEntry[]> {
  const { rows } = await client.query<MapEntry>(
    `select m.map_key as key, m.name, m.chamber_id as "chamberId", j.abbr,
            case when m.chamber_id = 'us-lower' then 'congress'
                 when c.kind in ('upper', 'lower') then c.kind else 'unicameral' end as layer
       from ml.district_maps m
       join core.jurisdictions j on j.id = m.jurisdiction_id
       left join core.chambers c on c.id = m.chamber_id
      order by m.name`,
  );
  return rows;
}

export type FigurePage = {
  /** billType: the bill-type group the figure counts (K-453), "all" for an "All" figure. */
  figure: Figure & { scope: string; panel: PanelName; total: number; billType: BillTypeGroup };
  panel: Panel;
  /** The legislature the number belongs to, for the way back to its dashboard. */
  legislature: { abbr: string; title: string } | null;
  chamberName: string | null;
  bills: {
    id: string;
    identifier: string;
    title: string;
    stage: string;
    /** The stage a dead bill died in, for its stage bar (as lib/data/bills.ts reads it). */
    lastLive: Stage | null;
    abbr: string;
    lastActionOn: string | null;
    path: string;
  }[];
  members: { id: string; name: string; party: string | null; district: string | null }[];
  page: number;
  pageSize: number;
};

export const PAGE_SIZE = 100;

/** One number and one page of the bills (or members) behind it, in the order the job stored. */
export async function figurePage(client: ClientBase, id: string, page: number): Promise<FigurePage | null> {
  // An "All" figure, or one bill-type group's (K-453): each id is in one of the two tables.
  const f = await client.query<Figure & { scope: string; panel: PanelName; total: number; billType: BillTypeGroup }>(
    `select f.scope, f.panel, ${FIGURE_COLS},
            coalesce(cardinality(f.bill_ids), cardinality(f.person_ids), 0) as total, 'all' as "billType"
       from ml.dashboard_figures f where f.id = $1
     union all
     select f.scope, f.panel, ${FIGURE_COLS}, cardinality(f.bill_ids) as total, f.bill_type as "billType"
       from ml.dashboard_type_figures f where f.id = $1`,
    [id],
  );
  const row = f.rows[0];
  if (!row) return null;
  const figure = { ...row, value: Number(row.value), total: Number(row.total) };
  // The panel's own row only (K-1052): this page prints its session and sources, and was sent every
  // figure on it, hundreds of rows, to show one.
  const header = await readPanels(client, figure.scope, [figure.panel], figure.billType, false);
  const panel = (await citedPanels(client, header, figure.billType)).get(figure.panel)!;
  const chamberName = figure.chamberId
    ? ((await client.query<{ name: string }>(`select name from core.chambers where id = $1`, [figure.chamberId])).rows[0]
        ?.name ?? null)
    : null;
  const legislature =
    (
      await client.query<{ abbr: string; title: string }>(
        `select abbr, legislature_name as title from core.jurisdictions where id = $1`,
        [panel.jurisdictionId],
      )
    ).rows[0] ?? null;
  const from = (page - 1) * PAGE_SIZE + 1;
  const to = page * PAGE_SIZE;
  let bills: FigurePage["bills"] = [];
  let members: FigurePage["members"] = [];
  if (figure.kind === "bills") {
    bills = (
      await client.query<FigurePage["bills"][number]>(
        `select b.id, b.identifier, coalesce(b.short_title, b.title) as title, b.stage, j.abbr,
                (select split_part(k.dedupe_key, '>', 1) from core.event_keys k
                  where k.bill_id = b.id and k.type = 'stage.changed' and k.dedupe_key like '%>dead'
                  order by k.id desc limit 1) as "lastLive",
                b.last_action_on as "lastActionOn", ${BILL_PATH_SQL} as path
           from (select bill_ids from ml.dashboard_figures where id = $1
                 union all select bill_ids from ml.dashboard_type_figures where id = $1) f
           cross join lateral unnest(f.bill_ids[$2:$3]) with ordinality as x(id, n)
           join core.bills b on b.id = x.id
           join core.jurisdictions j on j.id = b.jurisdiction_id
           join core.sessions s on s.id = b.session_id
          order by x.n`,
        [id, from, to],
      )
    ).rows;
  } else {
    members = (
      await client.query<FigurePage["members"][number]>(
        `select pe.id, pe.full_name as name, r.party, d.code as district
           from ml.dashboard_figures f
           cross join lateral unnest(f.person_ids[$2:$3]) with ordinality as x(id, n)
           join core.people pe on pe.id = x.id
           left join lateral (
             select r.party, r.district_id from core.person_roles r
              where r.person_id = pe.id and (f.chamber_id is null or r.chamber_id = f.chamber_id)
              order by r.end_date is null desc, r.start_date desc limit 1) r on true
           left join core.districts d on d.id = r.district_id
          where f.id = $1 order by x.n`,
        [id, from, to],
      )
    ).rows;
  }
  return { figure, panel, legislature, chamberName, bills, members, page, pageSize: PAGE_SIZE };
}

/** A district map's page: the map, its panel, and every district's figures (K-27). */
export type DistrictMapData = {
  key: string;
  name: string;
  chamberId: string;
  abbr: string;
  layer: Layer;
  /** West, south, east, north; west is below -180 for a map across the 180th meridian. */
  bbox: number[];
  panel: Panel | null;
  data: LayerData;
  /** Other maps of the same state, for the chamber switch. */
  siblings: MapLink[];
};

const LAYER_SQL = `case when m.chamber_id = 'us-lower' then 'congress'
  when c.kind = 'upper' then 'upper' when c.kind = 'lower' then 'lower' else 'unicameral' end`;

/**
 * The most district rows one statement sends (K-643, decision 0655). A national state layer is
 * about 5,000 districts and 5 MB of figures; sent as one statement it ran past the 2 s statement
 * ceiling (decision 0500) while the rows crossed Hyperdrive, so the national map's state house and
 * senate layers failed with a 503. Under load the rows cross at as little as 0.4 MB/s: a batch of
 * 750 rows took 1.9 s in production, so a batch is 250 rows, about 250 KB. A map is never split,
 * so a batch can pass this by one map's districts (the largest, Pennsylvania's House, is 203).
 * Each batch is also one part of the layer the map loads on its own (`layerPart`).
 */
export const DISTRICT_ROWS_PER_READ = 250;

/** Map keys in batches of whole maps, each batch at most `limit` districts unless one map alone
 * is more. `maps` is in the order the batches are read. */
export function districtBatches(maps: readonly { key: string; districts: number }[], limit: number): string[][] {
  const batches: string[][] = [];
  let batch: string[] = [];
  let rows = 0;
  for (const m of maps) {
    if (batch.length > 0 && rows + m.districts > limit) {
      batches.push(batch);
      batch = [];
      rows = 0;
    }
    batch.push(m.key);
    rows += m.districts;
  }
  if (batch.length > 0) batches.push(batch);
  return batches;
}

/**
 * The ceiling on each statement of a national layer read (K-643, decision 0655): the dashboards
 * may wait longer than the 2 s web ceiling (decision 0500) for a layer, while the reader sees the
 * districts arrive part by part. Local to the read's transaction; the global ceiling stays.
 */
export const LAYER_STATEMENT_TIMEOUT = "10s";

/** A national layer's parts: each part's map keys, in the order the parts are read and joined. A
 * layer with no maps has one empty part, so every layer has a part 0. */
async function layerPlan(client: ClientBase, where: string, params: unknown[], rowsPerRead: number): Promise<string[][]> {
  // Every map of the layer with its count of base districts (a map with none counts 0), in the
  // order the maps are listed: by name.
  const { rows } = await client.query<{ key: string; districts: number }>(
    `select m.map_key as key, count(d.id)::int as districts
       from ml.district_maps m
       join core.jurisdictions j on j.id = m.jurisdiction_id
       left join core.chambers c on c.id = m.chamber_id
       left join ml.district_shapes s on s.map_key = m.map_key
       left join core.districts d on d.id = s.district_id and d.kind = 'base'
      where ${where}
      group by m.map_key, m.name
      order by m.name, m.map_key`,
    params,
  );
  const batches = districtBatches(rows, rowsPerRead);
  return batches.length > 0 ? batches : [[]];
}

export type ShapeRow = {
  id: string;
  map: string;
  code: string;
  name: string;
  members: { id: string; name: string; party: string | null }[];
  figures: DistrictDatum["figures"];
};

/** The districts drawn on a set of maps, as the job stored them. */
async function shapeRows(client: ClientBase, keys: readonly string[], type: BillTypeGroup): Promise<ShapeRow[]> {
  const { rows } = await client.query<ShapeRow>(
    // Only base districts draw a shape: a floterial district overlaps them and is not placed on
    // the map (K-606).
    `select s.district_id as id, s.map_key as map, s.code, s.name, s.members,
            case when $2::text = 'all' then s.figures
                 else coalesce((select jsonb_object_agg(k, v) from jsonb_each(s.figures) as e(k, v)
                                 where k = any($3::text[])), '{}'::jsonb)
                      || coalesce(s.type_figures -> $2::text, '{}'::jsonb) end as figures
       from ml.district_shapes s
       join ml.district_maps m on m.map_key = s.map_key
       join core.districts d on d.id = s.district_id and d.kind = 'base'
      where s.map_key = any($1::text[])
      order by m.name, m.map_key, nullif(substring(s.code from '([0-9]+)$'), '')::int nulls last, s.code`,
    [keys, type, UNTYPED_MEASURES],
  );
  return rows;
}

/** The maps and districts of a set of maps, in the shape the map and its tables read. For a
 * bill-type group other than "All" (K-453), each district's bill figures are the group's
 * (district_shapes.type_figures) and its vote and shape figures stay; each map's bills behind and
 * reasons are the group's. Maps come by name, districts by their map's name and then their
 * number, so the reads of a layer's parts joined in order are the rows of one read. */
async function mapsRows(client: ClientBase, keys: readonly string[], type: BillTypeGroup): Promise<LayerData> {
  if (keys.length === 0) return { maps: [], districts: [] };
  const read = await client.query<Omit<MapDatum, "sponsoredBills" | "bills" | "sessions" | "reasons"> & { facts: Record<string, unknown> | null; layer: string }>(
    `select m.map_key as key, m.name, j.abbr, m.chamber_id as "chamberId", ${LAYER_SQL} as layer,
            to_json(p.computed_at) #>> '{}' as "computedAt", coalesce(p.sources, '[]'::jsonb) as sources, p.facts
       from ml.district_maps m
       join core.jurisdictions j on j.id = m.jurisdiction_id
       left join core.chambers c on c.id = m.chamber_id
       left join ml.dashboard_panels p on p.scope = m.map_key and p.panel = 'district_map'
      where m.map_key = any($1::text[])
      order by m.name, m.map_key`,
    [keys],
  );
  // Each map's feeds, moved to their newest check that found nothing new (K-425, decision 0483).
  // A map's key is not a legislature; its state's abbreviation is.
  const maps = await liveReads(client, read.rows, (m) => m.abbr);
  // The districts, kept until one of these maps is counted again (K-1052).
  const shapes = await kept(["district-rows", keys.join(","), type], {
    version: JSON.stringify(read.rows.map((m) => [m.key, m.name, m.computedAt])),
    maxAge: COUNTED_MAX_AGE,
    read: () => shapeRows(client, keys, type),
    keep: () => read.rows.every((m) => m.computedAt !== null),
  });
  return {
    maps: maps.map(({ facts: all, layer: _layer, ...m }) => {
      const facts = factsForType(all, type);
      const counts = (facts?.billCounts ?? {}) as Record<string, number>;
      const sessions = (facts?.sessions ?? {}) as Record<string, { name?: string } | null>;
      return {
        ...m,
        sponsoredBills: Number(counts[`${m.chamberId}|sponsored`] ?? 0),
        bills: Object.fromEntries(
          DISTRICT_MEASURES.map((x) => [x, Number(counts[`${m.chamberId}|${x}`] ?? 0)]),
        ) as MapDatum["bills"],
        sessions: { votes: sessions.votes?.name ?? null, bills: sessions.bills?.name ?? null },
        reasons: readReasons(facts?.reasons),
      };
    }),
    districts: shapes.map((d) => ({
      id: d.id,
      map: d.map,
      code: d.code,
      name: d.name,
      party: districtParty(d.members),
      members: d.members.map((p) => [p.id, p.name, p.party] as [string, string, string | null]),
      figures: Object.fromEntries(
        Object.entries(d.figures ?? {}).map(([k, f]) => [k, { id: f.id, value: Number(f.value), bills: Number(f.bills) }]),
      ),
    })),
  };
}

/** Each part's LayerData joined in part order: the whole layer. */
export function joinParts(parts: readonly LayerData[]): LayerData {
  return { maps: parts.flatMap((p) => p.maps), districts: parts.flatMap((p) => p.districts) };
}

/** The layer's filter on ml.district_maps m and core.chambers c. The layer is checked against the
 * closed set and bound as a parameter, never written into the SQL (decision 0396). */
function layerWhere(layer: Layer): { where: string; params: unknown[] } {
  if (!isLayer(layer)) throw new Error(`Unknown district layer: ${String(layer)}`);
  if (layer === "congress") return { where: "m.chamber_id = 'us-lower'", params: [] };
  return {
    where: "m.chamber_id <> 'us-lower' and coalesce(c.kind, 'unicameral') in ($1::text, 'unicameral')",
    params: [layer],
  };
}


/** Every district of one layer in the country, for the national map's Districts view: its parts
 * joined in order. A one-chamber legislature belongs to both state layers. */
export async function layerData(
  client: ClientBase,
  layer: Layer,
  type: BillTypeGroup = "all",
  rowsPerRead: number = DISTRICT_ROWS_PER_READ,
): Promise<LayerData> {
  const { where, params } = layerWhere(layer);
  await client.query(`set local statement_timeout = '${LAYER_STATEMENT_TIMEOUT}'`);
  const plan = await layerPlan(client, where, params, rowsPerRead);
  const parts: LayerData[] = [];
  for (const keys of plan) parts.push(await mapsRows(client, keys, type));
  return joinParts(parts);
}

/** Part `part` (from 0) of a national layer (K-643): a batch of whole maps and their districts,
 * with the layer's part count and map count, so the map can draw each part as it arrives. Null
 * past the last part. */
export async function layerPart(
  client: ClientBase,
  layer: Layer,
  part: number,
  type: BillTypeGroup = "all",
  rowsPerRead: number = DISTRICT_ROWS_PER_READ,
): Promise<LayerPart | null> {
  const { where, params } = layerWhere(layer);
  await client.query(`set local statement_timeout = '${LAYER_STATEMENT_TIMEOUT}'`);
  const plan = await layerPlan(client, where, params, rowsPerRead);
  const keys = plan[part];
  if (!Number.isInteger(part) || part < 0 || !keys) return null;
  const data = await mapsRows(client, keys, type);
  return { part, parts: plan.length, mapCount: plan.reduce((n, p) => n + p.length, 0), ...data };
}

export async function districtMap(client: ClientBase, key: string, type: BillTypeGroup = "all"): Promise<DistrictMapData | null> {
  const m = await client.query<{ key: string; name: string; chamberId: string; abbr: string; layer: string; bbox: number[] }>(
    `select m.map_key as key, m.name, m.chamber_id as "chamberId", j.abbr, ${LAYER_SQL} as layer, m.bbox
       from ml.district_maps m join core.jurisdictions j on j.id = m.jurisdiction_id
       left join core.chambers c on c.id = m.chamber_id where m.map_key = $1`,
    [key],
  );
  const map = m.rows[0];
  if (!map) return null;
  const panel = (await panels(client, key, ["district_map"], type)).get("district_map") ?? null;
  const data = await mapsRows(client, [key], type);
  const siblings = (
    await client.query<MapLink>(
      `select m.map_key as key, m.name, m.chamber_id as "chamberId" from ml.district_maps m
        where m.jurisdiction_id = (select jurisdiction_id from ml.district_maps where map_key = $1)
        order by m.chamber_id = 'us-lower', m.chamber_id desc`,
      [key],
    )
  ).rows;
  return {
    ...map,
    // A one-chamber legislature is drawn from the state house layer (it is in both).
    layer: (map.layer === "unicameral" ? "lower" : map.layer) as Layer,
    bbox: (map.bbox ?? []).map(Number),
    panel,
    data,
    siblings,
  };
}
