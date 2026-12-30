// K-98 (decision 0142): a long list fits the board and the Gantt with far less scrolling, and the
// timelines are easier to read. The board sizes stage columns by their cards and names empty
// stages in one line; the Gantt is HTML with pinned axis and labels, a density, and a zoom; the
// bill timeline groups same-day actions and stacks stage names; the history prints each date once.
// Pure rendering: no database.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({ useRouter: () => ({ push: () => {} }) }));

import type { Action, BillRow } from "@/lib/data/bills";
import type { TimelineData } from "@/lib/data/timeline";
import { COMPACT_FROM, densityOf, folderParams, folderQuery } from "@/lib/folderView";
import { Board } from "@/components/Board";
import { CHART_MIN_BILLS, FolderTimeline } from "@/components/FolderTimeline";
import { FolderToolbar } from "@/components/FolderToolbar";
import { Timeline, stackLabels } from "@/components/Timeline";
import { HISTORY_SHOWN, HistoryLog } from "@/components/HistoryLog";

const row = (n: number, over: Partial<BillRow> = {}): BillRow => ({
  itemId: `item-${n}`,
  watchlistId: "w",
  billId: `bill-${n}`,
  identifier: `HB ${n}`,
  title: `Concerning test ${n}`,
  jurisdictionId: "j",
  abbr: "wa",
  chamberKind: "lower",
  chamberName: "House of Representatives",
  timeZone: "America/Los_Angeles",
  stage: "in_committee",
  lastLive: null,
  lastActionOn: "2027-02-01",
  lastAction: null,
  sponsor: null,
  sponsorParty: null,
  sponsorDistrict: null,
  position: "monitor",
  reviewDue: false,
  positionSetAt: null,
  removalPositions: 0,
  priority: 0,
  clientName: null,
  assigneeName: "Olive Park",
  addedAt: new Date(),
  ...over,
});

describe("density in the address", () => {
  // K-467 (decision 0520): the Gantt's zoom left the address; the chart keeps it per list for the
  // session, so an old zoom= link is read and ignored.
  it("reads a known density, drops anything else, and ignores an old zoom", () => {
    expect(folderQuery({ view: "board", density: "compact", zoom: "4" }, "table")).toEqual({
      view: "board",
      sort: "latest",
      chamber: null,
      density: "compact",
    });
    const q = folderQuery({ density: "tiny", zoom: "3" }, "table");
    expect(q.density).toBeUndefined();
    expect(folderParams(folderQuery({ view: "timeline", density: "comfortable", zoom: "2" }, "table"), "table")).toEqual({
      view: "timeline",
      chamber: undefined,
      sort: undefined,
      density: "comfortable",
    });
  });

  it("starts a long folder compact unless the reader chose", () => {
    const q = folderQuery({}, "table");
    expect(densityOf(q, COMPACT_FROM - 1)).toBe("comfortable");
    expect(densityOf(q, COMPACT_FROM)).toBe("compact");
    expect(densityOf({ ...q, density: "comfortable" }, 200)).toBe("comfortable");
  });
});

describe("folder toolbar controls", () => {
  const render = (query: Record<string, string>, count: number) =>
    renderToStaticMarkup(
      <FolderToolbar
        base="/w/acme/lists/x"
        query={folderQuery(query, "table")}
        defaultView="table"
        chambers={[
          { value: "", label: "All chambers" },
          { value: "upper", label: "Senate" },
        ]}
        count={count}
      />,
    );

  it("offers the density on the board, keeping the chamber and sort", () => {
    const html = render({ view: "board", chamber: "upper", sort: "stage" }, 60);
    expect(html).toContain('aria-label="Density"');
    expect(html).toContain('href="/w/acme/lists/x?view=board&amp;chamber=upper&amp;sort=stage&amp;density=comfortable"');
    // 60 bills start compact, so Compact is the current segment.
    expect(html).toMatch(/aria-current="page"[^>]*>Compact</);
    expect(html).not.toContain('aria-label="Zoom"');
  });

  it("keeps a chosen density when a menu is submitted, and leaves the zoom to the chart", () => {
    const html = render({ view: "timeline", density: "compact", zoom: "2" }, 60);
    expect(html).toContain('<input type="hidden" name="density" value="compact"/>');
    expect(html).not.toContain('name="zoom"');
    expect(html).not.toContain('aria-label="Zoom"');
    expect(html).toContain('href="/w/acme/lists/x?view=timeline&amp;density=compact"');
  });

  it("shows no density on the table", () => {
    expect(render({ view: "table" }, 60)).not.toContain('aria-label="Density"');
  });
});

describe("board", () => {
  const rows = [
    ...Array.from({ length: 12 }, (_, i) => row(i + 1)),
    row(20, { stage: "introduced" }),
    row(21, { stage: "dead", lastLive: "in_committee" }),
  ];

  it("names empty stages in one line and sizes each column by its cards", () => {
    const html = renderToStaticMarkup(<Board rows={rows} slug="s" />);
    expect(html).toContain("No bills in: Passed committee, Passed origin chamber,");
    expect(html).not.toContain('aria-label="Passed committee"');
    expect(html).toMatch(/aria-label="In committee" style="flex-grow:12"/);
    expect(html).toMatch(/aria-label="Introduced" style="flex-grow:1"/);
    expect(html).toContain('aria-label="Dead"');
  });

  it("puts a compact card on two lines with the full title on hover", () => {
    const compact = renderToStaticMarkup(<Board rows={rows} slug="s" density="compact" />);
    expect(compact).toContain('class="board compact"');
    expect(compact).toContain('title="Concerning test 1"');
    expect(compact).not.toContain("Olive Park");
    const comfortable = renderToStaticMarkup(<Board rows={rows} slug="s" />);
    expect(comfortable).toContain("Olive Park");
  });

  it("keeps red and blue out of the board", () => {
    expect(renderToStaticMarkup(<Board rows={rows} slug="s" density="compact" />)).not.toMatch(/--(dem|rep)/);
  });
});

function timelineData(rows: BillRow[], today = "2027-02-25"): TimelineData {
  return {
    bills: new Map(
      rows.map((r, i) => [
        r.billId,
        {
          billId: r.billId,
          committee: { from: "2025-01-13", to: "2025-02-03" },
          floor: i % 2 ? { from: "2025-02-03", to: null } : null,
          second: null,
          hearings: [{ id: `h${i}`, on: "2025-01-30" }],
          votes: [],
        },
      ]),
    ),
    cutoffs: [],
    today,
  };
}

describe("Gantt", () => {
  const rows = Array.from({ length: CHART_MIN_BILLS }, (_, i) => row(i + 1));

  it("takes the density as a class, and says each row in words", () => {
    const html = renderToStaticMarkup(<FolderTimeline rows={rows} data={timelineData(rows)} slug="s" density="compact" />);
    expect(html).toContain('class="m-0 box gantt-box compact"');
    expect(html).toContain('<span class="sr-only">. Committee Jan 13, 2025 – Feb 3, 2025. Hearings Jan 30, 2025.</span>');
    expect(html).toContain('title="Concerning test 1"');
  });

  it("labels the first paint's axis without overlap, with the year on January", () => {
    // Before scripts measure the chart, the axis is drawn for the whole range at 720 px (K-467).
    const html = renderToStaticMarkup(<FolderTimeline rows={rows} data={timelineData(rows)} slug="s" />);
    const labels = [...html.matchAll(/class="gantt-tick"[^>]*>([^<]+)</g)].map((m) => m[1]);
    const years = [...html.matchAll(/class="gantt-tick-year">([^<]+)</g)].map((m) => m[1]);
    expect(labels.length).toBeGreaterThan(2);
    // January's year is its own line under the month (W11).
    expect(labels).toContain("Jan");
    expect(years).toContain("2026");
    // The ticks run a view's width either side of the range, so a pan has them ready.
    expect(years).toContain("2025");
  });

  it("puts the Today label before its line at the right edge", () => {
    const html = renderToStaticMarkup(<FolderTimeline rows={rows} data={timelineData(rows)} slug="s" />);
    expect(html).toContain('class="gantt-today-flag end"');
  });
});

const act = (id: string, actedOn: string, chamberId: string | null, description: string, actor = "legislature"): Action => ({
  id,
  actedOn,
  chamberId,
  actor,
  description,
});

describe("bill timeline", () => {
  const chambers = [
    { id: "H", kind: "lower", name: "House of Representatives", seats: 98 },
    { id: "S", kind: "upper", name: "Senate", seats: 49 },
  ];
  const actions = [
    act("a1", "2025-01-13", "H", "First reading, referred to Housing."),
    act("a2", "2025-01-29", "H", "Executive action taken."),
    act("a3", "2025-01-29", "H", "Majority; do pass."),
    act("a4", "2025-01-29", "H", "Minority; do not pass."),
    act("a5", "2025-03-07", "S", "First reading, referred to Local Government."),
    act("a6", "2025-05-12", null, "Governor signed.", "executive"),
  ];
  const stages = [
    { from: "introduced", to: "in_committee", occurredOn: "2025-01-13" },
    { from: "in_committee", to: "passed_committee", occurredOn: "2025-01-14" },
    { from: "passed_committee", to: "passed_origin", occurredOn: "2025-01-15" },
  ];

  it("draws one dot with a count for actions on one day in one lane, labeled with each", () => {
    const html = renderToStaticMarkup(
      <Timeline actions={actions} stages={stages} chambers={chambers} originChamberId="H" abbr="wa" />,
    );
    expect(html).toContain('aria-label="Timeline of 6 actions by chamber, Jan 13, 2025 to May 12, 2025"');
    expect(html).toMatch(
      /class="btl-dot many"[^>]*title="Jan 29, 2025: Executive action taken.; Majority; do pass.; Minority; do not pass\."[^>]*>3</,
    );
    expect(html).toContain('aria-label="3 actions on Jan 29, 2025"');
    // The chart's four dots, not the legend's sample bubble.
    expect([...html.matchAll(/class="btl-dot(?: many)?"/g)]).toHaveLength(4);
    expect(html).toContain("3 actions");
    expect(html).not.toContain("viewBox");
  });

  it("stacks stage names that would overprint into separate rows", () => {
    const placed = stackLabels([
      { pct: 0, text: "In committee" },
      { pct: 1, text: "Passed committee" },
      { pct: 2, text: "Passed origin chamber" },
      { pct: 60, text: "Enacted" },
    ]);
    expect(placed.map((p) => p.row)).toEqual([0, 1, 2, 0]);
    expect(stackLabels([{ pct: 98, text: "Passed both chambers" }])[0]!.alignEnd).toBe(true);
    const html = renderToStaticMarkup(
      <Timeline actions={actions} stages={stages} chambers={chambers} originChamberId="H" abbr="wa" />,
    );
    expect(html).toContain('class="btl rows-3"');
  });
});

describe("history", () => {
  const names = new Map([
    ["H", "House of Representatives"],
    ["S", "Senate"],
  ]);

  it("prints a day's date once, keeping it for screen readers on the day's other rows", () => {
    const html = renderToStaticMarkup(
      <HistoryLog
        actions={[act("a1", "2025-01-13", "H", "First."), act("a2", "2025-01-29", "H", "Second."), act("a3", "2025-01-29", "H", "Third.")]}
        originChamberId="H"
        abbr="wa"
        chamberName={names}
      />,
    );
    // Newest first: Third, then Second on the same day, then First.
    expect(html).toMatch(/<tr role="row">.*Jan 29, 2025<\/td>.*Third\./);
    expect(html).toContain('<tr role="row" class="same-day"><td role="cell" class="nowrap"><span class="sr-only">Jan 29, 2025</span>');
    expect(html).toContain('class="new-day"');
  });

  it("folds actions after the first 10 under one line", () => {
    const many = Array.from({ length: HISTORY_SHOWN + 5 }, (_, i) =>
      act(`a${i}`, `2025-02-${String(i + 1).padStart(2, "0")}`, "S", `Action ${i}.`),
    );
    const html = renderToStaticMarkup(<HistoryLog actions={many} originChamberId="H" abbr="wa" chamberName={names} />);
    expect(html).toContain("<summary>Show all 15 actions</summary>");
    expect(html).toContain("Senate");
  });
});
