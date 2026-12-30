// What a question may carry about the page it is asked on (K-1027 review, decision 0898).
//
// One rule everywhere: nothing from a workspace page reaches a model unless the About line for that
// very page is on screen when the question is sent. The line is the drawer's own state (`shown`),
// set from the page's markup after a navigation; at the moment of sending the page is read again
// (`current`) and the two must agree, address and subject, or the question goes without the page.
// A public page with no subject keeps decision 0750's plain page address.
import { pageSubject, type PageSubject } from "./suggestion";

export type PageContext = { page: string | null; subject: PageSubject | null };
export const NO_PAGE: PageContext = { page: null, subject: null };

/** A workspace's own pages: lists, notes, clients, drafts. Private to its members. */
export function isPrivatePath(pathname: string): boolean {
  return pathname === "/w" || pathname.startsWith("/w/") || pathname.startsWith("/account") || pathname.startsWith("/assistant");
}

/** The address a question may name: a private page's query (filters, search words) never goes. */
export function addressOf(pathname: string, search: string): string {
  return isPrivatePath(pathname) ? pathname : `${pathname}${search}`;
}

export function samePage(a: PageSubject | null, b: PageSubject | null): boolean {
  return a === b || (!!a && !!b && a.type === b.type && a.id === b.id && a.title === b.title);
}

/** The page as it is now: its address and the subject its markup names. */
export type PageReading = { path: string; address: string; subject: PageSubject | null };

export function readPage(doc: Document, loc: { pathname: string; search: string }): PageReading {
  return { path: loc.pathname, address: addressOf(loc.pathname, loc.search), subject: pageSubject(doc, loc.pathname) };
}

/**
 * The context a question carries. `shown` is what the About line says (null when no line is drawn),
 * with the address it was read for; `removed` is the reader's Leave this page out.
 */
export function sendContext(input: {
  shown: { address: string | null; subject: PageSubject | null };
  removed: boolean;
  current: PageReading;
}): PageContext {
  const { shown, removed, current } = input;
  if (removed) return NO_PAGE;
  // The line is on screen for this very page, and the page still says the same thing.
  if (shown.subject && current.subject && shown.address === current.address && samePage(shown.subject, current.subject)) {
    return { page: current.address, subject: current.subject };
  }
  // A public page that has no subject sends its address, as before; a private one sends nothing.
  if (!isPrivatePath(current.path) && !current.subject && !shown.subject && shown.address === current.address) {
    return { page: current.address, subject: null };
  }
  return NO_PAGE;
}

/** What the page's heading looked like when it was read, to tell a new page from the last one's markup. */
export type HeadingMark = { path: string; heading: Element | null; text: string | null; idValue: string | null };

export function headingMark(doc: Document, path: string): HeadingMark {
  const heading = doc.querySelector("main h1, h1");
  return {
    path,
    heading,
    text: heading?.textContent ?? null,
    idValue: doc.querySelector("[data-subject-id]")?.getAttribute?.("data-subject-id") ?? null,
  };
}

/**
 * True while the address has moved on but the markup is still the last page's: the same heading
 * element with the same words and the same subject id. A subject read then belongs to the old page.
 */
export function staleHeading(before: HeadingMark | null, now: HeadingMark): boolean {
  if (!before || before.path === now.path || !now.heading) return false;
  return before.heading === now.heading && before.text === now.text && before.idValue === now.idValue;
}
