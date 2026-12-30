// The public dashboards index (spec section 7): the national map of every legislature (States) and
// of every district (Districts), a sortable table of every legislature with every figure, and the
// district maps by state. Reads only the panels the dashboard job precomputes (AGENTS.md rule 25).
// The map draws in the browser from our own tiles; the table carries every figure without it.
// docs/decisions/0061-legislature-dashboards.md, docs/decisions/0082-maplibre-map.md
import Link from "next/link";
import * as route from "@/lib/route";
import { sharedRead } from "@/lib/cache";
import { allMaps, legislatures, type Legislature, type MapEntry } from "@/lib/data/dashboards";
import { loadLawHub } from "@/lib/data/lawHub";
import { lawCounts } from "@/lib/data/lawCounts";
import { PageShell } from "@/components/PageShell";
import { PhoneRows } from "@/components/PhoneRows";
import { later } from "@/lib/phoneRows";
import { AskAiSection } from "@/lib/workspace-slots/server";
import { nationalMount } from "@/lib/workspace-slots/server";
import { KestrelMap } from "@/components/map/KestrelMap";
import { isSortKey, sortLegislatures, type SortKey } from "@/components/NationalMap";
import { LegislatureTable } from "@/components/LegislatureTables";
import { TopicBox } from "@/components/topics/TopicBox";
import { formatCount, formatDate, formatDateTime } from "@/lib/format";
import { one } from "@/lib/page";
import { withQuery } from "@/lib/paging";
import { LAYERS } from "@/lib/map/modes";
import { initialState } from "@/lib/map/state";
import { billTypeOptions } from "@/lib/map/billTypes";
import { tilesUrl } from "@/lib/map/tiles";
import { mapStates, type MapLegislature } from "@/lib/map/mapStates";

export const dynamic = "force-dynamic";

export const metadata = { title: "Dashboards" };

type SP = Record<string, string | string[] | undefined>;

/** The district maps of each state, by layer, for the table under the Districts view. */
function mapsByState(maps: MapEntry[], names: Map<string, string>): { abbr: string; name: string; maps: MapEntry[] }[] {
  const out = new Map<string, { abbr: string; name: string; maps: MapEntry[] }>();
  for (const m of maps) {
    const row = out.get(m.abbr) ?? { abbr: m.abbr, name: names.get(m.abbr) ?? m.abbr.toUpperCase(), maps: [] };
    row.maps.push(m);
    out.set(m.abbr, row);
  }
  return [...out.values()].sort((a, b) => a.name.localeCompare(b.name));
}

export default route.public(async function DashboardsPage({ searchParams }: { searchParams?: Promise<SP> } = {}) {
  const sp = (await searchParams) ?? {};
  const initial = initialState(sp);
  const sort: SortKey = isSortKey(one(sp.sort)) ? (one(sp.sort) as SortKey) : "name";
  const dir = one(sp.dir) === "desc" ? "desc" : one(sp.dir) === "asc" ? "asc" : sort === "name" ? "asc" : "desc";
  // Every bill figure counts the bill-type group the address asks for (K-453); "All" keeps its key.
  const type = initial.type;
  const [{ states, congress }, maps, hub, law] = await Promise.all([
    sharedRead(type === "all" ? ["legislatures"] : ["legislatures", type], (client) => legislatures(client, type)),
    sharedRead(["maps"], (client) => allMaps(client)),
    sharedRead(["law", "hub-v3"], (client) => loadLawHub(client)),
    // The law layers (K-594, decision 0622): one read of the counts the dashboards job keeps, so
    // the page counts no orders, hearings, or code (rule 25). A database without the table yet
    // draws the map without them, not an error.
    sharedRead(["law", "counts-v1"], (client) => lawCounts(client)).catch(() => ({})),
  ]);
  const lawCounted = Object.values(law)
    .map((l) => l.countedAt)
    .filter((d): d is string => Boolean(d))
    .sort((a, b) => b.localeCompare(a))[0];
  const counted = [congress, ...states]
    .map((l) => l?.computedAt)
    .filter((d): d is Date => Boolean(d))
    .map((d) => new Date(d))
    .sort((a, b) => b.getTime() - a.getTime())[0];
  // The tables' rows are the map's objects plus the two fields only the tables read, so their
  // figures, chambers, and sources are the same objects and React sends them once (K-415, decision
  // 0473). Congress is a table row only; the map draws the states.
  const shown = mapStates(states, law);
  const row = (m: MapLegislature, l: Legislature) => ({ ...m, kind: l.kind, sessionName: l.sessionName });
  const rows = [
    ...(congress ? [row(mapStates([congress], law)[0]!, congress)] : []),
    ...sortLegislatures(shown.map((m, i) => row(m, states[i]!)), sort, dir),
  ];
  const typeQuery = type === "all" ? "" : `?type=${type}`;
  const query = `view=${initial.view}&mode=${initial.mode}${type === "all" ? "" : `&type=${type}`}`;
  // Five key columns by default, the rest under one link that works without scripts (audit
  // 2026-12-06, finding 24).
  const more = one(sp.columns) === "more";
  const tableQuery = `${query}${more ? "&columns=more" : ""}`;
  const columnsHref = withQuery(
    "/dashboards",
    {
      view: initial.view,
      mode: initial.mode,
      type: type === "all" ? undefined : type,
      sort: sort === "name" ? undefined : sort,
      dir,
      columns: more ? "more" : undefined,
    },
    { columns: more ? null : "more" },
  );
  const mapStateRows = mapsByState(maps, new Map(states.map((l) => [l.abbr, l.name])));
  // The menu offers the finer kinds any legislature has.
  const billTypes = billTypeOptions([congress, ...states].flatMap((l) => l?.billTypes ?? []), type);
  return (
    <PageShell
      crumbs="Kestrel / Dashboards"
      title="Dashboards"
      meta="Counts from the bills, members, and roll calls Kestrel stores. A legislature whose bills are not loaded yet says so."
    >
      {/* The dashboards' look, from the State board (K-378, decision 0449). */}
      <div className="dash">
      <TopicBox />
      <section className="section panel" data-panel="national" aria-labelledby="national-map">
        <div className="section-head k-head">
          <h2 id="national-map">State legislatures and districts</h2>
        </div>
        <nav className="jump-links" aria-label="Noncontiguous legislatures">
          {["ak", "hi", "pr"].map((abbr) => {
            const state = shown.find((s) => s.abbr === abbr);
            return state && <Link key={abbr} prefetch={false} href={`/dashboards/${abbr}${typeQuery}`}>{state.name}</Link>;
          })}
        </nav>
        <KestrelMap tilesUrl={tilesUrl()} initial={initial} states={shown} billTypes={billTypes} askAi />
        <h3 id="legislature-table">Every legislature</h3>
        <div className={more ? "dash-table-more" : "dash-table-five"}>
          <LegislatureTable rows={rows} sort={sort} dir={dir} query={tableQuery} billType={type} />
        </div>
        <p className="note">
          <Link className="k-quiet" href={columnsHref} data-hold-nav="">
            {more ? "Fewer columns" : "More columns"}
          </Link>
        </p>
        <p className="source" data-source="">
          Each row shows a legislature&apos;s source and as-of time. When a source is behind, &quot;Not current&quot; names
          that source and its own last read time.
          {counted ? ` Counted ${formatDateTime(counted)}.` : " Not counted yet."}
          {lawCounted ? ` Executive orders, hearings, and code counted ${formatDateTime(lawCounted)}.` : " Executive orders, hearings, and code are not counted yet."}
        </p>
      </section>
      {/* Ask AI about the national dashboard (K-728); a chosen state's slider range or a district
          in the map's side panel switches this panel's subject in place. */}
      <AskAiSection subject={nationalMount(counted ? counted.toISOString() : null)} />
      <section className="section">
        <div className="section-head k-head">
          <h2 id="district-layers">District maps</h2>
        </div>
        {maps.length === 0 ? (
          <p className="empty box">No district maps have been drawn yet.</p>
        ) : (
          <PhoneRows total={mapStateRows.length} noun="states">
            <div className="box scroll-x">
              <table className="t" data-district-maps="">
                <caption className="sr-only">Each state&apos;s district maps. Each map lists every district with its figures.</caption>
                <thead>
                  <tr>
                    <th scope="col">State</th>
                    <th scope="col">{LAYERS.congress.label}</th>
                    <th scope="col">{LAYERS.upper.label}</th>
                    <th scope="col">{LAYERS.lower.label}</th>
                  </tr>
                </thead>
                <tbody>
                  {mapStateRows.map((s, i) => (
                    <tr key={s.abbr} {...later(i)}>
                      <td data-label="">{s.name}</td>
                      {(["congress", "upper", "lower"] as const).map((layer) => {
                        const m = s.maps.find((x) => (layer === "congress" ? x.layer === "congress" : x.layer === layer || x.layer === "unicameral"));
                        return <td key={layer}>{m ? <Link href={`/dashboards/districts/${m.key}${typeQuery}`} prefetch={false}>{m.name}</Link> : <span className="muted">None</span>}</td>;
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </PhoneRows>
        )}
      </section>
      <section className="section" aria-labelledby="dash-other-law">
        <div className="section-head">
          <h2 id="dash-other-law">Beyond legislation</h2>
          <p className="source">
            Executive orders, committee hearings, and codified statutes tracked alongside bills.
          </p>
        </div>
        <div className="law-hub-grid">
          <Link href="/executive-orders" className="law-hub-card">
            <div className="law-hub-kicker">Executive action</div>
            <h3 className="law-hub-title">Executive orders</h3>
            <dl className="law-hub-stats">
              <div>
                <dt>Orders stored</dt>
                <dd>{formatCount(hub.orders.total)}</dd>
              </div>
              <div>
                <dt>Jurisdictions</dt>
                <dd>{formatCount(hub.orders.jurisdictions)}</dd>
              </div>
              <div>
                <dt>Latest signed</dt>
                <dd>{hub.orders.latestSignedOn ? formatDate(hub.orders.latestSignedOn) : "—"}</dd>
              </div>
            </dl>
          </Link>
          <Link href="/hearings" className="law-hub-card">
            <div className="law-hub-kicker">Committees</div>
            <h3 className="law-hub-title">Hearings</h3>
            <dl className="law-hub-stats">
              <div>
                <dt>Upcoming</dt>
                <dd>{formatCount(hub.hearings.upcoming)}</dd>
              </div>
              <div>
                <dt>Past</dt>
                <dd>{formatCount(hub.hearings.past)}</dd>
              </div>
              <div>
                <dt>Jurisdictions</dt>
                <dd>{formatCount(hub.hearings.jurisdictions)}</dd>
              </div>
            </dl>
          </Link>
          <Link href="/law" className="law-hub-card">
            <div className="law-hub-kicker">Codified law</div>
            <h3 className="law-hub-title">Statutes &amp; codes</h3>
            <dl className="law-hub-stats">
              <div>
                <dt>Codes</dt>
                <dd>{formatCount(hub.codes.length)}</dd>
              </div>
              <div>
                <dt>Sections</dt>
                <dd>{formatCount(hub.codes.reduce((s, c) => s + c.sections, 0))}</dd>
              </div>
            </dl>
          </Link>
        </div>
      </section>
      </div>
    </PageShell>
  );
});
