// How the vote page's district shapes are shaded (K-226, decision 0305). Pure, so the rules can
// be tested without a browser. Each map feature (a district, or a state on the U.S. Senate) takes
// its seats' color groups from lib/seats groupOf, the same groups the seat chart and the tile grid
// use: party colors mean party only, and Aye and Nay use the vote colors (design spec section 3).
// A feature whose seats fall in more than one group (a multi-member district, or a state whose two
// senators voted apart) is hatched in its two largest groups, as the dashboards hatch a split
// delegation.
import type { VoteMapSeat } from "@/lib/data/voteMap";
import { STATE_NAMES } from "@/lib/fips";
import { groupOf, legend, positionWord, seatHref, type ColorMode, type Group, type LegendRow, type Seat } from "@/lib/seats";
import { partyLetter } from "@/lib/party";

export type UnitShade = {
  /** The map feature id. */
  id: string;
  name: string;
  seats: VoteMapSeat[];
  /** One fill, or two for a hatch, in CSS (resolved to colors in the browser). */
  fills: string[];
  /** An outline color, for a not-voting seat drawn as paper with its party's edge. */
  stroke: string | null;
};

/** A map seat as a lib/seats Seat, so the chart's color groups and legend apply unchanged. */
export function asSeat(s: VoteMapSeat, i: number): Seat {
  return {
    key: String(i),
    personId: s.personId,
    name: s.name,
    title: s.title,
    party: s.party,
    district: s.district,
    position: s.position,
    brokeWithParty: false,
    committeeKind: null,
    tenureYears: null,
    termYears: null,
    unity: null,
    onCommittee: null,
    chair: false,
  };
}

/** The feature's name: the district's own name, or a senator's state spelled out. */
export function unitName(s: VoteMapSeat, senate: boolean): string {
  if (senate) return STATE_NAMES[(s.unit ?? "").toLowerCase()] ?? s.unitName ?? "";
  return s.unitName ?? (s.district ? `District ${s.district}` : "");
}

export function shadeUnits(seats: VoteMapSeat[], mode: ColorMode, senate = false): UnitShade[] {
  const byUnit = new Map<string, { seats: VoteMapSeat[]; groups: Map<string, { g: Group; n: number }> }>();
  seats.forEach((s, i) => {
    if (!s.unit) return;
    const u = byUnit.get(s.unit) ?? { seats: [] as VoteMapSeat[], groups: new Map<string, { g: Group; n: number }>() };
    const g = groupOf(asSeat(s, i), mode);
    const had = u.groups.get(g.key);
    if (had) had.n += 1;
    else u.groups.set(g.key, { g, n: 1 });
    u.seats.push(s);
    byUnit.set(s.unit, u);
  });
  const out: UnitShade[] = [];
  for (const [id, u] of byUnit) {
    // The largest groups first; a tie goes to the legend's order (aye before nay before others).
    const groups = [...u.groups.values()].sort((a, b) => b.n - a.n || a.g.rank - b.g.rank || a.g.key.localeCompare(b.g.key));
    const top = groups.slice(0, 2).map((x) => x.g);
    out.push({
      id,
      name: unitName(u.seats[0]!, senate),
      seats: [...u.seats].sort((a, b) => a.name.localeCompare(b.name)),
      fills: top.map((g) => g.fill),
      stroke: top.length === 1 ? (top[0]!.stroke ?? null) : null,
    });
  }
  return out.sort((a, b) => a.id.localeCompare(b.id));
}

/** The legend under the map: every seat counted once, in the chart's order and words. */
export function voteLegend(seats: VoteMapSeat[], mode: ColorMode): LegendRow[] {
  return legend(seats.map(asSeat), mode);
}

/** Seats the map cannot place: no role and no district on the cast, or no shape for it. */
export function unplaced(seats: VoteMapSeat[]): VoteMapSeat[] {
  return seats.filter((s) => !s.unit);
}

/** One line per seat for the hover note: "Rep. A. Moreno (D): Aye". */
export function seatLine(s: VoteMapSeat): string {
  const party = s.party ? ` (${partyLetter(s.party)})` : "";
  return `${s.title ? `${s.title} ` : ""}${s.name}${party}: ${positionWord(s.position)}`;
}

/** The member's page, or null for a cast that names no known person. */
export function memberHref(s: VoteMapSeat): string | null {
  return seatHref(s);
}

/** A hatch's image name for a pair of fills. */
export function patternName(fills: string[]): string {
  return `vote-hatch:${fills.join("|")}`;
}

/** A hollow group's image name: thin lines of the edge color on the fill. */
export function thinName(stroke: string, fill: string): string {
  return `vote-thin:${stroke}|${fill}`;
}

export type Pattern = {
  image: string;
  /**
   * "hatch": even stripes of two groups (seats that voted apart). "thin": thin lines of
   * `fills[0]` on `fills[1]`, for a feature whose one group the chart draws hollow (not voting).
   */
  kind: "hatch" | "thin";
  fills: [string, string];
  ids: string[];
};

/**
 * The patterned features grouped by image, one pattern layer each: the hatched splits, and the
 * hollow groups. The chart draws a not-voting seat as paper edged in its party's color; on the
 * map a 2-pixel edge vanishes around a small district at the national view, and the paper alone
 * reads as an unshaded hole (black in the dark theme), so a hollow shape is drawn as thin lines
 * of its edge color on the paper (decision 0311).
 */
export function patterns(units: UnitShade[]): Pattern[] {
  const by = new Map<string, Pattern>();
  for (const u of units) {
    let p: Pattern | undefined;
    if (u.fills.length >= 2) {
      const image = patternName(u.fills);
      p = by.get(image) ?? { image, kind: "hatch", fills: [u.fills[0]!, u.fills[1]!], ids: [] };
    } else if (u.stroke && u.fills[0]) {
      const image = thinName(u.stroke, u.fills[0]);
      p = by.get(image) ?? { image, kind: "thin", fills: [u.stroke, u.fills[0]], ids: [] };
    }
    if (!p) continue;
    p.ids.push(u.id);
    by.set(p.image, p);
  }
  return [...by.values()];
}

/** A legend swatch drawn like the map's thin-line pattern. */
export function thinSwatch(stroke: string, fill: string): string {
  return `repeating-linear-gradient(135deg, ${stroke} 0 2px, ${fill} 2px 5px)`;
}

/** A district of the vote's plan that no cast is placed on, and why. */
export type EmptyDistrict = { id: string; code: string; why: "vacant" | "delegate" | "no_cast" };

/** The note's sentence naming the districts left unshaded, by reason, or "" for none. */
export function emptyNote(empty: EmptyDistrict[]): string {
  if (empty.length === 0) return "";
  const reasons = [
    ["vacant", "vacant on the vote date"],
    ["delegate", "delegates, who have no floor vote"],
    ["no_cast", "no vote on record for the member"],
  ] as const;
  const said = reasons.flatMap(([why, words]) => {
    const codes = empty.filter((e) => e.why === why).map((e) => e.code);
    return codes.length ? [`${codes.join(", ")} (${words})`] : [];
  });
  const n = empty.length;
  return ` ${n} ${n === 1 ? "district is" : "districts are"} not shaded: ${said.join("; ")}.`;
}
