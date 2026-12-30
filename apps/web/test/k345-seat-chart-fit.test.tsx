// K-345: every seat chart fits its viewBox, keeps clear of the total and majority line, and
// draws no two seats on top of each other (the Delaware Senate's 21 seats were cut off at the
// edges and ran into "11 for a majority").
import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { seatViewBox, semicircle, type Seat } from "@/lib/seats";
import { SeatChart } from "@/components/SeatChart";

// The total (20px serif, baseline y = -16; "435" is about 32 wide) and the line under it (7.5px,
// baseline y = -2; "11 for a majority" is about 54 wide), in SVG units.
const TEXT = [
  { left: -17, right: 17, top: -32, bottom: -14 },
  { left: -30, right: 30, top: -9, bottom: 2 },
];
// Every chamber size up to 60, then the sizes of real larger chambers.
const SIZES = [...Array.from({ length: 59 }, (_, i) => i + 2), 63, 70, 75, 98, 100, 101, 110, 120, 150, 163, 203, 400, 435];

function circles(n: number) {
  return semicircle(n).map((p) => ({ cx: p.x * 100, cy: -p.y * 100, r: p.r * 100 }));
}

function box(viewBox: string) {
  const [x, y, w, h] = viewBox.split(" ").map(Number) as [number, number, number, number];
  return { left: x, top: y, right: x + w, bottom: y + h };
}

describe("seat chart layout (K-345)", () => {
  it("keeps every seat and its ring inside the viewBox", () => {
    for (let n = 1; n <= 435; n++) {
      const cs = circles(n);
      const b = box(seatViewBox(semicircle(n).map((p) => ({ r: p.r * 100 }))));
      expect(cs, `n=${n}`).toHaveLength(n);
      // One check per side for the seat that reaches farthest: a check per seat was 380,000 calls
      // and passed the 5 s limit on a busy machine. The ring is 0.45 r wide, centered on the edge.
      const reach = (side: (c: (typeof cs)[number], ring: number) => number) =>
        cs.map((c) => side(c, c.r * 1.225));
      expect(Math.min(...reach((c, ring) => c.cx - ring)), `n=${n}`).toBeGreaterThanOrEqual(b.left);
      expect(Math.max(...reach((c, ring) => c.cx + ring)), `n=${n}`).toBeLessThanOrEqual(b.right);
      expect(Math.min(...reach((c, ring) => c.cy - ring)), `n=${n}`).toBeGreaterThanOrEqual(b.top);
      expect(Math.max(...reach((c, ring) => c.cy + ring)), `n=${n}`).toBeLessThanOrEqual(b.bottom);
    }
  });

  it("keeps every seat clear of the total and the majority line", () => {
    for (let n = 2; n <= 435; n++) {
      const gaps = circles(n).flatMap((c) =>
        TEXT.map((t) => {
          const nx = Math.max(t.left, Math.min(c.cx, t.right));
          const ny = Math.max(t.top, Math.min(c.cy, t.bottom));
          return Math.hypot(c.cx - nx, c.cy - ny) - c.r;
        }),
      );
      expect(Math.min(...gaps), `n=${n}`).toBeGreaterThan(0);
    }
  });

  it("draws no two seats on top of each other", () => {
    for (const n of SIZES) {
      const cs = circles(n);
      let closest = Infinity;
      for (let i = 0; i < cs.length; i++) {
        for (let j = i + 1; j < cs.length; j++) {
          const a = cs[i]!;
          const b = cs[j]!;
          closest = Math.min(closest, Math.hypot(a.cx - b.cx, a.cy - b.cy) - a.r - b.r);
        }
      }
      expect(closest, `n=${n}`).toBeGreaterThan(0);
    }
  });

  it("draws the chart with the fitted viewBox", () => {
    const seats = Array.from({ length: 21 }, (_, i) => ({
      key: `s${i}`,
      personId: null,
      name: `Member ${i}`,
      party: i < 15 ? "Democratic" : "Republican",
      district: String(i + 1),
      position: null,
      brokeWithParty: false,
      chair: false,
    })) as unknown as Seat[];
    const html = renderToStaticMarkup(<SeatChart seats={seats} mode="party" label="Senate" />);
    expect(html).toContain(`viewBox="${seatViewBox(semicircle(21).map((p) => ({ r: Math.round(p.r * 10000) / 100 })))}"`);
    expect(html).not.toContain('viewBox="-108 -108 216 116"');
  });
});
