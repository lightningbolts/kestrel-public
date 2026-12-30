// A district map (spec section 7, "District map"): the current districts of one chamber on the
// dashboards map, shaded by party, bills sponsored, a legislator score, or district shape. The
// table below the map carries every number, each a link to the bills or members behind it, so it
// alone covers the map. docs/decisions/0082-maplibre-map.md
import type { Metadata } from "next";
import Link from "next/link";
import { perRequest } from "@/lib/requestCache";
import { placeLabel } from "@/lib/congress";
import { notFound } from "next/navigation";
import * as route from "@/lib/route";
import { sharedRead } from "@/lib/cache";
import { PanelSource } from "@/components/Dashboard";
import { DistrictTable, UnplacedMembersNote } from "@/components/DistrictTable";
import { LiveSegmented } from "@/components/QueryLink";
import { PageShell } from "@/components/PageShell";
import { ShareButton } from "@/lib/workspace-slots/client";
import { SeatBar } from "@/components/SeatBar";
import { AskAiSection } from "@/lib/workspace-slots/server";
import { districtMapMount } from "@/lib/workspace-slots/server";
import { KestrelMap } from "@/components/map/KestrelMap";
import { districtMap } from "@/lib/data/dashboards";
import { initialState } from "@/lib/map/state";
import { billTypeOptions, factsBillTypes, readBillType, type BillTypeGroup } from "@/lib/map/billTypes";
import { tilesUrl } from "@/lib/map/tiles";

export const dynamic = "force-dynamic";

/** The map choices a chamber link carries to the next chamber's map. */
const DISTRICT_KEEP = ["overlay", "score", "range", "type"] as const;

/** One read of the map's shared entry per request, for the tab title and the page (decision 0414),
 * counted for one bill-type group (K-453); "All" keeps its key. */
const readMapCached = perRequest((map: string, type: BillTypeGroup) =>
  sharedRead(type === "all" ? ["district-map", map] : ["district-map", map, type], (client) => districtMap(client, map, type)),
);
// Always two arguments, so the title's read and the page's share one cache entry.
const readMap = (map: string, type: BillTypeGroup = "all") => readMapCached(map, type);

/** The sitting voting members of a chamber, and how many have no district on file (finding 3). */
const readUnplaced = perRequest((chamberId: string) =>
  sharedRead(["district-unplaced", chamberId], async (client) => {
    const { rows } = await client.query<{ unplaced: number; total: number }>(
      `select count(*) filter (where r.district_id is null)::int as unplaced,
              count(*)::int as total
         from core.person_roles r
        where r.chamber_id = $1 and r.end_date is null and r.voting`,
      [chamberId],
    );
    return rows[0] ?? { unplaced: 0, total: 0 };
  }),
);

/** The map's own name as the tab title ("Washington House districts"), read through the same cache as the page. */
export async function generateMetadata({
  params,
  searchParams,
}: {
  params: Promise<{ map: string }>;
  searchParams?: Promise<Record<string, string | string[] | undefined>>;
}): Promise<Metadata> {
  const { map } = await params;
  if (!/^[a-z0-9-]{1,40}$/.test(map)) return { title: "District map not found" };
  const m = await readMap(map, readBillType((await searchParams)?.type));
  return { title: m ? m.name : "District map not found" };
}

export default route.public(async function DistrictMapPage({
  params,
  searchParams,
}: {
  params: Promise<{ map: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const { map } = await params;
  if (!/^[a-z0-9-]{1,40}$/.test(map)) notFound();
  const sp = await searchParams;
  const type = readBillType(sp.type);
  const m = await readMap(map, type);
  if (!m) notFound();
  const unplaced = await readUnplaced(m.chamberId);
  const initial = { ...initialState(sp), view: "districts" as const, layer: m.layer };
  const billTypes = billTypeOptions(factsBillTypes(m.panel?.facts), type);
  const panel = m.panel;
  const seats = (panel?.figures ?? []).filter((f) => f.measure === "seats");
  const dashboardHref = m.chamberId.startsWith("us-") ? "/dashboards/us" : `/dashboards/${m.abbr}`;
  const typeHref = (href: string) => (type === "all" ? href : `${href}?type=${type}`);
  const keep = new URLSearchParams();
  if (initial.overlay !== "party") keep.set("overlay", initial.overlay);
  if (initial.overlay === "score") keep.set("score", initial.score);
  if (initial.overlay === "score" && initial.range) keep.set("range", initial.range);
  if (type !== "all") keep.set("type", type);
  const q = keep.size ? `?${keep}` : "";
  return (
    <PageShell
      crumbs={
        <>
          <Link href="/">Kestrel</Link> / <Link href="/dashboards">Dashboards</Link> /{" "}
          <Link href={typeHref(dashboardHref)}>{placeLabel(m.chamberId.startsWith("us-") ? { abbr: "us" } : { abbr: m.abbr })}</Link> / District
          map
        </>
      }
      title={m.name}
      meta="Districts in effect today, from the Census Bureau's TIGER/Line outlines."
      actions={
        <ShareButton
          target={{
            type: "district_map",
            id: m.key,
            url: `/dashboards/districts/${m.key}${q}`,
            title: m.name,
            jurisdiction: placeLabel(m.chamberId.startsWith("us-") ? { abbr: "us" } : { abbr: m.abbr }),
          }}
        />
      }
    >
      {/* The dashboards' look, from the State board (K-378, decision 0449). */}
      <div className="dash">
      <section className="panel" data-panel="district_map" aria-labelledby="panel-district_map">
        <div className="section-head k-head">
          <h2 id="panel-district_map">District map</h2>
          {m.siblings.length > 1 ? (
            // The map writes overlay, score, and range into the address on the client, so each
            // chamber link reads them from there; without scripts it is the server's link.
            <LiveSegmented
              label="Chamber"
              keep={DISTRICT_KEEP}
              current={m.key}
              options={m.siblings.map((s) => ({
                value: s.key,
                label: s.chamberId.startsWith("us-") ? "U.S. House" : s.name.split(", ").pop()!,
                href: `/dashboards/districts/${s.key}${q}`,
              }))}
            />
          ) : null}
        </div>
        <KestrelMap
          key={m.key}
          tilesUrl={tilesUrl()}
          initial={initial}
          billTypes={billTypes}
          askAi
          district={{ key: m.key, name: m.name, chamberId: m.chamberId, layer: m.layer, bbox: m.bbox, data: m.data }}
        />
        <UnplacedMembersNote
          count={unplaced.unplaced}
          total={unplaced.total}
          floterial={m.abbr === "nh" && m.layer === "lower"}
        />
        {seats.length > 0 ? (
          <div className="note" data-seats="">
            <SeatBar seats={seats} label={`${m.name}: seats by party`} />
          </div>
        ) : null}
        {/* The same district objects as the map's, so React sends them once (K-415, decision 0473). */}
        <DistrictTable name={m.name} districts={m.data.districts} />
        <PanelSource panel={panel} />
      </section>
      {/* Ask AI about this map (K-728); a district's side panel switches the panel to that one
          district in place, without moving the map or its legend. */}
      <AskAiSection
        subject={districtMapMount(m.key, m.panel?.computedAt.toISOString() ?? null)}
        timeZone={m.panel?.timeZone}
      />
      </div>
    </PageShell>
  );
});
