// Paging for the long tables of the organization and lobbyist pages (K-972, decision 0869). The
// page reads one shared entry, so every table's rows are already here: each table takes one page of
// them, chosen by its own address parameter (?filings=2), and draws the shared Pager under it.
// Another table's page stays in every link, so paging one table never resets another, and a link
// goes back to its own table (#filings). A page past the end shows the last page.
import { Pager } from "@/components/Pager";
import { rangeSummary, slicePage, withQuery } from "@/lib/paging";
import { pageParam } from "@/lib/params";

export type PageSearch = Record<string, string | string[] | undefined>;

/** One table's slice of `rows`, from the address parameter `key`. */
export function pageOf<T>(rows: T[], sp: PageSearch, key: string, size = 25) {
  return slicePage(rows, pageParam(sp[key]), size);
}

/** The shared Pager for one table: "Filings 26 to 30 of 30." and the links, keeping the other tables' pages. */
export function LobbyPager({
  path,
  sp,
  keys,
  param,
  anchor,
  noun,
  slice,
  total,
}: {
  path: string;
  sp: PageSearch;
  /** Every paging parameter on the page, so a link keeps the others. */
  keys: readonly string[];
  param: string;
  anchor: string;
  noun: { one: string; many: string };
  slice: ReturnType<typeof pageOf>;
  total: number;
}) {
  const current: Record<string, string | undefined> = {};
  for (const k of keys) {
    const page = pageParam(sp[k]);
    if (k !== param && page > 1) current[k] = String(page);
  }
  const at = (n: number) => `${withQuery(path, current, { [param]: n > 1 ? String(n) : null })}#${anchor}`;
  const summary = rangeSummary(noun, slice.first, slice.rows.length, total);
  return (
    <Pager
      // Each pager names its table, so a screen reader's list of landmarks tells them apart.
      label={`${noun.many}, pages`}
      // One page has no links to move by, so it is a line of text, not a navigation landmark.
      landmark={slice.pages > 1}
      summary={summary}
      firstHref={slice.pages > 1 ? (slice.page > 1 ? at(1) : null) : undefined}
      prevHref={slice.pages > 1 ? (slice.page > 1 ? at(slice.page - 1) : null) : undefined}
      nextHref={slice.pages > 1 ? (slice.page < slice.pages ? at(slice.page + 1) : null) : undefined}
    />
  );
}
