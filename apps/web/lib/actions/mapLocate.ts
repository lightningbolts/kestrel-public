"use server";
// The dashboards map's address search and dropped pin (spec sections 7 and 8). An address goes to
// the Census Geocoder for a point, and the point to the PostGIS check against core.districts; the
// map then zooms to the district and marks the point. Unlike the district finder, nothing is kept:
// no cookie, and the address is not stored, logged, or put in a URL. The public rate limit
// applies, because the middleware gates the POST to the page like any other request.
//
// When the geocoder finds nothing, OpenStreetMap offers "did you mean" choices (decision 0133).
// A picked suggestion goes to the geocoder again by its full line, and uses its own point when the
// geocoder still cannot match it and the source matched that house.
import { geocodeAddress, GeocoderUnavailable } from "@/lib/geocoder";
import { districtsAtPoint, todayIso, validPoint, type DistrictKind } from "@/lib/data/districts";
import { withPublic } from "@/lib/data/public";
import { exactSuggestion, fallbackSuggestions, type AddressSuggestion } from "@/lib/address-suggest";

export type LocateChoice = {
  label: string;
  lat: number;
  lon: number;
  stateAbbr: string | null;
  /** An OpenStreetMap suggestion: picking it sends this line to the geocoder first. */
  line?: string;
  /** The suggestion matched the house, so its point may stand in for the geocoder's. */
  exact?: boolean;
};

export type LocateResult =
  | {
      status: "found";
      lat: number;
      lon: number;
      stateAbbr: string | null;
      districts: { kind: DistrictKind; id: string }[];
    }
  /**
   * Several places match: the reader picks one, and the map then locates its point. `suggested`:
   * the geocoder found nothing, and these are OpenStreetMap's suggestions.
   */
  | { status: "choices"; choices: LocateChoice[]; more: boolean; suggested?: boolean }
  | { status: "incomplete" | "no_match" | "geocoder_unavailable" | "outside" | "empty" };

export type LocateInput = {
  address?: string;
  lat?: number;
  lon?: number;
  stateAbbr?: string | null;
  /** The point of a picked suggestion that matched the house. */
  hint?: { lat: number; lon: number } | null;
  /** The line is a suggestion the reader picked: no second round of suggestions. */
  picked?: boolean;
};

/**
 * `stateAbbr`: the state the reader has selected or zoomed into. A line with no state or ZIP code
 * is looked up in it, and its matches come first in a pick list.
 */
export async function locateAction(input: LocateInput): Promise<LocateResult> {
  let point: { lat: number; lon: number };
  if (typeof input.lat === "number" && typeof input.lon === "number") {
    point = { lat: input.lat, lon: input.lon };
  } else {
    const address = String(input.address ?? "").trim().slice(0, 200);
    if (!address) return { status: "empty" };
    try {
      const state = typeof input.stateAbbr === "string" && /^[a-z]{2}$/.test(input.stateAbbr) ? input.stateAbbr : null;
      const geo = await geocodeAddress(address, { stateAbbr: state });
      if (geo.status === "choices") {
        return {
          status: "choices",
          more: geo.more,
          choices: geo.choices.map((c) => ({ label: c.label, lat: c.lat, lon: c.lon, stateAbbr: c.stateAbbr })),
        };
      }
      if (geo.status === "match") {
        point = { lat: geo.lat, lon: geo.lon };
      } else if (input.hint && typeof input.hint.lat === "number" && typeof input.hint.lon === "number") {
        // A picked suggestion the geocoder cannot match: its own point, as a dropped pin is.
        point = { lat: input.hint.lat, lon: input.hint.lon };
      } else {
        if (input.picked) return { status: geo.status };
        const suggestions = await fallbackSuggestions(address, { stateAbbr: state }).catch(() => [] as AddressSuggestion[]);
        if (suggestions.length === 0) return { status: geo.status };
        // One suggestion is the typed line in another spelling, at a house point (K-613, finding
        // F21): take that point, as a picked suggestion would, instead of listing it again. A
        // street-level match still lists the choices, so the reader is never left with nothing.
        const match = exactSuggestion(address, suggestions);
        if (match?.exact) {
          point = { lat: match.lat, lon: match.lon };
        } else {
          return {
            status: "choices",
            more: false,
            suggested: true,
            choices: suggestions.map((s) => ({ label: s.line, lat: s.lat, lon: s.lon, stateAbbr: s.stateAbbr, line: s.line, exact: s.exact })),
          };
        }
      }
    } catch (error) {
      if (error instanceof GeocoderUnavailable) return { status: "geocoder_unavailable" };
      throw error;
    }
  }
  if (!validPoint(point.lat, point.lon)) return { status: "outside" };
  const found = await withPublic((client) => districtsAtPoint(client, point, todayIso()));
  if (found.length === 0) return { status: "outside" };
  const state =
    found.find((d) => d.kind === "upper" || d.kind === "lower")?.stateAbbr ??
    found.find((d) => d.kind === "congress")?.code.split("-")[0]?.toLowerCase() ??
    null;
  return {
    status: "found",
    lat: point.lat,
    lon: point.lon,
    stateAbbr: state,
    districts: found.map((d) => ({ kind: d.kind, id: d.districtId })),
  };
}
