// K-604: the dashboards at 375 px and their honest words (full-pass report F1, F3, F11, F27, F28,
// F30, F22, and the audit #6 correction).
import { readFileSync } from "node:fs";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: () => {} }),
  useSearchParams: () => new URLSearchParams(),
}));
import { MakeupPanel } from "@/components/DashboardPanels";
import { DistrictTable, UnplacedMembersNote, districtShortName } from "@/components/DistrictTable";
import { LegislatureTable } from "@/components/NationalMap";
import { MapLegend } from "@/components/map/MapParts";
import type { Figure, Panel } from "@/lib/data/dashboards";
import type { DistrictDatum } from "@/lib/map/modes";

const read = (path: string) => readFileSync(new URL(`../${path}`, import.meta.url), "utf8");
const text = (html: string) => html.replace(/<[^>]+>/g, "").replace(/&#x27;/g, "'").replace(/&amp;/g, "&");
const css = (path: string) => read(path).replace(/\/\*[\s\S]*?\*\//g, "");

/** Every rule whose selector names `sel`, as [selector, body]. */
function rules(source: string, sel: string): [string, string][] {
  return [...source.matchAll(/([^{}]+)\{([^{}]*)\}/g)]
    .filter((m) => m[1]!.includes(sel))
    .map((m) => [m[1]!.trim(), m[2]!]);
}

function district(name: string): DistrictDatum {
  return {
    id: "00000000-0000-0000-0000-000000000001",
    map: "nh-lower",
    code: "1",
    name,
    party: "dem",
    members: [["00000000-0000-0000-0000-000000000002", "Kris Schultz", "Democratic"]],
    figures: {},
  };
}

describe("the district table names its districts", () => {
  it("shows the district's own name, not the chamber prefix", () => {
    expect(districtShortName("New Hampshire State House District Belknap 01")).toBe("Belknap 01");
    expect(districtShortName("Washington State House District 1")).toBe("1");
    expect(districtShortName("Massachusetts 1st Barnstable District")).toBe("Massachusetts 1st Barnstable District");
    const html = renderToStaticMarkup(
      <DistrictTable name="New Hampshire House" districts={[district("New Hampshire State House District Belknap 01")]} />,
    );
    expect(html).toContain("Belknap 01");
    expect(html).not.toContain("New Hampshire State House District Belknap 01");
  });

  it("says how many members the map could not place, in either wording", () => {
    const floterial = renderToStaticMarkup(<UnplacedMembersNote count={55} total={382} floterial />);
    expect(text(floterial)).toBe(
      "55 of 382 members sit in floterial districts that overlap multiple base districts and are not shown on this map.",
    );
    const other = renderToStaticMarkup(<UnplacedMembersNote count={2} total={49} floterial={false} />);
    expect(text(other)).toBe("2 of 49 members have no mapped district and are not shown on this map.");
    expect(renderToStaticMarkup(<UnplacedMembersNote count={0} total={49} floterial={false} />)).toBe("");
  });
});

describe("a nonpartisan chamber shows no majority line", () => {
  let seq = 0;
  const fig = (measure: string, value: number, extra: Partial<Figure> = {}): Figure =>
    ({
      id: `00000000-0000-0000-0000-${String(++seq).padStart(12, "0")}`,
      chamberId: "ne-unicameral",
      grp: "Nonpartisan",
      label: "",
      measure,
      value,
      kind: "members",
      ord: 0,
      ...extra,
    }) as Figure;
  const panel = (parties: Figure[], control: Record<string, unknown> = {}): Panel => ({
    scope: "ne",
    panel: "makeup",
    jurisdictionId: "ocd-jurisdiction/country:us/state:ne/government",
    sessionId: null,
    sessionName: "109",
    sessionIdentifier: "109",
    computedAt: new Date("2026-12-06T00:00:00Z"),
    sources: [],
    facts: { control },
    figures: parties,
    timeZone: "America/Chicago",
  });
  const chambers = [{ id: "ne-unicameral", name: "Legislature", kind: "unicameral" }];

  it("leaves out 'Nonpartisan members hold a majority. 25 of 49 seats make a majority.'", () => {
    const html = renderToStaticMarkup(
      <MakeupPanel
        panel={panel([fig("seats", 49), fig("seats", 49, { grp: "*" })], { "ne-unicameral": { majority: "Nonpartisan", seats: 49 } })}
        chambers={chambers}
        noParty="nonpartisan"
      />,
    );
    expect(text(html)).not.toMatch(/majority/i);
    expect(html).toContain("Members sitting");
  });

  it("still states the majority when members belong to parties", () => {
    const dem = fig("seats", 30, { grp: "Democratic" });
    const rep = fig("seats", 19, { grp: "Republican" });
    const html = renderToStaticMarkup(
      <MakeupPanel
        panel={panel([dem, rep, fig("seats", 49, { grp: "*" })], {
          "ne-unicameral": { majority: "Democratic", seats: 49, needed: 25 },
        })}
        chambers={chambers}
        noParty={null}
      />,
    );
    expect(text(html)).toContain("Democrats hold a majority. 25 of 49 seats make a majority.");
  });
});

describe("the Every legislature table stacks on a phone", () => {
  const row = {
    abbr: "wa",
    name: "Washington",
    title: "Washington State Legislature",
    kind: "state",
    sessionName: "2025-2026",
    computedAt: new Date("2026-12-06T00:00:00Z"),
    sources: [],
    timeZone: "America/Los_Angeles",
    notCurrent: [],
    reasons: {},
    figures: {
      introduced: { id: "f1", chamberId: "wa-lower", grp: "", label: "", measure: "introduced", value: 400, kind: "bills", ord: 0 },
      enacted: { id: "f2", chamberId: "wa-lower", grp: "", label: "", measure: "enacted", value: 40, kind: "bills", ord: 0 },
      acted_7d: { id: "f3", chamberId: "wa-lower", grp: "", label: "", measure: "acted_7d", value: 12, kind: "bills", ord: 0 },
    },
    chambers: [],
    makeup: null,
    representation: {},
    senators: [],
    law: undefined,
  };
  it("marks the table as stacked and labels its short phone columns", () => {
    const html = renderToStaticMarkup(<LegislatureTable rows={[row as never]} sort="name" dir="asc" />);
    expect(html).toMatch(/<table[^>]*class="t stack"[^>]*data-legislatures=""/);
    expect(html).toContain('data-label="Bills"');
    expect(html).toContain('data-label="Enacted"');
    expect(html).toContain('data-label="Last 7 days"');
  });

  it("draws the three figures in one row under the name, under 100 px tall", () => {
    const source = css("app/styles/dashboards.css");
    const tr = rules(source, ".dash-table-five [data-legislatures].t.stack tbody tr")
      .map(([, body]) => body)
      .join("");
    expect(tr).toContain("display: grid");
    expect(tr).toContain("grid-template-columns: repeat(3, minmax(0, 1fr))");
    const hidden = rules(source, ":nth-child(17)").map(([, body]) => body).join("");
    expect(hidden).toContain("display: none");
    expect(rules(source, "td[data-label]").map(([, body]) => body).join("")).toContain("display: inline");
  });
});

describe("the map and date controls fit a phone", () => {
  const map = css("components/map/map.css");
  it("caps the map, slider, and address row at the page's width", () => {
    expect(rules(map, ".kmap-controls, .kmap-tb, .kmap-range").map(([, b]) => b).join("")).toContain("max-width: 100%; min-width: 0");
    expect(rules(map, ".krange").map(([, b]) => b).join("")).toContain("max-width: 100%; min-width: 0");
    expect(rules(map, ".kmap-tb, .kmap-tb[data-tb=\"view\"]").map(([, b]) => b).join("")).toContain("flex-wrap: wrap");
    expect(
      rules(css("app/styles/dashboards.css"), ".dash, .dash .panel, .dash-bands > section")
        .map(([, b]) => b)
        .join(""),
    ).toContain("max-width: 100%; min-width: 0");
  });

  it("folds the legend under a details disclosure with a 44 px summary", () => {
    const html = renderToStaticMarkup(<MapLegend title="Party unity" />);
    expect(html).toContain('<details class="kmap-legend"');
    expect(html).toContain('<summary class="kmap-legend-summary">Legend</summary>');
    expect(rules(map, ".kmap-legend-summary").map(([, b]) => b).join("")).toContain("min-height: var(--control-h)");
  });

  it("gives the law outline rows and the date picker the touch control height", () => {
    const dash = css("app/styles/dashboards.css");
    expect(rules(dash, ".law-outline-row").map(([, b]) => b).join("")).toContain("min-height: var(--control-h)");
    expect(rules(map, ".krange-cal-btn, .krange-cal-nav").map(([, b]) => b).join("")).toContain(
      "width: var(--control-h); height: var(--control-h)",
    );
  });

  it("removes the all-caps transform from the Beyond legislation kicker", () => {
    expect(rules(css("app/styles/dashboards.css"), ".dash .law-hub-kicker").map(([, b]) => b).join("")).toContain(
      "text-transform: none",
    );
  });
});
