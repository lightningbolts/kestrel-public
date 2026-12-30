// K-886: verify (1) dashboards map defaults to the displayed slider date window so states whose
// new session just started (e.g. CA 2027-2028) are compared apples-to-apples over the same
// calendar window, (2) U.S. Code citations with en-dashes (e.g. 42 U.S.C. 1397n–10) resolve
// cleanly instead of 404ing, and (3) mobile FooterGroup is a native <details> accordion whose
// motion stops under reduced motion (K-890 review, decision 0791).
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { defaultSpan, rangeStates, spanFromDay, spanToDay, type WeekSeries } from "@/lib/map/range";
import { citeParamFor, statutePath } from "@/lib/data/statutes";
import { FooterGroup } from "@/components/FooterGroup";
import type { MapLegislature } from "@/lib/map/mapStates";

const zeros = (n: number) => new Array<number>(n).fill(0);

describe("K-886 default dashboard map date window", () => {
  it("computes defaultSpan matching the slider's sessionStart-to-latest window and compares states apples-to-apples", () => {
    const caWeeks = { i: zeros(10), e: zeros(10), ie: zeros(10), a: zeros(10), b: zeros(10) };
    const waWeeks = { i: zeros(10), e: zeros(10), ie: zeros(10), a: zeros(10), b: zeros(10) };
    // CA had 800 bills earlier in the 2-year window + 100 in the brand-new session
    caWeeks.i[2] = 800;
    caWeeks.i[9] = 100;
    // WA had 500 bills in the same window
    waWeeks.i[2] = 500;
    const series: WeekSeries = {
      first: "2025-01-06",
      weeks: 10,
      computedAt: "2025-03-14T12:00:00Z",
      sessionStart: "2025-01-20",
      states: { ca: caWeeks, wa: waWeeks },
    };
    const span = defaultSpan(series);
    expect(spanFromDay(series, span)).toBe("2025-01-20");
    expect(spanToDay(series, span)).toBe("2025-03-14");

    const mk = (abbr: string, sessionBills: number, sessionName: string): MapLegislature =>
      ({
        abbr,
        name: abbr.toUpperCase(),
        sessionName,
        sources: [],
        timeZone: "America/Los_Angeles",
        notCurrent: [],
        reasons: {},
        makeup: null,
        senators: [],
        figures: { introduced: { id: `${abbr}-i`, measure: "introduced", value: sessionBills, bills: sessionBills } },
        chambers: [],
        representation: {},
      }) as unknown as MapLegislature;

    // Raw session totals had CA (100, new session) < WA (500, older session);
    // applying defaultSpan compares both states over the same window -> CA (900) > WA (500).
    const ranged = rangeStates(
      [mk("ca", 100, "2027-2028 Regular Session"), mk("wa", 500, "2025-2026 Regular Session")],
      series,
      span,
    );
    expect(ranged[0]!.figures.introduced!.value).toBe(900);
    expect(ranged[1]!.figures.introduced!.value).toBe(500);
  });
});

describe("K-886 U.S. Code en-dash citations", () => {
  it("accepts en-dash and em-dash U.S.C. cites and round-trips through statutePath", () => {
    const cites = ["42 U.S.C. 1397n\u201310", "42 U.S.C. 300gg\u20131", "26 U.S.C. 1\u20142"];
    for (const cite of cites) {
      const path = statutePath("us", cite);
      const slug = path.replace(/^\/law\/us\//, "");
      expect(citeParamFor("us", slug)).toBe(cite);
    }
    expect(citeParamFor("us", "42%20U.S.C.%201983;drop")).toBeNull();
  });
});

describe("K-886 mobile footer accordion", () => {
  it("renders native details disclosures and stops the chevron transition under reduced motion", () => {
    const html = renderToStaticMarkup(
      <FooterGroup
        heading="Legislatures"
        links={[
          ["/bills", "Bills"],
          ["/votes", "Votes"],
        ]}
      />,
    );
    expect(html).toContain('<details');
    expect(html).toContain('class="foot-group"');
    expect(html).toContain('<summary class="foot-group-head">');
    expect(html).toContain("<h2>Legislatures</h2>");
    expect(html).not.toContain("<button");
    expect(html).not.toContain("foot-group-panel");

    const css = readFileSync(resolve(process.cwd(), "app/globals.css"), "utf8");
    expect(css).toContain(".foot-group[open] .foot-chevron { transform: rotate(180deg); }");
    expect(css).toContain("@media (prefers-reduced-motion: reduce) { .foot-chevron { transition: none; } }");
    expect(css).not.toContain("grid-template-rows");
  });
});
