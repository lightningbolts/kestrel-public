// K-460: the dashboard summary names what it counts by the Bill type choice ("768 resolutions this
// session", not "768 bills this session").
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { SummaryPanel } from "@/components/DashboardPanels";
import type { Figure } from "@/lib/data/dashboards";
import type { BillTypeGroup } from "@/lib/map/billTypes";

let seq = 0;
const fig = (measure: string, value: number): Figure =>
  ({ id: `00000000-0000-0000-0000-${String(++seq).padStart(12, "0")}`, chamberId: null, grp: "", label: "", measure, value, kind: "bills", ord: 0, bills: value }) as never;

const panel = (figures: Figure[]) => ({
  panel: "summary",
  computedAt: new Date("2026-12-04T10:00:00Z"),
  facts: {},
  sources: [],
  timeZone: "America/Los_Angeles",
  figures,
});

const text = (billType: BillTypeGroup, figures: Figure[]) =>
  renderToStaticMarkup(<SummaryPanel panel={panel(figures) as never} chambers={[]} billType={billType} />).replace(/<[^>]+>/g, " ").replace(/\s+/g, " ");

describe("the summary's count noun", () => {
  it("says resolutions, joint resolutions, and memorials for those choices", () => {
    expect(text("resolutions", [fig("introduced", 768)])).toContain("768 resolutions this session");
    expect(text("joint-resolutions", [fig("introduced", 54)])).toContain("54 joint resolutions this session");
    expect(text("memorials", [fig("introduced", 1)])).toContain("1 memorial this session");
  });

  it("keeps bills for All and Bills", () => {
    expect(text("all", [fig("introduced", 5041)])).toContain("5,041 bills this session");
    expect(text("bills", [fig("introduced", 4244)])).toContain("4,244 bills this session");
  });

  it("names the choice when nothing is counted", () => {
    expect(text("resolutions", [])).toContain("No resolutions are recorded for this legislature yet.");
    expect(text("all", [])).toContain("No bills are recorded for this legislature yet.");
  });
});
