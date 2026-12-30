// Address suggestions from Photon and Nominatim (decision 0133), against recorded answers only
// (AGENTS.md rule 14). The fixtures were recorded once by
// scripts/fixtures/record_address_suggestions.py; no test here calls a live source.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ClientBase } from "pg";
import {
  decodeSuggestion,
  encodeSuggestion,
  fallbackSuggestions,
  MAX_SUGGESTIONS,
  nominatimUrl,
  paceNominatim,
  parseNominatim,
  parsePhoton,
  photonUrl,
  suggestAddresses,
  typedNumber,
  type AddressSuggestion,
} from "@/lib/address-suggest";
import { findDistricts } from "@/lib/data/districts";
import { parseCensusResponse } from "@/lib/geocoder";
import { noMatch } from "./geocoder-fixtures";
import { POST } from "@/app/api/address-suggestions/route";
import { isPublic, PUBLIC_ROUTES } from "@/lib/route";

const DIR = join(__dirname, "fixtures", "address-suggest");
const UA = "Kestrel/0.0.0 (+https://example.test/bot; bot@example.test)";

type Case = { id: string; source: "photon" | "nominatim"; line: string; state: string | null };
const CASES: Case[] = JSON.parse(readFileSync(join(DIR, "cases.json"), "utf8"));
const byId = (id: string) => CASES.find((c) => c.id === id)!;
const recorded = (id: string): unknown => JSON.parse(readFileSync(join(DIR, "responses", `${id}.json`), "utf8"));

/** A fetch that answers each recorded case's URL with its fixture, and fails on anything else. */
function recordedFetch() {
  const calls: { url: string; init?: RequestInit }[] = [];
  const urls = new Map(
    CASES.map((c) => [c.source === "photon" ? photonUrl(c.line, c.state) : nominatimUrl(c.line, c.state), c.id] as const),
  );
  const fn = (async (url: string | URL | Request, init?: RequestInit) => {
    calls.push({ url: String(url), init });
    const id = urls.get(String(url));
    if (!id) throw new Error(`no fixture for ${String(url)}`);
    return new Response(JSON.stringify(recorded(id)), { status: 200 });
  }) as typeof fetch;
  return { fn, calls };
}

/** An in-memory stand-in for the Cloudflare Cache API. */
function memoryCache() {
  const store = new Map<string, string>();
  const cache = {
    async match(req: Request) {
      const body = store.get(req.url);
      return body === undefined ? undefined : new Response(body);
    },
    async put(req: Request, res: Response) {
      store.set(req.url, await res.text());
    },
  } as unknown as Cache;
  return { cache, store };
}

const noPace = async () => undefined;

describe("recorded requests", () => {
  it("every case has its recorded answer", () => {
    for (const c of CASES) expect(() => recorded(c.id), c.id).not.toThrow();
  });

  it("asks Photon for houses and streets, biased to the reader's state", () => {
    const url = new URL(photonUrl("  600   4th Ave ", "wa"));
    expect(url.origin + url.pathname).toBe("https://photon.komoot.io/api/");
    expect(url.searchParams.get("q")).toBe("600 4th Ave");
    expect(url.searchParams.getAll("layer")).toEqual(["house", "street"]);
    expect([url.searchParams.get("lat"), url.searchParams.get("lon"), url.searchParams.get("zoom")]).toEqual(["47.4", "-122.3", "7"]);
    // No state: a weak bias to the middle of the country.
    expect(new URL(photonUrl("1600 Pennsylvania Ave")).searchParams.get("zoom")).toBe("4");
  });

  it("asks Nominatim in the US, with the reader's state added to a line without one", () => {
    const url = new URL(nominatimUrl("Seattle City Hall", "wa"));
    expect(url.searchParams.get("q")).toBe("Seattle City Hall, WA");
    expect(url.searchParams.get("countrycodes")).toBe("us,pr");
    expect(new URL(nominatimUrl("600 4th Ave, Seattle, WA 98104", "or")).searchParams.get("q")).toBe("600 4th Ave, Seattle, WA 98104");
  });
});

describe("parsePhoton", () => {
  it("turns a partial line into full addresses", () => {
    const c = byId("photon-capitol-partial");
    const list = parsePhoton(recorded(c.id), { line: c.line, stateAbbr: c.state });
    // The Capitol and the House chamber share one address: one suggestion.
    expect(list).toEqual([
      { line: "416 Sid Snyder Avenue Southwest, Olympia, WA 98501", lat: expect.any(Number), lon: expect.any(Number), stateAbbr: "wa", exact: true },
    ]);
    expect(list[0]!.lat).toBeCloseTo(47.04, 1);
    expect(list[0]!.lon).toBeCloseTo(-122.9, 1);
  });

  it("lists at most five, one per address, in the reader's state first", () => {
    const c = byId("photon-city-hall-street");
    const list = parsePhoton(recorded(c.id), { line: c.line, stateAbbr: c.state });
    expect(list.length).toBeLessThanOrEqual(MAX_SUGGESTIONS);
    expect(list[0]!.line).toBe("600 4th Avenue, Seattle, WA 98104");
    expect(new Set(list.map((s) => s.line)).size).toBe(list.length);
    const firstOther = list.findIndex((s) => s.stateAbbr !== "wa");
    if (firstOther >= 0) expect(list.slice(firstOther).every((s) => s.stateAbbr !== "wa")).toBe(true);
  });

  it("offers a street with the typed number, marked not exact", () => {
    const c = byId("photon-street-only");
    const list = parsePhoton(recorded(c.id), { line: c.line, stateAbbr: c.state });
    expect(list[0]).toMatchObject({ line: "9999 Sid Snyder Avenue Southwest, Olympia, WA 98504", stateAbbr: "wa", exact: false });
  });

  it("keeps only US addresses with a number and a street", () => {
    const c = byId("photon-no-state");
    const list = parsePhoton(recorded(c.id), { line: c.line });
    expect(list.length).toBe(MAX_SUGGESTIONS);
    for (const s of list) expect(s.line).toMatch(/^1600 Pennsylvania Avenue/);
    expect(list.map((s) => s.stateAbbr)).toContain("dc");
  });

  it("drops places with no house number, and reads an empty answer", () => {
    const c = byId("photon-city-hall-name");
    const list = parsePhoton(recorded(c.id), { line: c.line, stateAbbr: c.state });
    expect(list[0]!.line).toBe("600 4th Avenue, Seattle, WA 98104");
    for (const s of list) expect(s.line).toMatch(/^\d+ /);
    expect(parsePhoton(recorded("photon-nothing"), { line: "qqqq zzzz xxxx" })).toEqual([]);
    expect(parsePhoton(null)).toEqual([]);
    expect(parsePhoton({ features: [{ properties: { countrycode: "US" } }] })).toEqual([]);
  });

  it("reads the typed house number", () => {
    expect(typedNumber("21306 11th Dr SE")).toBe("21306");
    expect(typedNumber("1201B Main St")).toBe("1201B");
    expect(typedNumber("37-20 81st St")).toBe("37-20");
    expect(typedNumber("37-20A 81st St")).toBe("37-20A");
    expect(typedNumber("Seattle City Hall")).toBeNull();
    expect(typedNumber("600")).toBeNull();
  });

  it("keeps a house number like 37-20 on a street match", () => {
    const street = { type: "street", name: "81st Street", city: "New York", state: "New York", postcode: "11372", countrycode: "US" };
    const list = parsePhoton({ features: [{ geometry: { coordinates: [-73.88, 40.75] }, properties: street }] }, { line: "37-20 81st St" });
    expect(list[0]!.line).toBe("37-20 81st Street, New York, NY 11372");
  });

  it("keeps the house match when a street match has the same line", () => {
    const where = { city: "Olympia", state: "Washington", postcode: "98501", countrycode: "US" };
    const features = [
      { geometry: { coordinates: [-122.9, 47.03] }, properties: { ...where, type: "street", name: "Sid Snyder Avenue Southwest" } },
      { geometry: { coordinates: [-122.905, 47.035] }, properties: { ...where, type: "house", housenumber: "416", street: "Sid Snyder Avenue Southwest" } },
    ];
    const list = parsePhoton({ features }, { line: "416 Sid Snyder" });
    expect(list).toEqual([
      { line: "416 Sid Snyder Avenue Southwest, Olympia, WA 98501", lat: 47.035, lon: -122.905, stateAbbr: "wa", exact: true },
    ]);
  });
});

describe("parseNominatim", () => {
  it("finds an address from a building's name", () => {
    const list = parseNominatim(recorded("nominatim-city-hall-name"), { line: "Seattle City Hall", stateAbbr: "wa" });
    expect(list).toEqual([
      { line: "600 4th Avenue, Seattle, WA 98104", lat: expect.any(Number), lon: expect.any(Number), stateAbbr: "wa", exact: true },
    ]);
  });

  it("names the town when there is no city, and reads an empty answer", () => {
    const list = parseNominatim(recorded("nominatim-city-hall-street"), { line: "600 4th Ave", stateAbbr: "wa" });
    expect(list[0]!.line).toBe("600 4th Avenue, Seattle, WA 98104");
    expect(list.some((s) => /, (Buckley|Oroville|Aberdeen), WA \d{5}$/.test(s.line))).toBe(true);
    expect(parseNominatim(recorded("nominatim-nothing"))).toEqual([]);
  });
});

describe("suggestAddresses and fallbackSuggestions", () => {
  it("send the rule 13 User-Agent and need it", async () => {
    const { fn, calls } = recordedFetch();
    const c = byId("photon-capitol-partial");
    await suggestAddresses(c.line, { fetch: fn, userAgent: UA, stateAbbr: c.state, cache: null });
    expect(new Headers(calls[0]!.init?.headers).get("user-agent")).toBe(UA);
    await expect(suggestAddresses(c.line, { fetch: fn, userAgent: null, cache: null })).rejects.toThrow(/KESTREL_BOT_DOMAIN/);
  });

  it("ask nothing for a short line", async () => {
    const { fn, calls } = recordedFetch();
    expect(await suggestAddresses("600", { fetch: fn, userAgent: UA, cache: null })).toEqual([]);
    expect(calls).toHaveLength(0);
  });

  it("serve a repeated line from the cache, under a key that does not hold the line", async () => {
    const { fn, calls } = recordedFetch();
    const { cache, store } = memoryCache();
    const c = byId("photon-capitol-partial");
    const first = await suggestAddresses(c.line, { fetch: fn, userAgent: UA, stateAbbr: c.state, cache });
    const second = await suggestAddresses(c.line, { fetch: fn, userAgent: UA, stateAbbr: c.state, cache });
    expect(second).toEqual(first);
    expect(calls).toHaveLength(1);
    const [key] = [...store.keys()];
    expect(key).toMatch(/^https:\/\/address-suggest\.kestrel\.internal\/[0-9a-f]{64}$/);
    expect(key).not.toContain("Snyder");
  });

  it("drop the URL, and so the line, from errors", async () => {
    const down = (async () => {
      throw new Error("fetch failed for https://photon.komoot.io/api/?q=416+Sid+Snyder");
    }) as typeof fetch;
    const error = await suggestAddresses("416 Sid Snyder", { fetch: down, userAgent: UA, cache: null }).catch((e: unknown) => e);
    expect(String(error)).not.toContain("Snyder");
  });

  it("merge Nominatim and Photon on submit, Nominatim first, one per address", async () => {
    const { fn, calls } = recordedFetch();
    const list = await fallbackSuggestions("Seattle City Hall", { fetch: fn, userAgent: UA, stateAbbr: "wa", cache: null, pace: noPace });
    expect(calls.map((c) => new URL(c.url).host).sort()).toEqual(["nominatim.openstreetmap.org", "photon.komoot.io"]);
    expect(list[0]!.line).toBe("600 4th Avenue, Seattle, WA 98104");
    expect(list.filter((s) => s.line === "600 4th Avenue, Seattle, WA 98104")).toHaveLength(1);
    expect(list.length).toBeLessThanOrEqual(MAX_SUGGESTIONS);
  });

  it("give an empty list when both find nothing or both fail", async () => {
    const { fn } = recordedFetch();
    expect(await fallbackSuggestions("qqqq zzzz xxxx", { fetch: fn, userAgent: UA, stateAbbr: "wa", cache: null, pace: noPace })).toEqual([]);
    const down = (async () => new Response("", { status: 503 })) as typeof fetch;
    expect(await fallbackSuggestions("600 4th Ave", { fetch: down, userAgent: UA, cache: null, pace: noPace })).toEqual([]);
  });

  it("space Nominatim requests a second apart", async () => {
    vi.useFakeTimers();
    let t = 1_000_000;
    const now = () => t;
    await paceNominatim(now);
    let second = false;
    const p = paceNominatim(now).then(() => (second = true));
    await vi.advanceTimersByTimeAsync(999);
    expect(second).toBe(false);
    t += 1000;
    await vi.advanceTimersByTimeAsync(1);
    await p;
    expect(second).toBe(true);
  });

  afterEach(() => {
    vi.useRealTimers();
  });
});

describe("a picked suggestion in a form field", () => {
  it("round-trips, and rejects anything else", () => {
    const s: AddressSuggestion = { line: "600 4th Avenue, Seattle, WA 98104", lat: 47.6038904, lon: -122.3300986, stateAbbr: "wa", exact: true };
    expect(decodeSuggestion(encodeSuggestion(s))).toEqual({ ...s, lat: 47.60389, lon: -122.330099 });
    for (const bad of ["", "600 4th Ave", "osm|x|1|1|a", "osm|1|1|2|a", "osm|1|1|1|"]) expect(decodeSuggestion(bad), bad).toBeNull();
  });
});

describe("POST /api/address-suggestions", () => {
  // The line travels in the body: the request URL never holds it.
  const ask = (body: unknown) =>
    new Request("https://kestrel.test/api/address-suggestions", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
    });

  it("is a public route with the public rate limit", () => {
    expect(isPublic(POST)).toBe(true);
    expect(PUBLIC_ROUTES).toContain("/api/address-suggestions");
  });

  it("answers a short line with nothing, and is never cached", async () => {
    const res = await POST(ask({ q: "600" }));
    expect(await res.json()).toEqual({ suggestions: [] });
    expect(res.headers.get("cache-control")).toBe("no-store");
  });

  it("answers a body that is not JSON with nothing", async () => {
    const res = await POST(new Request("https://kestrel.test/api/address-suggestions", { method: "POST", body: "q=416" }));
    expect(await res.json()).toEqual({ suggestions: [] });
    expect(res.headers.get("cache-control")).toBe("no-store");
  });

  it("answers an empty list when Photon cannot be asked", async () => {
    // No User-Agent in the test environment: the source is not asked at all.
    const res = await POST(ask({ q: "416 Sid Snyder", state: "wa" }));
    expect(await res.json()).toEqual({ suggestions: [] });
    expect(res.headers.get("cache-control")).toBe("no-store");
  });
});

describe("the finder with suggestions", () => {
  const client = {} as ClientBase;
  const census = async () => parseCensusResponse(noMatch(), { line: "Seattle City Hall, WA" });

  it("offers OpenStreetMap's choices when the geocoder finds nothing", async () => {
    const sug: AddressSuggestion = { line: "600 4th Avenue, Seattle, WA 98104", lat: 47.6, lon: -122.33, stateAbbr: "wa", exact: true };
    const result = await findDistricts({ address: "Seattle City Hall", stateAbbr: "wa" }, { client, geocode: census, suggest: async () => [sug] });
    expect(result).toEqual({ status: "suggestions", suggestions: [sug] });
  });

  it("shows the error only when both find nothing", async () => {
    const result = await findDistricts({ address: "qqqq zzzz xxxx", stateAbbr: "wa" }, { client, geocode: census, suggest: async () => [] });
    expect(result).toEqual({ status: "no_match" });
    const asked: string[] = [];
    const picked = await findDistricts(
      { address: "9999 Sid Snyder Avenue Southwest, Olympia, WA 98501", picked: true },
      { client, geocode: census, suggest: async (a) => (asked.push(a), []) },
    );
    // A picked line the geocoder cannot match, with no house point: no second round of choices.
    expect(picked).toEqual({ status: "no_match" });
    expect(asked).toEqual([]);
  });

  it("uses a picked house's point when the geocoder cannot match its line", async () => {
    const queries: unknown[][] = [];
    const db = {
      async query(_sql: string, params: unknown[]) {
        queries.push(params);
        return { rows: [] };
      },
    } as unknown as ClientBase;
    const result = await findDistricts(
      { address: "600 4th Avenue, Seattle, WA 98104", hint: { lat: 47.6, lon: -122.33 }, picked: true },
      { client: db, geocode: census, suggest: async () => [], on: "2026-11-25" },
    );
    expect(queries[0]!.slice(0, 2)).toEqual([47.6, -122.33]);
    expect(result).toEqual({ status: "outside" });
  });
});
