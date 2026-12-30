// K-174 (decision 0263): a seat chart's total is the chamber's stated voting seats. Delegates
// without a floor vote are listed apart and never counted in the total, the majority, or party
// control; vacant seats are drawn as vacant, so seats = members sitting + vacancies. A chamber
// with no stated total says "N seats filled".
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { controlNote, seatChartHref } from "@/components/DashboardPanels";
import { SeatChart } from "@/components/SeatChart";
import { nonvotingTitle, seatCaption, seatCount, seatSummary, type Seat } from "@/lib/seats";

function seat(i: number, party: string, district: string, title = "Rep."): Seat {
  return {
    key: `k${i}`,
    personId: null,
    name: `M. Member${i}`,
    title,
    party,
    district,
    position: null,
    brokeWithParty: false,
    committeeKind: null,
    tenureYears: null,
    termYears: 2,
    unity: null,
    onCommittee: null,
    chair: false,
  };
}

const count = (html: string, re: RegExp) => html.match(re)?.length ?? 0;

// The U.S. House as production holds it: 433 voting members (2 seats vacant) and six members
// without a floor vote, the five delegates and Puerto Rico's resident commissioner.
const house = [
  ...Array.from({ length: 213 }, (_, i) => seat(i, "Democratic", `ST-${i + 1}`)),
  ...Array.from({ length: 220 }, (_, i) => seat(1000 + i, "Republican", `ST-${i + 1}`)),
];
const delegates = ["DC-AL", "PR-AL", "GU-AL", "VI-AL", "AS-AL", "MP-AL"].map((d, i) =>
  seat(2000 + i, i % 2 ? "Republican" : "Democratic", d, nonvotingTitle("Rep.", d)),
);

describe("the U.S. House", () => {
  const c = seatCount(435, house.length, delegates.length);

  it("counts 435 seats, 218 for a majority, 2 vacant, and 6 delegates apart", () => {
    expect(c).toEqual({ seats: 435, filled: 433, vacant: 2, needed: 218, delegates: 6 });
    expect(seatCaption(c)).toEqual({ total: "435", center: "218 for a majority" });
    expect(seatSummary(c)).toBe("433 members, 2 vacant, of 435 seats; 6 delegates (non-voting) shown apart.");
  });

  it("draws 433 member dots and 2 vacant dots, totals 435, and lists the delegates apart", () => {
    const html = renderToStaticMarkup(
      <SeatChart seats={house} mode="party" label="House seats" count={c} delegates={delegates} ring="chair" />,
    );
    expect(count(html, /<circle[^>]*data-seat=""/g)).toBe(433);
    expect(count(html, /<circle[^>]*data-vacant=""/g)).toBe(2);
    expect(html).toContain('class="seat-total">435<');
    expect(html).not.toContain(">439<");
    expect(html).toContain("218 for a majority");
    expect(html).toMatch(/Vacant <span class="num">2<\/span>/);
    expect(html).toContain("Delegates (non-voting)");
    // The delegates are names in a list, never seats in the semicircle.
    for (const d of delegates) expect(html).toContain(d.name);
    expect(html).toContain("Res. Comm. M. Member2001");
    expect(html).toContain("Del. M. Member2000");
    // The party legend counts voting members only: 213 Democrats, not 216.
    expect(html).toMatch(/Democrats <span class="num">213<\/span>/);
    expect(html).toMatch(/Republicans <span class="num">220<\/span>/);
  });

  it("decides control by voting seats only", () => {
    const note = renderToStaticMarkup(<p>{controlNote("Republican", { majority: "Republican", seats: 435, needed: 218 })}</p>);
    expect(note).toBe("<p>Republicans hold a majority. 218 of 435 seats make a majority.</p>");
  });
});

describe("a multi-member chamber", () => {
  // Washington's House: 49 districts, two seats each, 98 seats; one seat vacant.
  const wa = Array.from({ length: 97 }, (_, i) => seat(i, i % 2 ? "Republican" : "Democratic", String(Math.floor(i / 2) + 1)));
  const c = seatCount(98, wa.length);

  it("totals the chamber's seats, not its districts", () => {
    expect(c).toEqual({ seats: 98, filled: 97, vacant: 1, needed: 50, delegates: 0 });
    const html = renderToStaticMarkup(<SeatChart seats={wa} mode="party" label="Seats" count={c} />);
    expect(html).toContain('class="seat-total">98<');
    expect(html).toContain("50 for a majority");
    expect(count(html, /data-vacant=""/g)).toBe(1);
    expect(html).not.toContain("Delegates (non-voting)");
    expect(seatSummary(c)).toBe("97 members, 1 vacant, of 98 seats.");
  });
});

describe("a chamber with no stated total", () => {
  // Puerto Rico's House grows after an election to seat the minority, so no total is stored.
  const pr = Array.from({ length: 53 }, (_, i) => seat(i, "Partido Nuevo Progresista", String(i)));
  const c = seatCount(null, pr.length);

  it('says "53 seats filled" and gives no majority line or vacancies', () => {
    expect(c).toEqual({ seats: null, filled: 53, vacant: 0, needed: null, delegates: 0 });
    const html = renderToStaticMarkup(<SeatChart seats={pr} mode="party" label="Seats" count={c} />);
    expect(html).toContain('class="seat-total">53<');
    expect(html).toContain("seats filled");
    expect(html).not.toContain("for a majority");
    expect(count(html, /data-vacant=""/g)).toBe(0);
    expect(seatSummary(c)).toBe("53 seats filled; the chamber's total is not recorded.");
    expect(controlNote(null, { majority: null, seats: null })).toBe("No party holds a majority of the seats filled.");
    expect(seatChartHref({ id: "pr-upper", name: "Senate", kind: "upper" })).toBe("/people?leg=pr&makeup=upper");
    expect(seatChartHref({ id: "us-lower", name: "House", kind: "lower" })).toBe("/people?leg=us");
  });
});

describe("a stated total of zero", () => {
  it("is read as not recorded", () => {
    expect(seatCount(0, 5).seats).toBeNull();
  });
});
