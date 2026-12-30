// The drawer's first suggestion (K-737, plan 3.4): on a bill, person, committee, vote, dashboard, or
// map page it offers "Ask about <the page's subject>". It reads only what the page already shows, so
// opening the drawer never asks the server for anything (AGENTS.md rule 25).
import { ASK_COPY, fill } from "./copy";

/** The heading is shortened so one suggestion stays one line in a small sheet. */
const MAX_SUBJECT = 72;

/** A real entity id, as every page that loaded one renders on its main element (K-797). */
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function clean(value: string | null | undefined): string | null {
  const text = value?.replace(/\s+/g, " ").trim() ?? "";
  if (!text || /not found/i.test(text)) return null;
  return text.length > MAX_SUBJECT ? `${text.slice(0, MAX_SUBJECT - 1).trimEnd()}...` : text;
}

/** The subject a page already shows: its kind, its own path id, and its cleaned title (K-796). */
export type PageSubject = { type: string; id: string; title: string };

/** A path pattern, its page kind, and how to read the identifier out of the path it matched. */
type KindRule = readonly [RegExp, string, (match: RegExpMatchArray) => string];

const KINDS: ReadonlyArray<KindRule> = [
  [/^\/bills\/([^/?#]+)\/([^/?#]+)\/([^/?#]+)/, "bill", (match) => `${match[1]}/${match[2]}/${match[3]}`],
  [/^\/w\/[^/]+\/bills\/([^/?#]+)/, "bill", (match) => match[1]!],
  [/^\/people\/([^/?#]+)/, "person", (match) => match[1]!],
  [/^\/w\/[^/]+\/people\/([^/?#]+)/, "person", (match) => match[1]!],
  [/^\/committees\/([^/?#]+)/, "committee", (match) => match[1]!],
  [/^\/votes\/([^/?#]+)/, "vote", (match) => match[1]!],
  [/^\/w\/[^/]+\/votes\/([^/?#]+)/, "vote", (match) => match[1]!],
  // The dashboard's own id is everything after /dashboards, such as "wa" or "districts/wa".
  [/^\/dashboards(?:\/([^?#]*))?$/, "dashboard", (match) => match[1] ?? ""],
  [/^\/w\/[^/]+\/lists\/([^/?#]+)/, "list", (match) => match[1]!],
  [/^\/law\/([^/?#]+)\/([^/?#]+)/, "law", (match) => `${match[1]}/${match[2]}`],
];

/** The page kind a path names, or null when the page has no subject to ask about. */
export function pageKind(pathname: string): string | null {
  return kindRule(pathname)?.[1] ?? null;
}

function kindRule(pathname: string): KindRule | null {
  for (const entry of KINDS) if (entry[0].test(pathname)) return entry;
  return null;
}

/**
 * The page's own subject, read from what the page already draws: its heading and, for a bill, its
 * bill number. The id is the entity's real id when the page rendered one (K-797), else the path's
 * own identifier, so nothing is fetched (AGENTS.md rule 25).
 */
export function pageSubject(doc: Document, pathname: string): PageSubject | null {
  const entry = kindRule(pathname);
  if (!entry) return null;
  const match = entry[0].exec(pathname);
  if (!match) return null;
  const pathId = entry[2](match);
  if (!pathId) return null;
  const shownId = doc.querySelector("[data-subject-id]")?.getAttribute?.("data-subject-id") ?? null;
  const id = shownId && UUID.test(shownId) ? shownId : pathId;
  const heading = doc.querySelector("main h1, h1")?.textContent ?? null;
  const billNumber =
    entry[1] === "bill"
      ? doc.querySelector("main .head .eyebrow .bill-no, .head .eyebrow .bill-no")?.textContent ?? null
      : null;
  const title = entry[1] === "bill" ? clean(billNumber) ?? clean(heading) : clean(heading);
  return title ? { type: entry[1], id, title } : null;
}

/**
 * "Ask about HB 1000" from the page's own heading and bill number. For a bill the number is the
 * subject, because the heading is the long title; elsewhere the heading is.
 */
export function suggestionFor(pathname: string, heading: string | null, billNumber?: string | null): string | null {
  const kind = pageKind(pathname);
  if (!kind) return null;
  const subject = kind === "bill" ? clean(billNumber) ?? clean(heading) : clean(heading);
  return subject ? fill(ASK_COPY.suggestion, { subject }) : null;
}

/** The heading and bill number already drawn on the page, as the drawer reads them on first open. */
export function suggestionFromDocument(doc: Document, pathname: string): string | null {
  const heading = doc.querySelector("main h1, h1")?.textContent ?? null;
  const billNumber = doc.querySelector("main .head .eyebrow .bill-no, .head .eyebrow .bill-no")?.textContent ?? null;
  return suggestionFor(pathname, heading, billNumber);
}
