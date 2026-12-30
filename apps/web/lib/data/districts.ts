// The district finder (spec sections 8 and 17, "Address lookup").
//
// 1. An address goes to the Census Geocoder, which returns a point and its district codes.
// 2. A PostGIS point-in-polygon check against the TIGER shapes in core.districts, for the map in
//    effect on the day, confirms them. Where the shapes are loaded, that check decides; the
//    geocoder's code is kept beside it only to note a disagreement (the geocoder serves the newest
//    map, which can start before the members elected under it take office).
// 3. When the geocoder is down, a point from the reader's device goes to the PostGIS check alone.
// 4. When the geocoder finds nothing, OpenStreetMap (Nominatim once, and Photon) offers "did you
//    mean" choices (decision 0133). A picked suggestion that the geocoder still cannot match
//    uses the suggestion's own point, when the source matched that house.
// Only district codes leave this module. The address is never stored or logged.
import type { ClientBase } from "pg";
import {
  geocodeAddress,
  GeocoderUnavailable,
  type CensusDistrict,
  type DistrictKind,
  type GeocodeResult,
} from "@/lib/geocoder";
import { fallbackSuggestions, type AddressSuggestion } from "@/lib/address-suggest";

export type { DistrictKind } from "@/lib/geocoder";

export const KINDS: DistrictKind[] = ["congress", "upper", "lower"];

export type PointDistrict = {
  districtId: string;
  chamberId: string;
  kind: DistrictKind;
  /** 'floterial' for a New Hampshire House district that overlaps its base districts (K-606). */
  districtKind: "base" | "floterial";
  stateAbbr: string;
  code: string;
  name: string;
  planYear: number;
};

/** Which finder kind a chamber is: the U.S. House is "congress"; a unicameral body is "upper". */
export const CHAMBER_KIND_SQL = `case when c.id = 'us-lower' then 'congress'
  when c.id = 'us-upper' then 'us-senate'
  when c.kind in ('upper', 'unicameral') then 'upper'
  when c.kind = 'lower' then 'lower' end`;

/** Every district whose shape covers the point, from the maps in effect on `on` (a date). */
export async function districtsAtPoint(
  client: ClientBase,
  point: { lat: number; lon: number },
  on: string,
): Promise<PointDistrict[]> {
  const { rows } = await client.query<PointDistrict>(
    `select d.id as "districtId", d.chamber_id as "chamberId", ${CHAMBER_KIND_SQL} as kind,
            d.kind as "districtKind", j.abbr as "stateAbbr", d.code, d.name,
            d.plan_year as "planYear"
       from core.districts d
       join core.chambers c on c.id = d.chamber_id
       join core.jurisdictions j on j.id = c.jurisdiction_id
      where st_covers(d.geom, st_setsrid(st_makepoint($2, $1), 4326)::geography)
        and d.valid_from <= $3::date and (d.valid_to is null or d.valid_to > $3::date)
      order by d.chamber_id, d.kind, d.code`,
    [point.lat, point.lon, on],
  );
  // A point on a shared boundary can fall in two districts of one chamber; keep the first for
  // each chamber and district kind. The order puts base before floterial, so a New Hampshire
  // point keeps both its base and its floterial House district (K-606).
  const seen = new Set<string>();
  return rows.filter((r) => {
    const key = `${r.chamberId}:${r.districtKind}`;
    if (!r.kind || seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

/** True when core.districts holds shapes for this state's chambers on `on`. */
async function hasShapes(client: ClientBase, stateAbbr: string, on: string): Promise<Set<DistrictKind>> {
  const { rows } = await client.query<{ kind: DistrictKind }>(
    `select distinct ${CHAMBER_KIND_SQL} as kind
       from core.districts d
       join core.chambers c on c.id = d.chamber_id
       join core.jurisdictions j on j.id = c.jurisdiction_id
      where d.kind = 'base'
        and d.valid_from <= $2::date and (d.valid_to is null or d.valid_to > $2::date)
        and ((j.abbr = $1 and j.kind <> 'federal')
             or (c.id = 'us-lower' and d.code like upper($1) || '-%'))`,
    [stateAbbr, on],
  );
  return new Set(rows.map((r) => r.kind));
}

export type FoundDistrict = {
  kind: DistrictKind;
  code: string;
  name: string;
  /** "postgis" when our TIGER shapes answered; "census" when only the geocoder did. */
  source: "postgis" | "census";
  /** The geocoder's code for the same kind, when it gave one. */
  censusCode: string | null;
};

export type FinderResult =
  | {
      status: "found";
      stateAbbr: string;
      /** "matched": the geocoder found the address. "point": the reader gave a point instead. */
      via: "matched" | "point";
      districts: FoundDistrict[];
    }
  /** Several places match the address: the reader picks one by its label. */
  | { status: "choices"; choices: { label: string; stateAbbr: string | null }[]; more: boolean }
  /** The geocoder found nothing; OpenStreetMap offers these instead ("did you mean"). */
  | { status: "suggestions"; suggestions: AddressSuggestion[] }
  | { status: "incomplete" }
  | { status: "no_match" }
  | { status: "geocoder_unavailable" }
  | { status: "outside" };

/** `stateAbbr`: the state the page is about, added to a line that names no state or ZIP code. */
export type FinderInput =
  | {
      address: string;
      stateAbbr?: string | null;
      /** The point of the suggestion the reader picked, used when the geocoder cannot match it. */
      hint?: { lat: number; lon: number } | null;
      /** The line is a suggestion the reader picked: no second round of suggestions. */
      picked?: boolean;
    }
  | { lat: number; lon: number };

export type FinderDeps = {
  client: ClientBase;
  /** The map date. Defaults to today (UTC). */
  on?: string;
  geocode?: (address: string, stateAbbr?: string | null) => Promise<GeocodeResult>;
  /** "Did you mean" choices when the geocoder finds nothing. Defaults to fallbackSuggestions. */
  suggest?: (address: string, stateAbbr?: string | null) => Promise<AddressSuggestion[]>;
};

export function todayIso(now = new Date()): string {
  return now.toISOString().slice(0, 10);
}

/** Valid map coordinates: the 50 states, DC, and the territories sit well inside these. */
export function validPoint(lat: number, lon: number): boolean {
  return Number.isFinite(lat) && Number.isFinite(lon) && lat >= -15 && lat <= 72 && lon >= -180 && lon <= 180;
}

export async function findDistricts(input: FinderInput, deps: FinderDeps): Promise<FinderResult> {
  const on = deps.on ?? todayIso();
  let census: CensusDistrict[] = [];
  let censusState: string | null = null;
  let point: { lat: number; lon: number };
  let via: "matched" | "point";
  if ("address" in input) {
    let geo: GeocodeResult;
    try {
      const geocode = deps.geocode ?? ((a: string, st?: string | null) => geocodeAddress(a, { stateAbbr: st }));
      geo = await geocode(input.address, input.stateAbbr);
    } catch (error) {
      if (error instanceof GeocoderUnavailable) return { status: "geocoder_unavailable" };
      throw error;
    }
    if (geo.status === "choices") {
      return {
        status: "choices",
        choices: geo.choices.map((c) => ({ label: c.label, stateAbbr: c.stateAbbr })),
        more: geo.more,
      };
    }
    if (geo.status === "match") {
      census = geo.districts;
      censusState = geo.stateAbbr;
      point = { lat: geo.lat, lon: geo.lon };
      via = "matched";
    } else if (input.hint && validPoint(input.hint.lat, input.hint.lon)) {
      // A picked suggestion the geocoder cannot match: its own point, as "Use my location" is.
      point = { lat: input.hint.lat, lon: input.hint.lon };
      via = "point";
    } else {
      if (input.picked) return { status: geo.status };
      const suggest = deps.suggest ?? ((a: string, st?: string | null) => fallbackSuggestions(a, { stateAbbr: st }));
      const suggestions = await suggest(input.address, input.stateAbbr).catch(() => [] as AddressSuggestion[]);
      return suggestions.length > 0 ? { status: "suggestions", suggestions } : { status: geo.status };
    }
  } else {
    if (!validPoint(input.lat, input.lon)) return { status: "outside" };
    point = input;
    via = "point";
  }

  const found = await districtsAtPoint(deps.client, point, on);
  const stateAbbr =
    found.find((d) => d.kind === "upper" || d.kind === "lower")?.stateAbbr ??
    found.find((d) => d.kind === "congress")?.code.split("-")[0]?.toLowerCase() ??
    censusState;
  if (!stateAbbr) return { status: "outside" };
  // PostGIS answers for every kind whose shapes are loaded for this state, even with no hit
  // (a point in open water has no state house district). The geocoder fills only the kinds
  // with no shapes at all. A miss on every polygon is still an answer when the state's shapes
  // are loaded, so the check runs whether or not the point hit anything.
  const loaded = await hasShapes(deps.client, stateAbbr, on);
  const districts: FoundDistrict[] = [];
  for (const kind of KINDS) {
    // A New Hampshire point can be in a base and a floterial House district; keep both, base
    // first, so the cookie and /reps list both districts' members (K-606).
    const mine = found.filter((d) => d.kind === kind);
    const theirs = census.find((d) => d.kind === kind);
    if (mine.length > 0) {
      for (const d of mine) {
        districts.push({ kind, code: d.code, name: d.name, source: "postgis", censusCode: theirs?.code ?? null });
      }
    } else if (theirs && !loaded.has(kind)) {
      districts.push({ kind, code: theirs.code, name: theirs.name, source: "census", censusCode: theirs.code });
    }
  }
  if (districts.length === 0) return { status: "outside" };
  return { status: "found", stateAbbr, via, districts };
}

// The finder's cookie holds the state and the district codes, nothing else (spec section 17).
export const DISTRICT_COOKIE = "kestrel_districts";

export type DistrictChoice = { stateAbbr: string; districts: { kind: DistrictKind; code: string }[] };

const CODE = /^[A-Za-z0-9-]{1,12}$/;

/** "wa|congress:WA-7|upper:34|lower:34" */
export function encodeDistricts(choice: DistrictChoice): string {
  return [choice.stateAbbr, ...choice.districts.map((d) => `${d.kind}:${d.code}`)].join("|");
}

export function decodeDistricts(value: string | undefined | null): DistrictChoice | null {
  if (!value) return null;
  const [state, ...parts] = value.split("|");
  if (!state || !/^[a-z]{2}$/.test(state)) return null;
  const districts: DistrictChoice["districts"] = [];
  for (const part of parts) {
    const [kind, code] = part.split(":");
    if (!KINDS.includes(kind as DistrictKind) || !code || !CODE.test(code)) return null;
    // One of each code per kind. A New Hampshire reader keeps both the base and the floterial
    // House district, two codes of one kind (K-606).
    if (districts.some((d) => d.kind === kind && d.code === code)) return null;
    districts.push({ kind: kind as DistrictKind, code });
  }
  return districts.length > 0 ? { stateAbbr: state, districts } : null;
}
