// A folder's toolbar (design spec section 7): the view switch and the chamber, sort, and density
// controls (the Timeline's zoom is in the chart, K-467), each with its name above it (K-382, the Workspace boards). The menus are a GET
// form, so the choice lives in the address and survives a reload or a shared link. The toolbar is a
// NavArea (K-405): a change loads in a transition and dims the folder below until it arrives.
// Share, with up to three member initials, and Export sit in the page head beside the title
// (FolderShare).
import Form from "next/form";
import Link from "next/link";
import type { Workspace } from "@/lib/db";
import {
  DENSITIES,
  DENSITY_LABELS,
  FOLDER_VIEWS,
  densityOf,
  filterParams,
  isFiltered,
  MAX_FOLDER_SEARCH,
  POSITION_FILTER_OPTIONS,
  REVIEW_FILTER_OPTIONS,
  SORT_OPTIONS,
  VIEW_LABELS,
  folderParams,
  type FolderQuery,
  type FolderView,
} from "@/lib/folderView";
import { withQuery } from "@/lib/paging";
import { MenuSelect, type MenuOption } from "./MenuSelect";
import { NavArea } from "./NavArea";
import { Segmented } from "./Segmented";

export type Sharer = { userId?: string; name: string | null; email: string; avatarUrl?: string | null };

/** How many distinct circle tones the share row has (styles/workspace.css, `.initials [data-tone]`). */
export const SHARE_TONES = 3;

/**
 * The first three members, one circle each, never one person twice, each with its own tone (K-441).
 * The tone comes from the member's id, and moves to the next free one when an earlier circle has it,
 * so two people with the same initials ("KC" and "KC") never look the same.
 */
export function shareCircles(sharers: Sharer[]): { key: string; label: string; text: string; tone: number; avatarUrl?: string | null }[] {
  const seen = new Set<string>();
  const out: { key: string; label: string; text: string; tone: number; avatarUrl?: string | null }[] = [];
  for (const p of sharers) {
    const key = p.userId ?? p.email.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    let tone = [...key].reduce((h, c) => (h * 31 + c.charCodeAt(0)) >>> 0, 7) % SHARE_TONES;
    while (out.some((c) => c.tone === tone)) tone = (tone + 1) % SHARE_TONES;
    out.push({ key, label: p.name?.trim() || p.email, text: initials(p), tone, avatarUrl: p.avatarUrl ?? null });
    if (out.length === SHARE_TONES) break;
  }
  return out;
}

/** The same initials the members table shows (settings page). */
export function initials(p: Sharer): string {
  const src = p.name?.trim() || p.email;
  return src
    .split(/[\s@.]+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((w) => w[0]!.toUpperCase())
    .join("");
}

/** Hidden fields that carry the given query values through a GET form. */
function Kept({ values, skip = [] }: { values: Record<string, string | undefined>; skip?: string[] }) {
  return (
    <>
      {Object.entries(values).map(([k, v]) => (v && !skip.includes(k) ? <input key={k} type="hidden" name={k} value={v} /> : null))}
    </>
  );
}

/**
 * The folder's filters (K-916, decision 0817): a search for words or a bill number, then Position,
 * Owner, Review, and Client menus. A GET form, so it works without scripts (the Find button
 * submits it) and every choice lives in the address; the SQL applies them before paging. The
 * view, chamber, order, and density ride along as hidden fields.
 */
function FolderFilters({
  base,
  query,
  params,
  filters,
}: {
  base: string;
  query: FolderQuery;
  params: Record<string, string | undefined>;
  filters: { owners: MenuOption[] | null; clients: MenuOption[] };
}) {
  const filtered = isFiltered(query);
  const on = [query.pos, query.assignee, query.review, query.client].filter(Boolean).length;
  const clear = withQuery(base, params, { q: null, pos: null, assignee: null, review: null, client: null, page: null });
  return (
    <div className="folder-tools-row folder-filters">
      <Form action={base} scroll={false} data-keep-scroll="" className="menu-form" role="search" aria-label="Filter bills">
        <Kept values={params} skip={["q", "pos", "assignee", "review", "client"]} />
        <div className="tool">
          <label className="sr-only" htmlFor="folder-q">
            Find a bill
          </label>
          {/* The field and its button wrap as one unit (K-927). */}
          <div className="find-field">
            <input
              key={`q:${query.q ?? ""}`}
              id="folder-q"
              name="q"
              type="search"
              defaultValue={query.q ?? ""}
              maxLength={MAX_FOLDER_SEARCH}
              placeholder="Bill or title"
            />
            <button className="btn" type="submit">
              Find
            </button>
          </div>
        </div>
        {/* Four menus few readers use on every visit (K-1063, decision 0927): closed until asked for,
            open while one of them is on. The fields post either way. */}
        <details className="more-filters" open={on > 0} key={`f:${on > 0}`}>
          <summary className="btn">{on > 0 ? `Filters (${on})` : "Filters"}</summary>
          <div className="more-filters-row">
            <div className="tool">
              <span className="label-inline">Position</span>
              <MenuSelect name="pos" label="Position" defaultValue={query.pos ?? ""} submitOnChange options={POSITION_FILTER_OPTIONS} />
            </div>
            {filters.owners ? (
              <div className="tool">
                <span className="label-inline">Owner</span>
                <MenuSelect name="assignee" label="Owner" defaultValue={query.assignee ?? ""} submitOnChange options={filters.owners} />
              </div>
            ) : null}
            <div className="tool">
              <span className="label-inline">Review</span>
              <MenuSelect name="review" label="Review" defaultValue={query.review ?? ""} submitOnChange options={REVIEW_FILTER_OPTIONS} />
            </div>
            {filters.clients.length > 0 ? (
              <div className="tool">
                <span className="label-inline">Client</span>
                <MenuSelect
                  name="client"
                  label="Client"
                  defaultValue={query.client ?? ""}
                  submitOnChange
                  options={[{ value: "", label: "Every client" }, ...filters.clients]}
                />
              </div>
            ) : null}
          </div>
        </details>
        {filtered ? (
          <Link href={clear} scroll={false} data-keep-scroll="" className="clear-filters">
            Clear filters
          </Link>
        ) : null}
      </Form>
    </div>
  );
}

export function FolderToolbar({
  query,
  base,
  defaultView,
  chambers,
  count = 0,
  filters = null,
}: {
  /** The folder's path. */
  base: string;
  query: FolderQuery;
  defaultView: FolderView;
  /** The chamber menu; one entry ("All chambers") hides the menu. */
  chambers: MenuOption[];
  /** The bills the view shows, after the chamber menu: it sets the default density. */
  count?: number;
  /**
   * The filter row (K-916): the Owner menu's people (null hides it) and the Client menu's
   * clients (none hides it). Left out, the folder has no filter row.
   */
  filters?: { owners: MenuOption[] | null; clients: MenuOption[] } | null;
}) {
  const params = folderParams(query, defaultView);
  const dense = query.view === "board" || query.view === "timeline";
  const density = densityOf(query, count);
  return (
    <NavArea className="folder-tools">
      <div className="tool">
        <span className="label-inline">View</span>
        <Segmented
          label="View"
          current={query.view}
          scroll={false}
          options={FOLDER_VIEWS.map((v) => ({
            value: v,
            label: VIEW_LABELS[v],
            href: withQuery(base, params, { view: v === defaultView ? null : v }),
          }))}
        />
      </div>
      {/* K-946: Density follows the view switch, so on a tablet the top row holds View and Density
          and the second holds Chamber and Sort, never Density alone. */}
      {dense ? (
        <div className="tool">
          <span className="label-inline">Density</span>
          <Segmented
            label="Density"
            current={density}
            scroll={false}
            options={DENSITIES.map((d) => ({ value: d, label: DENSITY_LABELS[d], href: withQuery(base, params, { density: d }) }))}
          />
        </div>
      ) : null}
      {chambers.length > 1 || query.view !== "activity" ? (
        <Form action={base} scroll={false} data-keep-scroll="" className="menu-form">
          {params.view ? <input type="hidden" name="view" value={params.view} /> : null}
          {chambers.length > 1 ? (
            <div className="tool">
              <span className="label-inline">Chamber</span>
              <MenuSelect name="chamber" label="Chamber" defaultValue={query.chamber ?? ""} submitOnChange options={chambers} />
            </div>
          ) : null}
          {query.view === "activity" ? null : (
            <div className="tool">
              {/* Named on screen, so "Latest action" reads as the order, not a column (K-198). */}
              <span className="label-inline">Sort by</span>
              <MenuSelect name="sort" label="Sort by" defaultValue={query.sort} submitOnChange options={SORT_OPTIONS} />
            </div>
          )}
          {/* With the activity view the sort is newest first by definition; keep a chosen order for the other views. */}
          {query.view === "activity" && params.sort ? <input type="hidden" name="sort" value={params.sort} /> : null}
          {params.density ? <input type="hidden" name="density" value={params.density} /> : null}
          {/* The filters stay as they are when the chamber or order changes (K-916). */}
          <Kept values={filterParams(query)} />
          <noscript>
            <button className="btn" type="submit">
              Show
            </button>
          </noscript>
        </Form>
      ) : null}
      {filters ? <FolderFilters base={base} query={query} params={params} filters={filters} /> : null}
    </NavArea>
  );
}

/**
 * Share, with the first three members as initials, and Export, for the page head's actions. A
 * client guest sees neither, so the page passes nothing to the head for a guest.
 */
export function FolderShare({ ws, sharers }: { ws: Workspace; sharers: Sharer[] }) {
  if (ws.role === "guest") return null;
  const shown = shareCircles(sharers);
  const names = shown.map((p) => p.label).join(", ");
  return (
    <>
      <Link className="btn" href={`/w/${ws.slug}/settings`}>
        Share
        {shown.length > 0 ? (
          <span className="initials" role="img" aria-label={`Shared with ${names}`}>
            {shown.map((p) => (
              <span key={p.key} aria-hidden="true" title={p.label} data-tone={p.tone}>
                {p.avatarUrl ? (
                  // eslint-disable-next-line @next/next/no-img-element
                  <img src={p.avatarUrl} alt="" referrerPolicy="no-referrer" />
                ) : (
                  p.text
                )}
              </span>
            ))}
          </span>
        ) : null}
      </Link>
      {ws.canEdit ? (
        <Link className="btn" href={`/w/${ws.slug}/reports`}>
          Export
        </Link>
      ) : null}
    </>
  );
}
