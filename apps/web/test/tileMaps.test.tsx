// K-209 (decision 0292): the U.S. Senate's state grid, its side figures, and the empty state of a
// chamber with no tile layout.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { DistrictMapPanel } from "@/components/DistrictMapPanel";
import { mapFigures, mapSeats, mapUnit, senateTiles, tileKey, type Seat } from "@/lib/seats";

const STATES =
  "AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split(
    " ",
  );

function senator(key: string, state: string, party: string, position: string | null): Seat {
  return {
    key,
    personId: key,
    name: `S. ${key}`,
    title: "Sen.",
    party,
    district: null,
    position,
    brokeWithParty: false,
    committeeKind: "none",
    tenureYears: null,
    termYears: 6,
    unity: null,
    onCommittee: null,
    chair: false,
    state,
  };
}

describe("Senate state grid", () => {
  const tiles = senateTiles();

  it("has one tile per state, two seats each, no two on one cell", () => {
    expect(tiles.map((t) => t.district).sort()).toEqual([...STATES].sort());
    expect(tiles.every((t) => t.seats === 2)).toBe(true);
    expect(new Set(tiles.map((t) => `${t.col},${t.row}`)).size).toBe(50);
  });

  it("places each senator on their state's tile", () => {
    const seats = [senator("a", "WA", "Democratic", "aye"), senator("b", "WA", "Democratic", "nay")];
    expect(tileKey(seats[0]!)).toBe("WA");
    const wa = mapSeats(tiles, seats).filter((p) => p.district === "WA");
    expect(wa.map((p) => p.seat?.key)).toEqual(["a", "b"]);
    expect(mapUnit("us-upper")).toBe("state");
    expect(mapUnit("us-lower")).toBe("district");
  });

  it("counts states with an aye and split delegations", () => {
    const seats = [
      senator("a", "WA", "Democratic", "aye"),
      senator("b", "WA", "Democratic", "nay"),
      senator("c", "TX", "Republican", "aye"),
      senator("d", "TX", "Republican", "aye"),
      senator("e", "OR", "Democratic", "nay"),
    ];
    const f = mapFigures("state", seats, []);
    expect(f.withAye).toBe(2);
    expect(f.split).toEqual(["WA"]);
    expect(f.ayeLabel).toBe("states with at least one aye");
    expect(f.splitLabel(1)).toBe("split delegation");
    const html = renderToStaticMarkup(
      <DistrictMapPanel tiles={tiles} seats={seats} mode="vote" label="Senate states" shapeMap={null} split={[]} unit="state" />,
    );
    expect(html).toContain("states with at least one aye");
    expect(html).toContain("split delegation: WA");
    expect(html).not.toContain("District WA");
  });
});

describe("a chamber with no tile layout", () => {
  it("shows only the empty-state line, with no zero figures", () => {
    const html = renderToStaticMarkup(
      <DistrictMapPanel tiles={[]} seats={[]} mode="vote" label="House districts" shapeMap={null} split={[]} unit="district" />,
    );
    expect(html).toContain("No tile layout has been loaded for this chamber yet");
    expect(html).not.toContain("districts with at least one aye");
    expect(html).not.toContain("split district");
    expect(html).not.toContain("data-map-figures");
  });
});
