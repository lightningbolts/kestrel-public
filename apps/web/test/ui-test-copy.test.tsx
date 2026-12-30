// Copy fixes from the 2026-11-25 user test (docs/reviews/2026-11-25-ui-ux-user-test.md), with the
// words Neon wrote: the blank-map note (F-21, C-1) and the roll-call grid's "Different chamber"
// (F-08, C-4).
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { VoteGridTable } from "@/components/VoteGridTable";
import type { Legislature } from "@/lib/data/dashboards";
import type { Member, VoteGrid } from "@/lib/data/people";
import { COPY } from "@/lib/map/copy";
import { allUnderMinimum } from "@/lib/map/modes";

const fig = (measure: string, bills: number) =>
  ({ id: measure, chamberId: null, grp: "*", label: measure, measure, value: bills, kind: "bills", ord: 1, bills }) as never;
const state = (abbr: string, recent: number, introduced: number): Legislature => ({
  abbr,
  reasons: {},
  name: abbr,
  timeZone: "America/Los_Angeles",
  title: abbr,
  kind: "state",
  sessionName: null,
  computedAt: null,
  sources: [],
  notCurrent: [],
  chambers: [],
  makeup: null,
  representation: {},
  senators: [],
  figures: { introduced: fig("introduced", introduced), acted_7d: fig("acted_7d", recent) },
});

describe("blank national map", () => {
  it("says why when every state has fewer than 20 bills behind the mode", () => {
    const states = [state("wa", 12, 3000), state("or", 0, 900)];
    // The count scale (K-163 made a rate the default for Recent activity).
    expect(allUnderMinimum(states, "recent", "count")).toBe(true);
    expect(allUnderMinimum(states, "bills", "count")).toBe(false);
    expect(allUnderMinimum([state("wa", 25, 3000), state("or", 0, 900)], "recent", "count")).toBe(false);
    // Party, Senate, and population modes are not bill counts.
    expect(allUnderMinimum(states, "legislators", "count")).toBe(false);
    expect(allUnderMinimum([], "recent", "count")).toBe(false);
    // A state with no figure in the mode is not a small count.
    const none = (abbr: string) => ({ ...state(abbr, 0, 0), figures: {} }) as Legislature;
    expect(allUnderMinimum([none("wa"), none("or")], "recent", "count")).toBe(false);
    expect(allUnderMinimum([none("wa"), state("or", 4, 900)], "recent", "count")).toBe(true);
    expect(allUnderMinimum([none("wa"), state("or", 40, 900)], "recent", "count")).toBe(false);
    // Per seat, the 20-bill rule counts the bills acted on themselves, as the count does.
    expect(allUnderMinimum(states, "recent", "rate")).toBe(true);
    // A share counts the session's bills: Washington's 3,000 shade Enactment rate.
    expect(allUnderMinimum(states, "enacted", "rate")).toBe(false);
    expect(COPY.allUnderMinimum).toBe(
      "No state is shaded because each has fewer than 20 bills behind this figure. See the counts in the table below.",
    );
  });
});

describe("roll-call grid", () => {
  it("says the other chamber in the cell's accessible name, with an en dash and no repeated words", () => {
    const member = (personId: string, chamberId: string) => ({ personId, name: personId, chamberId }) as unknown as Member;
    const grid: VoteGrid = {
      votes: [
        { voteId: "v1", votedOn: "2026-03-01", motion: "Final passage", billIdentifier: null, billPath: null, chamberId: "senate", chamberName: "Senate" },
      ],
      casts: new Map([["v1", new Map([["sen", "aye"]])]]),
      total: 1,
      skipped: 0,
      older: null,
      sources: [],
    };
    const html = renderToStaticMarkup(
      <VoteGridTable members={[member("sen", "senate"), member("rep", "house"), member("sen2", "senate")]} grid={grid} />,
    );
    expect(html).not.toContain("Different chamber<");
    expect(html).toContain('aria-label="Different chamber"');
    expect(html).toContain("–");
    expect(html.match(/No record/g)).toHaveLength(1);
  });
});

describe("dashboard on a Free plan", () => {
  it("shows the plan note, with the billing link for an owner only", async () => {
    const { DashboardPlanNote } = await import("@/components/DashboardPlanNote");
    const owner = renderToStaticMarkup(<DashboardPlanNote owner base="/w/firm" />);
    // Billing is its own tab now (K-600); the #billing anchor on settings went nowhere (K-913).
    expect(owner).toContain('href="/w/firm/settings/billing"');
    const member = renderToStaticMarkup(<DashboardPlanNote owner={false} base="/w/firm" />);
    expect(member).toContain("Ask an owner to upgrade.");
    expect(member).not.toContain("href=");
  });

  it("returns before the count line and the panels", async () => {
    const { readFileSync } = await import("node:fs");
    const page = readFileSync(new URL("../app/w/[ws]/insights/page.tsx", import.meta.url), "utf8");
    const gate = page.indexOf("if (!paid)");
    expect(gate).toBeGreaterThan(0);
    const panels = page.indexOf('<InsightPanelSection name="pipeline"');
    // The count line is in DashboardFilters (K-1075), which the page draws once, after the gate.
    const filters = readFileSync(new URL("../components/DashboardFilters.tsx", import.meta.url), "utf8");
    expect(filters).toContain('"tracked bill"');
    expect(page).not.toContain('"tracked bill"');
    const count = page.indexOf("<DashboardFilters");
    expect(page.lastIndexOf("<DashboardFilters")).toBe(count);
    expect(count).toBeGreaterThan(gate);
    expect(panels).toBeGreaterThan(gate);
    expect(page.slice(gate, count)).toContain("return (");
  });
});
