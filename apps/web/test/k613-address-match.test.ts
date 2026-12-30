// K-613 finding F21: the address lookup recognizes a "Did you mean" suggestion that is the typed
// line in another spelling, so the Capitol line is a match instead of a pick list. Recorded Photon
// data only (AGENTS.md rule 14); no test calls a live geocoder.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it, vi } from "vitest";
import { addressKey, exactSuggestion, parsePhoton } from "@/lib/address-suggest";

const state = vi.hoisted(() => ({
  calls: [] as { address?: string; picked?: boolean; hint?: { lat: number; lon: number } }[],
  results: [] as unknown[],
}));

vi.mock("@/lib/data/districts", () => ({
  DISTRICT_COOKIE: "kestrel_districts",
  encodeDistricts: () => "qm|congress:QM-1|upper:1|lower:1",
  findDistricts: async (input: unknown) => {
    state.calls.push(input as (typeof state.calls)[number]);
    return state.results.shift();
  },
}));
vi.mock("@/lib/data/public", () => ({ withPublic: async (fn: (client: unknown) => unknown) => fn({}) }));
vi.mock("next/headers", () => ({ cookies: async () => ({ set: () => undefined }) }));
vi.mock("next/navigation", () => ({
  redirect: (url: string) => {
    throw new Error(`redirect:${url}`);
  },
}));

import { findAction } from "@/lib/actions/finder";

const DIR = join(__dirname, "fixtures", "address-suggest");
const recorded = (id: string): unknown => JSON.parse(readFileSync(join(DIR, "responses", `${id}.json`), "utf8"));

/** The real recorded suggestion for "416 Sid Snyder": the Capitol's address. */
const capitol = parsePhoton(recorded("photon-capitol-partial"), { line: "416 Sid Snyder", stateAbbr: "wa" })[0]!;

describe("the address normalizer (F21)", () => {
  it("treats the Capitol line and its suggestion as equal", () => {
    expect(addressKey("416 Sid Snyder Ave SW, Olympia, WA 98504")).toBe(
      addressKey("416 Sid Snyder Avenue Southwest, Olympia, WA 98504"),
    );
    // The recorded suggestion spells the street out and carries its own city and ZIP.
    expect(addressKey("416 Sid Snyder Ave SW, Olympia, WA 98501")).toBe(addressKey(capitol.line));
  });

  it("removes case, punctuation, repeated spaces, and a ZIP+4's last four digits", () => {
    expect(addressKey("  600   4th Ave., Seattle, WA 98104-1234 ")).toBe(addressKey("600 4th Avenue Seattle WA 98104"));
    expect(addressKey("100 Main St")).toBe(addressKey("100 Main Street"));
    expect(addressKey("100 Main St")).not.toBe(addressKey("100 Main Ave"));
  });
});

describe("a suggestion that equals the typed line (F21)", () => {
  const other = { ...capitol, line: "416 Sid Snyder Avenue Southwest, Olympia, WA 98504", lat: 1, lon: 2 };

  it("is the match, not a choice, even among other suggestions", () => {
    expect(exactSuggestion(capitol.line, [capitol])).toEqual(capitol);
    expect(exactSuggestion(capitol.line, [other, capitol])).toEqual(capitol);
  });

  it("is not a match when the lines differ, or when two suggestions share its key", () => {
    expect(exactSuggestion("600 4th Ave, Seattle, WA 98104", [capitol])).toBeNull();
    expect(exactSuggestion(capitol.line, [capitol, { ...capitol }])).toBeNull();
  });

  it("makes the finder take the suggestion instead of listing it", async () => {
    state.calls.length = 0;
    state.results.length = 0;
    state.results.push(
      // The source offers three lines; one is the typed address in another spelling.
      { status: "suggestions", suggestions: [other, capitol] },
      {
        status: "found",
        stateAbbr: "wa",
        via: "matched",
        districts: [{ kind: "congress", code: "WA-10", name: "District 10", source: "census", censusCode: "WA-10" }],
      },
    );
    const form = new FormData();
    form.set("address", "416 Sid Snyder Ave SW, Olympia, WA 98501");
    form.set("state", "wa");
    await expect(findAction({ error: null, askForLocation: false }, form)).rejects.toThrow(/redirect:/);
    expect(state.calls).toHaveLength(2);
    expect(state.calls[1]).toMatchObject({ address: capitol.line, picked: true, hint: { lat: capitol.lat, lon: capitol.lon } });
  });

  it("still gives choices when no suggestion equals the typed line", async () => {
    state.calls.length = 0;
    state.results.length = 0;
    state.results.push({ status: "suggestions", suggestions: [other, capitol] });
    const form = new FormData();
    form.set("address", "600 4th Ave, Seattle, WA 98104");
    form.set("state", "wa");
    const result = await findAction({ error: null, askForLocation: false }, form);
    expect(state.calls).toHaveLength(1);
    expect(result.choices).toHaveLength(2);
  });
});
