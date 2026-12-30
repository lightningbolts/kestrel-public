// K-15: the seat chart and the district map (spec section 15). Every Washington seat in both
// must be reachable by keyboard: each is a focusable SVG element with a text label, and the
// arrow, Home, and End keys walk all of them. The seats come from the recorded WSLWS member
// lists, and the tiles from the Washington layout files.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { DistrictMap } from "@/components/DistrictMap";
import { SeatChart } from "@/components/SeatChart";
import {
  DOT_MIN_SEATS,
  dotLayout,
  groupOf,
  legend,
  mapSeats,
  nextSeat,
  orderSeats,
  rowCount,
  seatLabel,
  semicircle,
  type Seat,
  type Tile,
} from "@/lib/seats";

const ROOT = new URL("../../../", import.meta.url);
const read = (rel: string) => readFileSync(fileURLToPath(new URL(rel, ROOT)), "utf8");

type Member = { id: string; first: string; last: string; party: string; district: string };

function members(file: string): Member[] {
  const xml = read(`services/ingest/tests/fixtures/wa_wslws/roster/${file}`);
  const field = (block: string, tag: string) => block.match(new RegExp(`<${tag}>([^<]*)</${tag}>`))?.[1]?.trim() ?? "";
  return [...xml.matchAll(/<Member>([\s\S]*?)<\/Member>/g)]
    .map((m) => ({
      id: field(m[1]!, "Id"),
      first: field(m[1]!, "FirstName"),
      last: field(m[1]!, "LastName"),
      party: field(m[1]!, "Party"),
      district: field(m[1]!, "District"),
    }))
    .filter((m) => m.last && m.party && m.district); // blank records left by members who moved
}

function layout(chamber: string): Tile[] {
  const data = JSON.parse(read(`services/ingest/src/kestrel_ingest/districts/tile_layouts/${chamber}.json`)) as {
    tiles: Record<string, [number, number]>;
  };
  const seats = chamber === "wa-lower" ? 2 : 1;
  return Object.entries(data.tiles).map(([district, [col, row]]) => ({ district, col, row, seats }));
}

const POSITIONS = ["aye", "nay", "aye", "excused", "aye", "nay", "absent"];

/** The chamber's seats: up to `per` members per district from the member list, newest first. */
function seatsFor(file: string, title: string, per: number): Seat[] {
  const byDistrict = new Map<string, Member[]>();
  for (const m of members(file).sort((a, b) => Number(b.id) - Number(a.id))) {
    const list = byDistrict.get(m.district) ?? [];
    if (list.length < per) list.push(m);
    byDistrict.set(m.district, list);
  }
  return [...byDistrict.values()].flat().map((m, i) => ({
    key: m.id,
    personId: m.id,
    name: `${m.first.slice(0, 1)}. ${m.last}`,
    title,
    party: m.party === "D" ? "Democratic" : "Republican",
    district: m.district,
    position: POSITIONS[i % POSITIONS.length]!,
    brokeWithParty: i % 17 === 0,
    committeeKind: (["rules", "fiscal", "policy", "none"] as const)[i % 4]!,
    tenureYears: i % 12,
    termYears: per === 2 ? 2 : 4,
    unity: 0.8 + (i % 20) / 100,
    onCommittee: null,
    chair: false,
  }));
}

/** The focusable seats in rendered markup: elements with data-seat, tabindex 0, and a label. */
function focusable(html: string): string[] {
  return [...html.matchAll(/<(circle|rect) data-seat=""([^>]*)>/g)].map((m) => {
    const attrs = m[2]!;
    expect(attrs).toContain('tabindex="0"');
    const label = attrs.match(/aria-label="([^"]*)"/)?.[1];
    expect(label, "every seat has a text label").toBeTruthy();
    return label!;
  });
}

/** Walks every seat with the arrow keys from the first, and back with Home and End. */
function walk(count: number): number[] {
  const seen = [0];
  let at = 0;
  for (let i = 0; i < count + 2; i++) {
    at = nextSeat(at, "ArrowRight", count)!;
    if (seen[seen.length - 1] !== at) seen.push(at);
  }
  expect(nextSeat(at, "Home", count)).toBe(0);
  expect(nextSeat(0, "End", count)).toBe(count - 1);
  expect(nextSeat(0, "ArrowLeft", count)).toBe(0);
  expect(nextSeat(count - 1, "ArrowUp", count)).toBe(count - 2);
  expect(nextSeat(3, "a", count)).toBeNull();
  return seen;
}

const CHAMBERS = [
  { name: "House", chamber: "wa-lower", file: "house-members.xml", title: "Rep.", per: 2, seats: 98 },
  { name: "Senate", chamber: "wa-upper", file: "senate-members.xml", title: "Sen.", per: 1, seats: 49 },
] as const;

describe.each(CHAMBERS)("Washington $name", ({ chamber, file, title, per, seats: total }) => {
  const seats = seatsFor(file, title, per);

  it("has a seat for every member", () => {
    expect(seats).toHaveLength(total);
  });

  it("draws every seat in the seat chart as a focusable, labeled element reachable by keyboard", () => {
    const html = renderToStaticMarkup(<SeatChart seats={seats} mode="party_vote" label="Seats" center="50 for a majority" />);
    const labels = focusable(html);
    expect(labels).toHaveLength(total);
    expect(new Set(labels).size).toBe(total);
    for (const s of seats) expect(labels).toContain(seatLabel(s).replaceAll("&", "&amp;"));
    expect(walk(labels.length)).toEqual([...Array(total).keys()]);
    expect(html).toContain('role="group"');
  });

  it("draws every seat in the district map, split per member, reachable by keyboard", () => {
    const tiles = layout(chamber);
    expect(tiles).toHaveLength(49);
    const html = renderToStaticMarkup(<DistrictMap tiles={tiles} seats={seats} mode="party_vote" label="Districts" />);
    const labels = focusable(html);
    expect(labels).toHaveLength(total);
    expect(labels.filter((l) => l.includes("no member recorded"))).toEqual([]);
    expect(walk(labels.length)).toEqual([...Array(total).keys()]);
    if (per === 2) {
      // A two-member district's tile is two parts, one per seat.
      const parts = mapSeats(tiles, seats).filter((p) => p.district === "15");
      expect(parts.map((p) => [p.part, p.parts])).toEqual([
        [0, 2],
        [1, 2],
      ]);
    }
  });
});

describe("seat chart layout", () => {
  it("uses 1 row up to 12 seats, then 2, 3, 5, 7, or 8 rows", () => {
    expect([1, 12, 13, 30, 49, 98, 150, 400].map(rowCount)).toEqual([1, 1, 2, 2, 3, 5, 7, 8]);
  });

  it("places exactly one point per seat, left to right, inside the semicircle", () => {
    for (const n of [1, 9, 49, 98, 435]) {
      const pts = semicircle(n);
      expect(pts).toHaveLength(n);
      for (const p of pts) {
        expect(p.y).toBeGreaterThanOrEqual(-1e-9);
        expect(Math.hypot(p.x, p.y)).toBeLessThanOrEqual(1 + 1e-9);
      }
      const angles = pts.map((p) => Math.atan2(p.y, p.x));
      for (let i = 1; i < angles.length; i++) expect(angles[i]!).toBeLessThanOrEqual(angles[i - 1]! + 1e-9);
    }
  });

  it("orders Democrats, independents, Republicans, then by the color group", () => {
    const base = seatsFor("senate-members.xml", "Sen.", 1);
    const ordered = orderSeats(base, "party_vote");
    const parties = ordered.map((s) => s.party);
    expect(parties.indexOf("Republican")).toBeGreaterThan(parties.lastIndexOf("Democratic"));
    const dems = ordered.filter((s) => s.party === "Democratic").map((s) => groupOf(s, "party_vote").rank);
    expect(dems).toEqual([...dems].sort((a, b) => a - b));
  });

  it("labels a seat with title, name, party, district, and Aye or Nay", () => {
    const s = seatsFor("house-members.xml", "Rep.", 2)[0]!;
    expect(seatLabel({ ...s, name: "A. Moreno", party: "Democratic", district: "15", position: "aye", brokeWithParty: false })).toBe(
      "Rep. A. Moreno (D-15): Aye",
    );
    expect(seatLabel({ ...s, name: "A. Moreno", party: "Republican", district: "15", position: "nay", brokeWithParty: true })).toBe(
      "Rep. A. Moreno (R-15): Nay, broke with party",
    );
  });

  it("uses party colors only for party, and Aye and Nay words in the legend", () => {
    const seats = seatsFor("house-members.xml", "Rep.", 2);
    for (const mode of ["vote", "committee", "tenure", "unity"] as const) {
      for (const s of seats) expect(groupOf(s, mode).fill).not.toMatch(/--(dem|rep|ind)\b/);
    }
    const words = legend(seats, "vote").map((r) => r.label);
    expect(words).toEqual(expect.arrayContaining(["Aye", "Nay"]));
    expect(words.join(" ")).not.toMatch(/\b(Yes|No|Yea)\b/);
  });

  it("fades members off the picked committee to 18% and rings party breaks", () => {
    const seats = seatsFor("senate-members.xml", "Sen.", 1).map((s, i) => ({ ...s, onCommittee: i < 5 }));
    const html = renderToStaticMarkup(<SeatChart seats={seats} mode="party" label="Seats" />);
    expect(html.match(/opacity="0.18"/g)).toHaveLength(seats.length - 5);
    expect(html).toContain('stroke="var(--ink)"');
  });
});

describe("large multi-member districts", () => {
  // A New Hampshire-sized district: eleven seats in one tile, one of them vacant.
  const house = seatsFor("house-members.xml", "Rep.", 2).slice(0, 10).map((x) => ({ ...x, district: "H9" }));
  const tile: Tile = { district: "H9", col: 0, row: 0, seats: 11 };

  it("draws a cluster of dots past the threshold, every seat focusable and labeled", () => {
    const html = renderToStaticMarkup(<DistrictMap tiles={[tile]} seats={house} mode="party" label="Districts" />);
    const labels = focusable(html);
    expect(labels).toHaveLength(11);
    expect(labels.filter((l) => l.includes("no member recorded"))).toHaveLength(1);
    expect(html.match(/<circle data-seat=""/g)).toHaveLength(11);
    expect(html).not.toContain("<rect data-seat");
  });

  it("keeps side-by-side parts at or under the threshold", () => {
    const few = house.slice(0, DOT_MIN_SEATS);
    const html = renderToStaticMarkup(
      <DistrictMap tiles={[{ ...tile, seats: DOT_MIN_SEATS }]} seats={few} mode="party" label="Districts" />,
    );
    expect(html.match(/<rect data-seat=""/g)).toHaveLength(DOT_MIN_SEATS);
    expect(html).not.toContain("<circle");
  });

  it("places dots inside the tile without overlap", () => {
    for (const parts of [5, 7, 11, 16]) {
      const dots = [...Array(parts).keys()].map((i) => dotLayout(parts, i, 0, 32, 90, 58));
      for (const d of dots) {
        expect(d.cx - d.r).toBeGreaterThanOrEqual(0);
        expect(d.cx + d.r).toBeLessThanOrEqual(90);
        expect(d.cy - d.r).toBeGreaterThanOrEqual(32);
        expect(d.cy + d.r).toBeLessThanOrEqual(90);
      }
      for (let i = 0; i < dots.length; i++)
        for (let j = i + 1; j < dots.length; j++)
          expect(Math.hypot(dots[i]!.cx - dots[j]!.cx, dots[i]!.cy - dots[j]!.cy)).toBeGreaterThan(dots[i]!.r * 2);
    }
  });
});

describe("link to the true-shape map", () => {
  const seats = seatsFor("senate-members.xml", "Sen.", 1);
  const tiles = layout("wa-upper");

  it("links to the dashboards district map when the chamber has one", () => {
    const html = renderToStaticMarkup(<DistrictMap tiles={tiles} seats={seats} mode="party" label="Districts" shapeMap="wa-upper" />);
    expect(html).toContain('href="/dashboards/districts/wa-upper"');
  });

  it("shows no link when it has none", () => {
    const html = renderToStaticMarkup(<DistrictMap tiles={tiles} seats={seats} mode="party" label="Districts" />);
    expect(html).not.toContain("/dashboards/districts/");
  });

  it("still links when the chamber has a true-shape map but no tile layout", () => {
    const html = renderToStaticMarkup(<DistrictMap tiles={[]} seats={seats} mode="party" label="Districts" shapeMap="ga-upper" />);
    expect(html).toContain('href="/dashboards/districts/ga-upper"');
    expect(html).not.toContain("Tiles are equal in size");
  });
});
