// The floor vote list's filters (K-858, decision 0766), on the hearings page's model
// (lib/hearing-filters.ts): chamber, the vote type (every roll call or only appointments), the
// result, a date range, and search words over the motion and the bill. The address holds every
// one, so a filtered list can be shared and the page works without scripts. Pure: the client
// filter panel and the server page both read it.
import { CHAMBER_KINDS, MAX_SEARCH, parseDay, type ChamberKind } from "@/lib/bill-filters";
import { withQuery } from "@/lib/paging";

export type FloorVoteKind = "all" | "appointments";
/** A roll call's stored result (core.votes.result). */
export type FloorVoteResult = "pass" | "fail";

/** The result menu's words: "pass" is Passed for a bill and Adopted for an amendment. */
export const FLOOR_VOTE_RESULTS = [
  { value: "pass", label: "Passed or adopted" },
  { value: "fail", label: "Failed or not adopted" },
] as const;

export type FloorVoteFilters = {
  chamber: ChamberKind | null;
  kind: FloorVoteKind;
  /** Only roll calls with this stored result. Not offered on the appointments list. */
  result: FloorVoteResult | null;
  q: string;
  /** YYYY-MM-DD days, in the legislature's own time zone, as core.votes.voted_on stores them. */
  from: string | null;
  to: string | null;
};

export const NO_FLOOR_VOTE_FILTERS: FloorVoteFilters = { chamber: null, kind: "all", result: null, q: "", from: null, to: null };

type Raw = string | string[] | undefined;
const first = (v: Raw) => (Array.isArray(v) ? v[0] : v);

/** The filters an address asks for. An unknown value is dropped; a date that is not one is an error. */
export function parseFloorVoteFilters(sp: Record<string, Raw>): {
  filters: FloorVoteFilters;
  typed: { from: string; to: string };
  errors: string[];
} {
  const errors: string[] = [];
  const typed = { from: (first(sp.from) ?? "").trim().slice(0, 20), to: (first(sp.to) ?? "").trim().slice(0, 20) };
  const day = (text: string, label: string) => {
    if (!text) return null;
    const d = parseDay(text);
    if (!d) errors.push(`${label} is not a date. Use YYYY-MM-DD.`);
    return d;
  };
  let from = day(typed.from, "The first date");
  let to = day(typed.to, "The last date");
  if (from && to && to < from) [from, to] = [to, from];
  const chamber = (first(sp.chamber) ?? "").trim().toLowerCase();
  const kind: FloorVoteKind = first(sp.type) === "appointments" ? "appointments" : "all";
  const result = (first(sp.result) ?? "").trim().toLowerCase();
  return {
    filters: {
      chamber: (CHAMBER_KINDS as readonly string[]).includes(chamber) ? (chamber as ChamberKind) : null,
      kind,
      // An appointment confirmation has no stored result to filter on (K-596), so the
      // appointments list takes none.
      result: kind === "all" && (result === "pass" || result === "fail") ? result : null,
      q: (first(sp.q) ?? "").replace(/\s+/g, " ").trim().slice(0, MAX_SEARCH),
      from,
      to,
    },
    typed,
    errors,
  };
}

/** The address's query values for `f`, defaults left out. `state` is the legislature shown. */
export function floorVoteQuery(state: string | undefined, f: FloorVoteFilters): Record<string, string | undefined> {
  return {
    state,
    chamber: f.chamber ?? undefined,
    type: f.kind === "appointments" ? "appointments" : undefined,
    result: f.result ?? undefined,
    q: f.q || undefined,
    from: f.from ?? undefined,
    to: f.to ?? undefined,
  };
}

/**
 * The page's address with some filters changed; a change starts again at the first page. A move
 * to the appointments list drops the result, which it does not offer, and a new legislature drops
 * the chamber.
 */
export function floorVotesHref(
  state: string | undefined,
  f: FloorVoteFilters,
  changes: Record<string, string | null> = {},
): string {
  const next = { ...changes };
  if (next.type === "appointments") next.result = null;
  if (next.type === "all") next.type = null;
  if ("state" in next && next.state !== (state ?? null)) next.chamber = null;
  return withQuery("/votes", floorVoteQuery(state, f), next);
}

/** True when anything narrows the list beyond the legislature. */
export function hasFloorVoteFilters(f: FloorVoteFilters): boolean {
  return Boolean(f.chamber || f.kind === "appointments" || f.result || f.q || f.from || f.to);
}
