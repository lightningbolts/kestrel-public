"use server";
// The district finder's form (spec sections 8 and 17). The address arrives in the POST body, goes
// to the Census Geocoder, and is then dropped: it is not stored, logged, or put in a URL. Only the
// state and district codes are kept, in a cookie. The public rate limit applies, because
// middleware gates the POST to /find like any other request to it.
import { cookies } from "next/headers";
import { redirect } from "next/navigation";
import {
  DISTRICT_COOKIE,
  encodeDistricts,
  findDistricts,
  type FinderInput,
} from "@/lib/data/districts";
import { withPublic } from "@/lib/data/public";
import { STATE_NAMES, isStateCode } from "@/lib/fips";
import { FINDER_COPY } from "@/lib/finder-copy";
import { DISTRICTS_FLAG_COOKIE } from "@/lib/page-loading";
import {
  decodeSuggestion,
  encodeSuggestion,
  exactSuggestion,
  normalizeLine,
  type AddressSuggestion,
} from "@/lib/address-suggest";

export type FinderChoice = {
  /** The geocoder's form of the address, or an OpenStreetMap suggestion's line. */
  label: string;
  /** "Outside Washington" when the page is about another state; otherwise null. */
  tag: string | null;
  /** Posted back as `pick`: the label itself, or an encoded suggestion (encodeSuggestion). */
  value?: string;
};

export type FinderState = {
  error: string | null;
  askForLocation: boolean;
  /** Several places matched: the reader picks one. */
  choices?: FinderChoice[];
  /** The geocoder named more places than the list shows. */
  more?: boolean;
  /** The choices are OpenStreetMap suggestions after the geocoder found nothing ("did you mean"). */
  suggested?: boolean;
};


const YEAR = 60 * 60 * 24 * 365;

function readState(form: FormData): string | null {
  const state = String(form.get("state") ?? "").toLowerCase();
  return isStateCode(state) ? state : null;
}

/** A picked suggestion as finder input: its line, and its point when the source matched the house. */
function fromSuggestion(s: AddressSuggestion, stateAbbr: string | null): FinderInput {
  return { address: s.line, stateAbbr, hint: s.exact ? { lat: s.lat, lon: s.lon } : null, picked: true };
}

function readInput(form: FormData): FinderInput | null {
  const pick = String(form.get("pick") ?? "").trim().slice(0, 300);
  if (pick) {
    // A "did you mean" suggestion, or a pick from the geocoder's list (its own form of the address).
    const suggestion = decodeSuggestion(pick);
    if (suggestion) return fromSuggestion(suggestion, readState(form));
    return { address: pick.slice(0, 200), stateAbbr: readState(form) };
  }
  const lat = Number(form.get("lat"));
  const lon = Number(form.get("lon"));
  if (form.get("lat") && form.get("lon") && Number.isFinite(lat) && Number.isFinite(lon)) return { lat, lon };
  const address = String(form.get("address") ?? "").trim().slice(0, 200);
  if (!address) return null;
  // The box sets `suggested` when the reader picks a suggestion as they type; it counts only while
  // the line is still the one picked.
  const typed = decodeSuggestion(String(form.get("suggested") ?? ""));
  if (typed && normalizeLine(typed.line).toUpperCase() === normalizeLine(address).toUpperCase()) {
    return fromSuggestion(typed, readState(form));
  }
  return { address, stateAbbr: readState(form) };
}

export async function findAction(_prev: FinderState, form: FormData): Promise<FinderState> {
  // Cancel on the pick list: a submit button, so it also works without JavaScript.
  if (form.get("cancel")) return { error: null, askForLocation: false };
  const input = readInput(form);
  if (!input) return { error: FINDER_COPY.empty, askForLocation: false };
  let result = await withPublic((client) => findDistricts(input, { client }));
  // "Did you mean" offered the typed line itself under another spelling (K-613, finding F21):
  // take that suggestion as the match instead of asking the reader to choose it again.
  if (result.status === "suggestions" && "address" in input && !input.picked) {
    const match = exactSuggestion(input.address, result.suggestions);
    if (match) {
      result = await withPublic((client) =>
        findDistricts(fromSuggestion(match, input.stateAbbr ?? null), { client }),
      );
    }
  }
  switch (result.status) {
    // Both come only after OpenStreetMap found nothing either (decision 0133).
    case "incomplete":
    case "no_match":
      return { error: FINDER_COPY.noMatch, askForLocation: true };
    case "suggestions": {
      const page = readState(form);
      return {
        error: null,
        askForLocation: false,
        suggested: true,
        choices: result.suggestions.map((s) => ({
          label: s.line,
          value: encodeSuggestion(s),
          tag:
            page && s.stateAbbr && s.stateAbbr !== page
              ? FINDER_COPY.otherStateTag.replace("{state}", STATE_NAMES[page]!)
              : null,
        })),
      };
    }
    case "choices": {
      const page = readState(form);
      return {
        error: null,
        askForLocation: false,
        more: result.more,
        choices: result.choices.map((c) => ({
          label: c.label,
          tag:
            page && c.stateAbbr && c.stateAbbr !== page
              ? FINDER_COPY.otherStateTag.replace("{state}", STATE_NAMES[page]!)
              : null,
        })),
      };
    }
    case "geocoder_unavailable":
      return {
        error: "The Census address service did not answer. Use your location instead, or try again in a minute.",
        askForLocation: true,
      };
    case "outside":
      return { error: "That place is not inside a district we have a map for.", askForLocation: false };
    case "found":
      break;
  }
  (await cookies()).set(DISTRICT_COOKIE, encodeDistricts(result), {
    httpOnly: true,
    sameSite: "lax",
    secure: process.env.NODE_ENV === "production",
    maxAge: YEAR,
    path: "/",
  });
  // A flag a script can read, so the Your legislators skeleton draws at full width (decision 0269).
  (await cookies()).set(DISTRICTS_FLAG_COOKIE, "1", { sameSite: "lax", secure: process.env.NODE_ENV === "production", maxAge: YEAR, path: "/" });
  const back = String(form.get("back") ?? "");
  // A same-site path, with at most one section anchor such as #my-votes, so the reader lands back
  // on the section they used.
  redirect(/^\/(bills|civic)(\/[A-Za-z0-9/_-]*)?(#[a-z-]+)?$/.test(back) ? back : "/reps");
}

export async function forgetDistrictsAction(): Promise<void> {
  (await cookies()).delete(DISTRICT_COOKIE);
  (await cookies()).delete(DISTRICTS_FLAG_COOKIE);
  redirect("/reps");
}
