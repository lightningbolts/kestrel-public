// Pure helpers of the public lobbying pages (K-939, decision 0840): addresses, period labels and
// parameters. No database import, so client components (the bill pages' Lobbying section) can use them.
import { formatCount } from "@/lib/format";

export const WA_ID = "ocd-jurisdiction/country:us/state:wa/government";
export const US_ID = "ocd-jurisdiction/country:us/government";

/** A jurisdiction by its abbreviation: "wa", "us", or any state added as data. */
export type LobbyPlace = string;

/** The two places the site was built on; others are named by the data (core.jurisdictions). */
export const LOBBY_PLACES: Record<string, { id: string; name: string; adapter: string; source: string }> = {
  wa: { id: WA_ID, name: "Washington", adapter: "wa-pdc", source: "the Washington Public Disclosure Commission" },
  us: { id: US_ID, name: "Congress", adapter: "us-lda", source: "LDA.gov" },
};

/**
 * A place the overview can show: Washington and Congress, which are always offered, and every other
 * state with a row in core.lobby_sources or a rollup, named by core.jurisdictions (K-972). A state
 * is added by loading it, not by changing code.
 */
export type PlaceInfo = { id: string; abbr: string; name: string; adapter: string | null };

export const placeOfId = (id: string): LobbyPlace | null => (id === WA_ID ? "wa" : id === US_ID ? "us" : null);

/** A place's name: the data's when it names it, else the built-in's, else its abbreviation. */
export const placeName = (names: Record<string, string> | undefined, abbr: string): string =>
  LOBBY_PLACES[abbr]?.name ?? names?.[abbr] ?? abbr.toUpperCase();

/** LDA.gov's terms (decision 0324): name the source with the date read, and this sentence. */
export const LDA_DISCLAIMER =
  "The Senate Office of Public Records cannot vouch for the data or analyses derived from these data after the data have been retrieved from LDA.gov.";

export const LOBBY_PAGE_SIZE = 50;
export const LOBBY_CSV_CAP = 1000;

type Raw = string | string[] | undefined;
const one = (v: Raw): string | undefined => (Array.isArray(v) ? v[0] : v);

/**
 * The jurisdiction an address names: its two-letter abbreviation, or "wa". Only the shape is
 * checked here; the read says whether Kestrel has lobbying data for it (an unknown one shows
 * Washington's).
 */
export function placeParam(v: Raw): string {
  const s = one(v)?.toLowerCase() ?? "";
  return /^[a-z]{2}$/.test(s) ? s : "wa";
}

/** "All legislatures": the lobbying page's choice until a reader picks one (K-1049, decision 0918). */
export const ALL_PLACES = "all";

/**
 * The place the lobbying page shows: the one its address names, else every place. An address from before
 * "All legislatures" with a period, an issue or a page number and no place meant Washington, so it still
 * does: none of them means anything for every place at once. A name alone searches every place.
 */
export function pagePlace(sp: { j?: Raw; period?: Raw; issue?: Raw; page?: Raw }): string {
  const s = one(sp.j)?.toLowerCase() ?? "";
  if (/^[a-z]{2}$/.test(s)) return s;
  return !s && (one(sp.period) || one(sp.issue) || one(sp.page)) ? "wa" : ALL_PLACES;
}

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
export const isUuid = (v: string): boolean => UUID.test(v);

/**
 * A lobbyist's or firm's address (decision 0840): its source and that source's own id, so it never
 * changes between loads. pdc-<PDC filer id> is a Washington lobbyist or firm,
 * lda-registrant-<id> a federal registrant (a firm, or an organization that files for itself),
 * lda-lobbyist-<id> a federal lobbyist.
 */
export type FilerKind = "pdc" | "lda-registrant" | "lda-lobbyist" | "state";
export function parseFilerKey(key: string): { kind: FilerKind; id: string; abbr?: string } | null {
  const m = /^(pdc|lda-registrant|lda-lobbyist)-(.+)$/.exec(key);
  if (m) {
    const kind = m[1] as FilerKind;
    const id = m[2]!;
    if (kind === "pdc" ? !/^[A-Za-z0-9][A-Za-z0-9 ._-]{0,39}$/.test(id) : !/^[1-9]\d{0,11}$/.test(id)) return null;
    return { kind, id };
  }
  // A state added as data (K-957): the jurisdiction's abbreviation and the source's own filer id, 'or-123'.
  const state = /^([a-z]{2})-([A-Za-z0-9][A-Za-z0-9 ._-]{0,39})$/.exec(key);
  return state ? { kind: "state", id: state[2]!, abbr: state[1]! } : null;
}
export const filerHref = (key: string) => `/lobbying/lobbyists/${encodeURIComponent(key)}`;
export const orgHref = (id: string) => `/lobbying/orgs/${id}`;
/** `place` is the state's name and `abbr` its abbreviation, which decides who files there. */
export const filerKindLabel = (kind: FilerKind, place = "", abbr = ""): string =>
  kind === "pdc"
    ? "Washington lobbyist or firm"
    : kind === "state"
      ? `${place} ${filerNouns(abbr).one}`.trim()
      : kind === "lda-registrant"
        ? "Federal registrant"
        : "Federal lobbyist";

/** "Q1 2025" for a federal quarter, "2025" for a Washington year. */
export function periodLabel(place: string, start: string): string {
  const [y, m] = start.slice(0, 10).split("-").map(Number);
  return place === "us" ? `Q${Math.floor((m! - 1) / 3) + 1} ${y}` : String(y);
}
/**
 * The /lobbying address for these choices, with `change` applied (null removes a value). Built
 * from the parts every time, so a pager or a filter link never stacks a second query string on one
 * that already has filters. `period` is the first day of a period the reader chose, or null for
 * the newest.
 */
export function lobbyHref(
  f: { place: string; period: string | null; issue: string | null; q: string | null },
  change: Record<string, string | null> = {},
): string {
  const parts: Record<string, string | null> = {
    j: f.place === ALL_PLACES ? null : f.place,
    period: f.period ? periodSlug(f.place, f.period) : null,
    issue: f.issue,
    q: f.q,
    ...change,
  };
  const sp = new URLSearchParams();
  for (const [k, v] of Object.entries(parts)) if (v) sp.set(k, v);
  const query = sp.toString();
  return query ? `/lobbying?${query}` : "/lobbying";
}

/** "Q1 2025 to Q3 2025", or one label when both ends fall in the same period. */
export function periodRange(place: string, first: string, last: string): string {
  const a = periodLabel(place, first);
  const b = periodLabel(place, last);
  return a === b ? a : `${a} to ${b}`;
}

/** "January 2025": a month, such as a Washington L-2 report's. */
export function monthLabel(day: string): string {
  return new Date(`${day.slice(0, 10)}T00:00:00Z`).toLocaleDateString("en-US", { month: "long", year: "numeric", timeZone: "UTC" });
}

/** "Q1 2025": the quarter a day falls in. */
const quarterLabel = (day: string): string => `Q${Math.ceil(Number(day.slice(5, 7)) / 3)} ${day.slice(0, 4)}`;

/** "January to June 2025": the half year a day falls in. */
const halfLabel = (day: string): string => `${Number(day.slice(5, 7)) <= 6 ? "January to June" : "July to December"} ${day.slice(0, 4)}`;

/**
 * The time one filing covers: a quarter, a registration's year, a half year, or a report's month. A
 * place that reports by the half year has filers with shorter periods too (New York's public
 * corporations report every two months), so there `end`, the last day the report states, decides.
 * `amount` null says that the row is a registration, where a place has those beside its reports.
 */
export const filingLabel = (place: string, start: string, end?: string | null, amount?: number | null): string => {
  const { unit } = filingCalendar(place);
  // Idaho's registrations and yearly reports are for the year, and some reports for half of one,
  // beside its monthly ones (decision 0926).
  if (place === "id" && end && end.slice(5, 7) !== start.slice(5, 7))
    return start.slice(5, 7) === "01" && end.slice(5, 7) === "12" ? periodLabel(place, start) : halfLabel(start);
  // Kentucky's agents and employers report May to August and September to December as one (decision 0948).
  if (place === "ky" && Number(start.slice(5, 7)) > 4) return thirdLabel(start);
  // Oregon's registrations are for the year, beside its quarterly reports (decision 0890).
  if (place === "or" && amount === null) return periodLabel(place, start);
  if (unit === "half" && end) {
    const last = monthLabel(end);
    return start.slice(0, 7) === end.slice(0, 7) ? last : `${monthLabel(start).split(" ")[0]} to ${last}`;
  }
  if (unit === "half") return halfLabel(start);
  if (unit === "quarter") return quarterLabel(start);
  if (unit === "third") return thirdLabel(start);
  return place === "us" || unit === "year" ? periodLabel(place, start) : monthLabel(start);
};

/** The address form of a period: "2025-q1" or "2025". */
export function periodSlug(place: string, start: string): string {
  const [y, m] = start.slice(0, 10).split("-").map(Number);
  return place === "us" ? `${y}-q${Math.floor((m! - 1) / 3) + 1}` : String(y);
}
/** A period's first day from its address form, or null for anything else. */
export function periodParam(place: string, v: Raw): string | null {
  const s = one(v)?.toLowerCase() ?? "";
  const m = place === "us" ? /^(20\d\d)-q([1-4])$/.exec(s) : /^(20\d\d)$/.exec(s);
  if (!m) return null;
  const month = place === "us" ? (Number(m[2]) - 1) * 3 + 1 : 1;
  return `${m[1]}-${String(month).padStart(2, "0")}-01`;
}

export function textParam(v: Raw, max = 80): string | null {
  const s = one(v)?.replace(/\s+/g, " ").trim() ?? "";
  return s.length >= 2 ? s.slice(0, max) : null;
}

/** States whose organizations report their own spending, firms' fees included (decisions 0885 and 0886). */
const REPORTED_BY_ORGANIZATION: ReadonlySet<string> = new Set(["ca", "ny"]);
/** States where an employer reports beside its lobbyists and counts among a period's filers (decision 0887). */
const EMPLOYERS_FILE: ReadonlySet<string> = new Set(["oh", "md", "nc", "or", "ky"]);
/** States whose amounts are never an organization's: Nevada reports spending by lobbyist. */
export const NO_ORG_AMOUNTS: ReadonlySet<string> = new Set(["nv"]);
/** States where a row with no amount is a registration, which never has one: no note counts them.
 * North Carolina too (its lobbyists' rows), though its amounts are compensation. */
const REGISTRATIONS_BESIDE_AMOUNTS: ReadonlySet<string> = new Set(["md", "nv", "or", "id"]);
/** States whose filer id is made from the name, because the source gives none that lasts: no page shows it. */
const NO_FILER_ID: ReadonlySet<string> = new Set(["oh", "md", "nv", "nc", "ne", "ny", "sd", "la", "id", "al", "ct", "ky"]);
export const showsFilerId = (place: string): boolean => !NO_FILER_ID.has(place);

type Nouns = { one: string; many: string };
const DECLARATIONS: Nouns = { one: "declaration", many: "declarations" };
/** Iowa's rows are declarations wherever they are counted (decision 0903). A place is its abbreviation or its id. */
const declares = (place: string): boolean => place === "ia" || place === "ocd-jurisdiction/country:us/state:ia/government";

/** What rows are called when they are counted: `one`, unless every one of them is a declaration. */
export const countNouns = (places: string | readonly string[], one: string): Nouns => {
  const list = typeof places === "string" ? [places] : places;
  return list.length > 0 && list.every(declares) ? DECLARATIONS : { one, many: `${one}s` };
};

/** What a place's rows are called when they are counted: Maryland's and Nevada's are registrations and reports. */
export const reportNouns = (place: string): Nouns =>
  declares(place) ? DECLARATIONS : REGISTRATIONS_BESIDE_AMOUNTS.has(place) || place === "nc" ? { one: "filing", many: "filings" } : { one: "report", many: "reports" };

/**
 * Whether a period's organizations are listed by how many lobbyists they have, with no spending: a
 * place that gives no amounts, one whose amounts are never an organization's, or a year of
 * registrations whose amounts are not published yet.
 */
export const listedByFilers = (place: string, amounts: AmountKind | null, spend: number | null): boolean =>
  amounts === "none" || NO_ORG_AMOUNTS.has(place) || (REGISTRATIONS_BESIDE_AMOUNTS.has(place) && spend === null);

/**
 * What one filing is, from the row: a registration, an employer's yearly total (Maryland), or a
 * report. Illinois and Texas are read from registrations only (K-978).
 */
export function filingKind(place: string, amount: number | null): string {
  if (REGISTRATIONS_BESIDE_AMOUNTS.has(place)) return amount === null ? "Registration" : place === "or" || place === "id" ? "Expenditure report" : "Expenditure total";
  // North Carolina's yearly report: a lobbyist's row mostly states nothing (decision 0903).
  if (place === "nc") return amount === null ? "Registration" : "Yearly report";
  if (place === "ia") return "Declarations";
  return filingCalendar(place).unit === "year" ? "Registration" : "Report";
}
export const REGISTRATION_NOTE = "A registration says who lobbies for whom. It gives no amount.";
/** What stands where a filing gives no amount: a registration never does. */
export const noAmountCell = (place: string): string | undefined =>
  REGISTRATIONS_BESIDE_AMOUNTS.has(place) || place === "nc" ? "None: a registration" : undefined;

/** Said where a year's figures can grow because filings can be added until it ends, or null. */
export const openYearNote = (place: string, year: string, ends: string): string | null =>
  place === "ia"
    ? `Lobbyists can declare on bills until ${ends}, so the figures for ${year} can still grow.`
    : filingCalendar(place).unit === "year"
      ? `Registrations for ${year} can be added or changed until ${ends}, so these figures can still grow.`
      : null;

/** The head of a lobbyist's or firm's amounts: Maryland's employers and Nevada's lobbyists report what they spent. */
export const filerAmountHead = (place: string): string => (place === "us" ? "Income" : REGISTRATIONS_BESIDE_AMOUNTS.has(place) ? "Expenditures" : "Compensation");
/** Whether a row's amount is its expenses, as the place reports no pay. */
export const amountIsExpenses = (place: string): boolean => REGISTRATIONS_BESIDE_AMOUNTS.has(place);

/**
 * Maryland publishes expenditures for each half of a lobbying year (November to April, May to October)
 * and then for the whole. `through` is the last day the loaded tables cover (decision 0887).
 */
export const wholeSpendingYear = (place: string, through: string | null | undefined): boolean => place !== "md" || through?.slice(5) === "10-31";
export const readsSpendingThrough = (place: string): boolean => place === "md";
/** Said where a year holds only its first half's table. */
export const HALF_YEAR_NOTE = "Half a year: only the table for November to April is published so far.";

/** Where an organization's year holds registrations and no published total (Maryland): not "Not reported". */
export const noSpendingCell = (place: string): string | undefined => (place === "md" ? "No total" : place === "or" || place === "id" ? "No report" : undefined);

/** Where an organization with no amount in one of two years is left out of what changed, not shown as nothing. */
export const comparesBothYears = (place: string): boolean => place === "md" || place === "or" || place === "id";

/** What a state's exact total is called under the figure. */
export const totalLabel = (place: string): string =>
  place === "nc" ? "Compensation and expenditures reported" : place === "md" ? "Expenditures employers reported" : place === "nv" || place === "id" ? "Expenditures lobbyists reported" : place === "or" ? "Expenditures clients and lobbyists reported" : "Compensation and expenses reported";

/** What a state's total in ranges is called. Louisiana's list gives pay and no expenses. */
export const rangeTotalLabel = (place: string): string => (place === "la" ? "Compensation, reported in ranges" : "Compensation and expenses, reported in ranges");

/** Said on an organization's page in Nevada, the one place of NO_ORG_AMOUNTS. */
export const NO_ORG_AMOUNT_NOTE = "Nevada reports spending by lobbyist, not by client, so no organization has an amount.";

/** What a state's exact amounts are made of: beside the total, and under the list of organizations. */
export function spendingNotes(place: string): { total: string; list: string } {
  if (place === "ny") {
    return {
      total: "Each organization's own reports are counted. Lobbying firms report the same payments again, so theirs are not. Nor is what a firm pays another firm for a client whose own payment is counted.",
      list: "Spending is what each organization reported for the period: what it paid its own lobbyists and the lobbying firms it hired, and its lobbying expenses.",
    };
  }
  if (place === "md") {
    return {
      total: "Each employer's total, as the State Ethics Commission publishes it for the lobbying year from November to October.",
      list: "Spending is each employer's total lobbying expenditures for the lobbying year. It includes what the employer paid its lobbyists, which is not counted again.",
    };
  }
  if (place === "nc") {
    return {
      total: "As the Secretary of State compiles each year: what principals paid their lobbyists and spent on lobbying, without the contracts with officials its totals also add.",
      list: "Spending is what a principal paid its lobbyists, which by law is one figure for lobbying and other work, and its reported lobbying expenditures, including any stated on its lobbyists' rows.",
    };
  }
  if (place === "ky") {
    return {
      total: "What lobbyists report being paid by each employer, and each employer's reported expenses. Employers report the same pay again, so it is counted once. What lobbyists spent out of pocket is not loaded.",
      list: "Spending is what lobbyists reported being paid for the organization, and the organization's own reported advertising, events and other lobbying expenses.",
    };
  }
  if (place === "nv") {
    return {
      total: "What lobbyists report spending, mostly on events for legislators. Their pay is not reported.",
      list: `${NO_ORG_AMOUNT_NOTE} The list goes by how many lobbyists are registered for the organization.`,
    };
  }
  if (place === "or") {
    return {
      total: "What clients and employers report spending on lobbying each quarter, and what lobbyists spent and were not paid back for.",
      list: "Spending is what each client or employer reported for lobbying, its lobbyists' pay included. What a lobbyist spent and was not paid back counts toward the total, not toward an organization.",
    };
  }
  if (place === "id") {
    return {
      total: "What lobbyists report spending on lobbying. Their pay is not reported.",
      list: "Spending is what lobbyists reported spending for the organization. It does not include their pay.",
    };
  }
  return REPORTED_BY_ORGANIZATION.has(place)
    ? {
        total: "Each organization's own reports are counted. Lobbying firms report the same payments again, so theirs are not.",
        list: "Spending is what each organization reported for the period: its own lobbyists, the lobbying firms it paid, and its other payments to influence legislation and agencies.",
      }
    : {
        total: "Pay from a lobbying firm to its own people is not counted: the clients' payments to the firm already are.",
        list: "Spending is what lobbyists reported for the organization: compensation and expenses. A lobbyist's own funds count toward the total, not toward an organization.",
      };
}

/** Who files a place's reports, for a count of one, of many, and at the head of a column of counts. */
export const filerNouns = (place: string): { one: string; many: string; head: string } =>
  place === "us"
    ? { one: "registrant", many: "registrants", head: "Registrants" }
    : REPORTED_BY_ORGANIZATION.has(place)
      ? { one: "organization or firm", many: "organizations and firms", head: "Organizations or firms" }
      : EMPLOYERS_FILE.has(place)
        ? { one: "lobbyist or employer", many: "lobbyists and employers", head: "Lobbyists or employers" }
      : place === "nv" || place === "ia" || place === "sd" || place === "tn" || place === "id" || place === "ct"
        ? { one: "lobbyist", many: "lobbyists", head: "Lobbyists" }
      : { one: "lobbyist or firm", many: "lobbyists and firms", head: "Lobbyists or firms" };

export function basisWords(basis: "lda-expenses" | "lda-income" | "pdc-l2" | "state-reports", place = ""): string {
  if (basis === "lda-expenses") return "Its own LD-2 expenses";
  if (basis === "lda-income") return "Its firms' LD-2 income";
  if (basis === "state-reports" && place === "ky") return "Its own and its lobbyists' reports";
  if (basis === "state-reports") return REPORTED_BY_ORGANIZATION.has(place) || place === "md" || place === "nc" || place === "or" ? "Its own reports" : "Its lobbyists' reports";
  return "Its lobbyists' L-2 reports";
}

// --- the filing calendar (K-972, decision 0869) ------------------------------------------------
// When a period's reports are due, in one place for every page and read. A period is complete once
// its due day has passed: until then reports are still coming in and its totals can grow, whatever
// the count of reports so far. A jurisdiction not listed takes the state default (calendar-year
// reports, the 15th of the next month).

export type FilingCalendar = {
  /** Days after a reporting unit's last day that its reports are due. */
  days: number;
  /** The zone whose calendar day decides it. */
  zone: string;
  /**
   * What is reported at once: a "period" (a federal quarter has one due day), each "month", "quarter"
   * or "half" of it, or a "year" of registrations, which can be filed or changed until the year ends
   * (K-978). A quarter's reports are due within the next month, so `days` never runs past its end.
   * A "third" is Ohio's four months, due like a quarter.
   */
  unit: "period" | "month" | "quarter" | "third" | "half" | "year";
};
/** A registration year opens on its page once this many days have passed: renewals fill January. */
const REGISTRATION_OPENS = 30;
export const FILING_CALENDARS: Record<string, FilingCalendar> = {
  // LD-2s are due 20 days after the quarter.
  us: { days: 20, zone: "America/New_York", unit: "period" },
  // L-2s are monthly, due the 15th of the next month: a year's last is due 15 days after it.
  wa: { days: 15, zone: "America/Los_Angeles", unit: "month" },
  // Colorado's lobbyists report each month by the 15th of the next (K-978, decision 0875).
  co: { days: 15, zone: "America/Denver", unit: "month" },
  // California's employers and firms report each quarter by the last day of the next month (K-995,
  // decision 0885): April 30, July 31, October 31 and January 31.
  ca: { days: 31, zone: "America/Los_Angeles", unit: "quarter" },
  // New York's clients report each half year by the 15th of the next month (K-996, decision 0886).
  ny: { days: 15, zone: "America/New_York", unit: "half" },
  // Illinois and Texas are read from registrations, which last until December 31.
  il: { days: 0, zone: "America/Chicago", unit: "year" },
  tx: { days: 0, zone: "America/Chicago", unit: "year" },
  // Ohio's employers and agents report January to April, May to August and September to December,
  // by the last day of the next month (K-1005, decision 0887).
  oh: { days: 31, zone: "America/New_York", unit: "third" },
  // Maryland's rows are registrations and yearly totals; Nevada's registrations and a year's items.
  md: { days: 0, zone: "America/New_York", unit: "year" },
  nv: { days: 0, zone: "America/Los_Angeles", unit: "year" },
  // Oregon's clients and lobbyists report each quarter by the 15th of the next month (decision 0890).
  or: { days: 15, zone: "America/Los_Angeles", unit: "quarter" },
  // Louisiana's list is of registrations, which last until December 31.
  la: { days: 0, zone: "America/Chicago", unit: "year" },
  // Kentucky reports January to April by the month, then four months at once, due the 15th after
  // (KRS 6.821, K-1099, decision 0948).
  ky: { days: 15, zone: "America/New_York", unit: "month" },
  // Nebraska's lobbyists report each calendar quarter within 30 days (Neb. Rev. Stat. 49-1483,
  // K-1021, decision 0889).
  ne: { days: 30, zone: "America/Chicago", unit: "quarter" },
  // South Dakota and Tennessee are read from registrations (K-1021).
  sd: { days: 0, zone: "America/Chicago", unit: "year" },
  tn: { days: 0, zone: "America/Chicago", unit: "year" },
  // Iowa's declarations are dated, and a row holds a month's (K-1006, decision 0903).
  ia: { days: 0, zone: "America/Chicago", unit: "month" },
  // Idaho's lobbyists report each month by the 15th of the next (Idaho Code 67-6619, K-1061).
  id: { days: 15, zone: "America/Boise", unit: "month" },
  // Alabama is read from its yearly lists of registered lobbyists.
  al: { days: 0, zone: "America/Chicago", unit: "year" },
  // North Carolina compiles one report a year.
  nc: { days: 0, zone: "America/New_York", unit: "year" },
  // Connecticut's dataset lists registrations (K-1060, decision 0925).
  ct: { days: 0, zone: "America/New_York", unit: "year" },
};
export const DEFAULT_FILING_CALENDAR: FilingCalendar = { days: 15, zone: "America/Los_Angeles", unit: "month" };
export const filingCalendar = (place: string): FilingCalendar => FILING_CALENDARS[place] ?? DEFAULT_FILING_CALENDAR;

/**
 * Whether one report behind most of a total is worth naming (decision 0875). Not where the amounts are
 * an employer's yearly or half-yearly expenses (Maryland) or a lobbyist's (Nevada): such a figure is the
 * total itself, and no slip.
 */
export const notesOneReport = (place: string): boolean => !amountIsExpenses(place) || (!NO_ORG_AMOUNTS.has(place) && filingCalendar(place).unit !== "year");
/** The jurisdictions, by id, whose organizations report their own expenses a part of the year at a time. */
export const OWN_EXPENSES_IN_PARTS: readonly string[] = [...REGISTRATIONS_BESIDE_AMOUNTS].filter(notesOneReport).map((place) => `ocd-jurisdiction/country:us/state:${place}/government`);

const addDays = (day: string, n: number): string => {
  const d = new Date(`${day.slice(0, 10)}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + n);
  return d.toISOString().slice(0, 10);
};
/** The last day of the month `day` falls in. */
const monthEnd = (day: string): string => {
  const d = new Date(`${day.slice(0, 7)}-01T00:00:00Z`);
  d.setUTCMonth(d.getUTCMonth() + 1, 0);
  return d.toISOString().slice(0, 10);
};

/** The last day of the quarter `day` falls in. */
const quarterEnd = (day: string): string => monthEnd(`${day.slice(0, 4)}-${String(Math.ceil(Number(day.slice(5, 7)) / 3) * 3).padStart(2, "0")}-01`);

/** The last day of the four months `day` falls in. */
const thirdEnd = (day: string): string => monthEnd(`${day.slice(0, 4)}-${String(Math.ceil(Number(day.slice(5, 7)) / 4) * 4).padStart(2, "0")}-01`);
/** "May to August 2026". */
const thirdLabel = (day: string): string => {
  const first = `${day.slice(0, 4)}-${String(Math.ceil(Number(day.slice(5, 7)) / 4) * 4 - 3).padStart(2, "0")}-01`;
  return `${monthLabel(first).split(" ")[0]} to ${monthLabel(thirdEnd(day))}`;
};

/** The last day of the month, quarter, four months or half year, whichever `place` reports by, that `day` falls in. */
export const reportedThrough = (place: string, day: string): string => {
  if (place === "ky" && Number(day.slice(5, 7)) > 4) return thirdEnd(day);
  const { unit } = filingCalendar(place);
  if (unit === "half") return `${day.slice(0, 4)}-${Number(day.slice(5, 7)) <= 6 ? "06-30" : "12-31"}`;
  return unit === "quarter" ? quarterEnd(day) : unit === "third" ? thirdEnd(day) : monthEnd(day);
};

/**
 * The last day a year-to-date comparison covers, from the day its totals state. Where filers' periods
 * differ in length (New York) the totals already state the last day every kind of report reaches.
 */
export const comparedThrough = (place: string, through: string): string => (filingCalendar(place).unit === "half" ? through.slice(0, 10) : reportedThrough(place, through));

/** Whether a period's reports come due a part at a time, so that a year under way has some. */
export const reportsInParts = (place: string): boolean => ["month", "quarter", "third", "half"].includes(filingCalendar(place).unit);

/** The day a period's last reports are due (YYYY-MM-DD), from its last day. */
export function filingDueOn(place: string, periodEnd: string): string {
  const cal = filingCalendar(place);
  const due = addDays(periodEnd, cal.days);
  if (cal.unit !== "quarter" && cal.unit !== "third") return due;
  const end = monthEnd(addDays(periodEnd, 1));
  return due < end ? due : end;
}

/**
 * The day until which a year so far cannot be set against the year before, or null: while a quarter's
 * (or half year's) reports are still coming in, it would look like a fall for nearly every organization.
 */
export function comparableAfter(place: string, through: string, today: string): string | null {
  if (!["quarter", "half"].includes(filingCalendar(place).unit)) return null;
  const due = filingDueOn(place, reportedThrough(place, through));
  return due >= today ? due : null;
}

/** The day the period's first reports are due: its one due day, or its first month's. */
export function firstDueOn(place: string, start: string, end: string): string {
  const cal = filingCalendar(place);
  if (cal.unit === "year") return addDays(start, REGISTRATION_OPENS);
  return filingDueOn(place, cal.unit === "period" ? end : reportedThrough(place, start));
}

/** True once the last due day has passed; the due day itself is still open. `today` is a local day. */
export const periodComplete = (place: string, periodEnd: string, today: string): boolean => today > filingDueOn(place, periodEnd);

/** True once at least one reporting deadline has fully passed: the period has real reports. */
export const periodStarted = (place: string, start: string, end: string, today: string): boolean => today > firstDueOn(place, start, end);

/** The next reports to come due in a period: a month or quarter of it, or the whole period. Null once all are due. */
export function nextDue(place: string, start: string, end: string, today: string): { label: string; due: string } | null {
  const cal = filingCalendar(place);
  if (cal.unit === "year") return null;
  if (cal.unit === "period") {
    const due = filingDueOn(place, end);
    return due >= today ? { label: periodLabel(place, start), due } : null;
  }
  for (let m = start.slice(0, 7); m <= end.slice(0, 7); ) {
    const last = reportedThrough(place, `${m}-01`);
    const due = filingDueOn(place, last);
    if (due >= today && cal.unit === "half") return { label: halfLabel(last), due };
    if (due >= today && cal.unit === "quarter") return { label: quarterLabel(last), due };
    if (due >= today && cal.unit === "third") return { label: thirdLabel(last), due };
    if (due >= today && place === "ky" && Number(m.slice(5, 7)) > 4) return { label: thirdLabel(last), due };
    if (due >= today) return { label: new Date(`${m}-01T00:00:00Z`).toLocaleDateString("en-US", { month: "long", timeZone: "UTC" }), due };
    const d = new Date(`${m}-01T00:00:00Z`);
    d.setUTCMonth(d.getUTCMonth() + 1);
    m = d.toISOString().slice(0, 7);
  }
  return null;
}

// --- amounts (K-978, decisions 0861 and 0875) -----------------------------------------------------
// A figure is exact, a range, or not given. A range is shown as its two ends and never as one figure,
// and a missing amount is never $0.

export type Amount = { exact: number | null; low?: number | null; high?: number | null };

/**
 * What a place's stored totals say it reports: "exact" amounts, "range"s, or "none" when every
 * report of every period gave no amount, as in a state whose source is only registrations. Worked
 * out from the totals, never from a list of states. Null while a place has no totals.
 */
export type AmountKind = "exact" | "range" | "none";
export function amountKind(
  periods: readonly { spend: number | null; spendLow: number | null; reports: number; noAmount: number | null }[],
): AmountKind | null {
  if (periods.length === 0) return null;
  if (periods.some((p) => p.spendLow !== null)) return "range";
  return periods.every((p) => p.spend === null && p.noAmount !== null && p.noAmount >= p.reports) ? "none" : "exact";
}

const USD = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 0 });

/** "$1,234,567", or the words for a figure no report gave. */
export function money(v: number | null | undefined, none = "Not reported"): string {
  return v === null || v === undefined ? none : USD.format(v);
}

/**
 * "$1,234", "$10,000 to $24,999", "$1,144,330 or more", or the words for no amount. The high end of
 * a band is published as $24,999.99, so its cents are dropped, never rounded into the next band.
 */
export function amountWords(a: Amount, none = "Not reported"): string {
  if (a.exact !== null && a.exact !== undefined) return USD.format(a.exact);
  if (a.low === null || a.low === undefined) return none;
  if (a.high === null || a.high === undefined) return `${USD.format(a.low)} or more`;
  return a.low === a.high ? USD.format(a.low) : `${USD.format(a.low)} to ${USD.format(Math.floor(a.high))}`;
}

/** "3 reports gave no amount." beside a figure, or null when every report gave one. */
export function noAmountWords(n: number | null | undefined): string | null {
  return n ? `${n.toLocaleString("en-US")} ${n === 1 ? "report" : "reports"} gave no amount.` : null;
}

/** What stands beside an amount: the reports that gave none, or why there is none to give (decision 0861). */
export function amountNote(a: Amount, noAmount: number | null | undefined, place = ""): string | null {
  // A Kentucky row with no pay is an employer's own report, which never has one.
  if (place === "ky" && a.exact === null) return null;
  if (REGISTRATIONS_BESIDE_AMOUNTS.has(place) || place === "nc") return null;
  const missing = noAmountWords(noAmount);
  if (missing || noAmount === null || noAmount === undefined) return missing;
  const none = a.exact === null && (a.low === null || a.low === undefined);
  return none ? "The pay is counted in the lobbying firm's own reports." : null;
}

/**
 * Whether a page leaves out the amounts of a place: its source gives none, or, while its first rollup
 * has written no totals to say so (`registrations` null), none of the rows shown has one (K-978).
 */
export function noAmounts(
  registrations: boolean | null | undefined,
  rows: readonly { exact: number | null; low: number | null; noAmount: number | null; reports: number }[],
): boolean {
  if (registrations !== null) return registrations === true;
  return rows.length > 0 && rows.every((r) => r.exact === null && r.low === null && r.noAmount !== null && r.noAmount >= r.reports);
}
/** The words for it when the source as a whole is not known to give none. */
export const NO_AMOUNT_HERE = "None of these reports gives an amount.";

export const REGISTRATIONS_ONLY = "Registrations only";
/** The one plain sentence about a place whose source has no amounts. */
export const registrationsNote = (name: string): string =>
  `${registeredNote(name)} It gives no amounts paid.`;

/**
 * The words for a place whose totals give no amount: registrations, or (Ohio, decision 0887) reports
 * that name the bills and state no pay.
 */
export function bareWords(place: string, name: string) {
  const words = plainWords(place, name);
  const note = NOT_LOADED[place];
  return note ? { ...words, note: `${registeredNote(name)} ${note}` } : words;
}

/** What a registrations place reports elsewhere and Kestrel does not load (K-1021, decision 0889). */
const NOT_LOADED: Record<string, string> = {
  sd: "Kestrel loads no amounts from the state's separate expense reports.",
  tn: "Employers report their spending in ranges, which Kestrel does not load.",
  ct: "Kestrel loads only an organization's own employees. The source does not name the clients of hired lobbying firms, so they are missing, and it gives no amounts paid.",
};
const registeredNote = (name: string): string => `${name}'s lobbying source lists who is registered to lobby for whom.`;

function plainWords(place: string, name: string) {
  if (place === "ia") {
    return {
      label: "No amounts",
      note: `${name}'s lobbyists declare for each client whether they are for, against or undecided on a bill, and record a withdrawn declaration. The declarations state no amounts.`,
      listHead: "Organizations whose lobbyists declared",
      did: "declared on bills",
      meta: "declarations",
      report: "declaration",
      overTime: "Declarations over time",
      order: "In order of how many lobbyists declared for the organization.",
      none: "No lobbyist declared for an organization this period.",
    };
  }
  return place === "oh"
    ? {
        label: "No amounts",
        note: `${name}'s lobbying reports name the employer, the legislative agent and the bills lobbied. Kestrel loads no amounts from them.`,
        listHead: "Organizations that reported lobbying",
        did: "reported lobbying",
        meta: "reports",
        report: "report",
        overTime: "Reports over time",
        order: "In order of how many lobbyists and employers reported for the organization.",
        none: "No organization reported lobbying this period.",
      }
    : {
        label: REGISTRATIONS_ONLY,
        note: registrationsNote(name),
        listHead: "Organizations with registered lobbyists",
        did: "registered lobbyists",
        meta: "registrations",
        report: "registration",
        overTime: "Registrations over time",
        order: "In order of how many lobbyists or firms are registered for the organization.",
        none: "No organization registered a lobbyist this period.",
      };
}

// --- places whose years have gaps (K-1021) ----------------------------------------------------------

/**
 * Whether a year can be set against the one before: only where a period of that year is loaded. A
 * place's first year has none, nor has a year after a gap (Nebraska publishes only each
 * legislature's second year). `starts` are the loaded periods' first days.
 */
export function hasYearBefore(starts: readonly string[], start: string): boolean {
  const before = String(Number(start.slice(0, 4)) - 1);
  return starts.some((s) => s.slice(0, 4) === before);
}

/**
 * Said on a finished year whose published reports stop before December (Nebraska's past files), or
 * null. `through` is a day of the last quarter with reports.
 */
export function partYearNote(place: string, complete: boolean, through: string | null | undefined): string | null {
  if (place !== "ne" || !complete || !through) return null;
  const end = reportedThrough(place, through);
  if (end.slice(5, 7) === "12") return null;
  return `The published reports for ${end.slice(0, 4)} end in ${monthLabel(end).split(" ")[0]}. No later quarter is in these totals.`;
}

// --- positions (K-978) ----------------------------------------------------------------------------

/** A position a state's reports take on a bill, as reported, with the reports' own words. */
export type ReportedPosition = { position: string; words: string[]; last: string; reports: number };
export const REPORTED_POSITION: Record<string, string> = {
  support: "Supporting",
  oppose: "Opposing",
  amend: "Amending",
  monitor: "Monitoring",
  undecided: "Undecided",
  withdrawn: "Withdrawn",
  other: "Other",
};
export const positionWord = (position: string): string => REPORTED_POSITION[position] ?? "Other";

// --- where an organization or lobbyist reports --------------------------------------------------

export type NamedPlace = { abbr: string; name: string };
const PLACES_NAMED = 3;

/** Washington, then Congress, then every other place by name; each under the site's own name for it. */
export function placeOrder(places: readonly NamedPlace[]): string[] {
  const rank = (p: NamedPlace) => (p.abbr === "wa" ? 0 : p.abbr === "us" ? 1 : 2);
  return [...places]
    .sort((a, b) => rank(a) - rank(b) || a.name.localeCompare(b.name))
    .map((p) => LOBBY_PLACES[p.abbr]?.name ?? p.name);
}

/** "Colorado", "Washington and Congress", "Washington, Congress, Colorado and 2 more". */
export function placeList(places: readonly NamedPlace[]): string {
  const names = placeOrder(places);
  if (names.length > PLACES_NAMED + 1) {
    return `${names.slice(0, PLACES_NAMED).join(", ")} and ${names.length - PLACES_NAMED} more`;
  }
  return names.length < 2 ? (names[0] ?? "") : `${names.slice(0, -1).join(", ")} and ${names.at(-1)}`;
}

/**
 * Whether a place has any bill to count from its reports (K-978, decision 0875), for the place whose id
 * is the SQL `jid`: some period of its totals counts one. Washington and Congress always do. False for a
 * source that names no bills, and for one that does while none is matched: `noBillsNote` says which. Null while the source has no totals. The one rule every
 * page, the CSV and the assistant's answers read (K-1005). A few rows through the totals' primary key.
 */
export const namesBillsSql = (jid: string): string => `(${jid} in ('${WA_ID}', '${US_ID}')
              or (select bool_or(lp.bills > 0) from core.lobby_jurisdiction_periods lp where lp.jurisdiction_id = ${jid}))`;

/** The positions of one bill as a phrase, newest month first: "supporting and opposing, earlier monitoring". */
export function positionWords(positions: readonly ReportedPosition[]): string {
  // Two positions last reported in one month have no order between them, so none is called earlier.
  const months = new Map<string, string[]>();
  for (const p of positions) {
    const month = p.last.slice(0, 7);
    months.set(month, [...(months.get(month) ?? []), positionWord(p.position).toLowerCase()]);
  }
  return [...months.entries()]
    .sort((a, b) => b[0].localeCompare(a[0]))
    .map(([, words]) => (words.length < 3 ? words.join(" and ") : `${words.slice(0, -1).join(", ")} and ${words.at(-1)}`))
    .join(", earlier ");
}

/**
 * The bills a period row `p` counts, or null when it counts none because Kestrel does not hold the
 * session they belong to (decision 0885): a 0 would say that the reports name none. The rollup counts
 * the bills it can match, so a count of 0 is unknown when the middle of the period is before the first
 * session whose bills Kestrel has. The middle, because a session can open weeks before its year:
 * California's of 2023 opened in December 2022, and Washington's of 2023 on January 9. The sessions
 * are read only for a count of 0, through the keys of core.sessions and core.bills. A list of one
 * place gives its id as a parameter (`jid`), so they are read once and not for every row.
 */
export const periodBillsSql = (jid = "p.jurisdiction_id"): string => `case when p.bills = 0
              and p.period_start + (p.period_end - p.period_start) / 2 < coalesce(
                (select min(hs.start_date) from core.sessions hs
                  where hs.jurisdiction_id = ${jid} and exists (select 1 from core.bills hb where hb.session_id = hs.id)),
                'infinity'::date)
             then null else p.bills end`;

/** A period's bill count in a cell or a CSV: periodBillsSql's null is never a 0. */
export const billCountWords = (bills: number | null): string => (bills === null ? "Not counted" : formatCount(bills));
export const BILLS_NOT_COUNTED = "Bills are not counted for a period before the first session Kestrel has";

/**
 * Whether each state's lobbying source names bills: a fact about the source, which the bills Kestrel
 * holds say nothing of (K-1021). Every state in the loaders' registry (states/live.py) has its line here.
 */
export const SOURCE_NAMES_BILLS: Record<string, boolean> = {
  ca: true,
  co: true,
  al: false,
  ct: false,
  ia: true,
  id: true,
  il: false,
  ky: true,
  la: false,
  md: false,
  nc: false,
  ne: true,
  nv: false,
  ny: true,
  oh: true,
  or: false,
  sd: false,
  tn: false,
  tx: false,
};

/**
 * Whether each lobbying source's reports state a position on a bill, as Kestrel reads them (K-1110).
 * Every state in the loaders' registry has its line here, and Washington and Congress. True only where
 * the loader stores a position: Colorado (decision 0875), Iowa (0903) and Nebraska (0889). California,
 * New York, Ohio, Idaho and Kentucky name bills and state none; the PDC's L-2 and the LD-2 state none either. Every page
 * that says what reports state reads this.
 */
export const SOURCE_STATES_POSITIONS: Record<string, boolean> = {
  wa: false,
  us: false,
  al: false,
  ca: false,
  co: true,
  ct: false,
  ia: true,
  id: false,
  il: false,
  ky: false,
  la: false,
  md: false,
  nc: false,
  ne: true,
  nv: false,
  ny: false,
  oh: false,
  or: false,
  sd: false,
  tn: false,
  tx: false,
};

/** Whether a place's reports state positions. A place is its abbreviation or its jurisdiction id. */
export const statesPositions = (place: string): boolean => SOURCE_STATES_POSITIONS[/\/state:([a-z]{2})\//.exec(place)?.[1] ?? placeOfId(place) ?? place] === true;

/** Said where bills or organizations are listed and none shown has a stated position. `silent` is the
 * page's own sentence, true only where no place listed states positions. */
export const noPositionNote = (places: readonly string[], shown: "the organizations shown" | "the bills listed here", silent: string): string =>
  places.some(statesPositions) ? `No position is stated for ${shown}.` : silent;

/** What to say where bills would be listed, for places with none to count (namesBillsSql is false):
 * their reports never name one, or they do and none has been matched to a bill Kestrel holds. */
export function noBillsNote(places: readonly NamedPlace[]): string {
  const silent = places.filter((p) => SOURCE_NAMES_BILLS[p.abbr] === false);
  const unmatched = places.filter((p) => SOURCE_NAMES_BILLS[p.abbr] !== false);
  return [
    ...(silent.length ? [`Lobbying reports in ${placeList(silent)} do not name bills`] : []),
    ...(unmatched.length ? [`Lobbying reports in ${placeList(unmatched)} name bills, but none has been matched to a bill Kestrel holds yet`] : []),
  ].join(". ");
}
