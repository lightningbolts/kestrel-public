// The Statutes page's address (K-1232, decision 1000). Pure: no database, no React.
import { uuidCursor, rowNumber, withQuery } from "@/lib/paging";
import { MAX_QUERY, normalizeQuery } from "@/lib/search";

export const STATUTES_PATH = "/statutes";

export type StatutesFilters = {
  /** A legislature's abbreviation, or null for all of them. */
  state: string | null;
  /** A session of that legislature, by its identifier. */
  session: string | null;
  q: string;
  /** The bill the page of the list starts after, and the number of its first row. */
  after: string | null;
  start: number;
};

type Search = Record<string, string | string[] | undefined>;
const first = (v: string | string[] | undefined) => (Array.isArray(v) ? v[0] : v) ?? "";

export function parseStatutesFilters(sp: Search): StatutesFilters {
  const abbr = first(sp.state).trim().toLowerCase();
  const state = /^[a-z]{2}$/.test(abbr) ? abbr : null;
  const session = first(sp.session).trim();
  const after = uuidCursor(sp.after);
  return {
    state,
    // A session belongs to one legislature.
    session: state && session && session.length <= 40 ? session : null,
    q: normalizeQuery(first(sp.q)).slice(0, MAX_QUERY),
    after,
    start: after ? rowNumber(sp.n) : 1,
  };
}

/** An address with these choices, always from the list's first page. */
export function statutesHref(f: Pick<StatutesFilters, "state" | "session" | "q">, page: { after: string; n: number } | null = null): string {
  return withQuery(
    STATUTES_PATH,
    { state: f.state ?? undefined, session: f.session ?? undefined, q: f.q || undefined },
    { after: page?.after ?? null, n: page ? String(page.n) : null },
  );
}
