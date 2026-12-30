// The recorded Census Geocoder cases (scripts/fixtures/record_census_geocoder.py): 50 addresses in
// 10 states, each with the three districts the geocoder named for it.
import { readFileSync } from "node:fs";
import { join } from "node:path";

const DIR = join(__dirname, "fixtures", "census-geocoder");

export type AddressCase = {
  id: string;
  state: string;
  address: string;
  expected: { congress: string; upper: string; lower: string };
};

export const CASES: AddressCase[] = JSON.parse(readFileSync(join(DIR, "addresses.json"), "utf8"));

export function recorded(id: string): unknown {
  return JSON.parse(readFileSync(join(DIR, "responses", `${id}.json`), "utf8"));
}

export function noMatch(): unknown {
  return JSON.parse(readFileSync(join(DIR, "no-match.json"), "utf8"));
}

/** The address-search cases (search-cases.json): incomplete and ambiguous lines. */
export function searchRecorded(id: string): unknown {
  return JSON.parse(readFileSync(join(DIR, "search", `${id}.json`), "utf8"));
}
