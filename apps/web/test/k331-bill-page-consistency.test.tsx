// K-331 (decision 0403): bill pages read the same way. Source lines sit after their box, a version
// never read cites no read time, every source has a plain name, Congress's text names Congress,
// and compared bills show their numbers and stages the way the bill list does. Pure rendering: no
// database.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: () => {}, refresh: () => {}, replace: () => {} }),
  usePathname: () => "/bills/wa/2025-2026/hb-1000",
  useSearchParams: () => new URLSearchParams(),
}));

import { BillText, billPageTitle } from "@/components/BillText";
import { PolicySpread, SynthesisBox } from "@/components/Compare";
import { FiscalNotes, formatFte } from "@/components/FiscalNotes";
import { DetailedSummaryBox, RelatedBillsBox } from "@/components/MachineText";
import { OtherSources } from "@/components/OtherLegislatures";
import { PlainSummaryBox } from "@/components/PlainSummary";
import { LengthPanel } from "@/components/SummaryLengths";
import { committeeNoun } from "@/components/WeighIn";
import type { CompareBill, SpreadBill, Synthesis } from "@/lib/data/compare";
import type { FiscalPackage } from "@/lib/data/fiscalNotes";
import type { DetailedSummary, RelatedBill } from "@/lib/data/machineText";
import type { Summary, Version } from "@/lib/data/versions";
import { billTextAdapter, capitalizeFirst, legislatureNoun, sourceName } from "@/lib/sources";

const AT = new Date("2026-11-30T18:05:00Z");

const version: Version = {
  id: "00000000-0000-0000-0000-000000000001",
  label: "Original bill",
  note: null,
  versionDate: "2026-01-12",
  url: "https://lawfilesext.leg.wa.gov/biennium/2025-26/Pdf/Bills/House%20Bills/1000.pdf",
  pageCount: 3,
  hasText: true,
  fromScan: false,
  readAt: null,
};

const summary: Summary = {
  versionId: version.id,
  compareToId: null,
  style: "plain",
  model: "test-model",
  promptVersion: "1",
  body: "Changes the rules.",
  createdAt: AT,
  sentences: null,
  spanish: null,
};

/** One element of rendered markup: enough of a DOM to ask where a source line sits. */
type El = { tag: string; cls: string[]; parent: El | null; children: El[]; text: string };

const VOID = new Set(["area", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"]);

/** Render to static markup (well formed, so a tag stack is enough) and build the element tree. */
function dom(node: React.ReactNode): El {
  const html = renderToStaticMarkup(<>{node}</>);
  const root: El = { tag: "#root", cls: [], parent: null, children: [], text: "" };
  let at = root;
  for (const m of html.matchAll(/<(\/?)([a-zA-Z0-9]+)([^>]*?)(\/?)>|([^<]+)/g)) {
    if (m[5] !== undefined) {
      const t = m[5].replace(/&#x27;/g, "'").replace(/&amp;/g, "&");
      for (let e: El | null = at; e; e = e.parent) e.text += t;
      continue;
    }
    const [, close, tag, attrs] = m;
    if (close) {
      at = at.parent!;
      continue;
    }
    const cls = /class="([^"]*)"/.exec(attrs!)?.[1]?.split(/\s+/) ?? [];
    const el: El = { tag: tag!, cls, parent: at, children: [], text: "" };
    at.children.push(el);
    if (!VOID.has(tag!) && !m[4]) at = el;
  }
  return root;
}

function all(root: El, pick: (e: El) => boolean): El[] {
  return root.children.flatMap((c) => [...(pick(c) ? [c] : []), ...all(c, pick)]);
}
const has = (c: string) => (e: El) => e.cls.includes(c);
const tagged = (t: string) => (e: El) => e.tag === t;

/** Every source line is outside every box and follows one. */
function expectSourcesAfterBoxes(root: El) {
  const lines = all(root, has("source"));
  expect(lines.length).toBeGreaterThan(0);
  for (const line of lines) {
    for (let e = line.parent; e; e = e.parent) expect(e.cls, line.text).not.toContain("box");
    const siblings = line.parent!.children;
    const before = siblings[siblings.indexOf(line) - 1];
    expect(before?.cls ?? [], line.text).toContain("box");
  }
}

describe("no read, no read time", () => {
  it("cites the source of a bill whose text was never read without a read time", () => {
    for (const versions of [[], [version]]) {
      const html = renderToStaticMarkup(<BillText versions={versions} version={null} text={null} />);
      expect(html).not.toContain("last read time not recorded");
      expect(html).toContain("From the bill text on the Legislature&#x27;s website.");
    }
  });

  it("names govinfo for a federal bill's text", () => {
    const html = renderToStaticMarkup(<BillText versions={[]} version={null} text={null} abbr="us" />);
    // K-344 (P2): the writer's name for Congress's text is "the bill text on govinfo".
    expect(html).toContain("From the bill text on govinfo.");
    expect(html).not.toContain("Legislature");
  });
});

describe("source names", () => {
  it("names the Congress re-read in plain words, as govinfo", () => {
    expect(sourceName("congress-renormalize")).toBe(sourceName("govinfo-billstatus"));
    expect(sourceName("congress-renormalize")).not.toContain("renormalize");
  });

  it("names govinfo for federal bill text, the Legislature for a state's", () => {
    expect(sourceName(billTextAdapter("us"))).toBe("the bill text on govinfo");
    expect(sourceName(billTextAdapter("us"))).not.toContain("Legislature");
    expect(sourceName(billTextAdapter("wa"))).toBe("the bill text on the Legislature's website");
    expect(legislatureNoun("us")).toBe("Congress");
    expect(capitalizeFirst(legislatureNoun("wa"))).toBe("The Legislature");
  });

  it("captions the home map with its sources' span, and folds every source, the newest first", () => {
    const reads = [
      { adapter: "wa-wslws", asOf: new Date("2026-11-30T10:00:00Z") },
      { adapter: "openstates", asOf: new Date("2026-11-30T12:00:00Z") },
      { adapter: "ca-leginfo", asOf: new Date("2026-11-29T12:00:00Z") },
    ].sort((a, b) => b.asOf.getTime() - a.asOf.getTime());
    const root = dom(<OtherSources sources={reads} timeZone="America/Los_Angeles" />);
    const first = root.children[0]!;
    expect(first.cls).toContain("source");
    // The span of read times across the sources, never one source alone (K-404, decision 0462).
    expect(first.text).toBe("As of Nov 29, 2026, 4:00 AM PST to Nov 30, 2026, 4:00 AM PST, from 3 sources.");
    const fold = all(root, tagged("details"))[0]!;
    expect(all(fold, tagged("summary"))[0]!.text).toContain("View all 3 sources");
    expect(all(fold, tagged("li")).map((li) => li.text)).toEqual([
      "Open States, as of Nov 30, 2026, 4:00 AM PST",
      "Washington Legislative Web Services, as of Nov 30, 2026, 2:00 AM PST",
      "California Legislative Information's bulk files, as of Nov 29, 2026, 4:00 AM PST",
    ]);
  });
});

describe("source line after the box", () => {
  it("PlainSummaryBox", () => {
    expectSourcesAfterBoxes(dom(<PlainSummaryBox version={version} summary={summary} />));
  });

  it("LengthPanel", () => {
    const choice = {
      value: "plain",
      label: "Plain",
      kind: "text",
      body: "Changes the rules.",
      model: "test-model",
      createdAt: AT,
      adapter: "bill-summary",
      partial: false,
      cited: null,
    } as const;
    expectSourcesAfterBoxes(dom(<LengthPanel choice={choice as never} version={version} textHref="/x/text" />));
  });

  it("DetailedSummaryBox and RelatedBillsBox", () => {
    const detail = {
      versionLabel: "Original bill",
      versionDate: "2026-01-12",
      inputChars: 10,
      textChars: 10,
      createdAt: AT,
      body: { overview: "It changes things.", changes: [], affected: [], money: [], dates: [], sections: [] },
    } as unknown as DetailedSummary;
    const related = [
      {
        billId: "b2",
        href: "/bills/or/2025/hb-2",
        abbr: "or",
        identifier: "HB 2",
        sessionName: "2025 Regular Session",
        title: "A bill",
        similarity: 0.8,
        sameJurisdiction: false,
        computedAt: AT,
      },
    ] as unknown as RelatedBill[];
    expectSourcesAfterBoxes(dom(<DetailedSummaryBox summary={detail} />));
    const root = dom(<RelatedBillsBox related={related} jurisdictionName="Washington" />);
    expectSourcesAfterBoxes(root);
    expect(all(root, (e) => e.tag === "a" && e.cls.includes("bill-no")).map((e) => e.text)).toEqual(["OR HB 2"]);
  });

  it("FiscalNotes, with the packages stacked", () => {
    const pkg = (id: number) =>
      ({
        packageId: id,
        status: "published",
        proposed: false,
        amendment: null,
        versionLabel: "Introduced",
        source: "tx-lbb",
        sourceUrl: "https://capitol.texas.gov/x.pdf",
        publishedOn: "2026-02-01",
        firstSeen: "2026-02-01",
        parseStatus: "link_only",
        notes: [],
        adapter: "tx-lbb-fiscal-notes",
        asOf: AT,
      }) as unknown as FiscalPackage;
    const root = dom(<FiscalNotes packages={[pkg(1), pkg(2)]} timeZone="America/Chicago" empty="None." fallback={null} />);
    // The fiscal panel has no box since K-597 (design spec: a box only around the bill text), so each
    // package's source line is outside every box and follows that package's body.
    const lines = all(root, has("source"));
    expect(lines).toHaveLength(2);
    for (const line of lines) {
      for (let e = line.parent; e; e = e.parent) expect(e.cls, line.text).not.toContain("box");
      const siblings = line.parent!.children;
      expect(siblings[siblings.indexOf(line) - 1]?.cls ?? [], line.text).toContain("fn-body");
    }
    expect(root.children[0]!.cls).toContain("stack");
    expect(formatFte(1234.5)).toBe("1,234.5");
    expect(formatFte(0.1 + 0.2)).toBe("0.3");
  });

  it("PolicySpread and SynthesisBox, with bill numbers and stage bars", () => {
    const spread = [
      { billId: "a", self: true, abbr: "wa", identifier: "HB 1000", href: "/a", title: "A", jurisdictionName: "Washington", stage: "in_committee", startedOn: "2026-01-12", similarity: null, computedAt: AT },
      { billId: "b", self: false, abbr: "or", identifier: "HB 2", href: "/b", title: "B", jurisdictionName: "Oregon", stage: "passed_origin", startedOn: "2026-02-01", similarity: 0.7, computedAt: AT },
    ] as unknown as SpreadBill[];
    const root = dom(<PolicySpread billId="a" spread={spread} />);
    expectSourcesAfterBoxes(root);
    expect(all(root, has("bill-no")).map((e) => e.text)).toEqual(["WA HB 1000", "OR HB 2"]);
    expect(all(root, has("stage")).filter((e) => e.parent!.tag === "td" && e.children.some(has("pips")))).toHaveLength(2);

    const bills = [
      { id: "a", abbr: "wa", identifier: "HB 1000" },
      { id: "b", abbr: "or", identifier: "HB 2" },
    ] as unknown as CompareBill[];
    const synthesis = {
      model: "test-model",
      createdAt: AT,
      overview: "Both do it.",
      common: [],
      differences: [{ topic: "Scope", bills: [{ billId: "a", approach: "Wide" }, { billId: "b", approach: "Narrow" }] }],
    } as unknown as Synthesis;
    const box = dom(<SynthesisBox synthesis={synthesis} bills={bills} stale={[]} />);
    expectSourcesAfterBoxes(box);
    expect(all(box, has("bill-no")).filter((e) => e.parent!.tag === "th").map((e) => e.text)).toEqual(["WA HB 1000", "OR HB 2"]);
  });
});

describe("bill page details", () => {
  it("drops a title's final period before the site name", () => {
    expect(billPageTitle("HB 1000", "Concerning the effective date.")).toBe("HB 1000, Concerning the effective date");
    expect(billPageTitle("HB 1000", "Concerning trees", "Text of ")).toBe("Text of HB 1000, Concerning trees");
  });

  it("names a committee in the weigh-in sentences", () => {
    expect(committeeNoun("Appropriations")).toBe("Appropriations committee");
    expect(committeeNoun("House Rules Committee")).toBe("House Rules Committee");
    expect(committeeNoun("Joint Committee on Finance")).toBe("Joint Committee on Finance");
  });
});
