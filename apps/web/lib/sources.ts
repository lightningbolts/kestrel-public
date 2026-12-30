// Source names for the "as of ... from ..." line on every panel (design spec section 8 rules).
import { CODES } from "@/lib/data/statutes";
import { formatAsOf } from "@/lib/format";

const ADAPTERS: Record<string, string> = {
  "wa-wslws": "Washington Legislative Web Services",
  "mi-legislature": "the Michigan Legislature's bill feed and web services",
  "or-olis": "the Oregon Legislature's OLIS data API",
  "ut-legislature": "the Utah Legislature's bill data",
  "ak-basis": "the Alaska Legislature's BASIS service",
  "wy-wyoleg": "the Wyoming Legislature's bill data API",
  "ar-arkleg": "the Arkansas Legislature's bill pages",
  "ar-arkleg-bills": "the Arkansas Legislature's bill pages",
  "sd-legislature": "the South Dakota Legislature's bill status data",
  "hi-capitol": "the Hawaii Legislature's status reports",
  "ct-cga": "the Connecticut General Assembly's bill files",
  "ct-cga-votes": "Connecticut House and Senate roll calls",
  openstates: "Open States",
  "govinfo-billstatus": "govinfo",
  // The rollup job's id also produces the two hearing-suffixed ids the ingest scan expects (K-605),
  // though the rollup reads filings rather than hearings; each still needs plain words.
  "lobby-rollups": "Kestrel's lobbying rollup job",
  "lobby-rollups-hearings": "Kestrel's lobbying rollup job (hearings)",
  "lobby-rollups-hearings-backfill": "Kestrel's lobbying rollup job (hearings backfill)",
  // Stored BILLSTATUS read itself, before it is joined to a bill (K-605).
  govinfo: "govinfo's BILLSTATUS files",
  // The re-read of the stored BILLSTATUS payloads (decision 0400): still govinfo's data.
  "congress-renormalize": "govinfo",
  "us-votes": "House Clerk and Senate roll calls",
  "bill-text": "the bill text on the Legislature's website",
  // Congress's text comes from govinfo's packages (decision 0046), not a legislature's website.
  "bill-text-us": "the bill text on govinfo",
  "bill-summary": "Kestrel's summary job, from the bill text on the Legislature's website",
  "bill-summary-us": "Kestrel's summary job, from the bill text on govinfo",
  "openstates-people": "Open States people data",
  // Former members, read from Open States' retired people file (K-605, finding F16).
  "openstates-people-retired": "Open States people data for former members",
  "congress-legislators": "the congress-legislators project",
  "openstates-people-committees": "Open States people data (committees)",
  "congress-legislators-committees": "the congress-legislators project (committees)",
  "census-tiger": "Census TIGER/Line district maps",
  "census-population": "the Census Bureau Vintage 2025 population estimates, by 2020 census block",
  "member-activity": "Kestrel's hourly count of sponsorships and roll calls",
  "policy-direction": "Machine-read from the summary",
  "bill-detail": "Kestrel's detailed summary job, from the bill text",
  "policy-matches": "Kestrel's comparison of bill subjects using BGE",
  "related-bills": "Kestrel's comparison of stored bill text",
  "bill-compare": "Kestrel's comparison job, from the stored bill summaries",
  "bill-summary-lengths": "Kestrel's summary lengths job, from the bill text",
  "federal-register-eo": "the Federal Register",
  "wa-governor-eo": "the Washington Governor's executive order list",
  "ne-governor-eo": "the Nebraska Governor's executive order list",
  "nj-governor-eo": "the New Jersey Governor's executive order list",
  "mt-governor-eo": "the Montana Governor's executive order list",
  "sd-governor-eo": "the South Dakota Secretary of State's executive order list",
  "ia-governor-eo": "the Iowa Governor's executive order list",
  "la-governor-eo": "the Louisiana Division of Administration's executive order list",
  "md-governor-eo": "the Maryland Governor's executive order list",
  "nv-governor-eo": "the Nevada Governor's executive order list",
  "nm-governor-eo": "the New Mexico Governor's executive order list",
  "ct-governor-eo": "the Connecticut Governor's executive order list",
  "hi-governor-eo": "the Hawaii Governor's executive order list",
  "az-governor-eo": "the Arizona Governor's executive order list",
  "de-governor-eo": "the Delaware Governor's executive order list",
  "fl-governor-eo": "the Florida Governor's executive order list",
  "ga-governor-eo": "the Georgia Governor's executive order list",
  "mi-governor-eo": "the Michigan Legislature's executive order list",
  "pr-governor-eo": "the Puerto Rico Governor's executive order list",
  "al-governor-eo": "the Alabama Governor's executive order list",
  "ak-governor-eo": "the Alaska Governor's administrative order list",
  "ar-governor-eo": "the Arkansas Governor's executive order list",
  "ca-governor-eo": "the California Governor's executive order list",
  "mo-governor-eo": "the Missouri Governor's executive order list",
  "ny-governor-eo": "the New York Governor's executive order list",
  "nc-governor-eo": "the North Carolina Governor's executive order list",
  "va-governor-eo": "the Virginia Governor's executive actions list",
  "wi-governor-eo": "the Wisconsin Governor's executive order list",
  "sc-governor-eo": "the South Carolina Governor's executive order list",
  "ut-governor-eo": "the Utah Governor's executive order list",
  "vt-governor-eo": "the Vermont Governor's executive order list",
  "wv-governor-eo": "the West Virginia Governor's executive order list",
  "wa-rcw": "the Code Reviser's RCW files",
  "wa-wac": "the Code Reviser's WAC files",
  "wa-wsr": "the Code Reviser's State Register files",
  "us-cfr": "govinfo's eCFR files",
  "us-fr": "the Federal Register",
  "us-code": "the Office of the Law Revision Counsel's U.S. Code files",
  "wa-ofm-fiscal-notes": "the Office of Financial Management fiscal note system",
  "tx-lbb-fiscal-notes": "the Texas Legislative Budget Board's fiscal notes",
  "ut-lfa-fiscal-notes": "the Utah Legislative Fiscal Analyst's fiscal notes",
  "wy-lso-fiscal-notes": "the Wyoming Legislative Service Office's fiscal notes",
  "me-ofpr-fiscal-notes": "the Maine Office of Fiscal and Program Review's fiscal notes",
  "sc-rfa-fiscal-notes": "the South Carolina Revenue and Fiscal Affairs Office's fiscal impact statements",
  "us-cbo": "the Congressional Budget Office",
  "us-cbo-links": "the Congressional Budget Office cost estimates listed in govinfo BILLSTATUS",
  // Congress's floor and schedule feeds.
  "us-schedules": "the House and Senate floor and committee schedules",
  "us-house-floor": "the House Clerk's floor summary",
  "us-senate-floor": "the Senate's floor activity file",
  "us-senate-press": "the Senate Periodical Press Gallery's floor log",
  // State fast adapters (decision 0393): each official site by its own name.
  "al-alison": "the Alabama Legislature's ALISON service",
  "al-alison-votes": "Alabama House and Senate roll calls",
  "ar-arkleg-votes": "Arkansas House and Senate roll calls",
  "az-legservice": "the Arizona Legislature's bill status service",
  "ca-leginfo": "California Legislative Information's bulk files",
  "co-leg": "the Colorado General Assembly's bill search",
  "de-legis": "the Delaware General Assembly's website",
  "fl-flhouse": "the Florida Legislature's bill pages",
  "ga-legis": "the Georgia General Assembly's website",
  "ga-legis-votes": "Georgia House and Senate roll calls",
  "ia-legis": "the Iowa Legislature's website",
  "ia-legis-journal": "the Iowa House and Senate journals",
  "id-legislature": "the Idaho Legislature's bill status list",
  "il-ilga": "the Illinois General Assembly's website",
  "il-ilga-text": "the bill text on the Illinois General Assembly's website",
  "in-iga": "the Indiana General Assembly's website",
  "ks-kslegislature": "the Kansas Legislature's website",
  "ky-lrc": "the Kentucky Legislative Record",
  "la-legis": "the Louisiana Legislature's bill pages",
  // The bill pages themselves, before a vote or text feed names them (K-605).
  "ma-malegislature": "the Massachusetts Legislature's bill pages",
  "ma-malegislature-bills": "the Massachusetts Legislature's bill pages",
  "ma-malegislature-text": "the bill text on the Massachusetts Legislature's website",
  "ma-malegislature-votes": "Massachusetts House and Senate roll calls",
  "md-mgaleg": "the Maryland General Assembly's website",
  "me-legislature": "the Maine Legislature's Bill Tracker",
  "mn-legislature": "the Minnesota Legislature's bill pages",
  "mn-revisor": "the Minnesota Revisor of Statutes' bill pages",
  "mn-legislature-votes": "Minnesota House and Senate roll calls",
  "mo-legislature": "the Missouri General Assembly's websites",
  "ms-billstatus": "the Mississippi Legislature's bill status pages",
  "mt-legmt": "the Montana Legislature's bill data",
  "nc-ncleg": "the North Carolina General Assembly's action feeds",
  "nd-legis": "the North Dakota Legislative Assembly's bill data",
  "ne-legislature": "the Nebraska Legislature's website",
  "nh-gencourt": "the New Hampshire General Court's bill data",
  "nj-njleg": "the New Jersey Legislature's bill database",
  "nj-njleg-bills": "the New Jersey Legislature's bill database",
  "nj-njleg-votes": "New Jersey Assembly and Senate roll calls",
  "nm-nmlegis": "the New Mexico Legislature's legislation listing",
  "nv-nelis": "the Nevada Legislature's NELIS service",
  "ny-nysenate": "the New York State Senate's Open Legislation service",
  "ny-nysenate-text": "the bill text from the New York State Senate's Open Legislation service",
  "oh-solar": "the Ohio Legislature's website",
  "ok-okhouse": "the Oklahoma House's floor votes",
  "pa-palegis": "the Pennsylvania General Assembly's bill history",
  "pa-palegis-votes": "Pennsylvania House and Senate roll calls",
  "pa-house-session": "the Pennsylvania House Daily Session Update",
  "pr-sutra": "the Puerto Rico Legislative Assembly's SUTRA system",
  "ri-rilegislature": "the Rhode Island General Assembly's roll calls and bill text",
  "sc-statehouse": "the South Carolina Legislature's status reports",
  "tx-tlo": "Texas Legislature Online",
  "tx-tlo-text": "the bill text on Texas Legislature Online",
  // Committee witness lists on the Texas Legislative Council's FTP site (decision 0522).
  "tx-witness": "the Texas Legislature's committee witness lists",
  "az-rts": "the Arizona Legislature's Request to Speak sign-ins",
  "va-lis": "Virginia's Legislative Information System",
  "vt-legislature": "the Vermont Legislature's website",
  "vt-legislature-milestones": "the Vermont Legislature's Bills Passed lists",
  "vt-legislature-votes": "Vermont House and Senate roll calls",
  "wi-legis": "the Wisconsin State Legislature's website",
  "wv-wvlegis": "the West Virginia Legislature's committee schedules and agendas",
  "dc-council": "the DC Council's hearing notices",
  // Other sources a panel can cite.
  "openstates-committees": "Open States data (committees)",
  "us-lda": "the Senate's Lobbying Disclosure Act filings",
  "lda-gov": "the Senate's Lobbying Disclosure Act filings",
  related_bills: "Kestrel's comparison of stored bill text",
  // The universal connections explorer reads Kestrel's own indexed core records (K-889).
  "kestrel-connections": "Kestrel's indexed bill, legislator, committee, statute, vote, lobbying, and rules records",
  "kestrel-member-votes": "Kestrel's count of recorded roll call votes",
  restage: "Kestrel's restage job",
  "worker-deploy": "Kestrel's worker update",
  "wa-pdc": "the Public Disclosure Commission's lobbying records",
  "ca-sos-lobby": "the California Secretary of State's lobbying reports",
  "co-sos-lobby": "the Colorado Secretary of State's lobbying records",
  "ct-ose-lobby": "the Connecticut Office of State Ethics' list of lobbyists on data.ct.gov",
  "il-sos-lobby": "the Illinois Secretary of State's lobbyist registrations",
  "id-sos-lobby": "the Idaho Secretary of State's lobbyist registrations and reports",
  "al-ethics-lobby": "the Alabama Ethics Commission's lists of registered lobbyists",
  "la-ethics-lobby": "the Louisiana Board of Ethics' list of current lobbyists",
  "ny-coelig-lobby": "the New York Commission on Ethics and Lobbying in Government's reports",
  "ia-legis-lobby": "the Iowa Legislature's lobbyist declarations",
  "md-ethics-lobby": "the Maryland State Ethics Commission's lobbying records",
  "nc-sos-lobby": "the North Carolina Secretary of State's lobbying compilation reports",
  "ky-klec-lobby": "the Kentucky Legislative Ethics Commission's lobbying reports",
  "nv-lcb-lobby": "the Nevada Legislative Counsel Bureau's lobbyist reports",
  "ne-clerk-lobby": "the Nebraska Clerk of the Legislature's lobbying reports",
  "sd-sos-lobby": "the South Dakota Secretary of State's lobbyist registrations",
  "tn-bec-lobby": "the Tennessee Bureau of Ethics and Campaign Finance's lobbyist registrations",
  "oh-jlec-lobby": "the Ohio Joint Legislative Ethics Committee's lobbying reports",
  "or-ogec-lobby": "the Oregon Government Ethics Commission's lobbying records",
  "tx-tec-lobby": "the Texas Ethics Commission's lobbyist registrations",
  // The health check's per-legislature bill freshness target (decision 0303), not one adapter.
  "bill-data": "the Legislature's bill feeds",
  // Nationwide live chamber broadcast closed-caption early hints (K-876, decision 0781).
  "live-floor-captions": "live chamber floor broadcasts",
};

/** The bulk text loaders are one adapter per state (`bulk-text-<state>`, decision 0393). */
const BULK_TEXT = /^bulk-text-[a-z]{2}$/;

/**
 * The feeds that read a legislature's bills, actions, and hearings. An empty panel cites the
 * newest of these, never a feed that reads something else for the state, such as the governor's
 * executive orders or the census (UI test 2026-11-25).
 */
export const LEGISLATURE_FEEDS: readonly string[] = [
  "wa-wslws",
  "ct-cga",
  "hi-capitol",
  "sd-legislature",
  "ar-arkleg-bills",
  "wy-wyoleg",
  "ak-basis",
  "ut-legislature",
  "mi-legislature",
  "or-olis",
  "openstates",
  "govinfo-billstatus",
  "us-schedules",
  // Every other state fast adapter that reads bills, actions, or hearings (decision 0393). Feeds
  // that read only roll calls, text, or early hints are left out.
  "al-alison",
  "az-legservice",
  "ca-leginfo",
  "co-leg",
  "de-legis",
  "fl-flhouse",
  "ga-legis",
  "ia-legis",
  "id-legislature",
  "il-ilga",
  "in-iga",
  "ks-kslegislature",
  "ky-lrc",
  "la-legis",
  "ma-malegislature-bills",
  "md-mgaleg",
  "me-legislature",
  "mn-revisor",
  "mo-legislature",
  "ms-billstatus",
  "mt-legmt",
  "nc-ncleg",
  "nd-legis",
  "ne-legislature",
  "nh-gencourt",
  "nj-njleg-bills",
  "nm-nmlegis",
  "nv-nelis",
  "ny-nysenate",
  "oh-solar",
  "pa-palegis",
  "pr-sutra",
  "sc-statehouse",
  "tx-tlo",
  "va-lis",
  "wi-legis",
  "wv-wvlegis",
  "dc-council",
];

/** Whether an adapter reads a legislature's bills, actions, or hearings (`LEGISLATURE_FEEDS`). */
export function isLegislatureFeed(adapter: string | null | undefined): boolean {
  return !!adapter && LEGISLATURE_FEEDS.includes(adapter);
}

type Read = { adapter: string | null; asOf: Date | string | null };

/**
 * The read a bill figure cites: the newest read of a legislature feed among `sources`, else the
 * newest read of any of them. A legislature's sources also hold its roster and the census, which
 * run more often than some bill feeds, so "newest of all" named the roster on a bill count
 * (decision 0393).
 */
export function newestBillRead<T extends Read>(sources: readonly T[]): T | null {
  const timed = sources.filter((x) => x.asOf);
  const newest = (list: T[]) =>
    [...list].sort((a, b) => new Date(b.asOf!).getTime() - new Date(a.asOf!).getTime())[0] ?? null;
  return newest(timed.filter((x) => isLegislatureFeed(x.adapter))) ?? newest(timed);
}

/** The text source a bill page cites: Congress's for a federal bill, else the legislature's. */
export function billTextAdapter(abbr: string | null | undefined): string {
  return abbr?.toLowerCase() === "us" ? "bill-text-us" : "bill-text";
}

/** The summary source a bill page cites: Congress's text on govinfo for a federal bill (K-344). */
export function billSummaryAdapter(abbr: string | null | undefined): string {
  return abbr?.toLowerCase() === "us" ? "bill-summary-us" : "bill-summary";
}

/** The body a bill page names: "Congress" for a federal bill, else "the Legislature". */
export function legislatureNoun(abbr: string | null | undefined): string {
  return abbr?.toLowerCase() === "us" ? "Congress" : "the Legislature";
}

/** A phrase with its first letter capitalized, for a source name that starts a sentence or cell. */
export function capitalizeFirst(s: string): string {
  return s.charAt(0).toUpperCase() + s.slice(1);
}

/** "…-hearings" and "…-hearings-backfill" read the same source's hearing schedule (K-605). */
const HEARINGS_SUFFIX = /^(.+)-hearings(?:-backfill)?$/;

/** The publisher host in a code's home_url, or "" when the row has no readable address. */
function homeHost(homeUrl: string): string {
  try {
    return new URL(homeUrl).host;
  } catch {
    return "";
  }
}

/**
 * A state code's source, named from its row in CODES (which loadCodes fills): the code's own name
 * and the host it is read from, so a lobbyist sees "the New Jersey Statutes site
 * (lis.njleg.state.nj.us)" and never a raw adapter id (K-672).
 */
function codeSourceName(adapter: string): string | null {
  for (const code of Object.values(CODES)) {
    if (code.source !== adapter) continue;
    const host = homeHost(code.homeUrl);
    return host ? `the ${code.name} site (${host})` : `the ${code.name} site`;
  }
  return null;
}

export function sourceName(adapter: string | null | undefined): string {
  if (!adapter) return "source not recorded";
  const named = ADAPTERS[adapter];
  if (named) return named;
  // A state's hearing feed names its source, with the hearings said plainly (finding F16).
  const hearings = HEARINGS_SUFFIX.exec(adapter);
  if (hearings) {
    const base = ADAPTERS[hearings[1]!];
    if (base) return `${base} hearing schedules`;
  }
  const code = codeSourceName(adapter);
  if (code) return code;
  return BULK_TEXT.test(adapter) ? "the bulk bill text files on the Legislature's website" : adapter;
}

/**
 * One source on a panel's source line: "As of Nov 3, 2026, 4:05 PM PST, from govinfo", or, when
 * no finished run of that source is on record, "From govinfo, last read time not recorded". Rows
 * that name no source at all say so: "Source and read time not recorded".
 */
export function sourcePhrase(
  adapter: string | null | undefined,
  asOf: Date | string | null | undefined,
  timeZone?: string,
): string {
  if (!adapter) return asOf ? `As of ${formatAsOf(asOf, timeZone)}, source not recorded` : "Source and read time not recorded";
  const name = sourceName(adapter);
  return asOf ? `As of ${formatAsOf(asOf, timeZone)}, from ${name}` : `From ${name}, last read time not recorded`;
}

/** A source past its freshness target, with its own newest successful read (null: none on record). */
export type BehindSource = { adapter: string; lastSuccess: string | Date | null };

/**
 * The behind sources that a line actually cites: a source the panel does not read, such as the
 * governor's order list on a bill count, never marks the panel not current (UI test F-26).
 */
export function behindAmong(
  behind: readonly BehindSource[] | null | undefined,
  cited: readonly { adapter: string | null }[],
): BehindSource[] {
  const keys = new Set(cited.map((c) => c.adapter).filter((a): a is string => !!a));
  return (behind ?? []).filter((b) => keys.has(b.adapter));
}

/** A read's time for sorting, newest first; a source with no read time sorts last. */
const readTime = (at: Date | string | null | undefined): number => (at ? new Date(at).getTime() : 0);

/**
 * Each source once with its newest read time, newest first: the rows of a source line that cites
 * several sources (K-404, decision 0462). Rows can come in any order (Neon N-01).
 */
export function distinctReads(sources: readonly Read[]): Read[] {
  const seen = new Map<string, Date | string | null>();
  for (const s of sources) {
    const key = s.adapter ?? "";
    const had = seen.get(key);
    if (!seen.has(key) || (s.asOf && (!had || readTime(s.asOf) > readTime(had)))) seen.set(key, s.asOf);
  }
  return [...seen]
    .map(([adapter, asOf]) => ({ adapter: adapter || null, asOf }))
    .sort((a, b) => readTime(b.asOf) - readTime(a.asOf));
}

/**
 * One row of a source list, the source first and then its time: "Open States, as of Nov 3, 2026,
 * 4:05 PM PST" (K-404). The words are sourcePhrase's, in the other order.
 */
export function sourceListPhrase(
  adapter: string | null | undefined,
  asOf: Date | string | null | undefined,
  timeZone?: string,
): string {
  // "The Ohio Legislature's website" starts a line; a name's own case stays ("govinfo").
  const named = adapter ? sourceName(adapter) : "Source not recorded";
  const name = named.startsWith("the ") ? capitalizeFirst(named) : named;
  return asOf ? `${name}, as of ${formatAsOf(asOf, timeZone)}` : `${name}, last read time not recorded`;
}

/**
 * The span of read times across several sources, oldest to newest, for a caption that covers
 * them all, never one source alone: "As of Nov 30, 2026, 4:00 AM PST to Dec 2, 2026, 11:46 PM
 * PST, from 43 sources" (K-404). Null when no source has a read time.
 */
export function readSpanPhrase(sources: readonly Read[], timeZone?: string): string | null {
  const reads = distinctReads(sources);
  const timed = reads.filter((r) => r.asOf);
  if (timed.length === 0) return null;
  const newest = formatAsOf(timed[0]!.asOf, timeZone);
  const oldest = formatAsOf(timed.at(-1)!.asOf, timeZone);
  const when = newest === oldest ? newest : `${oldest} to ${newest}`;
  return `As of ${when}, from ${reads.length} sources`;
}
