// K-604: the law pages' honest counts, pager, title case, history, and linked cites (full-pass
// report F4, F24, F25, F26, F40, F42, and the audit #6 correction).
import { readFileSync } from "node:fs";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => {} }) }));
import { CiteText, StatuteBillsList, StatuteChildren } from "@/components/Statutes";
import { ShadeLegend } from "@/components/LawViews";
import {
  citesInText,
  dedupeHistory,
  displayHeading,
  historyRefs,
  type ChildNode,
  type StatuteBill,
} from "@/lib/data/statutes";

const read = (path: string) => readFileSync(new URL(`../${path}`, import.meta.url), "utf8");
const text = (html: string) => html.replace(/<[^>]+>/g, "").replace(/&#x27;/g, "'").replace(/&amp;/g, "&");

function bill(n: number): StatuteBill {
  return {
    billId: `00000000-0000-0000-0000-${String(n).padStart(12, "0")}`,
    identifier: `HB ${1000 + n}`,
    title: `Bill ${n}`,
    session: "2025-2026",
    path: `/bills/wa/2025-2026/hb-${1000 + n}`,
    kinds: ["amends"],
    cites: ["RCW 46.61.010"],
    versionId: "00000000-0000-0000-0000-000000000001",
    versionLabel: "Engrossed",
    sectionOrdinal: 1,
    heading: "Sec. 1.",
    lastActionOn: "2026-03-12",
    stage: "in_committee",
  };
}

describe("statute headings are title case", () => {
  it("converts an all-caps heading and keeps stored mixed case", () => {
    expect(displayHeading("MOTOR VEHICLES.")).toBe("Motor Vehicles");
    expect(displayHeading("RULES OF THE ROAD")).toBe("Rules of the Road");
    expect(displayHeading("TITLE XLVII")).toBe("Title XLVII");
    expect(displayHeading("CHAPTER 46.61 RCW")).toBe("Chapter 46.61 RCW");
    expect(displayHeading("Minimum hourly wage.")).toBe("Minimum hourly wage.");
    expect(displayHeading(null)).toBeNull();
  });

  it("renders the heading in title case on the list, not the stored capitals", () => {
    const node: ChildNode = {
      cite: "RCW 49",
      level: "title",
      parentCite: null,
      heading: "LABOR REGULATIONS",
      officialUrl: "https://x.test/49",
      removed: false,
      depth: 0,
      sectionCount: 10,
      children: 1,
      bills: 2,
      activityAt: null,
    };
    const html = renderToStaticMarkup(<StatuteChildren abbr="wa" nodes={[node]} label="Titles" />);
    expect(html).toContain("Labor Regulations");
    expect(html).not.toContain("LABOR REGULATIONS");
  });
});

describe("a section's history and cites", () => {
  it("prints every session law once, even when versions repeat it", () => {
    const history =
      "2026 c 260 s 111; 2025 c 417 s 1311\n1971 ex.s. c 288 s 20 2026 c 260 s 111; 2025 c 417 s 1311";
    expect(historyRefs(history)).toEqual([
      "2026 c 260 s 111",
      "2025 c 417 s 1311",
      "1971 ex.s. c 288 s 20",
    ]);
    expect(dedupeHistory(history)).toBe("2026 c 260 s 111; 2025 c 417 s 1311; 1971 ex.s. c 288 s 20");
    expect(dedupeHistory("2025 c 1 s 1; 2019 c 236 s 2")).toBe("2025 c 1 s 1; 2019 c 236 s 2");
  });

  it("finds every RCW cite in the text and links only the stored ones", () => {
    const body =
      "This act adds a new section to chapter 39.114 RCW and amends RCW 39.114.010 and RCW 39.114.020, but not RCW 84.52.065.";
    expect(citesInText(body)).toEqual(["RCW 39.114.010", "RCW 39.114.020", "RCW 84.52.065"]);
    const html = renderToStaticMarkup(
      <CiteText text={body} abbr="wa" cites={["RCW 39.114.010", "RCW 39.114.020"]} />,
    );
    expect(html).toContain('<a href="/law/wa/RCW-39.114.010">RCW 39.114.010</a>');
    expect(html).toContain('<a href="/law/wa/RCW-39.114.020">RCW 39.114.020</a>');
    expect(html).not.toContain('href="/law/wa/RCW-84.52.065"');
    expect(html).toContain("RCW 84.52.065");
  });

  it("wires the duplicate-free history and linked text into the section page", () => {
    const page = read("app/(public)/law/[state]/[cite]/page.tsx");
    expect(page).toContain("dedupeHistory(current.history)");
    expect(page).toMatch(/<CiteText\s+text=\{para\}/);
    expect(page).toContain("displayHeading(node.heading)");
    // The "any session" table holds the sessions before this one, never the same five bills.
    // The page's reads live in lib/data/lawPages.ts since K-1052.
    expect(read("lib/data/lawPages.ts")).toMatch(/statuteBills\(\s*client,\s*code,\s*node,\s*BILL_LIMIT,\s*null,\s*null,\s*sessionId,?\s*\)/);
    expect(page).toContain("Bills that change it in earlier sessions");
  });
});

describe("the code's bill list pages", () => {
  it("shows one page of 50 rows under the summary and a next-page link", () => {
    const rows = Array.from({ length: 50 }, (_, i) => bill(i + 1));
    const html = renderToStaticMarkup(
      <StatuteBillsList
        bills={rows}
        abbr="wa"
        total={2828}
        start={1}
        nextHref="/law/wa?view=treemap&after=x&n=51"
        firstHref={null}
      />,
    );
    expect(html.match(/class="bill-no"/g)).toHaveLength(50);
    expect(text(html)).toContain("Bills 1 to 50 of 2,828.");
    expect(text(html)).toContain("Next 50 bills");
    expect(html).toContain('href="/law/wa?view=treemap&amp;after=x&amp;n=51"');
  });

  it("uses the keyset pager at 50 rows on the code's page", () => {
    const page = read("app/(public)/law/[state]/page.tsx");
    expect(read("lib/data/lawPages.ts")).toContain("statuteBills(client, code, null, PAGE_SIZE + 1, sessionId, after)");
    expect(page).toContain("StatuteBillsList");
    expect(read("components/Statutes.tsx")).toContain('nextLabel="Next 50 bills"');
    expect(read("components/Statutes.tsx")).toContain('rangeSummary({ one: "Bill", many: "Bills" }');
  });

  it("shows an empty list as plain text, not a bordered box", () => {
    const html = renderToStaticMarkup(
      <StatuteBillsList bills={[]} abbr="wa" total={0} start={1} nextHref={null} firstHref={null} />,
    );
    expect(html).toContain('<p class="empty">');
    expect(html).not.toContain("empty box");
  });
});

describe("the law views", () => {
  it("names the treemap in one word", () => {
    expect(read("components/LawViews.tsx")).toContain('treemap: "Treemap"');
  });

  it("says the shaded total counts a bill once for each part it changes", () => {
    const node = (cite: string, bills: number): ChildNode => ({
      cite,
      level: "chapter",
      parentCite: "RCW 46",
      heading: `${cite} heading`,
      officialUrl: "https://x.test/",
      removed: false,
      depth: 2,
      sectionCount: 10,
      children: 4,
      bills,
      activityAt: null,
    });
    const html = renderToStaticMarkup(<ShadeLegend nodes={[node("RCW 46.61", 36), node("RCW 46.62", 29)]} />);
    expect(text(html)).toContain("65 bills touch the parts below, counting a bill once for each part it changes");
  });

  it("opens the outline instead of the treemap below 640 px", () => {
    const css = read("app/styles/dashboards.css");
    expect(css).toContain(".law-phone-only { display: none; }");
    expect(css).toContain(".law-wide-only { display: none; }");
    expect(css).toContain(".law-phone-only { display: block; }");
    const root = read("app/(public)/law/[state]/page.tsx");
    expect(root).toContain('chosenView ? parseStatuteView(viewValue) : "outline"');
    expect(root).not.toContain("law-switch-wide");
    const page = read("app/(public)/law/[state]/[cite]/page.tsx");
    expect(page).toContain("law-phone-only");
    expect(page).toContain("law-wide-only");
  });
});
