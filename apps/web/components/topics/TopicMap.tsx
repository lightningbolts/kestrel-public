// The topic comparison's bill map (K-951, K-1070): each state shaded by the bills matching the current
// filters, on the dashboards' MapLibre map. Each state opens its panel; Congress sits above the map.
// The home page's tile grid stands in only where the map cannot be drawn.
import Link from "next/link";
import { legislatureName } from "@/lib/congress";
import { formatCount } from "@/lib/format";
import { quartileBins } from "@/lib/map/modes";
import { STATE_TILES } from "@/lib/stateTiles";
import { statePanelHref, type TopicAddress } from "@/lib/topics/address";
import { COPY } from "@/lib/topics/copy";
import { tilesUrl } from "@/lib/map/tiles";
import { TopicStatesMap } from "@/components/topics/TopicStatesMap";
import "./topics.css";

export type TopicMapRow = {
  abbr: string;
  name: string;
  kind: string;
  total: number;
};

export function TopicMap({
  rows,
  totalBills,
  addr,
}: {
  rows: TopicMapRow[];
  /** Bills matching every filter, across all legislatures; fewer than 20 draws no map. */
  totalBills: number;
  addr: TopicAddress;
}) {
  if (totalBills < 20) return <p className="empty box">{COPY.few_bills}</p>;
  const byAbbr = new Map(rows.map((r) => [r.abbr, r]));
  // Scale only the states drawn on the map; Congress sits above it and would otherwise skew the top bucket.
  const stateOnly = STATE_TILES.flatMap(([abbr]) => {
    const r = byAbbr.get(abbr);
    return r ? [r] : [];
  });
  // A legislature with no matching bills keeps a plain tile, so the lightest shade means some.
  const bins = quartileBins(stateOnly.map((r) => r.total).filter((n) => n > 0)).map((b, i) =>
    i === 0 ? { ...b, lo: Math.max(1, b.lo) } : b,
  );
  const anyZero = stateOnly.some((r) => r.total === 0);
  const shade = (v: number) => {
    if (v === 0 || bins.length === 0) return null;
    return (bins.find((b) => v <= b.hi) ?? bins.at(-1)!).cls;
  };
  const congress = byAbbr.get("us");
  const nameOf = (r: TopicMapRow) => legislatureName(r);
  const billsLabel = (r: TopicMapRow) =>
    `${formatCount(r.total)} ${r.total === 1 ? "bill" : "bills"}`;
  const tileName = (r: TopicMapRow) => `${nameOf(r)}: ${billsLabel(r)}`;
  const grid = (
    <>
      {/* The key comes before the shades it explains (K-1063). */}
      {bins.length > 0 ? (
        <div className="tile-legend">
          <ul>
            {anyZero ? (
              <li>
                <i className="swatch topic-tile-none" aria-hidden="true" />0
              </li>
            ) : null}
            {bins.map((b) => (
              <li key={b.cls}>
                <i className={`swatch tile-${b.cls}`} aria-hidden="true" />
                {b.lo === b.hi
                  ? formatCount(b.hi)
                  : `${formatCount(b.lo)} to ${formatCount(b.hi)}`}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
      <ul className="tilegrid" aria-label={COPY.map_title} data-tilegrid="">
        {STATE_TILES.map(([abbr, col, row]) => {
          const r = byAbbr.get(abbr);
          // Grid placement comes from the layout data, the one inline style allowed.
          const place = { gridColumn: col + 1, gridRow: row + 1 };
          if (!r) {
            return <li key={abbr} style={place} className="tile-off" aria-hidden="true" />;
          }
          const cls = shade(r.total);
          const label = tileName(r);
          return (
            <li key={abbr} style={place} data-abbr={abbr} data-edge={col < 2 ? "start" : col > 7 ? "end" : undefined}>
              <Link
                href={statePanelHref(addr, abbr)}
                className={cls ? `tile-${cls}` : undefined}
                aria-label={label}
                data-tip={label}
              >
                {abbr.toUpperCase()}
                <small>{formatCount(r.total)}</small>
              </Link>
            </li>
          );
        })}
      </ul>
    </>
  );
  return (
    <figure className="topic-map">
      {congress ? (
        <p className="home-map-congress">
          <Link href={statePanelHref(addr, "us")}>
            {`${nameOf(congress)}: ${billsLabel(congress)}`}
          </Link>
        </p>
      ) : null}
      <TopicStatesMap
        tilesUrl={tilesUrl()}
        title="Matching bills"
        label={COPY.map_title}
        states={STATE_TILES.flatMap(([abbr]) => {
          const r = byAbbr.get(abbr);
          return r ? [{ abbr, name: nameOf(r), value: billsLabel(r), shade: shade(r.total) ?? "none", href: statePanelHref(addr, abbr) }] : [];
        })}
        keys={[
          ...(anyZero ? [{ key: "0", label: "0", swatch: "tile-empty" }] : []),
          ...bins.map((b) => ({ key: b.cls, swatch: `map-${b.cls}`, label: b.lo === b.hi ? formatCount(b.hi) : `${formatCount(b.lo)} to ${formatCount(b.hi)}` })),
        ]}
        fallback={grid}
      />
    </figure>
  );
}
