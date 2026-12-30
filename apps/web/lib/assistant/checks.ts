// Checks on an assistant answer (K-735, decision 0718). They flag and never edit. Links must be
// Kestrel pages a tool returned this turn; any other link is listed. Numbers must appear somewhere
// in this turn's tool results, using the K-725 check's own number reading (numbersIn), so a model
// cannot state a count it did not read. The Aye/Nay rule is the bill checks' too.
import { rollCallLabel } from "./votes";
import { numbersIn } from "@/lib/ai/checks";

export type AssistantChecks = {
  subject?: import("./onDevice/followup").ChatSubject;
  ok: boolean;
  nonEmpty: boolean;
  links: { checked: number; unverified: string[]; labels?: Record<string, string> };
  numbers: { checked: number; missing: string[] };
  voteWords: boolean;
};

/** Only the named record supplies its label. This never changes which links pass checking. */
export function rememberLabel(labels: Record<string, string>, name: string, value: unknown) {
  if (!value || typeof value !== "object") return;
  const row = value as Record<string, unknown>;
  for (const key of ["people", "committees", "members", "votes", "bills", "roll_calls", "candidates", "hearings", "upcoming", "past", "items"]) {
    const children = row[key];
    if (Array.isArray(children)) for (const child of children) rememberLabel(labels, key, child);
  }
  if (row.committee && typeof row.committee === "object") rememberLabel(labels, "committee", row.committee);
  const href = row.url ?? row.source;
  if (typeof href === "string") {
    const label = row.vote_id || href.includes("/votes/") ? [row.bill_identifier ?? row.identifier, row.label || rollCallLabel(row)].filter(Boolean).join(" — ")
      : row.name || [row.identifier, row.short_title || row.title].filter(Boolean).join(" — ");
    if (typeof label === "string" && label) labels[href] = label;
  }
  if (typeof row.bill_url === "string" && (row.bill_identifier || row.identifier)) {
    labels[row.bill_url] ??= [row.bill_identifier ?? row.identifier, row.bill_title].filter(Boolean).join(" — ");
  }
  if (name === "get_vote" && Array.isArray(row.roll_calls)) {
    if (typeof row.source === "string") labels[row.source] = [row.identifier, row.title].filter(Boolean).join(", ");
    for (const call of row.roll_calls) {
      if (call.source && call.label) labels[call.source] = call.label.replace(/: \d+ (Aye|Nay).*$/, "");
    }
    return;
  }
  if (name === "get_vote" && typeof href === "string") {
    const title = rollCallLabel(row).replace(/: \d+ (Aye|Nay).*$/, "");
    if (title) labels[href] = title;
  }
}

/** A markdown link's target, or a bare web address outside a link. */
const MARKDOWN_LINK = /\[[^\]]*\]\(\s*<?([^)\s>]+)>?\s*\)/g;
const BARE_URL = /(?<![(\[])\bhttps?:\/\/[^\s<>"')\]]+/g;
const RELATIVE_LINK = /\[[^\]]*\]\(\s*(<)?(\/[^)\s>]*)/g;
const BARE_RELATIVE = /(?<![\w:/])\/(?!\/)[a-z0-9][\w-]*(?:\/[^\s<>'")\]]*)?/gi;

function originOf(origin: string): string {
  return origin.replace(/\/+$/, "");
}

/** The links in an answer, as the page addresses a reader could follow. */
export function linksIn(body: string, origin: string): string[] {
  const seen = new Set<string>();
  for (const m of body.matchAll(MARKDOWN_LINK)) if (m[1] && !m[1].startsWith("#")) seen.add(m[1]);
  for (const m of body.matchAll(RELATIVE_LINK)) if (m[2] && !m[2].startsWith("//")) seen.add(`${originOf(origin)}${m[2]}`);
  for (const m of body.matchAll(BARE_URL)) seen.add(m[0].replace(/[.,;:]+$/, ""));
  for (const m of body.matchAll(BARE_RELATIVE)) seen.add(`${originOf(origin)}${m[0].replace(/[.,;:]+$/, "")}`);
  return [...seen];
}

/** One address without a trailing slash, so "/bills/1/" and "/bills/1" are one page. */
function normal(url: string): string {
  return url.replace(/\/+$/, "");
}

/**
 * What the checks find in `body`, written from the tool results of this turn. `allowed` holds the
 * addresses those results returned; a link not in it, or not on Kestrel's origin, is listed.
 */
export function checkAssistantAnswer(body: string, source: string, allowed: Iterable<string>, origin: string): AssistantChecks {
  const base = originOf(origin);
  const known = new Set([...allowed].map(normal));
  const links = linksIn(body, origin);
  const unverified = links.filter((link) => {
    const absolute = link.startsWith("/") ? `${base}${link}` : link;
    return !absolute.startsWith(`${base}/`) || !known.has(normal(absolute));
  });
  // A link's own address is not a claim about a record: strip links before reading numbers, so a
  // bill page's year or id in a URL is not flagged as a made-up number.
  const prose = body.replace(MARKDOWN_LINK, " ").replace(RELATIVE_LINK, " ").replace(BARE_URL, " ");
  const claims = numbersIn(prose.replace(/^\s*\d+[.)]\s/gm, " "));
  const numbers = numbersIn(source);
  const missing = [...claims].filter((n) => !numbers.has(n));
  const nonEmpty = body.trim().length > 0;
  const voteWords = /\b(yea|yeas|yes vote|yes votes|no vote|no votes)\b/i.test(body);
  return {
    ok: nonEmpty && unverified.length === 0 && missing.length === 0 && !voteWords,
    nonEmpty,
    links: { checked: links.length, unverified },
    numbers: { checked: claims.size, missing: missing.slice(0, 20) },
    voteWords,
  };
}

/** Check against every URL first. Keep only the subject, citations and named records for display and saving. */
export function answerSources(answer: string, checks: AssistantChecks, urls: Set<string>, labels: Record<string, string>, origin: string) {
  const subject = checks.subject;
  const known = [...urls].filter(url => url.startsWith(origin + "/"));
  const primary = subject && known.find(url => url.endsWith("/" + subject.id)
    || subject.type === "committee" && url.includes("committee=" + subject.id)
    || subject.type === "bill" && labels[url]?.split(" — ")[0] === subject.title && url.includes("/bills/"));
  if (primary && subject) labels[primary] ??= subject.title;
  const cited = linksIn(answer, origin).map(url => url.startsWith("/") ? origin + url : url).filter(url => urls.has(url));
  const words = (s: string) => " " + s.toLowerCase().replace(/[^\p{L}\d]+/gu, " ") + " ";
  const prose = words(answer);
  const named = known.filter(url => {
    const label = labels[url];
    if (!label) return false;
    // A bill number alone doesn't name every roll call on that bill.
    const titles = url.includes("/votes/") ? [label] : label.split(" — ");
    return titles.some(title => title && prose.includes(words(title)));
  });
  const sources = [...new Set([...(primary ? [primary] : []), ...cited, ...named])];
  const shown = Object.entries(labels).filter(([url]) => sources.includes(url));
  if (shown.length) checks.links.labels = Object.fromEntries(shown);
  return sources;
}
