// K-599 (W4, W11): a cutoff belongs to one legislature, so it draws only on that legislature's
// rows; and the Gantt axis drops labels that would overlap at the default zoom.
import { describe, expect, it } from "vitest";
import { cutoffsForLegislature, groupCutoffs, pickTicks } from "@/lib/folderView";
import { LABEL_GAP, dayOf, labelWidth, ticksFor, fitView } from "@/lib/ganttView";

const CUTOFFS = [
  { on: "2025-03-01", label: "Policy committee cutoff", legislature: "wa", legislatureName: "Washington" },
  { on: "2025-04-01", label: "Floor cutoff", legislature: "wa", legislatureName: "Washington" },
  { on: "2025-05-01", label: "Filing deadline", legislature: "mi", legislatureName: "Michigan" },
];

describe("cutoffs per legislature", () => {
  it("assigns a cutoff only to rows whose bill legislature matches", () => {
    expect(cutoffsForLegislature(CUTOFFS, "wa").map((c) => c.label)).toEqual([
      "Policy committee cutoff",
      "Floor cutoff",
    ]);
    expect(cutoffsForLegislature(CUTOFFS, "mi").map((c) => c.label)).toEqual(["Filing deadline"]);
    expect(cutoffsForLegislature(CUTOFFS, "us")).toEqual([]);
  });

  it("groups the list under each legislature's name", () => {
    const groups = groupCutoffs(CUTOFFS);
    expect(groups.map((g) => [g.name, g.cutoffs.length])).toEqual([
      ["Michigan", 1],
      ["Washington", 2],
    ]);
  });
});

describe("the tick picker", () => {
  it("drops ticks that would overlap at the default zoom", () => {
    const width = 720;
    const view = fitView({ lo: dayOf("2024-01-01"), hi: dayOf("2026-12-01"), today: dayOf("2026-06-01") }, width);
    const { ticks } = ticksFor(view.start, view.start + width / view.ppd, view.ppd);
    expect(ticks.length).toBeGreaterThan(1);
    for (let i = 1; i < ticks.length; i += 1) {
      const prev = ticks[i - 1]!;
      const tick = ticks[i]!;
      const prevWidth = Math.max(labelWidth(prev.label), prev.year ? labelWidth(prev.year) : 0);
      const tickWidth = Math.max(labelWidth(tick.label), tick.year ? labelWidth(tick.year) : 0);
      expect((tick.day - prev.day) * view.ppd).toBeGreaterThanOrEqual(Math.max(prevWidth, tickWidth) + LABEL_GAP - 0.001);
    }
  });

  it("keeps a January year on its own line, not inside the month label", () => {
    const { ticks } = ticksFor(dayOf("2025-01-01"), dayOf("2025-12-01"), 3);
    const jan = ticks.find((t) => t.label === "Jan");
    expect(jan?.year).toBe("2025");
    expect(ticks.every((t) => !/\d{4}/.test(t.label))).toBe(true);
  });

  it("drops a label that is too close to the one before it", () => {
    const ticks = [
      { day: 0, label: "Jan" },
      { day: 10, label: "Feb" },
      { day: 100, label: "Mar" },
    ];
    expect(pickTicks(ticks, 1).map((t) => t.label)).toEqual(["Jan", "Mar"]);
  });
});
