// The Census Geocoder (spec sections 8 and 17): an official, free service with no key, and the one
// outside call the public site makes at request time. It turns an address into a point and the
// congressional and state legislative districts around it.
//
// The address is never stored or logged. Nothing in this file writes it anywhere, and errors carry
// no URL, because the URL holds the address. Tests use recorded responses only
// (apps/web/test/fixtures/census-geocoder, recorded by scripts/fixtures/record_census_geocoder.py).
import { STATE_FIPS, STATE_NAMES } from "@/lib/fips";

export const GEOCODER_URL = "https://geocoding.geo.census.gov/geocoder/geographies/onelineaddress";

// Current address ranges and the current district vintage. Layers 54, 56, and 58 are the
// congressional, state senate, and state house districts in that vintage; the parser finds them
// by name, so a renumbering returns no districts and the PostGIS check still answers.
// Keep in step with PARAMS in scripts/fixtures/record_census_geocoder.py.
export const GEOCODER_PARAMS = {
  benchmark: "Public_AR_Current",
  vintage: "Current_Current",
  layers: "54,56,58",
  format: "json",
} as const;

/** The same version string the ingest service sends (services/ingest kestrel_ingest.__version__). */
export const KESTREL_VERSION = "0.0.0";

export type DistrictKind = "congress" | "upper" | "lower";

export type CensusDistrict = {
  kind: DistrictKind;
  /** Kestrel's district code (decision 0005): "WA-7", "WA-AL", "34", "O-2". */
  code: string;
  name: string;
  /** The map it comes from, for example "120th Congress" or "2026". */
  plan: string;
};

/** One place the geocoder matched. */
export type GeocodeMatch = {
  /** The geocoder's own form of the address, for example "600 4TH AVE, SEATTLE, WA, 98104". */
  label: string;
  lat: number;
  lon: number;
  /** Lower-case postal abbreviation, as in core.jurisdictions.abbr. */
  stateAbbr: string | null;
  districts: CensusDistrict[];
};

/** At most this many matches go to the reader as a pick list. */
export const MAX_CHOICES = 5;

export type GeocodeResult =
  | ({ status: "match" } & GeocodeMatch)
  /** Several places match: the reader picks one. `more` when the geocoder named more than we list. */
  | { status: "choices"; choices: GeocodeMatch[]; more: boolean }
  /** No match, and the line has no state and no ZIP code, which the geocoder needs to be sure. */
  | { status: "incomplete" }
  | { status: "no_match" };

/** The geocoder could not be asked or did not answer. The finder then needs a point. */
export class GeocoderUnavailable extends Error {
  constructor(reason: string) {
    super(`Census Geocoder unavailable: ${reason}`);
  }
}

/** `Kestrel/<version> (+https://<domain>/bot; <contact email>)` (AGENTS.md rule 13), or null. */
export function geocoderUserAgent(env: Record<string, string | undefined> = process.env): string | null {
  const domain = env.KESTREL_BOT_DOMAIN?.trim();
  const email = env.SCRAPER_CONTACT_EMAIL?.trim();
  if (!domain || !email) return null;
  return `Kestrel/${KESTREL_VERSION} (+https://${domain}/bot; ${email})`;
}

/** Leading zeros off a numeric code ("034" to "34"); any other code as is (decision 0005). */
export function legislativeCode(raw: string): string {
  return /^\d+$/.test(raw) ? String(Number(raw)) : raw;
}

/** "WA-7", or "WA-AL" for an at-large seat or a delegate (TIGER 00 and 98). */
export function congressCode(stateAbbr: string, raw: string): string {
  const n = raw === "00" || raw === "98" ? "AL" : legislativeCode(raw);
  return `${stateAbbr.toUpperCase()}-${n}`;
}

type Geography = Record<string, unknown>;

function str(v: unknown): string | null {
  return typeof v === "string" && v.trim() !== "" ? v.trim() : null;
}

function firstLayer(geos: Record<string, Geography[]>, test: (name: string) => boolean): [string, Geography] | null {
  for (const [name, list] of Object.entries(geos)) {
    if (test(name) && Array.isArray(list) && list[0]) return [name, list[0]];
  }
  return null;
}

// A ZIP code only at the end of the line, so a five-digit house number ("12345 Main St") is not one.
const ZIP = /\b\d{5}(?:-\d{4})?(?=[\s,]*$)/;
const ABBRS = new Set(Object.values(STATE_FIPS));
// Longest first, so "West Virginia" is not read as "Virginia".
const NAMES = new Map(
  Object.entries(STATE_NAMES)
    .sort((a, b) => b[1].length - a[1].length)
    .map(([abbr, name]) => [name.toLowerCase(), abbr]),
);

/**
 * The state a one-line address names, or null. The state counts only as the last part after a
 * comma ("..., Seattle, WA" or "..., Seattle WA"), or as a full state name at the end, so the
 * street type in "100 Oak Ct" is not read as Connecticut.
 */
export function lineState(line: string): string | null {
  const text = line.replace(ZIP, " ").replace(/[\s,]+$/, "").trim();
  const name = [...NAMES.keys()].find((n) => text.toLowerCase().endsWith(n) && /(^|[\s,])$/.test(text.slice(0, text.length - n.length)));
  if (name) return NAMES.get(name)!;
  if (!text.includes(",")) return null;
  const last = text.split(/[\s,]+/).pop()?.toLowerCase() ?? "";
  return ABBRS.has(last) ? last : null;
}

/** True when the line gives the geocoder a state or a ZIP code to search in. */
export function hasPlace(line: string): boolean {
  return ZIP.test(line) || lineState(line) !== null;
}

/** The line with the state added when it names neither a state nor a ZIP code. */
export function withState(line: string, stateAbbr: string | null | undefined): string {
  const abbr = stateAbbr?.toLowerCase();
  if (!abbr || !ABBRS.has(abbr) || hasPlace(line)) return line;
  return `${line.replace(/[\s,]+$/, "")}, ${abbr.toUpperCase()}`;
}

function sameAddress(a: string, b: string): boolean {
  const norm = (x: string) => x.toUpperCase().replace(/[\s,]+/g, " ").trim();
  return norm(a) === norm(b);
}

/** One entry of addressMatches to a point and districts, or null when it has no point. */
function parseMatch(raw: unknown): GeocodeMatch | null {
  const match = raw as {
    matchedAddress?: unknown;
    coordinates?: { x?: unknown; y?: unknown };
    addressComponents?: { state?: unknown };
    geographies?: Record<string, Geography[]>;
  };
  const lon = Number(match?.coordinates?.x);
  const lat = Number(match?.coordinates?.y);
  if (!Number.isFinite(lat) || !Number.isFinite(lon)) return null;
  const geos = match.geographies ?? {};
  const districts: CensusDistrict[] = [];
  const named = str(match.addressComponents?.state)?.toLowerCase() ?? null;
  let stateAbbr: string | null = named && ABBRS.has(named) ? named : null;

  const cd = firstLayer(geos, (n) => /Congressional Districts$/.test(n));
  if (cd) {
    const [name, g] = cd;
    stateAbbr ??= STATE_FIPS[str(g.STATE) ?? ""] ?? null;
    const field = Object.keys(g).find((k) => /^CD\d+$/.test(k));
    const raw = field ? str(g[field]) : null;
    if (stateAbbr && raw && raw !== "ZZ") {
      districts.push({
        kind: "congress",
        code: congressCode(stateAbbr, raw),
        name: str(g.NAME) ?? "",
        // "120th Congressional Districts" to "120th Congress".
        plan: name.replace(/ Congressional Districts$/, " Congress"),
      });
    }
  }
  for (const [kind, field, label] of [
    ["upper", "SLDU", "Upper"],
    ["lower", "SLDL", "Lower"],
  ] as const) {
    const layer = firstLayer(geos, (n) => n.endsWith(`State Legislative Districts - ${label}`));
    if (!layer) continue;
    const [, g] = layer;
    stateAbbr ??= STATE_FIPS[str(g.STATE) ?? ""] ?? null;
    const raw = str(g[field]);
    // ZZZ marks area with no district (open water).
    if (!raw || /^Z+$/.test(raw)) continue;
    districts.push({ kind, code: legislativeCode(raw), name: str(g.NAME) ?? "", plan: str(g.LSY) ?? "" });
  }
  return { label: str(match.matchedAddress) ?? "", lat, lon, stateAbbr, districts };
}

export type ParseContext = {
  /** The line sent, to tell an incomplete line from a wrong one and to spot a picked match. */
  line?: string;
  /** The state the reader is looking at: its matches are listed first. */
  stateAbbr?: string | null;
};

/**
 * One geocoder response body to a result. One match is a match; several are a pick list, unless
 * one is exactly the line sent (the reader picked it from an earlier list). Unknown shapes give no
 * districts.
 */
export function parseCensusResponse(body: unknown, context: ParseContext = {}): GeocodeResult {
  const raw = (body as { result?: { addressMatches?: unknown[] } })?.result?.addressMatches;
  const matches = (Array.isArray(raw) ? raw : []).map(parseMatch).filter((m): m is GeocodeMatch => m !== null);
  if (matches.length === 0) {
    return context.line !== undefined && !hasPlace(context.line) ? { status: "incomplete" } : { status: "no_match" };
  }
  const exact = context.line ? matches.find((m) => sameAddress(m.label, context.line!)) : undefined;
  const only = exact ?? (matches.length === 1 ? matches[0] : undefined);
  if (only) return { status: "match", ...only };
  const state = context.stateAbbr?.toLowerCase();
  // In the reader's state first; the geocoder's own order otherwise (a stable sort keeps it).
  const ordered = state ? [...matches].sort((a, b) => Number(b.stateAbbr === state) - Number(a.stateAbbr === state)) : matches;
  return { status: "choices", choices: ordered.slice(0, MAX_CHOICES), more: ordered.length > MAX_CHOICES };
}

export type GeocodeOptions = {
  fetch?: typeof fetch;
  userAgent?: string | null;
  timeoutMs?: number;
  /** The state the reader is looking at: added to a line with no state or ZIP code. */
  stateAbbr?: string | null;
};

/** Ask the Census Geocoder for one address. Throws GeocoderUnavailable when it cannot answer. */
export async function geocodeAddress(address: string, options: GeocodeOptions = {}): Promise<GeocodeResult> {
  const userAgent = options.userAgent === undefined ? geocoderUserAgent() : options.userAgent;
  if (!userAgent) throw new GeocoderUnavailable("KESTREL_BOT_DOMAIN and SCRAPER_CONTACT_EMAIL are not set");
  const doFetch = options.fetch ?? fetch;
  const line = withState(address, options.stateAbbr);
  const url = `${GEOCODER_URL}?${new URLSearchParams({ address: line, ...GEOCODER_PARAMS })}`;
  let res: Response;
  try {
    res = await doFetch(url, {
      headers: { "user-agent": userAgent, accept: "application/json" },
      signal: AbortSignal.timeout(options.timeoutMs ?? 8000),
    });
  } catch {
    // The error text can carry the URL, and so the address: drop it.
    throw new GeocoderUnavailable("no answer");
  }
  if (!res.ok) throw new GeocoderUnavailable(`HTTP ${res.status}`);
  let body: unknown;
  try {
    body = await res.json();
  } catch {
    throw new GeocoderUnavailable("the answer was not JSON");
  }
  return parseCensusResponse(body, { line, stateAbbr: options.stateAbbr });
}
