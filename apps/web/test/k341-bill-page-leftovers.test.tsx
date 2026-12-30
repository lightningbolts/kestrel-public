// K-341 (decision 0413): the bill page's leftovers from the Neon data review. One-chamber
// legislatures in the history and timeline, the text diff's source line, old ?version= links, and
// the summary panel's sources.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { HistoryLog } from "@/components/HistoryLog";
import { Timeline } from "@/components/Timeline";
import { VersionDiff } from "@/components/VersionDiff";
import { PanelSource } from "@/components/Dashboard";
import type { Action, Chamber, StageChange } from "@/lib/data/bills";
import type { Figure, Panel } from "@/lib/data/dashboards";

vi.mock("@/lib/auth", async (orig) => ({ ...(await orig<object>()), currentUserId: async () => null }));
vi.mock("@/lib/data/reps", async (orig) => ({ ...(await orig<object>()), readDistrictCookie: async () => null }));

const action = (id: string, actedOn: string, chamberId: string | null, actor: string | null, description: string) =>
  ({ id, actedOn, chamberId, actor, description }) as unknown as Action;

const council: Chamber[] = [{ id: "c1", name: "Council", kind: "unicameral" } as Chamber];
const nebraska: Chamber[] = [{ id: "n1", name: "Legislature", kind: "unicameral" } as Chamber];
const dcActions = [
  action("a1", "2025-01-07", "c1", null, "Introduced"),
  action("a2", "2025-03-04", "c1", null, "Passed final reading"),
  action("a3", "2025-03-10", null, "executive", "Transmitted to the Mayor"),
];

describe("one-chamber legislatures in the history and timeline", () => {
  it("names the Mayor, not the Governor, in D.C.'s history", () => {
    const html = renderToStaticMarkup(
      <HistoryLog actions={dcActions} originChamberId="c1" abbr="dc" chamberName={new Map([["c1", "Council"]])} />,
    );
    expect(html).toContain("Mayor");
    expect(html).not.toContain("Governor");
  });

  it("draws D.C.'s timeline with a Council lane and a Mayor lane, and no second chamber", () => {
    const stages = [{ from: "introduced", to: "to_executive", occurredOn: "2025-03-10" }] as unknown as StageChange[];
    const html = renderToStaticMarkup(
      <Timeline actions={dcActions} stages={stages} chambers={council} originChamberId="c1" abbr="dc" />,
    );
    expect(html).toContain("Mayor");
    expect(html).toContain("To the Mayor");
    expect(html).not.toContain("Governor");
    expect(html).not.toContain("Second chamber");
    expect(html.match(/class="btl-lane"/g)).toHaveLength(2);
  });

  it("draws Nebraska's timeline with no second-chamber lane", () => {
    const actions = [action("b1", "2025-01-09", "n1", null, "Introduced"), action("b2", "2025-04-01", null, "executive", "Signed")];
    const html = renderToStaticMarkup(
      <Timeline actions={actions} stages={[]} chambers={nebraska} originChamberId="n1" abbr="ne" />,
    );
    expect(html).not.toContain("Second chamber");
    expect(html).toContain("Governor");
    expect(html.match(/class="btl-lane"/g)).toHaveLength(2);
  });

  it("keeps two chamber lanes in a two-chamber legislature", () => {
    const chambers = [
      { id: "h", name: "House", kind: "lower" },
      { id: "s", name: "Senate", kind: "upper" },
    ] as Chamber[];
    const actions = [action("c1", "2025-01-09", "h", null, "Introduced"), action("c2", "2025-02-01", "s", null, "First reading")];
    const html = renderToStaticMarkup(<Timeline actions={actions} stages={[]} chambers={chambers} originChamberId="h" abbr="wa" />);
    expect(html.match(/class="btl-lane"/g)).toHaveLength(3);
    expect(html).toContain("Senate");
  });
});

describe("the text diff's source line", () => {
  const one = {
    id: "v1",
    label: "Introduced",
    note: null,
    versionDate: "2025-01-13",
    url: "https://example.test/1.pdf",
    pageCount: 3,
    hasText: true,
    fromScan: false,
  };

  it("names its source with no read time when no diff was read", () => {
    const html = renderToStaticMarkup(
      <VersionDiff href="/bills/wa/2025-2026/hb-1/text" abbr="wa" versions={[one]} pair={null} diff={null} summaries={[]} />,
    );
    expect(html).not.toContain("last read time not recorded");
    expect(html).toContain("From the bill text on the Legislature&#x27;s website.");
  });

  it("cites Congress's text for a federal bill, not the Legislature's website", () => {
    const html = renderToStaticMarkup(
      <VersionDiff href="/bills/us/119/hr-1/text" abbr="us" versions={[one]} pair={null} diff={null} summaries={[]} />,
    );
    expect(html).not.toContain("Legislature");
    expect(html).toContain("govinfo");
  });
});

/** What a page did: the redirect or 404 Next.js threw, or that it went on to load. */
async function outcome(page: Promise<unknown>): Promise<{ status?: number; location?: string; loaded?: true }> {
  try {
    await page;
    return { loaded: true };
  } catch (error) {
    const digest = String((error as { digest?: unknown }).digest ?? "");
    const redirect = /^NEXT_REDIRECT;[a-z]+;(.*);(\d{3});/.exec(digest);
    if (redirect) return { status: Number(redirect[2]), location: redirect[1] };
    if (digest.startsWith("NEXT_HTTP_ERROR_FALLBACK;404") || digest === "NEXT_NOT_FOUND") return { status: 404 };
    throw error;
  }
}

describe("old ?version= addresses", () => {
  const params = (state: string, session: string, id: string) => Promise.resolve({ state, session, id });

  it("is a 404 on an address that is not a bill route", async () => {
    const { default: BillPage } = await import("@/app/(public)/bills/[state]/[session]/[id]/page");
    const res = await outcome(BillPage({ params: params("wa", "2025", "<script>"), searchParams: Promise.resolve({ version: "x" }) }));
    expect(res).toEqual({ status: 404 });
  });

  it("redirects a bill route to its text page with each segment encoded", async () => {
    const { default: BillPage } = await import("@/app/(public)/bills/[state]/[session]/[id]/page");
    const res = await outcome(
      BillPage({ params: params("ca", "20252026%20Special%20Session%201", "abx1-2"), searchParams: Promise.resolve({ version: "x" }) }),
    );
    expect(res).toEqual({ status: 308, location: "/bills/ca/20252026%20Special%20Session%201/abx1-2/text?version=x" });
  });
});

describe("summary sources", () => {
  const fig = (measure: Figure["measure"]) => ({ id: `f-${measure}`, measure, value: 10 }) as unknown as Figure;
  const panel = (figures: Figure[]): Panel =>
    ({
      scope: "wa",
      panel: "summary",
      sessionName: null,
      computedAt: new Date("2025-03-01T12:00:00Z"),
      sources: [
        { adapter: "wa-legislature", asOf: "2025-03-01T10:00:00Z" },
        { adapter: "census-population", asOf: null },
      ],
      facts: {},
      figures,
      timeZone: "America/Los_Angeles",
    }) as unknown as Panel;

  it("leaves the Census out of the summary panel's line", () => {
    const html = renderToStaticMarkup(<PanelSource panel={panel([fig("introduced"), fig("residents_per_seat")])} />);
    expect(html).not.toContain("Census");
  });

  it("leaves the Census out of a figure page for any other figure", () => {
    const html = renderToStaticMarkup(<PanelSource panel={panel([fig("introduced")])} shown={[fig("introduced")]} />);
    expect(html).not.toContain("Census");
  });

  it("keeps the Census on a residents-per-seat figure's page", () => {
    const html = renderToStaticMarkup(<PanelSource panel={panel([fig("residents_per_seat")])} shown={[fig("residents_per_seat")]} />);
    expect(html).toContain("Census");
  });

  it("passes the figure page's figure to its source line", () => {
    const src = readFileSync(join(__dirname, "../app/(public)/dashboards/figures/[id]/page.tsx"), "utf8");
    expect(src).toMatch(/<PanelSource panel=\{panel\} shown=\{\[f\]\} \/>/);
  });
});
