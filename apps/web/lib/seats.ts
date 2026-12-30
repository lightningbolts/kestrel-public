// Seat chart and district map arithmetic (spec section 15; design spec sections 5 and 6).
// Pure functions, so the layout and the keyboard rules can be tested without a browser.
import { partyKey, partySuffix, type PartyKey } from "@/lib/party";
import { STATE_TILES } from "@/lib/stateTiles";

export type CommitteeKind = "rules" | "fiscal" | "policy" | "none";

/** One seat holder: a cast on a vote, or a sitting member on the chamber page. */
export type Seat = {
  key: string;
  personId: string | null;
  name: string; // "A. Moreno"
  title: string; // "Rep."
  party: string | null;
  district: string | null;
  /** The cast's position on a vote; null on the chamber page. */
  position: string | null;
  brokeWithParty: boolean;
  committeeKind: CommitteeKind | null;
  tenureYears: number | null;
  termYears: number | null;
  unity: number | null;
  /** With a committee picked: whether this seat sits on it. Null when no committee is picked. */
  onCommittee: boolean | null;
  chair: boolean;
  /** A U.S. senator's state ("WA"), which places the seat on the Senate's state grid. */
  state?: string | null;
};

export type ColorMode = "party_vote" | "vote" | "party" | "committee" | "tenure" | "unity";

export const VOTE_MODES: { value: ColorMode; label: string }[] = [
  { value: "party_vote", label: "Party and vote" },
  { value: "vote", label: "Vote only" },
  { value: "party", label: "Party" },
  { value: "committee", label: "Committee type" },
  { value: "tenure", label: "Tenure" },
];

export const CHAMBER_MODES: { value: ColorMode; label: string }[] = [
  { value: "party", label: "Party" },
  { value: "committee", label: "Committee type" },
  { value: "tenure", label: "Tenure" },
  { value: "unity", label: "Party unity" },
];

/**
 * The public site's chamber modes. Party unity stays off public pages (decision 0048); the
 * workspace pages read it from ml.member_party_unity (K-462, decision 0515), never from the
 * core.party_unity view, which reads every roll call of the session.
 */
export const PUBLIC_CHAMBER_MODES = CHAMBER_MODES.filter((m) => m.value !== "unity");

export const MAP_MODES: { value: ColorMode; label: string }[] = [
  { value: "party_vote", label: "Party and vote" },
  { value: "vote", label: "Vote only" },
  { value: "party", label: "Party only" },
];

export function colorMode(v: string | undefined, allowed: { value: ColorMode }[]): ColorMode {
  return allowed.find((m) => m.value === v)?.value ?? allowed[0]!.value;
}

// ----- Seat counts ---------------------------------------------------------------------------

/**
 * A chamber's seats (decision 0263). `seats` is the chamber's stated voting seats
 * (core.chambers.seats), or null when it is not recorded. `filled` counts the voting members
 * sitting; delegates and other members without a floor vote are counted apart and never in the
 * total, the majority, or party control. Vacancies are seats less voting members sitting.
 */
export type SeatCount = {
  seats: number | null;
  filled: number;
  vacant: number;
  /** Votes for a majority of the full chamber; null with no stated total. */
  needed: number | null;
  delegates: number;
};

export function seatCount(stated: number | null | undefined, filled: number, delegates = 0): SeatCount {
  const seats = stated && stated > 0 ? stated : null;
  return {
    seats,
    filled,
    vacant: seats === null ? 0 : Math.max(seats - filled, 0),
    needed: seats === null ? null : Math.floor(seats / 2) + 1,
    delegates,
  };
}

/** The number in the middle of a seat chart and the line under it: "435" and "218 for a majority",
 * or with no stated total, "53" and "seats filled". */
export function seatCaption(c: SeatCount): { total: string; center: string } {
  if (c.seats === null) return { total: String(c.filled), center: "seats filled" };
  return { total: String(c.seats), center: `${c.needed} for a majority` };
}

/**
 * The line under a vote's seat arc (K-602). A majority of the members voting says how many votes
 * were needed of how many were cast, so it matches the threshold sentence above: "48 needed (94
 * voting)". A majority of the seats shown keeps "50 for a majority"; any other rule keeps the
 * page's older "N for passage".
 */
export function seatCenterLine(threshold: string, needed: number | null, voting: number): string | null {
  if (needed === null) return null;
  if (threshold === "majority_voting") return `${needed} needed (${voting} voting)`;
  if (threshold === "majority_elected" || threshold === "majority_committee") return `${needed} for a majority`;
  return `${needed} for passage`;
}

/** A sentence for the chart's note: "433 members, 2 vacant, of 435 seats; 6 delegates (non-voting)
 * shown apart." With no stated total: "53 seats filled; the chamber's total is not recorded." */
export function seatSummary(c: SeatCount): string {
  const del = c.delegates
    ? `; ${c.delegates} ${c.delegates === 1 ? "delegate" : "delegates"} (non-voting) shown apart`
    : "";
  if (c.seats === null) return `${c.filled} seats filled; the chamber's total is not recorded${del}.`;
  const vac = c.vacant ? `, ${c.vacant} vacant,` : "";
  return `${c.filled} ${c.filled === 1 ? "member" : "members"}${vac} of ${c.seats} seats${del}.`;
}

/** The short title of a member without a floor vote: "Del.", or "Res. Comm." for Puerto Rico's
 * resident commissioner in the U.S. House. Other chambers' non-voting members keep the chamber's. */
export function nonvotingTitle(chamberTitle: string, district: string | null): string {
  if (chamberTitle !== "Rep." || !district || !/^[A-Z]{2}-/.test(district)) return chamberTitle;
  return district.startsWith("PR-") ? "Res. Comm." : "Del.";
}

// ----- Words ---------------------------------------------------------------------------------

const POSITION_WORDS: Record<string, string> = {
  aye: "Aye",
  nay: "Nay",
  present: "Present",
  not_voting: "Not voting",
  excused: "Excused",
  absent: "Absent",
  paired_aye: "Paired aye",
  paired_nay: "Paired nay",
};

export function shortTitle(memberTitle: string | null | undefined): string {
  if (!memberTitle) return "";
  if (/^representative/i.test(memberTitle)) return "Rep.";
  if (/^senator/i.test(memberTitle)) return "Sen.";
  if (/^delegate/i.test(memberTitle)) return "Del.";
  return memberTitle;
}

/** "A. Moreno" from given and family names, or the printed name as it stands. */
export function shortName(given: string | null, family: string | null, printed: string): string {
  if (family && given) return `${given.trim().slice(0, 1)}. ${family}`;
  return family ?? printed;
}

export function positionWord(position: string): string {
  return POSITION_WORDS[position] ?? position;
}

export type SeatParts = {
  /** "Rep. A. Moreno" */
  who: string;
  /** "D-15", or "" with no party. */
  suffix: string;
  party: PartyKey;
  /** "Aye", "broke with party", "chair", "not on this committee", in that order. */
  details: string[];
};

/** The pieces of a seat's label, shared by the hover bubble and the text label. */
export function seatParts(s: Seat): SeatParts {
  const details: string[] = [];
  if (s.position) details.push(positionWord(s.position));
  if (s.brokeWithParty) details.push("broke with party");
  if (s.chair) details.push("chair");
  if (s.onCommittee === false) details.push("not on this committee");
  return {
    who: `${s.title ? `${s.title} ` : ""}${s.name}`,
    suffix: partySuffix(s.party, s.district),
    party: partyKey(s.party),
    details,
  };
}

/** "Rep. A. Moreno (D-15): Aye", with ", broke with party" on a party break. */
export function seatLabel(s: Seat): string {
  const p = seatParts(s);
  const who = `${p.who}${p.suffix ? ` (${p.suffix})` : ""}`;
  return p.details.length ? `${who}: ${p.details.join(", ")}` : who;
}

/** The member's page, or null for a cast that names no known person. */
export function seatHref(s: Pick<Seat, "personId">): string | null {
  return s.personId && /^[0-9a-f-]{36}$/i.test(s.personId) ? `/people/${s.personId}` : null;
}

export type SeatData = {
  "data-seat": "";
  "aria-label": string;
  "data-who": string;
  "data-suffix"?: string;
  "data-party": PartyKey;
  "data-detail"?: string;
  "data-href"?: string;
};

const sentenceCase = (t: string) => t.slice(0, 1).toUpperCase() + t.slice(1);

/** The attributes SeatKeys reads off a drawn seat to fill the hover bubble and follow its link. */
export function seatData(s: Seat): SeatData {
  const p = seatParts(s);
  const href = seatHref(s);
  return {
    "data-seat": "",
    "aria-label": seatLabel(s),
    "data-who": p.who,
    ...(p.suffix ? { "data-suffix": p.suffix } : {}),
    "data-party": p.party,
    ...(p.details.length ? { "data-detail": sentenceCase(p.details.join(", ")) } : {}),
    ...(href ? { "data-href": href } : {}),
  };
}

// ----- Color groups --------------------------------------------------------------------------

export type Group = { key: string; label: string; fill: string; stroke?: string; rank: number };

// A Nay seat's pale party color is the calibrated token, which holds its contrast in both themes
// (design spec section 1; a mix with the surface fell to about 1.5:1 in dark, K-414).
const PALE = (k: PartyKey) => `var(--${k}-pale)`;
const PAPER = "var(--surface)";

function voteSide(position: string | null): "aye" | "nay" | "other" {
  if (position === "aye" || position === "paired_aye") return "aye";
  if (position === "nay" || position === "paired_nay") return "nay";
  return "other";
}

/** The legend group and fill of a seat in a color mode. Party colors only ever mean party. */
export function groupOf(s: Seat, mode: ColorMode): Group {
  const k = partyKey(s.party);
  const side = voteSide(s.position);
  // A seat whose cast no member matched has no party: it is never drawn or counted as an
  // independent (K-220, decision 0300).
  if (!s.party && (mode === "party_vote" || mode === "party")) {
    if (mode === "party") return { key: "none", label: "Party not on file", fill: PAPER, stroke: "var(--line-strong)", rank: 1 };
    if (side === "aye") return { key: "none-aye", label: "Party not on file, aye", fill: "var(--line-strong)", rank: 0 };
    if (side === "nay") return { key: "none-nay", label: "Party not on file, nay", fill: "var(--nv)", rank: 1 };
    return { key: "none-other", label: "Party not on file, not voting", fill: PAPER, stroke: "var(--line-strong)", rank: 2 };
  }
  switch (mode) {
    case "party_vote":
      if (side === "aye") return { key: `${k}-aye`, label: "Aye", fill: `var(--${k})`, rank: 0 };
      if (side === "nay") return { key: `${k}-nay`, label: "Nay", fill: PALE(k), rank: 1 };
      return { key: `${k}-other`, label: "Not voting", fill: PAPER, stroke: `var(--${k})`, rank: 2 };
    case "vote":
      if (side === "aye") return { key: "aye", label: "Aye", fill: "var(--yea)", rank: 0 };
      if (side === "nay") return { key: "nay", label: "Nay", fill: "var(--nay)", rank: 1 };
      return { key: "other", label: "Not voting", fill: "var(--nv)", rank: 2 };
    case "party":
      return { key: k, label: k === "dem" ? "Democrats" : k === "rep" ? "Republicans" : "Independents", fill: `var(--${k})`, rank: 0 };
    case "committee":
      switch (s.committeeKind) {
        case "rules":
          return { key: "rules", label: "Sits on Rules", fill: "var(--navy)", rank: 0 };
        case "fiscal":
          return { key: "fiscal", label: "Sits on a fiscal committee", fill: "var(--amber)", rank: 1 };
        case "policy":
          return { key: "policy", label: "Policy committees only", fill: "var(--s1)", rank: 2 };
        default:
          return { key: "none", label: "No committee seat", fill: PAPER, stroke: "var(--line-strong)", rank: 3 };
      }
    case "tenure": {
      const y = s.tenureYears;
      if (y === null) return { key: "unknown", label: "Tenure not recorded", fill: PAPER, stroke: "var(--line-strong)", rank: 3 };
      if (y < (s.termYears ?? 2)) return { key: "first", label: "In first term", fill: "var(--s1)", rank: 0 };
      if (y < 9) return { key: "mid", label: "3 to 8 years", fill: "var(--s2)", rank: 1 };
      return { key: "long", label: "9 years or more", fill: "var(--s4)", rank: 2 };
    }
    case "unity": {
      const u = s.unity;
      if (u === null) return { key: "unknown", label: "No party-line votes yet", fill: PAPER, stroke: "var(--line-strong)", rank: 3 };
      if (u < 0.85) return { key: "low", label: "Below 85%", fill: "var(--s1)", rank: 0 };
      if (u < 0.93) return { key: "mid", label: "85% to 92%", fill: "var(--s2)", rank: 1 };
      return { key: "high", label: "93% or higher", fill: "var(--s4)", rank: 2 };
    }
  }
}

const PARTY_RANK: Record<PartyKey, number> = { dem: 0, ind: 1, rep: 2 };

function districtNumber(d: string | null): number {
  const n = d ? Number.parseInt(d, 10) : Number.NaN;
  return Number.isNaN(n) ? Number.MAX_SAFE_INTEGER : n;
}

/** Party (Democrats, independents, Republicans), then the active color group, then district. */
export function orderSeats(seats: Seat[], mode: ColorMode): Seat[] {
  return [...seats].sort(
    (a, b) =>
      PARTY_RANK[partyKey(a.party)] - PARTY_RANK[partyKey(b.party)] ||
      groupOf(a, mode).rank - groupOf(b, mode).rank ||
      districtNumber(a.district) - districtNumber(b.district) ||
      a.name.localeCompare(b.name),
  );
}

export type LegendRow = {
  key: string;
  label: string;
  fill: string;
  stroke?: string;
  count: number;
  /** With a committee picked, how many of `count` sit on it; null when none is picked. */
  highlighted: number | null;
  party?: PartyKey;
};

/** Legend rows in chart order, each with its count and, with a committee picked, its members. */
export function legend(seats: Seat[], mode: ColorMode): LegendRow[] {
  const picked = seats.some((s) => s.onCommittee !== null);
  const rows = new Map<string, LegendRow>();
  for (const s of orderSeats(seats, mode)) {
    const g = groupOf(s, mode);
    const on = s.onCommittee ? 1 : 0;
    const row = rows.get(g.key);
    if (row) {
      row.count += 1;
      if (row.highlighted !== null) row.highlighted += on;
    } else
      rows.set(g.key, {
        key: g.key,
        label: g.label,
        fill: g.fill,
        stroke: g.stroke,
        count: 1,
        highlighted: picked ? on : null,
        party: mode === "party_vote" && s.party ? partyKey(s.party) : undefined,
      });
  }
  return [...rows.values()];
}

const PARTY_NAMES: Record<PartyKey, string> = { dem: "Democrats", rep: "Republicans", ind: "Independents" };

/**
 * A legend row as words (design spec sections 5 and 6): "Democrats" and "58", or with a committee
 * picked, "5 of 58" and "Democrats", which reads "5 of 58 Democrats". Party and vote rows are
 * "Democrats, aye".
 */
export function legendText(r: LegendRow): { label: string; count: string } {
  const label = r.party ? `${PARTY_NAMES[r.party]}, ${r.label.toLowerCase()}` : r.label;
  return { label, count: r.highlighted === null ? String(r.count) : `${r.highlighted} of ${r.count}` };
}

// ----- Hover bubble --------------------------------------------------------------------------

export type Box = { left: number; top: number; width: number; height: number };

export type BubblePlace = {
  left: number;
  top: number;
  /** Whether the bubble sits above the dot (its pointer at the bottom) or below it. */
  side: "above" | "below";
  /** The pointer's distance from the bubble's left edge, so it still points at the dot. */
  pointer: number;
};

/**
 * Where the hover bubble goes, in the chart's own pixels: centered over the dot with `gap` px
 * between, flipped below the dot when there is no room above, and slid sideways so it never
 * leaves the chart. A bubble wider or taller than the chart is pinned to the left or top edge.
 * The pointer stays over the dot, but at least `inset` px in from the bubble's corners.
 */
export function placeBubble(
  dot: Box,
  bubble: { width: number; height: number },
  chart: { width: number; height: number },
  { gap = 8, inset = 10 }: { gap?: number; inset?: number } = {},
): BubblePlace {
  const cx = dot.left + dot.width / 2;
  const clamp = (v: number, lo: number, hi: number) => Math.max(lo, Math.min(v, hi));
  const left = clamp(cx - bubble.width / 2, 0, Math.max(0, chart.width - bubble.width));
  const aboveTop = dot.top - gap - bubble.height;
  const belowTop = dot.top + dot.height + gap;
  const fitsAbove = aboveTop >= 0;
  const fitsBelow = belowTop + bubble.height <= chart.height;
  const side = fitsAbove || !fitsBelow ? "above" : "below";
  const top = clamp(side === "above" ? aboveTop : belowTop, 0, Math.max(0, chart.height - bubble.height));
  const pointer = clamp(cx - left, Math.min(inset, bubble.width / 2), Math.max(bubble.width - inset, bubble.width / 2));
  return { left, top, side, pointer };
}

// ----- Seat chart geometry -------------------------------------------------------------------

/** 1 row up to 12 seats, then 2, 3, 5, 7, or 8 rows as the body grows. */
export function rowCount(n: number): number {
  if (n <= 12) return 1;
  if (n <= 30) return 2;
  if (n <= 60) return 3;
  if (n <= 110) return 5;
  if (n <= 250) return 7;
  return 8;
}

export type Point = { x: number; y: number; r: number };

/**
 * Seat centers in a semicircle of outer radius 1 centered at (0, 0), y pointing up, sorted by
 * angle from left to right. Each row gets seats in proportion to its radius. `r` is the dot
 * radius in the same units.
 */
export function semicircle(n: number): Point[] {
  if (n <= 0) return [];
  const rows = rowCount(n);
  let layout = rings(n, rows, rows === 1 ? 1 : 0.4);
  // The total and the majority line sit inside the inner row (SeatChart): when the dots are
  // large (a small chamber, two or three rows), widen the inner row so they clear the text.
  if (rows > 1 && layout.inner - layout.dot < CENTER_CLEAR) {
    layout = rings(n, rows, Math.min(MAX_INNER, CENTER_CLEAR + layout.dot));
  }
  const dot = Math.min(layout.dot, MAX_DOT, rows > 1 ? layout.inner - CENTER_CLEAR : Infinity);
  const pts: (Point & { a: number })[] = [];
  layout.radii.forEach((radius, i) => {
    const c = layout.counts[i]!;
    for (let j = 0; j < c; j++) {
      const a = c === 1 ? Math.PI / 2 : Math.PI - (Math.PI * j) / (c - 1);
      pts.push({ x: radius * Math.cos(a), y: radius * Math.sin(a), r: dot, a });
    }
  });
  pts.sort((p, q) => q.a - p.a || p.y - q.y);
  return pts.map(({ x, y, r }) => ({ x, y, r }));
}

/** How far from the center (outer radius 1) the dots stay, so the total and majority line show. */
export const CENTER_CLEAR = 0.4;
const MAX_INNER = 0.6;
/** No dot wider than this, so a three-member committee is not three giant discs. */
const MAX_DOT = 0.16;

function rings(n: number, rows: number, inner: number) {
  const step = rows === 1 ? 0 : (1 - inner) / (rows - 1);
  const radii = Array.from({ length: rows }, (_, i) => inner + i * step);
  const total = radii.reduce((a, b) => a + b, 0);
  // Largest remainder, so the rows add up to n exactly.
  const exact = radii.map((r) => (n * r) / total);
  const counts = exact.map(Math.floor);
  let left = n - counts.reduce((a, b) => a + b, 0);
  const order = exact.map((e, i) => [e - Math.floor(e), i] as const).sort((a, b) => b[0] - a[0] || b[1] - a[1]);
  for (const [, i] of order) {
    if (left-- <= 0) break;
    counts[i]! += 1;
  }
  const outerCount = counts[rows - 1]!;
  const spacing = rows === 1 ? Math.PI / Math.max(n, 1) : step;
  const dot = Math.min(rows === 1 ? 0.45 * spacing : 0.4 * spacing, outerCount > 1 ? (0.45 * Math.PI) / (outerCount - 1) : 0.2);
  return { inner, radii, counts, dot };
}

/**
 * The chart's viewBox in SVG units (the semicircle's outer radius is 100): wide and tall enough
 * for the largest dot and its ring, so no seat is cut off at the edge, and down to y = 8 at
 * least for the majority line.
 */
export function seatViewBox(points: { r: number }[]): string {
  const r = points.reduce((m, p) => Math.max(m, p.r), 0);
  // A ring is drawn centered on the edge at 0.45 r wide (SeatChart), so it reaches 1.225 r out.
  const pad = Math.ceil(r * 1.25 + 2);
  const edge = 100 + pad;
  const bottom = Math.max(pad, 8);
  return `${-edge} ${-edge} ${2 * edge} ${edge + bottom}`;
}

// ----- District map geometry -----------------------------------------------------------------

export type Tile = { district: string; col: number; row: number; seats: number };

/**
 * What one tile stands for: a district, or on the U.S. Senate a state, whose two senators
 * share its tile (decision 0292).
 */
export type MapUnit = "district" | "state";

export function mapUnit(chamberId: string): MapUnit {
  return chamberId === "us-upper" ? "state" : "district";
}

/** The tile a seat sits on: its district, or a senator's state. */
export function tileKey(s: Seat): string | null {
  return s.district ?? s.state ?? null;
}

/**
 * The U.S. Senate's tiles: the 50 states of the state tile map (lib/stateTiles.ts), two seats
 * each. D.C. and Puerto Rico have no senators, so they are left out and the grid keeps its place.
 */
export function senateTiles(): Tile[] {
  return STATE_TILES.filter(([abbr]) => abbr !== "dc" && abbr !== "pr").map(([abbr, col, row]) => ({
    district: abbr.toUpperCase(),
    col,
    row,
    seats: 2,
  }));
}

/**
 * The side figures of a district map: tiles with at least one aye, and split tiles (a
 * multi-member district, or a state's two senators, with an aye against a nay). Districts take
 * their splits from core.vote_split_districts; the Senate's come from its 100 seats here.
 */
export function mapFigures(
  unit: MapUnit,
  seats: Seat[],
  split: { district: string }[],
): { withAye: number; split: string[]; ayeLabel: string; splitLabel: (n: number) => string } {
  const withAye = new Set(seats.filter((s) => voteSide(s.position) === "aye" && tileKey(s)).map((s) => tileKey(s)!));
  if (unit === "district") {
    return {
      withAye: withAye.size,
      split: split.map((s) => s.district),
      ayeLabel: "districts with at least one aye",
      splitLabel: (n) => (n === 1 ? "split district" : "split districts"),
    };
  }
  const nays = new Set(seats.filter((s) => voteSide(s.position) === "nay" && tileKey(s)).map((s) => tileKey(s)!));
  return {
    withAye: withAye.size,
    split: [...withAye].filter((k) => nays.has(k)).sort(),
    ayeLabel: "states with at least one aye",
    splitLabel: (n) => (n === 1 ? "split delegation" : "split delegations"),
  };
}

export type MapSeat = { seat: Seat | null; district: string; part: number; parts: number; col: number; row: number };

/**
 * One entry per seat part of every tile: a multi-member district's tile is split into one part
 * per seat. Seats are matched to their district's tile by district code; a part with no seat
 * holder is a vacancy. Ordered by row, then column, then part, which is also the keyboard order.
 */
export function mapSeats(tiles: Tile[], seats: Seat[]): MapSeat[] {
  const byDistrict = new Map<string, Seat[]>();
  for (const s of seats) {
    const key = tileKey(s);
    if (!key) continue;
    const list = byDistrict.get(key) ?? [];
    list.push(s);
    byDistrict.set(key, list);
  }
  const out: MapSeat[] = [];
  for (const t of [...tiles].sort((a, b) => a.row - b.row || a.col - b.col)) {
    const holders = (byDistrict.get(t.district) ?? []).sort((a, b) => a.name.localeCompare(b.name));
    const parts = Math.max(t.seats, holders.length, 1);
    for (let p = 0; p < parts; p++) {
      out.push({ seat: holders[p] ?? null, district: t.district, part: p, parts, col: t.col, row: t.row });
    }
  }
  return out;
}

/**
 * A tile with more seats than this draws them as a cluster of dots instead of side-by-side
 * parts (spec section 15: states with large multi-member districts, such as New Hampshire).
 * Two- and three-seat districts (Washington, Arizona, Vermont) keep their parts.
 */
export const DOT_MIN_SEATS = 4;

export type Dot = { cx: number; cy: number; r: number };

/**
 * Where seat `part` of `parts` sits in a dot cluster filling a `w` by `h` box at (x, y): a grid
 * shaped to the box, filled in reading order, centered, with round dots that never touch.
 */
export function dotLayout(parts: number, part: number, x: number, y: number, w: number, h: number): Dot {
  const cols = Math.max(1, Math.min(parts, Math.ceil(Math.sqrt((parts * w) / h))));
  const rows = Math.ceil(parts / cols);
  const cell = Math.min(w / cols, h / rows);
  const left = x + (w - cols * cell) / 2;
  const top = y + (h - rows * cell) / 2;
  const row = Math.floor(part / cols);
  // The last row is centered when it is not full.
  const inRow = row === rows - 1 ? parts - row * cols : cols;
  const shift = ((cols - inRow) * cell) / 2;
  return { cx: left + shift + ((part % cols) + 0.5) * cell, cy: top + (row + 0.5) * cell, r: cell * 0.4 };
}

// ----- Keyboard ------------------------------------------------------------------------------

/**
 * The seat index a key moves focus to, or null when the key does nothing. Arrow keys step to
 * the next or previous seat in reading order, Home and End jump to the first and last seat,
 * and focus stops at the ends.
 */
export function nextSeat(index: number, key: string, count: number): number | null {
  if (count <= 0) return null;
  switch (key) {
    case "ArrowRight":
    case "ArrowDown":
      return Math.min(index + 1, count - 1);
    case "ArrowLeft":
    case "ArrowUp":
      return Math.max(index - 1, 0);
    case "Home":
      return 0;
    case "End":
      return count - 1;
    default:
      return null;
  }
}

/** A voter's seat on one of the chamber's committees this session, so the page highlights a committee without a new read (K-326). */
export type CommitteeSeat = { committeeId: string; personId: string; chair: boolean };

/**
 * One committee's voters as indexes into the vote's seat list, and its chairs the same way: the
 * shape the page sends the browser, a few digits a seat rather than a row of ids (K-340, decision
 * 0412). A 100-seat Senate's 1,300 committee seats were 168 KB as rows.
 */
export type CommitteeSeats = { id: string; seats: number[]; chairs: number[] };

/** Rows of committee seats as indexes into `seats`; a person not on the vote is left out. */
export function committeeIndex(seats: readonly { personId: string | null }[], rows: readonly CommitteeSeat[]): CommitteeSeats[] {
  const at = new Map<string, number[]>();
  seats.forEach((s, i) => {
    if (s.personId) at.set(s.personId, [...(at.get(s.personId) ?? []), i]);
  });
  const out = new Map<string, CommitteeSeats>();
  for (const r of rows) {
    const where = at.get(r.personId);
    if (!where) continue;
    let c = out.get(r.committeeId);
    if (!c) out.set(r.committeeId, (c = { id: r.committeeId, seats: [], chairs: [] }));
    c.seats.push(...where);
    if (r.chair) c.chairs.push(...where);
  }
  for (const c of out.values()) {
    c.seats.sort((a, b) => a - b);
    c.chairs.sort((a, b) => a - b);
  }
  return [...out.values()];
}

/**
 * The seats with `committee` highlighted from its seat indexes: its members on, everyone else
 * dimmed, and its chairs ringed. With no committee, no seat is dimmed or ringed (K-427).
 */
export function highlightSeats<S extends { onCommittee: boolean | null; chair: boolean }>(
  seats: readonly S[],
  memberships: readonly CommitteeSeats[],
  committee: string | null,
): S[] {
  const hit = committee ? memberships.find((m) => m.id === committee) : undefined;
  const on = new Set(hit?.seats ?? []);
  const chairs = new Set(hit?.chairs ?? []);
  return seats.map((s, i) => ({ ...s, onCommittee: committee ? on.has(i) : null, chair: chairs.has(i) }));
}
