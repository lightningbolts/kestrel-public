// The hearings page's filters (K-450, decision 0506): Upcoming or Past, chamber, committee, status,
// "has a bill on the agenda", a date range, and search words over the committee name and the
// agenda's bills. The address holds every one, as on the bill list (lib/bill-filters.ts), so a
// filtered list can be shared and the page works without scripts. Pure: the client filter panel
// and the server page both read it.
import { CHAMBER_KINDS, MAX_SEARCH, parseDay, type ChamberKind } from "@/lib/bill-filters";
import { withQuery } from "@/lib/paging";

export type HearingView = "upcoming" | "past";

/** A hearing's stored status (core.hearings.status), as the page names it. Never invented. */
export const HEARING_STATUSES = [
  { value: "scheduled", label: "Scheduled" },
  { value: "changed", label: "Schedule changed" },
  { value: "cancelled", label: "Cancelled" },
  { value: "held", label: "Held" },
] as const;
export type HearingStatus = (typeof HEARING_STATUSES)[number]["value"];

export type HearingFilters = {
  view: HearingView;
  chamber: ChamberKind | null;
  committee: string | null;
  statuses: HearingStatus[];
  /** Only hearings with at least one bill on the agenda. */
  withBill: boolean;
  /** Only hearings the public may still speak at (takesTestimony); the upcoming list alone. */
  testimony?: boolean;
  q: string;
  /** YYYY-MM-DD days, in the legislature's own time zone. */
  from: string | null;
  to: string | null;
};

type Raw = string | string[] | undefined;
const first = (v: Raw) => (Array.isArray(v) ? v[0] : v);
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** The filters an address asks for. An unknown value is dropped; a date that is not one is an error. */
export function parseHearingFilters(sp: Record<string, Raw>): {
  filters: HearingFilters;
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
  const committee = (first(sp.committee) ?? "").trim();
  const statusList = (first(sp.status) ?? "")
    .split(",")
    .map((s) => s.trim().toLowerCase())
    .filter((s): s is HearingStatus => HEARING_STATUSES.some((x) => x.value === s));
  return {
    filters: {
      view: first(sp.view) === "past" ? "past" : "upcoming",
      chamber: (CHAMBER_KINDS as readonly string[]).includes(chamber) ? (chamber as ChamberKind) : null,
      committee: UUID.test(committee) ? committee.toLowerCase() : null,
      statuses: [...new Set(statusList)],
      withBill: first(sp.agenda) === "bill",
      // A past hearing takes no testimony, so the Past list has no such filter.
      ...(first(sp.agenda) === "testimony" && first(sp.view) !== "past" ? { testimony: true } : {}),
      q: (first(sp.q) ?? "").replace(/\s+/g, " ").trim().slice(0, MAX_SEARCH),
      from,
      to,
    },
    typed,
    errors,
  };
}

/** The address's query values for `f`, defaults left out. `state` is the legislature shown. */
export function hearingQuery(state: string | undefined, f: HearingFilters): Record<string, string | undefined> {
  return {
    state,
    view: f.view === "past" ? "past" : undefined,
    chamber: f.chamber ?? undefined,
    committee: f.committee ?? undefined,
    status: f.statuses.length ? f.statuses.join(",") : undefined,
    agenda: f.testimony ? "testimony" : f.withBill ? "bill" : undefined,
    q: f.q || undefined,
    from: f.from ?? undefined,
    to: f.to ?? undefined,
  };
}

export type HearingChange = string | readonly string[] | null;

/**
 * The page's address with some filters changed; a change starts again at the first page. A change
 * of view drops the dates, since a range of past days means nothing to the upcoming list.
 */
export function hearingsHref(state: string | undefined, f: HearingFilters, changes: Record<string, HearingChange> = {}): string {
  const next: Record<string, string | null> = {};
  for (const [k, v] of Object.entries(changes)) next[k] = v === null || typeof v === "string" ? v : v.length ? v.join(",") : null;
  if ("view" in next && (next.view ?? "upcoming") !== f.view) {
    next.from = null;
    next.to = null;
  }
  if (next.view === "past" && f.testimony && !("agenda" in next)) next.agenda = null;
  if (next.view === "upcoming") next.view = null;
  if ("state" in next && next.state !== state) next.committee = null;
  return withQuery("/hearings", hearingQuery(state, f), next).replace(/%2C/gi, ",");
}

/** True when anything narrows the list beyond the legislature and the view. */
export function hasHearingFilters(f: HearingFilters): boolean {
  return Boolean(f.chamber || f.committee || f.statuses.length || f.withBill || f.testimony || f.q || f.from || f.to);
}

/**
 * The address of one hearing: the hearings page filtered to its committee and day, scrolled to its
 * row. `past` says which list holds it.
 */
export function hearingHref(h: { id: string; abbr: string; day: string; committeeId: string | null }, past: boolean): string {
  const q = withQuery("/hearings", {}, {
    state: h.abbr,
    view: past ? "past" : null,
    committee: h.committeeId,
    from: h.day,
    to: h.day,
  });
  return `${q}#hearing-${h.id}`;
}

/** A hearing still counts as upcoming for three hours after it starts, as the upcoming list reads it. */
export const UPCOMING_GRACE_MS = 3 * 60 * 60 * 1000;

/** True when the hearing belongs on the Past list at `now`. */
export function isPastHearing(startsAt: Date | string, now: Date = new Date()): boolean {
  return new Date(startsAt).getTime() < now.getTime() - UPCOMING_GRACE_MS;
}

/** Plain words for a stored status in a row, or null where the row needs none ("scheduled"). */
export function statusNote(status: string): string | null {
  if (status === "scheduled") return null;
  return HEARING_STATUSES.find((s) => s.value === status)?.label ?? null;
}

export const MAX_HEARING_SEARCH = MAX_SEARCH;

/** An agenda item's kind, as a hearing row names it. */
export const AGENDA_KIND_WORDS: Record<string, string> = {
  public_hearing: "Public hearing",
  executive_action: "Committee vote",
  work_session: "Work session",
  other: "Other",
};

/** No filter at all: the upcoming list of a legislature. */
export const NO_HEARING_FILTERS: HearingFilters = {
  view: "upcoming",
  chamber: null,
  committee: null,
  statuses: [],
  withBill: false,
  q: "",
  from: null,
  to: null,
};
