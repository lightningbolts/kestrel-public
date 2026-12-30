// A legislature's dashboard (spec section 7, "Public dashboards"): every state, D.C., territory,
// and Congress (K-51). The page reads the panels the dashboard job precomputes (AGENTS.md rule 25)
// and runs no heavy query. A legislature with nothing loaded yet says so.
import { placeName } from "@/lib/congress";
import { Fragment } from "react";
import Link from "next/link";
import type { Metadata } from "next";
import { perRequest } from "@/lib/requestCache";
import { notFound, redirect } from "next/navigation";
import * as route from "@/lib/route";
import { sharedRead } from "@/lib/cache";
import { knownLegislature } from "@/lib/data/known";
import { DashboardLede, noPartyReason, PANEL_COMPONENTS } from "@/components/DashboardPanels";
import { dashboard, isScope, legislatureNames } from "@/lib/data/dashboards";
import { legislatureLabel } from "@/lib/data/bill-filters";
import { hasOrders } from "@/lib/data/orders";
import { LegislatureSwitch } from "@/components/LegislatureSwitch";
import { BillTypeSwitch } from "@/components/BillTypeSwitch";
import { billTypeOptions, factsBillTypes, readBillType, type BillTypeGroup } from "@/lib/map/billTypes";
import { one } from "@/lib/page";
import { PageShell } from "@/components/PageShell";
import { ShareButton } from "@/lib/workspace-slots/client";
import { AskAiSection } from "@/lib/workspace-slots/server";
import { dashboardMount } from "@/lib/workspace-slots/server";
import { newestAsOf } from "@/lib/workspace-slots/server";
import { PANEL_TITLES } from "@/lib/dashboardFormat";
import { TopicBox } from "@/components/topics/TopicBox";

export const dynamic = "force-dynamic";

/** One read of the dashboard per request, counted for one bill-type group (K-453); "All" keeps its
 * key from before. */
const loadCached = perRequest((scope: string, type: BillTypeGroup) =>
  sharedRead(type === "all" ? ["dashboard", scope] : ["dashboard", scope, type], (client) => dashboard(client, scope, type)),
);
// Always two arguments, so the title's read and the page's share one cache entry.
const load = (scope: string, type: BillTypeGroup = "all") => loadCached(scope, type);


export async function generateMetadata({
  params,
  searchParams,
}: {
  params: Promise<{ scope: string }>;
  searchParams?: Promise<Record<string, string | string[] | undefined>>;
}): Promise<Metadata> {
  const { scope } = await params;
  const d = isScope(scope) && (await knownLegislature(scope)) ? await load(scope, readBillType((await searchParams)?.type)) : null;
  return d ? { title: d.title, description: `Bills, party makeup, committees, and roll calls for ${d.title}.` } : { title: "Dashboard not found" };
}

export default route.public(async function DashboardPage({
  params,
  searchParams,
}: {
  params: Promise<{ scope: string }>;
  searchParams?: Promise<Record<string, string | string[] | undefined>>;
}) {
  const { scope } = await params;
  // A legislature Kestrel covers, before any read or key (K-413).
  if (!isScope(scope) || !(await knownLegislature(scope))) notFound();
  // The Legislature menu submits ?state= to this page; the dashboard of the one picked is its own
  // address, so the page sends the reader there (works with scripts off, decision 0067).
  const sp = (await searchParams) ?? {};
  const picked = (one(sp.state) ?? "").toLowerCase();
  // The bill type, a hidden field of the Legislature menu, carries to the legislature picked (K-453).
  const type = readBillType(sp.type);
  if (picked && picked !== scope && (await knownLegislature(picked))) {
    if (type !== "all") redirect(`/dashboards/${picked}?type=${type}`);
    redirect(`/dashboards/${picked}`);
  }
  const keep = { type: type === "all" ? undefined : type };
  const [d, all, orders] = await Promise.all([
    load(scope, type),
    // Only the names, for the menu and the place name: not every legislature's panels (K-325).
    sharedRead(["legislature-names"], (client) => legislatureNames(client)),
    sharedRead(["has-orders", scope], (client) => hasOrders(client, scope)),
  ]);
  if (!d) notFound();
  const choices = [...(all.congress ? [all.congress] : []), ...[...all.states].sort((a, b) => a.name.localeCompare(b.name))].map((l) => ({
    abbr: l.abbr,
    label: legislatureLabel(l),
  }));
  const place = placeName(all.states.find((l) => l.abbr === scope) ?? { abbr: scope }, d.title);
  const noParty = noPartyReason(d.panels.find((p) => p.name === "makeup")?.panel ?? null);
  const session = d.panels.find((p) => p.panel?.sessionName)?.panel?.sessionName ?? null;
  const panelOf = (name: string) => d.panels.find((p) => p.name === name)?.panel ?? null;
  const typeOptions = billTypeOptions(factsBillTypes(panelOf("summary")?.facts), type);
  const typeQuery = type === "all" ? "" : `?type=${type}`;
  // Ask AI about the dashboard (K-728): the scope and current bill type name the subject, and the
  // panels the page draws are the parts "Explain one panel" offers. Each part carries its own
  // computed time, so a saved answer is not called stale by a newer panel than it read. The district
  // map is not drawn as a panel here, so it is not offered as one; it still sets the page's as-of.
  const aiParts = d.panels
    .filter((p) => p.panel !== null && p.name !== "district_map")
    .map(({ name, panel }) => ({ value: name, label: PANEL_TITLES[name], asOf: panel!.computedAt.toISOString() }));
  const aiAsOf = newestAsOf(...d.panels.map((p) => p.panel?.computedAt ?? null));
  const aiTimeZone = d.panels.find((p) => p.panel !== null)?.panel?.timeZone;
  // Reserve the part picker's sixth field only when the address asks for the part task, so the
  // reserve and the chunk that replaces it have the same height (K-728, finding 7).
  const askedPartTask = aiParts.length > 0 && (one(sp.ai) ?? "").split(".")[0] === "dashboard_panel";
  return (
    <PageShell
      crumbs={
        <>
          <Link href="/">Kestrel</Link> / <Link href="/dashboards">Dashboards</Link> / {d.title}
        </>
      }
      title={d.title}
      meta={session ? <span data-label="">{session}</span> : "No session loaded yet"}
      below={<DashboardLede summary={panelOf("summary")} makeup={panelOf("makeup")} chambers={d.chambers} />}
      actions={
        <>
          {choices.length > 1 ? (
            <LegislatureSwitch action={`/dashboards/${scope}`} current={scope} legislatures={choices} hidden={keep} />
          ) : null}
          {d.loaded ? <BillTypeSwitch action={`/dashboards/${scope}`} current={type} options={typeOptions} /> : null}
          <ShareButton
            target={{
              type: "dashboard",
              id: scope,
              url: `/dashboards/${scope}${typeQuery}`,
              title: d.title,
              jurisdiction: place,
            }}
          />
        </>
      }
    >
      {/* The State board (K-378, decision 0449): each section on the page's width, every other one on
          a white band. */}
      <nav className="jump-links" aria-label="Dashboard sections">
        {d.panels.map(({ name }) => name === "district_map" ? null : (
          <a key={name} href={`#panel-${name}`}>{PANEL_TITLES[name]}</a>
        ))}
        <a href="#district-maps">District maps</a>
        <a href="#orders">Executive orders</a>
      </nav>
      <div className="dash dash-bands" data-dashboard="">
      {d.loaded ? null : (
        <p className="empty box" data-not-loaded="">
          Bills and members for {d.title} are not loaded yet. <Link href="/dashboards">View all dashboards</Link>.
        </p>
      )}
      {(() => {
        const firstPanel = d.panels.find((p) => p.name !== "district_map")?.name;
        return d.panels.map(({ name, panel }) => {
          if (name === "district_map") return null;
          const Panel = PANEL_COMPONENTS[name];
          return (
            <Fragment key={name}>
              <Panel panel={panel} chambers={d.chambers} scope={scope} noParty={noParty} billType={type} />
              {name === firstPanel ? <TopicBox state={scope} /> : null}
            </Fragment>
          );
        });
      })()}
      <section className="section">
        <div className="section-head k-head">
          <h2 id="district-maps">District maps</h2>
        </div>
        {d.maps.length === 0 ? (
          <p className="empty box">No district maps have been drawn yet.</p>
        ) : (
          <ul className="link-list k-links">
            {d.maps.map((m) => (
              <li key={m.key}>
                <Link className="k-quiet" href={`/dashboards/districts/${m.key}${typeQuery}`}>
                  {m.name}
                </Link>
              </li>
            ))}
          </ul>
        )}
      </section>
      <section className="section">
        <div className="section-head k-head">
          <h2 id="orders">Executive orders</h2>
        </div>
        {/* Only Congress and Washington load orders today; the link goes only where there are some (K-322). */}
        {orders ? (
          <p>
            <Link href={`/executive-orders?j=${scope}`}>
              Executive orders signed by {scope === "us" ? "the President" : scope === "dc" ? "the Mayor" : "the Governor"}
            </Link>
            , with status and full text.
          </p>
        ) : (
          // C-12, by Neon (Gemini), applied verbatim.
          <p className="empty box" data-no-orders="">
            Kestrel does not load executive orders for {place} yet.
          </p>
        )}
      </section>
      {/* The last band: adding it after every existing band keeps the alternating colours of
          "District maps" and "Executive orders" as they were (decision 0706). */}
      <AskAiSection
        subject={dashboardMount(scope, type, aiAsOf, aiParts)}
        reservePart={askedPartTask}
        timeZone={aiTimeZone}
      />
      </div>
    </PageShell>
  );
});
