// Address suggestions from OpenStreetMap data (decision 0133). Two free, keyless sources:
//
// - Photon (photon.komoot.io), for suggestions as the reader types and as a fallback on submit.
//   Its terms allow use of the public API when it is fair; heavy use is throttled.
// - Nominatim (nominatim.openstreetmap.org), only once on submit when the Census Geocoder finds
//   nothing (spec section 8: "v2 uses it only as a fallback"). Its usage policy forbids
//   autocomplete, so it never sees keystrokes, and allows at most 1 request a second.
//
// Both are called from our server with the rule 13 User-Agent, never from the browser, and both
// answers are kept in the Cloudflare cache under a hash of the request, so a repeated line does not
// reach the source again. The line itself is not stored or logged: errors carry no URL, and the
// cache key is a SHA-256 digest. Tests use recorded responses only
// (apps/web/test/fixtures/address-suggest, recorded by scripts/fixtures/record_address_suggestions.py).
import { geocoderUserAgent, lineState, withState } from "@/lib/geocoder";
import { STATE_NAMES, isStateCode } from "@/lib/fips";

export const PHOTON_URL = "https://photon.komoot.io/api/";
export const NOMINATIM_URL = "https://nominatim.openstreetmap.org/search";

/** At most this many suggestions go to the reader. */
export const MAX_SUGGESTIONS = 5;
/** The box asks for suggestions only once the line is this long. */
export const MIN_SUGGEST = 4;
/** Longest line sent anywhere. */
export const MAX_LINE = 120;
/** How long a cached answer is kept, in seconds. */
export const CACHE_TTL = 24 * 60 * 60;

export type AddressSuggestion = {
  /** A full one-line address: "600 4th Avenue, Seattle, WA 98104". Sent to the Census Geocoder. */
  line: string;
  lat: number;
  lon: number;
  /** Lower-case postal abbreviation, or null. */
  stateAbbr: string | null;
  /**
   * True when the source matched this house. False when it matched only the street and the house
   * number is the one the reader typed: the point is then somewhere on the street, so it is never
   * used for a district lookup.
   */
  exact: boolean;
};

// A point near the middle of each state's population, to bias Photon toward the state the reader
// is looking at. Approximate: a bias only orders results, it never filters them.
const STATE_BIAS: Record<string, [number, number]> = {
  al: [33.0, -86.8], ak: [61.4, -149.4], az: [33.4, -112.0], ar: [35.0, -92.4], ca: [35.5, -119.4],
  co: [39.5, -105.2], ct: [41.5, -72.9], de: [39.4, -75.6], dc: [38.9, -77.0], fl: [27.8, -81.6],
  ga: [33.4, -84.2], hi: [21.3, -157.9], id: [43.9, -115.4], il: [41.3, -88.4], in: [39.9, -86.3],
  ia: [41.9, -93.4], ks: [38.4, -97.0], ky: [37.8, -85.5], la: [30.7, -91.4], me: [44.2, -69.8],
  md: [39.1, -76.8], ma: [42.3, -71.4], mi: [42.9, -84.2], mn: [45.2, -93.5], ms: [32.6, -89.6],
  mo: [38.4, -92.2], mt: [46.6, -111.2], ne: [41.2, -97.4], nv: [36.6, -115.5], nh: [43.0, -71.5],
  nj: [40.4, -74.4], nm: [34.6, -106.3], ny: [41.5, -74.6], nc: [35.6, -79.6], nd: [47.4, -99.3],
  oh: [40.5, -82.6], ok: [35.6, -96.8], or: [44.7, -122.7], pa: [40.5, -77.0], ri: [41.8, -71.4],
  sc: [34.0, -81.0], sd: [44.0, -98.7], tn: [35.8, -86.4], tx: [30.9, -97.4], ut: [40.5, -111.8],
  vt: [44.1, -72.8], va: [38.0, -77.8], wa: [47.4, -122.3], wv: [38.8, -80.8], wi: [43.7, -89.2],
  wy: [42.8, -107.3], pr: [18.3, -66.4],
};
// The middle of the 48 states, when no state is known.
const US_BIAS: [number, number] = [39.8, -98.6];

const NAME_TO_ABBR = new Map(Object.entries(STATE_NAMES).map(([abbr, name]) => [name.toLowerCase(), abbr]));
// Photon and Nominatim name Puerto Rico as a country, not a US state.
const COUNTRIES = new Set(["us", "pr"]);

/** The line as sent and as cached: trimmed, spaces collapsed, at most MAX_LINE characters. */
export function normalizeLine(line: string): string {
  return line.replace(/\s+/g, " ").trim().slice(0, MAX_LINE);
}

// Street types and directions that name the same thing in different words (K-613, finding F21).
const ADDRESS_WORDS: Record<string, string> = {
  avenue: "ave", ave: "ave", av: "ave",
  street: "st", st: "st", str: "st", saint: "st",
  boulevard: "blvd", blvd: "blvd",
  drive: "dr", dr: "dr",
  road: "rd", rd: "rd",
  lane: "ln", ln: "ln",
  court: "ct", ct: "ct",
  place: "pl", pl: "pl",
  parkway: "pkwy", pkwy: "pkwy",
  highway: "hwy", hwy: "hwy",
  terrace: "ter", ter: "ter",
  circle: "cir", cir: "cir",
  square: "sq", sq: "sq",
  trail: "trl", trl: "trl",
  heights: "hts", hts: "hts",
  north: "n", n: "n",
  south: "s", s: "s",
  east: "e", e: "e",
  west: "w", w: "w",
  northeast: "ne", ne: "ne",
  northwest: "nw", nw: "nw",
  southeast: "se", se: "se",
  southwest: "sw", sw: "sw",
  apartment: "apt", apt: "apt",
  suite: "ste", ste: "ste",
  floor: "fl", fl: "fl",
  building: "bldg", bldg: "bldg",
};

/**
 * The key two written addresses share when they name the same place (K-613, finding F21): lower
 * case, no punctuation or repeated spaces, "Avenue"/"Ave", "Street"/"St", "Southwest"/"SW" and the
 * like treated as equal, and a ZIP+4 reduced to its five digits. Used only to recognize a
 * suggestion that is the typed line in another spelling, never to store or compare points.
 */
export function addressKey(line: string): string {
  return line
    .replace(/\b(\d{5})-\d{4}\b/g, "$1")
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, " ")
    .trim()
    .split(/\s+/)
    .map((word) => ADDRESS_WORDS[word] ?? word)
    .join(" ");
}

/**
 * The one suggestion that is the typed address in another spelling, or null. The match is found
 * among the list, so the Capitol line is taken even when the source also offered other streets.
 * If two suggestions somehow share the key, the reader still chooses.
 */
export function exactSuggestion(line: string, suggestions: readonly AddressSuggestion[]): AddressSuggestion | null {
  const key = addressKey(line);
  const matches = suggestions.filter((s) => addressKey(s.line) === key);
  return matches.length === 1 ? matches[0]! : null;
}

function knownState(abbr: string | null | undefined): string | null {
  const a = abbr?.toLowerCase();
  return isStateCode(a) ? a : null;
}

/** The Photon request for a line. Keep in step with scripts/fixtures/record_address_suggestions.py. */
export function photonUrl(line: string, stateAbbr?: string | null): string {
  const state = knownState(stateAbbr);
  const [lat, lon] = (state && STATE_BIAS[state]) || US_BIAS;
  const params = new URLSearchParams({ q: normalizeLine(line), limit: "15", lang: "en" });
  // Houses and streets only: no cities, shops, or bus stops.
  params.append("layer", "house");
  params.append("layer", "street");
  params.set("lat", String(lat));
  params.set("lon", String(lon));
  // A state-wide bias (zoom 7), weighed lightly against how well the text matches.
  params.set("zoom", state ? "7" : "4");
  params.set("location_bias_scale", "0.3");
  return `${PHOTON_URL}?${params}`;
}

/** The Nominatim request for a line. Keep in step with scripts/fixtures/record_address_suggestions.py. */
export function nominatimUrl(line: string, stateAbbr?: string | null): string {
  const params = new URLSearchParams({
    q: withState(normalizeLine(line), knownState(stateAbbr)),
    format: "jsonv2",
    addressdetails: "1",
    limit: String(MAX_SUGGESTIONS),
    countrycodes: "us,pr",
  });
  return `${NOMINATIM_URL}?${params}`;
}

/** The house number the reader typed at the start of the line ("21306", "1201B", "37-20"), or null. */
export function typedNumber(line: string): string | null {
  return /^\s*(\d+(?:-\d+)?[A-Za-z]?)(?=\s)/.exec(line)?.[1] ?? null;
}

type Parts = { number: string | null; street: string | null; city: string | null; state: string | null; zip: string | null };

/** "21306 11th Drive Southeast, Bothell, WA 98021", or null without a number and a street. */
function formatLine(p: Parts): string | null {
  if (!p.number || !p.street) return null;
  const tail = [p.state?.toUpperCase(), p.zip].filter(Boolean).join(" ");
  return [`${p.number} ${p.street}`, p.city, tail].filter(Boolean).join(", ");
}

function str(v: unknown): string | null {
  return typeof v === "string" && v.trim() !== "" ? v.trim() : null;
}

function finish(list: AddressSuggestion[], stateAbbr?: string | null): AddressSuggestion[] {
  // One entry per line, in first-seen order; a house match replaces a street match with the same line.
  const byLine = new Map<string, AddressSuggestion>();
  for (const s of list) {
    const key = s.line.toUpperCase();
    const prior = byLine.get(key);
    if (!prior || (s.exact && !prior.exact)) byLine.set(key, s);
  }
  const unique = [...byLine.values()];
  // In the reader's state first, the source's own order otherwise (a stable sort keeps it).
  const state = knownState(stateAbbr);
  const ordered = state ? unique.sort((a, b) => Number(b.stateAbbr === state) - Number(a.stateAbbr === state)) : unique;
  return ordered.slice(0, MAX_SUGGESTIONS);
}

export type ParseContext = { line?: string; stateAbbr?: string | null };

/** A Photon GeoJSON answer to suggestions: US houses, and streets with the typed house number. */
export function parsePhoton(body: unknown, context: ParseContext = {}): AddressSuggestion[] {
  const features = (body as { features?: unknown[] })?.features;
  const typed = context.line ? typedNumber(context.line) : null;
  const out: AddressSuggestion[] = [];
  for (const raw of Array.isArray(features) ? features : []) {
    const f = raw as { geometry?: { coordinates?: unknown[] }; properties?: Record<string, unknown> };
    const p = f?.properties ?? {};
    const country = str(p.countrycode)?.toLowerCase();
    if (!country || !COUNTRIES.has(country)) continue;
    const lon = Number(f.geometry?.coordinates?.[0]);
    const lat = Number(f.geometry?.coordinates?.[1]);
    if (!Number.isFinite(lat) || !Number.isFinite(lon)) continue;
    const state = country === "pr" ? "pr" : (NAME_TO_ABBR.get(str(p.state)?.toLowerCase() ?? "") ?? null);
    const type = str(p.type);
    let number = str(p.housenumber);
    let street = str(p.street);
    let exact = true;
    if (type === "street") {
      // A street alone: offer it with the number the reader typed, if any.
      street = str(p.name);
      number = typed;
      exact = false;
    }
    const line = formatLine({ number, street, city: str(p.city) ?? str(p.locality), state, zip: str(p.postcode) });
    if (line) out.push({ line, lat, lon, stateAbbr: state, exact });
  }
  return finish(out, context.stateAbbr);
}

/** A Nominatim jsonv2 answer (addressdetails=1) to suggestions. */
export function parseNominatim(body: unknown, context: ParseContext = {}): AddressSuggestion[] {
  const typed = context.line ? typedNumber(context.line) : null;
  const out: AddressSuggestion[] = [];
  for (const raw of Array.isArray(body) ? body : []) {
    const r = raw as { lat?: unknown; lon?: unknown; address?: Record<string, unknown> };
    const a = r?.address ?? {};
    const country = str(a.country_code)?.toLowerCase();
    if (!country || !COUNTRIES.has(country)) continue;
    const lat = Number(r.lat);
    const lon = Number(r.lon);
    if (!Number.isFinite(lat) || !Number.isFinite(lon)) continue;
    const iso = str(a["ISO3166-2-lvl4"])?.toLowerCase();
    const state =
      country === "pr" ? "pr" : (knownState(iso?.startsWith("us-") ? iso.slice(3) : null) ?? NAME_TO_ABBR.get(str(a.state)?.toLowerCase() ?? "") ?? null);
    let number = str(a.house_number);
    const exact = number !== null;
    number ??= typed;
    const city = str(a.city) ?? str(a.town) ?? str(a.village) ?? str(a.hamlet);
    const line = formatLine({ number, street: str(a.road), city, state, zip: str(a.postcode) });
    if (line) out.push({ line, lat, lon, stateAbbr: state, exact });
  }
  return finish(out, context.stateAbbr);
}

/** A source could not be asked or did not answer. */
export class SuggestUnavailable extends Error {
  constructor(source: string, reason: string) {
    super(`${source} unavailable: ${reason}`);
  }
}

export type SuggestOptions = {
  fetch?: typeof fetch;
  userAgent?: string | null;
  timeoutMs?: number;
  stateAbbr?: string | null;
  /** The Cloudflare cache, or null for none. Defaults to caches.default where it exists. */
  cache?: Cache | null;
  /** Waits until Nominatim may be asked again. Defaults to one request a second per isolate. */
  pace?: () => Promise<void>;
};

function defaultCache(): Cache | null {
  const c = (globalThis as { caches?: { default?: Cache } }).caches;
  return c?.default ?? null;
}

async function cacheKey(url: string): Promise<Request> {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(url));
  const hex = [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
  // A made-up URL under our own name: the key never holds the reader's line.
  return new Request(`https://address-suggest.kestrel.internal/${hex}`);
}

/** GET a JSON answer through the cache. Throws SuggestUnavailable when the source cannot answer. */
async function cachedJson(source: string, url: string, options: SuggestOptions, before?: () => Promise<void>): Promise<unknown> {
  const userAgent = options.userAgent === undefined ? geocoderUserAgent() : options.userAgent;
  if (!userAgent) throw new SuggestUnavailable(source, "KESTREL_BOT_DOMAIN and SCRAPER_CONTACT_EMAIL are not set");
  const cache = options.cache === undefined ? defaultCache() : options.cache;
  const key = cache ? await cacheKey(url) : null;
  if (cache && key) {
    const hit = await cache.match(key).catch(() => undefined);
    if (hit) return hit.json();
  }
  await before?.();
  let res: Response;
  try {
    res = await (options.fetch ?? fetch)(url, {
      headers: { "user-agent": userAgent, accept: "application/json" },
      signal: AbortSignal.timeout(options.timeoutMs ?? 4000),
    });
  } catch {
    // The error text can carry the URL, and so the line: drop it.
    throw new SuggestUnavailable(source, "no answer");
  }
  if (!res.ok) throw new SuggestUnavailable(source, `HTTP ${res.status}`);
  const text = await res.text();
  let body: unknown;
  try {
    body = JSON.parse(text);
  } catch {
    throw new SuggestUnavailable(source, "the answer was not JSON");
  }
  if (cache && key) {
    const stored = new Response(text, {
      headers: { "content-type": "application/json", "cache-control": `public, max-age=${CACHE_TTL}` },
    });
    await cache.put(key, stored).catch(() => undefined);
  }
  return body;
}

// Nominatim's limit is 1 request a second. Each Worker isolate waits its turn here; the fallback
// runs only on a failed submit, so isolates rarely ask at once (decision 0133).
let nextNominatim = 0;
export async function paceNominatim(now: () => number = Date.now): Promise<void> {
  const at = Math.max(now(), nextNominatim);
  nextNominatim = at + 1000;
  const wait = at - now();
  if (wait > 0) await new Promise((resolve) => setTimeout(resolve, wait));
}

/** Suggestions as the reader types: Photon only. An empty list for a short line. */
export async function suggestAddresses(line: string, options: SuggestOptions = {}): Promise<AddressSuggestion[]> {
  const q = normalizeLine(line);
  if (q.length < MIN_SUGGEST) return [];
  const body = await cachedJson("Photon", photonUrl(q, options.stateAbbr), options);
  return parsePhoton(body, { line: q, stateAbbr: options.stateAbbr });
}

/**
 * "Did you mean" choices after the Census Geocoder found nothing: Nominatim once, and Photon,
 * merged, Nominatim's first. A source that fails adds nothing; both failing gives an empty list.
 */
export async function fallbackSuggestions(line: string, options: SuggestOptions = {}): Promise<AddressSuggestion[]> {
  const q = normalizeLine(line);
  if (!q) return [];
  const pace = options.pace ?? (() => paceNominatim());
  const [nominatim, photon] = await Promise.all([
    cachedJson("Nominatim", nominatimUrl(q, options.stateAbbr), options, pace)
      .then((b) => parseNominatim(b, { line: q, stateAbbr: options.stateAbbr }))
      .catch(() => []),
    cachedJson("Photon", photonUrl(q, options.stateAbbr), options)
      .then((b) => parsePhoton(b, { line: q, stateAbbr: options.stateAbbr }))
      .catch(() => []),
  ]);
  return finish([...nominatim, ...photon], options.stateAbbr ?? lineState(q));
}

// A suggestion the reader picked travels back in a form field as one string, so a pick works
// without JavaScript: "osm|<lat>|<lon>|<1 or 0>|<line>".
export function encodeSuggestion(s: AddressSuggestion): string {
  return ["osm", s.lat.toFixed(6), s.lon.toFixed(6), s.exact ? "1" : "0", s.line].join("|");
}

export function decodeSuggestion(value: string | null | undefined): AddressSuggestion | null {
  if (!value?.startsWith("osm|")) return null;
  const [, lat, lon, exact, ...rest] = value.split("|");
  const line = normalizeLine(rest.join("|"));
  const la = Number(lat);
  const lo = Number(lon);
  if (!line || !Number.isFinite(la) || !Number.isFinite(lo) || (exact !== "1" && exact !== "0")) return null;
  return { line, lat: la, lon: lo, stateAbbr: lineState(line), exact: exact === "1" };
}
