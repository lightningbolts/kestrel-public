// K-76 (decision 0083): one type scale, one gap after a heading and before a source line, and a
// phone layout where charts keep their label size, tables stack, and the workspace tree is a drawer.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { BarChart, MIN_CHART_BILLS, type BarRow } from "@/components/Dashboard";
import type { Figure } from "@/lib/data/dashboards";
import { zoneName } from "@/lib/format";
import { siteCss } from "./k377-css";

vi.mock("next/navigation", () => ({ usePathname: () => "/w/x" }));
const { WorkspaceFrame, FoldersButton } = await import("@/components/WorkspaceFrame");

const WEB = join(__dirname, "..");
const read = (path: string) => readFileSync(join(WEB, path), "utf8");
const css = siteCss();
const stripComments = (s: string) => s.replace(/\/\*[\s\S]*?\*\//g, "");

describe("type scale", () => {
  it("defines the seven tokens", () => {
    for (const t of ["display", "title", "section", "sub", "body", "row", "small"]) {
      expect(css).toMatch(new RegExp(`--text-${t}:\\s*[\\d.]+px`));
    }
  });

  it("uses a token for every font size outside the listed control exceptions", () => {
    const allowed = [".btn.small", '.finder input[type="text"]', ".search-close", "h1", ".tile-label"];
    const raw: string[] = [];
    for (const m of stripComments(css).matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
      const selector = m[1]!.trim().split("\n").pop()!.trim();
      if (!/font-size:\s*[\d.]+px/.test(m[2]!)) continue;
      if (!allowed.some((a) => selector.split(",").some((s) => s.trim().endsWith(a)))) raw.push(selector);
    }
    expect(raw).toEqual([]);
    expect(read("components/map/map.css")).not.toMatch(/font-size:\s*[\d.]+px/);
  });

  it("gives h4 and .muted a rule", () => {
    expect(css).toMatch(/\nh4 \{[^}]*var\(--text-small\)/);
    expect(css).toMatch(/\n\.muted \{ color: var\(--muted\); \}/);
  });

  it("sets one gap after a heading and none before a source line, at zero specificity", () => {
    expect(css).toContain(":is(section, .section) > :is(h2, h3) { margin-bottom: 12px; }");
    expect(css).toContain(
      ":where(section, .section) > :where(h2, h3) + *, :where(.section-head) + * { margin-top: 0; }",
    );
    expect(css).toContain(":where(:is(p, ul, ol, dl):has(+ .source)) { margin-bottom: 0; }");
  });
});

function fig(i: number, value: number): Figure {
  return {
    id: `00000000-0000-0000-0000-00000000000${i}`,
    chamberId: null,
    grp: `g${i}`,
    label: `Member ${i}`,
    measure: "sponsored",
    value,
    kind: "bills",
    ord: i,
  } as Figure;
}

describe("bar chart", () => {
  const rows: BarRow[] = [
    { fig: fig(1, 40), label: "Alvarez", href: "/people/a", suffix: { text: "D-15", party: "Democratic" } },
    { fig: fig(2, 10), label: "Brooks", suffix: { text: "R-3", party: "Republican" } },
  ];

  it("draws HTML bars, not a scaled SVG", () => {
    const html = renderToStaticMarkup(
      <BarChart rows={rows} billCount={MIN_CHART_BILLS} caption="Bills sponsored" valueHeading="Bills" />,
    );
    expect(html).not.toContain("<svg");
    expect(html).toContain('data-chart=""');
    expect(html).toContain('class="bar-label" data-label=""');
    expect(html).toContain("--w:1");
    expect(html).toContain("--w:0.25");
    // The bar's value links to its figure (the data-figure marker went in K-325, decision 0398).
    expect(html).toContain('href="/dashboards/figures/00000000-0000-0000-0000-000000000001"');
  });

  it("puts each label over its bar whenever the chart is narrow, not only on a phone", () => {
    expect(css).toMatch(/\.chart \{[^}]*container-type: inline-size/);
    expect(css).toMatch(/@container \(max-width: 560px\) \{\s*\.bar-row \{ grid-template-columns: minmax\(0, 1fr\)/);
  });

  it("keeps the party fills on the chamber makeup bar", () => {
    // K-163 draws the makeup bar as the shared stacked seat bar (components/SeatBar.tsx).
    for (const p of ["dem", "rep", "ind"]) expect(css).toContain(`.seatbar-part.party-${p} { background: var(--${p}); }`);
  });

  it("is a table below the bill threshold", () => {
    const html = renderToStaticMarkup(
      <BarChart rows={rows} billCount={MIN_CHART_BILLS - 1} caption="Bills sponsored" valueHeading="Bills" />,
    );
    expect(html).toContain("data-chart-table");
    expect(html).not.toContain("bar-row");
  });
});

describe("stacked tables on a phone", () => {
  it("stacks the roll call, the breaks, and the version list", () => {
    const vote = read("components/VoteDetail.tsx");
    // The roll call adds its own class for its fixed columns (K-326): "t stack roll-call".
    expect(vote.match(/className="t stack(?: [\w-]+)?"/g)?.length).toBeGreaterThanOrEqual(2);
    for (const l of ["Vote", "Party majority"]) expect(vote).toContain(`data-label="${l}"`);
    // The place column is labeled "District" or, on the U.S. Senate, "State" (K-330); k330-vote-pages renders both.
    expect(vote).toContain("data-label={place}");
    const diff = read("components/VersionDiff.tsx");
    expect(diff).toContain('className="t stack"');
    for (const l of ["Date", "Pages", "Summary"]) expect(diff).toContain(`data-label="${l}"`);
  });
});

describe("workspace drawer", () => {
  it("renders closed, with a button that controls the tree", () => {
    const html = renderToStaticMarkup(
      <WorkspaceFrame tree={<button type="button">Inbox</button>}>
        <FoldersButton label="Workspace" />
      </WorkspaceFrame>,
    );
    expect(html).toContain('data-drawer="closed"');
    expect(html).toContain('id="ws-folders"');
    expect(html).toContain('aria-controls="ws-folders"');
    expect(html).toContain('aria-expanded="false"');
  });

  it("applies the drawer only with scripts, so the tree stays stacked without them", () => {
    // K-434 (decision 0492): the drawer, now a sheet, applies at 900 px and below.
    expect(css).toContain("@media (max-width: 900px) and (scripting: enabled)");
  });

  it("keeps Tab inside the open drawer", () => {
    const src = read("components/WorkspaceFrame.tsx");
    expect(src).toContain('e.key !== "Tab"');
    expect(src).toMatch(/active === last\)[\s\S]*first\.focus\(\)/);
  });
});

describe("time zone names", () => {
  it("names the zone, not the abbreviation", () => {
    expect(zoneName("America/Los_Angeles")).toBe("Pacific Time");
    expect(zoneName("America/New_York")).toBe("Eastern Time");
  });
});

describe("copy", () => {
  it("states the figure page's singular and its explanation on the meta line", () => {
    const page = read("app/(public)/dashboards/figures/[id]/page.tsx");
    expect(page).toContain('referred: { one: "bill referred to committee", many: "bills referred to committee" }');
    expect(page).toContain("meta={measureWords(f).behind}");
    expect(page).toContain("No bills match this figure.");
  });

  it("says what a vote switcher cast in Aye and Nay", () => {
    const reason = "`Voted Aye on ${plural(ayes, \"roll call\")}, Nay on ${formatCount(nays)}`";
    expect(read("lib/data/drafts.ts")).toContain(reason);
  });
});
