// The vote page's District map view: the tile map with its side figures (spec section 15,
// design spec section 5). A chamber with no tile layout shows only the map's one empty-state
// line, never "0 districts" figures that would read as a result (decision 0292).
//
// With the vote's id, the districts' real shapes are drawn above the tiles with MapLibre GL
// (K-226, decision 0305); the tile grid stays under them as the keyboard path, and it is the
// whole view with no WebGL or no tiles.
import { DistrictMap } from "@/components/DistrictMap";
import { VoteShapeMap } from "@/components/map/VoteShapeMap";
import { tilesUrl } from "@/lib/map/tiles";
import { mapFigures, type ColorMode, type MapUnit, type Seat, type Tile } from "@/lib/seats";

export function DistrictMapPanel({
  tiles,
  seats,
  mode,
  label,
  shapeMap,
  split,
  unit,
  voteId,
  tilesBase,
}: {
  /** The roll call, to draw its districts' shapes; none draws the tiles alone. */
  voteId?: string;
  tiles: Tile[];
  seats: Seat[];
  mode: ColorMode;
  label: string;
  shapeMap: string | null;
  split: { district: string }[];
  unit: MapUnit;
  /** The tiles' base URL as the server read it, for a panel drawn in the browser (K-326). */
  tilesBase?: string | null;
}) {
  const grid = <TileGrid tiles={tiles} seats={seats} mode={mode} label={label} shapeMap={shapeMap} split={split} unit={unit} />;
  if (!voteId) return grid;
  return (
    <VoteShapeMap voteId={voteId} tilesUrl={tilesBase === undefined ? tilesUrl() : tilesBase} mode={mode} label={label}>
      {grid}
    </VoteShapeMap>
  );
}

function TileGrid({
  tiles,
  seats,
  mode,
  label,
  shapeMap,
  split,
  unit,
}: {
  tiles: Tile[];
  seats: Seat[];
  mode: ColorMode;
  label: string;
  shapeMap: string | null;
  split: { district: string }[];
  unit: MapUnit;
}) {
  const map = <DistrictMap tiles={tiles} seats={seats} mode={mode} label={label} shapeMap={shapeMap} unit={unit} />;
  if (tiles.length === 0) return map;
  const f = mapFigures(unit, seats, split);
  return (
    <div className="aside-layout tight">
      {map}
      <div data-map-figures="">
        <p>
          <strong className="num">{f.withAye}</strong> {f.ayeLabel}
        </p>
        <p>
          <strong className="num">{f.split.length}</strong> {f.splitLabel(f.split.length)}
          {f.split.length > 0 ? `: ${f.split.join(", ")}` : ""}
        </p>
        <p className="note">
          {unit === "state"
            ? "State tiles: one per state, split between its two senators."
            : "District tiles: Census TIGER/Line district points, placed by script."}
        </p>
      </div>
    </div>
  );
}
