// Facts about one district map or one district on it (K-726, decision 0702; plan 3.1). Reads only
// ml.district_maps and the districts of that one map from ml.district_shapes. A whole map gives
// the highest and lowest ten districts for each figure, never every district; one district gives
// its members and figures. Both reads are the primary key or a prefix of it, so a map's rows are
// at most its own districts (the largest, Pennsylvania's House, is 203), never a national layer.
import { figureHref } from "@/lib/data/dashboards";
import { formatCount, formatPercent } from "@/lib/format";
import { DISTRICT_MEASURES, type DistrictMeasure } from "@/lib/map/modes";
import type { FactsBuilder } from "../facts";
import type { SubjectFact } from "../presets";
import { assemble, clean, fact } from "./util";

/** How many districts a whole-map figure names at each end. */
const TOP_N = 10;

type MapRow = { key: string; name: string; chamberId: string; computedAt: Date };
type Member = { id: string; name: string; party: string | null; seat?: string | null };
type FigureCell = { id: string; value: number; bills: number };
type ShapeRow = {
  districtId: string;
  code: string;
  name: string;
  seats: number;
  members: Member[];
  figures: Partial<Record<DistrictMeasure, FigureCell>>;
};
type RankRow = { districtId: string; code: string; name: string; figures: Partial<Record<DistrictMeasure, FigureCell>> };

// Primary key (map_key), with the map's own district_map panel on its primary key: one row each.
// The panel's time is when the map's figures and members were last counted, which is also the time
// the district map page shows; the map row's own time is only when its outlines were rebuilt. The
// page and this as-of therefore agree, so a fresh answer is not called stale by its own page.
export const MAP_SQL = `select m.map_key as key, m.name, m.chamber_id as "chamberId",
       coalesce(p.computed_at, m.computed_at) as "computedAt"
  from ml.district_maps m
  left join ml.dashboard_panels p on p.scope = m.map_key and p.panel = 'district_map'
 where m.map_key = $1`;

// Primary key (map_key, district_id). Measured cost: one row.
export const DISTRICT_SQL = `select s.district_id as "districtId", s.code, s.name, s.seats, s.members, s.figures
  from ml.district_shapes s
 where s.map_key = $1 and s.district_id = $2`;

// Primary key prefix (map_key). Measured cost: one row for each base district of the one map,
// at most 203 (Pennsylvania's House).
export const SHAPES_SQL = `select s.district_id as "districtId", s.code, s.name, s.figures
  from ml.district_shapes s
 where s.map_key = $1
 order by s.code`;

/** The words each figure's measure uses. */
const MEASURE_WORDS: Record<DistrictMeasure, string> = {
  sponsored: "Bills sponsored",
  acted_7d: "Bills with an action in the last seven days",
  actions_per_week: "Actions per week",
  enacted: "Bills enacted",
  enactment_rate: "Enactment rate",
  median_days: "Median days to first passage",
  unity: "Party unity",
  missed_rate: "Missed votes",
  cosponsor_bipartisan: "Bipartisan sponsorship",
  polsby_popper: "District compactness",
};

const PERCENT_MEASURES = new Set<DistrictMeasure>(["enactment_rate", "unity", "missed_rate", "cosponsor_bipartisan"]);

function measureValue(measure: DistrictMeasure, value: number): string {
  if (PERCENT_MEASURES.has(measure)) return formatPercent(value);
  if (measure === "median_days") return `${formatCount(value)} days`;
  if (measure === "actions_per_week") return value.toLocaleString("en-US", { maximumFractionDigits: value >= 10 ? 0 : 1 });
  if (measure === "polsby_popper") return value.toFixed(2);
  return formatCount(value);
}

function districtLabel(code: string, name: string): string {
  return clean(name) && clean(name) !== `District ${code}` ? `District ${code} (${clean(name)})` : `District ${code}`;
}

function ranking(shapes: readonly RankRow[], measure: DistrictMeasure): RankRow[] {
  return shapes
    .filter((s) => s.figures[measure])
    .sort((a, b) => (b.figures[measure]!.value - a.figures[measure]!.value) || a.code.localeCompare(b.code));
}

function listDistricts(rows: readonly RankRow[], measure: DistrictMeasure): string {
  return rows
    .map((r) => `${districtLabel(r.code, r.name)} ${measureValue(measure, r.figures[measure]!.value)}`)
    .join("; ");
}

export const districtMapFacts: FactsBuilder = async (client, _subjectId, ctx) => {
  const map = (await client.query<MapRow>(MAP_SQL, [ctx.ref.base])).rows[0];
  if (!map) return null;
  const mapHref = `/dashboards/districts/${map.key}`;
  const part = ctx.ref.part;
  if (part && !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(part)) return null;
  const asOf = map.computedAt.toISOString();
  const facts: SubjectFact[] = [];

  if (part) {
    const district = (await client.query<ShapeRow>(DISTRICT_SQL, [map.key, part])).rows[0];
    if (!district) return null;
    const label = `${map.name}, ${districtLabel(district.code, district.name)}`;
    facts.push(fact("district", `District: ${districtLabel(district.code, district.name)}`, mapHref));
    if (district.members.length === 0) {
      facts.push(fact("members", "Members: none recorded", mapHref));
    }
    for (const m of district.members) {
      facts.push(
        fact(
          "members",
          `Member: ${clean(m.name)}${m.party ? ` (${m.party})` : ""}${m.seat ? `, ${clean(m.seat)}` : ""}`,
          `/people/${m.id}`,
        ),
      );
    }
    for (const measure of DISTRICT_MEASURES) {
      const cell = district.figures[measure];
      if (!cell) continue;
      const bills = cell.bills ? `; ${formatCount(cell.bills)} bills behind` : "";
      facts.push(
        fact(
          "figure",
          `${MEASURE_WORDS[measure]}: ${measureValue(measure, cell.value)}${bills}`,
          cell.id ? figureHref(cell.id) : mapHref,
        ),
      );
    }
    return { label, asOf, ...assemble(label, facts) };
  }

  const label = `${map.name} district map`;
  const shapes = (await client.query<RankRow>(SHAPES_SQL, [map.key])).rows;
  facts.push(fact("map", `Map: ${map.name}`, mapHref));
  if (shapes.length === 0) {
    facts.push(fact("map", "No districts are recorded for this map.", mapHref));
    return { label, asOf, ...assemble(label, facts) };
  }
  for (const measure of DISTRICT_MEASURES) {
    const rows = ranking(shapes, measure);
    if (rows.length === 0) continue;
    // A small map's whole list is its own top and bottom; a larger one names only the ends. The
    // single list may run to twice the end size, or the two lists would name a district twice.
    if (rows.length <= 2 * TOP_N) {
      facts.push(fact("figure", `${MEASURE_WORDS[measure]}, highest first: ${listDistricts(rows, measure)}`, mapHref));
      continue;
    }
    facts.push(fact("figure", `${MEASURE_WORDS[measure]}, highest: ${listDistricts(rows.slice(0, TOP_N), measure)}`, mapHref));
    facts.push(
      fact(
        "figure",
        `${MEASURE_WORDS[measure]}, lowest: ${listDistricts([...rows].slice(-TOP_N).reverse(), measure)}`,
        mapHref,
      ),
    );
  }
  return { label, asOf, ...assemble(label, facts) };
};
