// The Census Geocoder client (spec sections 8 and 17), against recorded responses only (AGENTS.md
// rule 14). The fixtures were recorded once by scripts/fixtures/record_census_geocoder.py.
import { describe, expect, it } from "vitest";
import {
  GEOCODER_PARAMS,
  GEOCODER_URL,
  GeocoderUnavailable,
  geocodeAddress,
  geocoderUserAgent,
  hasPlace,
  lineState,
  MAX_CHOICES,
  parseCensusResponse,
  withState,
} from "@/lib/geocoder";
import { decodeDistricts, encodeDistricts, findDistricts } from "@/lib/data/districts";
import type { ClientBase } from "pg";
import { findAction } from "@/lib/actions/finder";
import { fillLink } from "@/lib/data/public";
import { CASES, noMatch, recorded, searchRecorded } from "./geocoder-fixtures";

const UA = "Kestrel/0.0.0 (+https://example.test/bot; bot@example.test)";

function fakeFetch(body: unknown, status = 200) {
  const calls: { url: string; init?: RequestInit }[] = [];
  const fn = (async (url: string | URL | Request, init?: RequestInit) => {
    calls.push({ url: String(url), init });
    return new Response(typeof body === "string" ? body : JSON.stringify(body), { status });
  }) as typeof fetch;
  return { fn, calls };
}

describe("Census Geocoder fixtures", () => {
  it("covers 50 addresses in 10 states", () => {
    expect(CASES).toHaveLength(50);
    expect(new Set(CASES.map((c) => c.state)).size).toBe(10);
  });

  it.each(CASES.map((c) => [c.id, c] as const))("%s parses to its three districts", (_id, c) => {
    const result = parseCensusResponse(recorded(c.id));
    expect(result.status).toBe("match");
    if (result.status !== "match") return;
    expect(result.stateAbbr).toBe(c.state);
    const byKind = Object.fromEntries(result.districts.map((d) => [d.kind, d.code]));
    expect(byKind).toEqual(c.expected);
    expect(result.lat).toBeGreaterThan(18);
    expect(result.lon).toBeLessThan(-60);
  });

  it("reads an address with no match", () => {
    expect(parseCensusResponse(noMatch())).toEqual({ status: "no_match" });
  });
});

describe("geocodeAddress", () => {
  it("needs the rule 13 User-Agent from the environment", () => {
    expect(geocoderUserAgent({})).toBeNull();
    expect(geocoderUserAgent({ KESTREL_BOT_DOMAIN: "example.test" })).toBeNull();
    expect(geocoderUserAgent({ KESTREL_BOT_DOMAIN: "example.test", SCRAPER_CONTACT_EMAIL: "bot@example.test" })).toBe(UA);
  });

  it("refuses to call without a User-Agent", async () => {
    const { fn, calls } = fakeFetch(recorded("wa-1"));
    await expect(geocodeAddress("600 4th Ave, Seattle, WA 98104", { fetch: fn, userAgent: null })).rejects.toBeInstanceOf(
      GeocoderUnavailable,
    );
    expect(calls).toHaveLength(0);
  });

  it("sends the address, the layers, and the User-Agent", async () => {
    const { fn, calls } = fakeFetch(recorded("wa-1"));
    const result = await geocodeAddress("600 4th Ave, Seattle, WA 98104", { fetch: fn, userAgent: UA });
    expect(result.status).toBe("match");
    expect(calls).toHaveLength(1);
    const url = new URL(calls[0]!.url);
    expect(`${url.origin}${url.pathname}`).toBe(GEOCODER_URL);
    expect(url.searchParams.get("address")).toBe("600 4th Ave, Seattle, WA 98104");
    for (const [k, v] of Object.entries(GEOCODER_PARAMS)) expect(url.searchParams.get(k)).toBe(v);
    expect((calls[0]!.init?.headers as Record<string, string>)["user-agent"]).toBe(UA);
  });

  it("reports an outage without the address", async () => {
    const down = (async () => {
      throw new Error("connect failed for https://geocoding.geo.census.gov/?address=600+4th+Ave");
    }) as typeof fetch;
    const error = await geocodeAddress("600 4th Ave", { fetch: down, userAgent: UA }).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(GeocoderUnavailable);
    expect(String((error as Error).message)).not.toContain("4th");
    await expect(geocodeAddress("x", { fetch: fakeFetch("", 503).fn, userAgent: UA })).rejects.toBeInstanceOf(GeocoderUnavailable);
    await expect(geocodeAddress("x", { fetch: fakeFetch("<html>", 200).fn, userAgent: UA })).rejects.toBeInstanceOf(
      GeocoderUnavailable,
    );
  });
});

describe("address search: incomplete and ambiguous lines", () => {
  it("finds a state or ZIP code in a line", () => {
    expect(hasPlace("600 4th Ave")).toBe(false);
    expect(hasPlace("600 4th Ave, Seattle")).toBe(false);
    expect(hasPlace("600 4th Ave 98104")).toBe(true);
    expect(hasPlace("600 4th Ave, Seattle, WA 98104-1234")).toBe(true);
    // A five-digit house number is not a ZIP code.
    expect(hasPlace("12345 Main St")).toBe(false);
    expect(hasPlace("12345 Main St, Seattle")).toBe(false);
    expect(withState("12345 Main St, Seattle", "wa")).toBe("12345 Main St, Seattle, WA");
    expect(lineState("600 4th Ave, Seattle, WA")).toBe("wa");
    expect(lineState("600 4th Ave, Seattle wa 98104")).toBe("wa");
    expect(lineState("1 Capitol St, Charleston, West Virginia")).toBe("wv");
    expect(lineState("1 Capitol St, Richmond, Virginia")).toBe("va");
    // A street type is not a state: "Ct" with no comma before it.
    expect(lineState("100 Oak Ct")).toBeNull();
  });

  it("adds the reader's state only to a line with no state or ZIP code", () => {
    expect(withState("600 4th Ave", "wa")).toBe("600 4th Ave, WA");
    expect(withState("600 4th Ave, Seattle, ", "wa")).toBe("600 4th Ave, Seattle, WA");
    expect(withState("400 Broadway, OR", "wa")).toBe("400 Broadway, OR");
    expect(withState("600 4th Ave 98104", "wa")).toBe("600 4th Ave 98104");
    expect(withState("600 4th Ave", null)).toBe("600 4th Ave");
    expect(withState("600 4th Ave", "zz")).toBe("600 4th Ave");
  });

  it("asks for the city and state when a street alone finds nothing", async () => {
    expect(parseCensusResponse(searchRecorded("street-only"), { line: "600 4th Ave" })).toEqual({ status: "incomplete" });
    // A full line that finds nothing is a plain miss.
    expect(parseCensusResponse(searchRecorded("street-only"), { line: "600 4th Ave, Seattle, WA" })).toEqual({ status: "no_match" });
    const { fn } = fakeFetch(searchRecorded("street-only"));
    expect(await geocodeAddress("600 4th Ave", { fetch: fn, userAgent: UA })).toEqual({ status: "incomplete" });
  });

  it("takes a single match for a city with no state", () => {
    const result = parseCensusResponse(searchRecorded("city-no-state"), { line: "600 4th Ave, Seattle" });
    expect(result.status).toBe("match");
    if (result.status !== "match") return;
    expect(result.label).toBe("600 4TH AVE, SEATTLE, WA, 98104");
    expect(result.stateAbbr).toBe("wa");
    expect(result.districts.map((d) => d.kind).sort()).toEqual(["congress", "lower", "upper"]);
  });

  it("lists several matches instead of taking the first", () => {
    const result = parseCensusResponse(searchRecorded("state-only-wa"), { line: "600 4th Ave, WA" });
    expect(result.status).toBe("choices");
    if (result.status !== "choices") return;
    expect(result.choices).toHaveLength(MAX_CHOICES);
    expect(result.more).toBe(true);
    expect(result.choices.every((c) => c.stateAbbr === "wa")).toBe(true);
    expect(result.choices[0]!.label).toBe("600 4TH AVE, ABERDEEN, WA, 98520");
    for (const c of result.choices) {
      expect(c.lat).toBeGreaterThan(45);
      expect(c.lon).toBeLessThan(-116);
    }
  });

  it("lists the reader's state first, in the geocoder's order otherwise", () => {
    const plain = parseCensusResponse(searchRecorded("springfield"), { line: "1 Main St, Springfield" });
    expect(plain.status).toBe("choices");
    if (plain.status !== "choices") return;
    expect(plain.choices.map((c) => c.stateAbbr)).toEqual(["me", "ma", "ma", "ma", "nh"]);
    const inMa = parseCensusResponse(searchRecorded("springfield"), { line: "1 Main St, Springfield", stateAbbr: "ma" });
    if (inMa.status !== "choices") throw new Error(inMa.status);
    expect(inMa.choices.map((c) => c.stateAbbr)).toEqual(["ma", "ma", "ma", "me", "nh"]);
    expect(inMa.more).toBe(true);
  });

  it("takes the match the reader picked from the list", () => {
    const line = "1 MAIN ST, SPRINGFIELD, MA, 01105";
    const result = parseCensusResponse(searchRecorded("springfield"), { line });
    expect(result.status).toBe("match");
    if (result.status !== "match") return;
    expect(result.label).toBe(line);
    expect(result.stateAbbr).toBe("ma");
  });

  it("sends the line with the reader's state added", async () => {
    const { fn, calls } = fakeFetch(searchRecorded("state-only-wa"));
    const result = await geocodeAddress("600 4th Ave", { fetch: fn, userAgent: UA, stateAbbr: "wa" });
    expect(new URL(calls[0]!.url).searchParams.get("address")).toBe("600 4th Ave, WA");
    expect(result.status).toBe("choices");
  });

  it("gives the finder the pick list and passes the page's state", async () => {
    const asked: (string | null | undefined)[] = [];
    const geocode = async (address: string, stateAbbr?: string | null) => {
      asked.push(stateAbbr);
      return parseCensusResponse(searchRecorded("springfield"), { line: address, stateAbbr });
    };
    // The finder answers before it needs the database.
    const client = {} as ClientBase;
    const result = await findDistricts({ address: "1 Main St, Springfield", stateAbbr: "ma" }, { client, geocode });
    expect(asked).toEqual(["ma"]);
    expect(result).toEqual({
      status: "choices",
      more: true,
      choices: [
        { label: "1 MAIN ST, SPRINGFIELD, MA, 01151", stateAbbr: "ma" },
        { label: "1 MAIN ST, SPRINGFIELD, MA, 01105", stateAbbr: "ma" },
        { label: "1 MAIN ST, SPRINGFIELD, MA, 01107", stateAbbr: "ma" },
        { label: "1 MAIN ST, SPRINGFIELD, ME, 04487", stateAbbr: "me" },
        { label: "1 MAIN ST, SPRINGFIELD, NH, 03284", stateAbbr: "nh" },
      ],
    });
    const street = async () => parseCensusResponse(searchRecorded("street-only"), { line: "600 4th Ave" });
    // OpenStreetMap finds nothing either (decision 0133), so the line is still incomplete.
    const none = async () => [];
    expect(await findDistricts({ address: "600 4th Ave" }, { client, geocode: street, suggest: none })).toEqual({ status: "incomplete" });
  });
});

describe("finder pick list", () => {
  it("Cancel clears the list on the server, for readers without JavaScript", async () => {
    const form = new FormData();
    form.set("address", "600 4th Ave, WA");
    form.set("cancel", "1");
    const before = { error: null, askForLocation: false, choices: [{ label: "600 4TH AVE, SEATTLE, WA, 98104", tag: null }], more: true };
    expect(await findAction(before, form)).toEqual({ error: null, askForLocation: false });
  });
});

describe("district cookie", () => {
  it("round-trips the state and codes", () => {
    const choice = {
      stateAbbr: "wa",
      districts: [
        { kind: "congress" as const, code: "WA-7" },
        { kind: "upper" as const, code: "34" },
        { kind: "lower" as const, code: "34" },
      ],
    };
    expect(encodeDistricts(choice)).toBe("wa|congress:WA-7|upper:34|lower:34");
    expect(decodeDistricts(encodeDistricts(choice))).toEqual(choice);
  });

  it("keeps a base and a floterial district of the same kind (K-606)", () => {
    const choice = {
      stateAbbr: "nh",
      districts: [
        { kind: "lower" as const, code: "1" },
        { kind: "lower" as const, code: "629" },
      ],
    };
    expect(encodeDistricts(choice)).toBe("nh|lower:1|lower:629");
    expect(decodeDistricts(encodeDistricts(choice))).toEqual(choice);
  });

  it("rejects anything else", () => {
    for (const bad of [
      "",
      "wa",
      "WA|upper:34",
      "wa|senate:34",
      "wa|upper:34|upper:34",
      "wa|upper:<script>",
      "wa|upper:34;path=/",
      "600 4th Ave|upper:34",
    ]) {
      expect(decodeDistricts(bad), bad).toBeNull();
    }
  });
});

describe("civic link patterns", () => {
  it("fills placeholders and escapes them", () => {
    expect(fillLink("https://app.leg.wa.gov/pbc/bill/{bill}", { bill: 1234 })).toBe("https://app.leg.wa.gov/pbc/bill/1234");
    expect(fillLink("https://x.test/{session}/{bill}", { session: "2025-2026", bill: "5 6" })).toBe("https://x.test/2025-2026/5%206");
    expect(fillLink("https://x.test/csi", {})).toBe("https://x.test/csi");
  });

  it("gives no link for a missing value or an unsafe scheme", () => {
    expect(fillLink("https://x.test/{hearing}", { bill: 1 })).toBeNull();
    expect(fillLink("javascript:alert(1)", {})).toBeNull();
    expect(fillLink("http://x.test/", {})).toBeNull();
  });
});
