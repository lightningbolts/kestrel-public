// What the national map draws for each legislature (K-325, decision 0398): the dashboards index
// passes every legislature to the map in the browser, so it sends only the fields the map and its
// state panel read. The tables under the map take the same figure, chamber, and source objects
// (K-415, decision 0473): React sends an object it has already sent as a reference, so they go to
// the browser once.
import type { Figure, Legislature, LegislatureChamber, SummaryMeasure } from "@/lib/data/dashboards";
import type { MapLaw, MapWs } from "@/lib/map/law";

/** A figure as the map shows it: its link (id), and its value with its format (measure). */
export type MapFigure = Pick<Figure, "id" | "measure" | "value">;

/** A seat count also names its party (grp), for the seat bar's colors and words. */
export type MapSeats = MapFigure & Pick<Figure, "grp">;

/** A summary figure carries the bills behind it, and the rising topic its name (label). */
export type MapSummary = MapFigure & { bills: number; label?: string };

export type MapChamber = Omit<LegislatureChamber, "seats"> & { seats: MapSeats[] };

export type MapLegislature = Pick<
  Legislature,
  "abbr" | "name" | "sources" | "timeZone" | "notCurrent" | "reasons" | "makeup" | "senators"
> & {
  sessionName?: string | null;
  figures: Partial<Record<SummaryMeasure, MapSummary>>;
  chambers: MapChamber[];
  representation: Partial<Record<"lower" | "upper" | "unicameral", MapFigure>>;
  /** Executive orders, hearings, and code (K-594, ml.law_counts); none until the job counts them. */
  law?: MapLaw;
  /** On a workspace map, the workspace's own figures for the state (K-594). */
  ws?: MapWs;
};

const fig = ({ id, measure, value }: Figure): MapFigure => ({ id, measure, value });

function mapRecord<K extends string, F extends Figure, T>(rec: Partial<Record<K, F>>, f: (x: F) => T): Partial<Record<K, T>> {
  const out: Partial<Record<K, T>> = {};
  for (const [k, v] of Object.entries(rec) as [K, F | undefined][]) if (v) out[k] = f(v);
  return out;
}

/** The map's copy of each legislature: the same figures, without the fields it never reads, and
 * its law counts (K-594) when the page read them. */
export function mapStates(states: Legislature[], law: Record<string, MapLaw> = {}): MapLegislature[] {
  return states.map((l) => ({
    ...(law[l.abbr] ? { law: law[l.abbr] } : {}),
    abbr: l.abbr,
    name: l.name,
    sessionName: l.sessionName,
    sources: l.sources,
    timeZone: l.timeZone,
    notCurrent: l.notCurrent,
    reasons: l.reasons,
    makeup: l.makeup,
    senators: l.senators,
    figures: mapRecord(l.figures, (f) => ({ ...fig(f), bills: f.bills, ...(f.measure === "top_topic" ? { label: f.label } : {}) })),
    chambers: l.chambers.map((c) => ({
      id: c.id,
      name: c.name,
      majority: c.majority,
      seats: c.seats.map((f) => ({ ...fig(f), grp: f.grp })),
    })),
    representation: mapRecord(l.representation, fig),
  }));
}
