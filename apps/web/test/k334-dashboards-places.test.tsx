// K-334 Done when: Puerto Rico and Vermont parties keep their own short forms in the neutral
// color; a one-chamber legislature (D.C., Nebraska) lists no "both chambers" or "second chamber"
// stage and no all-chambers row, and D.C. sends bills "To the Mayor"; the place-name helper
// gives "the United States" and "the District of Columbia"; the map date reads "Jul 1, 2025".
// Decision 0406.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { BarChart, FigureTable, figureTitle, type BarRow } from "@/components/Dashboard";
import { BipartisanPanel, BottlenecksPanel, noPartyReason, PacePanel } from "@/components/DashboardPanels";
import type { Chamber, Figure, Panel } from "@/lib/data/dashboards";
import { placeLabel, placeName } from "@/lib/congress";
import { COPY } from "@/lib/map/copy";
import { MODES } from "@/lib/map/modes";
import { partyKey, partyLetter, partySuffix } from "@/lib/party";
import { soleChamber, stageLabel, stagesFor, PIP_STAGES } from "@/lib/stages";

const source = (p: string) => readFileSync(join(__dirname, "..", p), "utf8");

let n = 0;
function fig(over: Partial<Figure>): Figure {
  n += 1;
  return {
    id: `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`,
    chamberId: null,
    grp: "",
    label: "",
    measure: "bills",
    value: 0,
    kind: "bills",
    ord: n,
    ...over,
  } as Figure;
}

function panel(scope: string, name: Panel["panel"], figures: Figure[], facts: Record<string, unknown> = {}): Panel {
  return {
    scope,
    panel: name,
    jurisdictionId: scope,
    sessionId: "s",
    sessionName: "2025-2026",
    sessionIdentifier: "2025",
    computedAt: new Date("2026-11-30T12:00:00Z"),
    sources: [],
    facts,
    figures,
    timeZone: "America/New_York",
  };
}

// The chambers as the seed stores them: D.C.'s Council and Nebraska's Legislature are each the
// only chamber; Washington has two and a joint group.
const DC: Chamber[] = [{ id: "dc-upper", name: "Council", kind: "unicameral" }];
const NE: Chamber[] = [{ id: "ne-upper", name: "Legislature", kind: "unicameral" }];
const WA: Chamber[] = [
  { id: "wa-lower", name: "House", kind: "lower" },
  { id: "wa-upper", name: "Senate", kind: "upper" },
  { id: "wa-joint", name: "Joint", kind: "joint" },
];

describe("party short forms", () => {
  // The names Open States stores for Puerto Rico (services/ingest/tests/fixtures/k302), and the rest.
  it.each([
    ["Partido Nuevo Progresista", "PNP"],
    ["Partido Popular Democrático", "PPD"],
    ["Partido Independentista Puertorriqueño", "PIP"],
    ["Proyecto Dignidad", "PD"],
    ["Progressive", "Prog"],
    ["New Progressive", "PNP"],
  ])("%s is %s, in the neutral color", (name, abbr) => {
    expect(partyLetter(name)).toBe(abbr);
    expect(partySuffix(name, "36")).toBe(`${abbr}-36`);
    expect(partyKey(name)).toBe("ind");
  });

  it("keeps D, R and I, and the first letter for any other party", () => {
    expect(partySuffix("Democratic", "15")).toBe("D-15");
    expect(partySuffix("Republican")).toBe("R");
    expect(partySuffix("Independent", "2")).toBe("I-2");
    expect(partySuffix("Libertarian", "4")).toBe("L-4");
    expect(partySuffix(null, "4")).toBe("");
  });
});

describe("a one-chamber legislature", () => {
  it("knows its one chamber, and that Washington has two", () => {
    expect(soleChamber(DC)).toBe("Council");
    expect(soleChamber(NE)).toBe("Legislature");
    expect(soleChamber(WA)).toBeNull();
  });

  it("lists no second-chamber stage, and D.C. sends bills to the Mayor", () => {
    const dc = stagesFor("Council").map((s) => stageLabel(s, "dc", "Council"));
    expect(dc).toEqual(["Introduced", "In committee", "Passed committee", "Passed the Council", "To the Mayor", "Enacted"]);
    const ne = stagesFor("Legislature").map((s) => stageLabel(s, "ne", "Legislature"));
    expect(ne.join("|")).not.toMatch(/both chambers|second chamber|origin chamber/i);
    expect(ne).toContain("To the governor");
    expect(stagesFor(null)).toEqual(PIP_STAGES);
    expect(stageLabel("passed_both", "wa")).toBe("Passed both chambers");
    expect(stageLabel("to_executive", "us")).toBe("To the President");
  });

  it("civic tools list the stages for the legislature's own chambers", () => {
    const civic = source("app/(public)/civic/page.tsx");
    expect(civic).toContain("stagesFor(sole)");
    expect(civic).toContain("stageLabel(s, state.abbr, sole)");
    expect(civic).not.toContain("PIP_STAGES");
  });

  it("the dashboard's stage chart has no second-chamber stage", () => {
    const stages = PIP_STAGES.map((s) => fig({ chamberId: "dc-upper", grp: s, label: s, value: s === "passed_both" ? 4 : s === "introduced" ? 30 : 0 }));
    const html = renderToStaticMarkup(<BottlenecksPanel panel={panel("dc", "bottlenecks", stages)} chambers={DC} />);
    expect(html).not.toMatch(/both chambers|second chamber|origin chamber/i);
    expect(html).toContain("Passed the Council");
    expect(html).toContain("To the Mayor");
  });

  it("the pace caption does not say both chambers", () => {
    const pace = [fig({ measure: "passed", grp: "2025", label: "2025-2026", value: 3 })];
    const html = renderToStaticMarkup(<PacePanel panel={panel("ne", "pace", pace)} chambers={NE} />);
    expect(html).not.toMatch(/both chambers/i);
  });

  it("the bipartisan table has no all-chambers row", () => {
    const totals = [
      fig({ chamberId: "ne-upper", grp: "*", label: "Legislature", measure: "bipartisan_share", value: 40 }),
      fig({ chamberId: null, grp: "*", label: "Both chambers", measure: "bipartisan_share", value: 40 }),
    ];
    const html = renderToStaticMarkup(<BipartisanPanel panel={panel("ne", "bipartisan", totals)} chambers={NE} />);
    expect(html).toContain("Legislature");
    expect(html).not.toContain("Both chambers");
    const wa = renderToStaticMarkup(
      <BipartisanPanel
        panel={panel("wa", "bipartisan", [
          fig({ chamberId: "wa-lower", grp: "*", label: "House", measure: "bipartisan_share", value: 40 }),
          fig({ chamberId: null, grp: "*", label: "Both chambers", measure: "bipartisan_share", value: 40 }),
        ])}
        chambers={WA}
      />,
    );
    expect(wa).toContain("Both chambers");
  });

  it("Nebraska's bipartisan panel gives the nonpartisan reason, not missing sponsor records", () => {
    const makeup = panel("ne", "makeup", [
      fig({ chamberId: "ne-upper", grp: "*", measure: "seats", value: 49 }),
      fig({ chamberId: "ne-upper", grp: "Nonpartisan", measure: "seats", value: 49 }),
    ]);
    expect(noPartyReason(makeup)).toBe("nonpartisan");
    const html = renderToStaticMarkup(<BipartisanPanel panel={panel("ne", "bipartisan", [])} chambers={NE} noParty="nonpartisan" />);
    expect(html).toContain(COPY.blank.reasons.nonpartisan_cosponsor);
    expect(html).not.toContain("Sponsor records are not available");
    const pr = panel("pr", "makeup", [fig({ chamberId: "pr-lower", grp: "Partido Nuevo Progresista", measure: "seats", value: 36 })]);
    expect(noPartyReason(pr)).toBe("no_major_parties");
    const wa = panel("wa", "makeup", [fig({ chamberId: "wa-lower", grp: "Democratic", measure: "seats", value: 58 })]);
    expect(noPartyReason(wa)).toBeNull();
    expect(noPartyReason(null)).toBeNull();
  });
});

describe("place names", () => {
  it('gives "the United States", "the District of Columbia", or the state', () => {
    expect(placeName({ abbr: "us", kind: "federal", name: "United States" })).toBe("the United States");
    expect(placeName({ abbr: "dc", name: "District of Columbia" })).toBe("the District of Columbia");
    expect(placeName({ abbr: "wa", name: "Washington" })).toBe("Washington");
    expect(placeName({ abbr: "az" })).toBe("Arizona");
  });

  it("names the place in a crumb without the article", () => {
    expect(placeLabel({ abbr: "az" })).toBe("Arizona");
    expect(placeLabel({ abbr: "us" })).toBe("Congress");
    expect(placeLabel({ abbr: "dc" })).toBe("District of Columbia");
  });

  it("civic tools head the how-a-bill-becomes-law part with it", () => {
    const civic = source("app/(public)/civic/page.tsx");
    expect(civic).toContain("const place = placeName(state)");
    expect(civic).toContain("title={`How a bill becomes law in ${place}`}");
    expect(civic).not.toMatch(/\{state\.name\}/);
    expect(civic).toContain("generateMetadata");
    // An unknown legislature still has the crumbs and a way back.
    expect(civic).toMatch(/We do not cover that legislature\. <Link href="\/bills">/);
  });

  it("the district map crumb names the state, not its postal code", () => {
    const page = source("app/(public)/dashboards/districts/[map]/page.tsx");
    expect(page).toContain("placeLabel(");
    expect(page).not.toContain("m.abbr.toUpperCase()");
  });
});

describe("dashboard details", () => {
  it("the map date reads Jul 1, 2025", () => {
    expect(COPY.residentsPerSeat).toBe("Estimated residents per seat (Jul 1, 2025)");
    expect(MODES.representation.words).toContain("Estimated Jul 1, 2025 residents");
    expect(source("app/(public)/dashboards/figures/[id]/page.tsx")).not.toContain("July 1");
  });

  it("committee names take the name style and topics do not", () => {
    const rows: BarRow[] = [
      { fig: fig({ value: 30 }), label: "Transportation", href: "/committees/wa-1", entity: true },
      { fig: fig({ value: 20 }), label: "Health", href: "/bills?topic=health" },
    ];
    for (const html of [
      renderToStaticMarkup(<BarChart rows={rows} billCount={50} caption="c" valueHeading="Bills" />),
      renderToStaticMarkup(<FigureTable rows={rows} caption="c" valueHeading="Bills" />),
    ]) {
      expect(html).toMatch(/<a class="person-link" href="\/committees\/wa-1">Transportation<\/a>/);
      expect(html).toMatch(/<a href="\/bills\?topic=health">Health<\/a>/);
    }
  });

  it("chart values are links like every other figure", () => {
    const html = renderToStaticMarkup(
      <BarChart rows={[{ fig: fig({ value: 30 }), label: "A" }]} billCount={50} caption="c" valueHeading="Bills" />,
    );
    expect(html).toMatch(/<a class="fig bar-value" href="\/dashboards\/figures\/[^"]+">30<\/a>/);
    expect(source("components/Dashboard.tsx")).not.toMatch(/<a href=\{figureHref/);
  });

  it('does not write "Joint committees: committees"', () => {
    const fs = [fig({ chamberId: null, grp: "c1", label: "Joint Rules", measure: "referred", value: 3 })];
    const html = renderToStaticMarkup(<BottlenecksPanel panel={panel("wa", "bottlenecks", fs)} chambers={WA} />);
    expect(html).toContain("<h3>Joint committees</h3>");
    expect(html).not.toContain("Joint committees: committees");
  });

  it("a figure title leaves out a label its words repeat", () => {
    expect(figureTitle("Bills acted on in the last 7 days", "0", "bills acted on in the last seven days")).toBe(
      "0 bills acted on in the last seven days",
    );
    expect(figureTitle("Enacted", "12", "bills enacted")).toBe("12 bills enacted");
    expect(figureTitle("Democrats", "58", "seats")).toBe("Democrats: 58 seats");
    expect(figureTitle("Bills sponsored this session", "12", "bills sponsored")).toBe("Bills sponsored this session: 12 bills sponsored");
  });

  it("a district with no figure says why in visible text", () => {
    // The table and its reasons moved into DistrictTable (K-415, decision 0473).
    const page = source("app/(public)/dashboards/districts/[map]/page.tsx") + source("components/DistrictTable.tsx");
    expect(page).not.toMatch(/>\s*None\s*</);
    expect(page).toContain("data-blank-reasons");
  });
});
