// The district map: equal tiles placed roughly where each district sits (spec section 15). A
// multi-member district's tile is split into one part per seat, or, past DOT_MIN_SEATS seats, holds
// a cluster of dots. Every seat is focusable and labeled, vacancies included. When the chamber has
// a true-shape map on the dashboards, a link under the tiles opens it. On the U.S. Senate a tile
// is a state, split between its two senators (decision 0292).
import Link from "next/link";
import { districtLabel } from "@/lib/chambers";
import { partySuffix } from "@/lib/party";
import {
  DOT_MIN_SEATS,
  dotLayout,
  groupOf,
  mapSeats,
  seatData,
  seatHref,
  tileKey,
  type ColorMode,
  type MapUnit,
  type Seat,
  type Tile,
} from "@/lib/seats";
import { SeatKeys } from "./SeatKeys";

// Grid units: one tile is U wide.
const U = 100;
const GAP = 10;
const HEAD = 32;

export function DistrictMap({
  tiles,
  seats,
  mode,
  label,
  shapeMap = null,
  unit = "district",
}: {
  tiles: Tile[];
  seats: Seat[];
  mode: ColorMode;
  label: string;
  /** The chamber's `ml.district_maps` key, when the dashboards draw its true shapes. */
  shapeMap?: string | null;
  /** What a tile stands for: a district, or a state on the U.S. Senate. */
  unit?: MapUnit;
}) {
  if (tiles.length === 0) {
    // The true-shape map is built apart from the tile layout, so it can exist without one.
    return shapeMap ? (
      <p className="note" data-shape-map="">
        No tile layout has been loaded for this chamber yet.{" "}
        <Link href={`/dashboards/districts/${shapeMap}`}>See the districts&apos; true shapes</Link>.
      </p>
    ) : (
      <p className="note">No tile layout has been loaded for this chamber yet, so there is no district map.</p>
    );
  }
  const cols = Math.max(...tiles.map((t) => t.col)) + 1;
  const rows = Math.max(...tiles.map((t) => t.row)) + 1;
  const parts = mapSeats(tiles, seats);
  const onMap = new Set(tiles.map((t) => t.district));
  const placed = new Set(seats.filter((s) => onMap.has(tileKey(s) ?? "")).map((s) => s.key));
  const unplaced = seats.filter((s) => !placed.has(s.key));
  return (
    <div className="district-map">
      <SeatKeys label={label}>
        <svg viewBox={`${-GAP} ${-GAP} ${cols * U + GAP} ${rows * U + GAP}`} role="presentation" className="map-svg">
          {tiles.map((t) => (
            <text key={`l-${t.district}`} x={t.col * U + 6} y={t.row * U + HEAD - 8} className="tile-code">
              {t.district}
            </text>
          ))}
          {parts.map((p) => {
            const dots = p.parts > DOT_MIN_SEATS;
            const w = (U - GAP) / p.parts;
            const x = p.col * U + p.part * w;
            const y = p.row * U + HEAD;
            const h = U - GAP - HEAD;
            const s = p.seat;
            const place = unit === "state" ? p.district : districtLabel(null, p.district);
            const vacant = `${place}${p.parts > 1 ? `, seat ${p.part + 1}` : ""}: no member recorded`;
            const data = s ? seatData(s) : { "data-seat": "" as const, "aria-label": vacant, "data-who": vacant };
            const text = data["aria-label"];
            const g = s ? groupOf(s, mode) : null;
            const paper = !s || s.onCommittee === false;
            const shared = {
              ...data,
              tabIndex: 0,
              role: s && seatHref(s) ? "link" : "img",
              fill: paper ? "var(--surface)" : g!.fill,
              stroke:
                s && s.brokeWithParty && s.position !== null
                  ? "var(--ink)"
                  : paper
                    ? "var(--line-strong)"
                    : (g!.stroke ?? "none"),
            };
            if (dots) {
              const d = dotLayout(p.parts, p.part, p.col * U, y, U - GAP, h);
              return (
                <circle
                  key={`${p.district}-${p.part}`}
                  {...shared}
                  data-dot=""
                  cx={d.cx}
                  cy={d.cy}
                  r={d.r}
                  strokeWidth={s && s.brokeWithParty ? 3 : 1.5}
                  strokeDasharray={s ? undefined : "3 2"}
                >
                  <title>{text}</title>
                </circle>
              );
            }
            return (
              <rect
                key={`${p.district}-${p.part}`}
                {...shared}
                x={x + 1}
                y={y}
                width={w - 2}
                height={h}
                strokeWidth={s && s.brokeWithParty ? 6 : 2.5}
                strokeDasharray={s ? undefined : "6 4"}
              >
                <title>{text}</title>
              </rect>
            );
          })}
        </svg>
      </SeatKeys>
      {unplaced.length > 0 ? (
        <p className="note">
          Not on the map (no {unit} tile): {unplaced.map((s) => `${s.name} (${partySuffix(s.party, s.district)})`).join(", ")}.
        </p>
      ) : null}
      {shapeMap ? (
        <p className="note" data-shape-map="">
          Tiles are equal in size. <Link href={`/dashboards/districts/${shapeMap}`}>See the districts&apos; true shapes</Link>.
        </p>
      ) : null}
    </div>
  );
}
