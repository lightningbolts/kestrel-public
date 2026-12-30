// K-1063 (decision 0927): the workspace shows the work first and the controls when asked. The
// people feed's count, sponsor changes as one row, the dashboard's empty panels, and the folds.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { ActivityFeed } from "@/components/ActivityFeed";
import { busiestFirst, DISTRICT_ROWS } from "@/components/InsightAttention";
import { QuietPanels } from "@/components/InsightPanel";
import { districtLeaders, WorkspaceDistrictMap } from "@/components/map/WorkspaceDistrictMap";
import { FolderToolbar } from "@/components/FolderToolbar";
import { groupChanges, SinceLastVisit } from "@/components/SinceLastVisit";
import type { Activity } from "@/lib/data/activity";
import { newOnFirstPage } from "@/lib/data/follows";
import { quietPanels, type DistrictMember, type Insights } from "@/lib/data/insights";
import type { BillChange } from "@/lib/data/seen";
import { condenseActivity, sponsorsLine } from "@/lib/eventText";
import { folderQuery } from "@/lib/folderView";

vi.mock("next/navigation", () => ({
  usePathname: () => "/w/x",
  useRouter: () => ({ push() {}, refresh() {}, replace() {}, prefetch() {} }),
  useSearchParams: () => new URLSearchParams(),
}));

describe("the followed legislators' count", () => {
  const item = (cursor: number, isNew: boolean) => ({ cursor: String(cursor), isNew });

  it("is exact when the page holds the whole feed", () => {
    expect(newOnFirstPage([item(9, true), item(5, false)], false, 7n)).toEqual({ count: 1, exact: true });
    expect(newOnFirstPage([], false, null)).toEqual({ count: 0, exact: true });
  });

  it("is exact when the page reaches the earliest floor, and a least number when it does not", () => {
    expect(newOnFirstPage([item(9, true), item(7, false)], true, 7n)).toEqual({ count: 1, exact: true });
    expect(newOnFirstPage([item(9, true), item(8, true)], true, 7n)).toEqual({ count: 2, exact: false });
    // Two people followed at different times: an old item on the page does not end the count.
    expect(newOnFirstPage([item(9, true), item(8, false)], true, 7n)).toEqual({ count: 1, exact: false });
  });
});

const sponsor = (eventId: string, name: string, over: Partial<Activity> = {}): Activity => ({
  eventId,
  type: "sponsor.changed",
  dedupeKey: `${name}-add`,
  occurredOn: "2026-12-10",
  detectedAt: new Date("2026-12-10T18:00:00Z"),
  payload: { change: "add", name, kind: "cosponsor" },
  billId: "b1",
  identifier: "SB 357",
  abbr: "oh",
  title: "A bill",
  position: "none" as Activity["position"],
  clientName: null,
  voteId: null,
  alerted: false,
  ...over,
});

describe("sponsor changes", () => {
  it("one bill's sponsors of one day are one row that names three and counts the rest", () => {
    const events = ["Ann", "Bo", "Cy", "Di", "Ed"].map((n, i) => sponsor(String(9 - i), n));
    const rows = condenseActivity(events);
    expect(rows).toHaveLength(1);
    expect(rows[0]!.sponsorNames).toEqual(["Ann", "Bo", "Cy", "Di", "Ed"]);
    const html = renderToStaticMarkup(<ActivityFeed events={events} slug="x" paged={false} news={new Map()} />);
    expect(html).toContain("5 sponsors added: Ann, Bo, Cy, and 2 more");
    // Nothing is lost: the row opens to every name, and a row that already names them all has no fold.
    expect(html).toContain("All 5 names");
    expect(html).toContain("Ann, Bo, Cy, Di, Ed");
    const three = renderToStaticMarkup(<ActivityFeed events={events.slice(0, 3)} slug="x" paged={false} news={new Map()} />);
    expect(three).not.toContain("sponsor-names");
  });

  it("another bill, another day, and a removal each keep a row", () => {
    const rows = condenseActivity([
      sponsor("9", "Ann"),
      sponsor("8", "Ann", { billId: "b2" }),
      sponsor("7", "Bo", { detectedAt: new Date("2026-12-08T18:00:00Z") }),
      sponsor("6", "Cy", { payload: { change: "remove", name: "Cy", kind: "cosponsor" } }),
    ]);
    expect(rows).toHaveLength(4);
  });

  it("an alert on any of them stays marked, and the feed's own list is unchanged", () => {
    const events = [sponsor("9", "Ann"), sponsor("8", "Bo", { alerted: true })];
    expect(condenseActivity(events)[0]!.alerted).toBe(true);
    expect(events[0]!.sponsorNames).toBeUndefined();
  });

  it("reads as plain words at every length", () => {
    expect(sponsorsLine("add", ["Ann"])).toBe("Sponsor added: Ann");
    expect(sponsorsLine("remove", ["Ann", "Bo"])).toBe("2 sponsors removed: Ann and Bo");
    expect(sponsorsLine("add", ["Ann", "Bo", "Cy"])).toBe("3 sponsors added: Ann, Bo, and Cy");
  });

  const change = (id: string, over: Partial<BillChange> = {}): BillChange => ({
    id, text: `Change ${id}`, detectedAt: "2026-12-10T18:00:00Z", occurredOn: "2026-12-10", ...over,
  });

  it("on the bill's page they are one row, and the rows past five fold", () => {
    const named = ["Ann", "Bo", "Cy", "Di"].map((name, i) =>
      change(`s${i}`, { text: `Sponsor added: ${name}`, sponsor: { change: "add", name } }));
    expect(groupChanges(named).map((c) => c.text)).toEqual(["4 sponsors added: Ann, Bo, Cy, and 1 more"]);
    const grouped = renderToStaticMarkup(<SinceLastVisit changes={named} since="2026-12-01T00:00:00Z" timeZone="America/New_York" />);
    expect(grouped).toContain("Ann, Bo, Cy, Di</p>");
    const html = renderToStaticMarkup(
      <SinceLastVisit changes={[1, 2, 3, 4, 5, 6, 7].map((n) => change(String(n)))} since="2026-12-01T00:00:00Z" timeZone="America/New_York" />,
    );
    expect(html).toContain("Show 2 more");
    expect(html.indexOf("Change 6")).toBeGreaterThan(html.indexOf("<details"));
    expect(html.indexOf("Change 5")).toBeLessThan(html.indexOf("<details"));
  });
});

describe("the dashboard", () => {
  const none = { cutoffs: { upcoming: [], missed: [] }, thisWeek: [], votes: [], sponsors: [], allies: [], stale: [] };

  it("says the empty panels in a line each, with one source line, and drops a panel that has rows", () => {
    expect(quietPanels(none)).toEqual(["cutoffs", "this_week", "votes", "sponsors", "allies", "stale"]);
    expect(quietPanels({ ...none, votes: [{}] as never })).not.toContain("votes");
    const at = { sources: [{ adapter: "wa", asOf: "2026-12-10T18:00:00Z" }], computedAt: new Date(), timeZone: "America/New_York" };
    const meta = new Proxy({}, { get: () => at }) as Insights["meta"];
    const html = renderToStaticMarkup(<QuietPanels panels={["cutoffs", "votes"]} meta={meta} />);
    expect(html).toContain("No cutoffs in the next 14 days for tracked bills.");
    expect(html).toContain("No recorded votes on tracked bills in the last 7 days.");
    expect(html.match(/class="source/g)).toHaveLength(1);
  });

  it("never calls a panel that has not been counted empty", () => {
    const meta = new Proxy({}, { get: () => ({ sources: [], computedAt: null, timeZone: "UTC" }) }) as Insights["meta"];
    const html = renderToStaticMarkup(<QuietPanels panels={["votes"]} meta={meta} />);
    expect(html).toContain("Not counted yet");
    expect(html).not.toContain("No recorded votes");
  });

  it("lists the members with the most tracked bills first, ten a page", () => {
    const m = (code: string, bills: string[]) =>
      ({ code, figures: { sponsored: bills, gatekeeper: [], with_us: bills, against_us: [] } }) as unknown as DistrictMember;
    expect(busiestFirst([m("1", []), m("2", ["a"]), m("3", ["a", "b"]), m("4", [])]).map((x) => x.code)).toEqual(["3", "2", "1", "4"]);
    expect(DISTRICT_ROWS).toBe(10);
  });
});

describe("the district map", () => {
  const district = (id: string, n: number, name: string) => ({
    id, name: `District ${id}`, counts: { sponsored: n, gatekeeper: 0, with_us: 0, against_us: 0 },
    members: [{ id: `p${id}`, name, party: "Democratic" }],
  });
  const districts = [district("1", 0, "Ann"), district("2", 6, "Bo"), district("3", 8, "Cy"), district("4", 2, "Di"), district("5", 1, "Ed")];

  it("says how many districts a measure reaches and who leads it, each number linked", () => {
    expect(districtLeaders(districts, "sponsored")).toMatchObject({ reached: 4, top: [{ id: "3" }, { id: "2" }, { id: "4" }] });
    const html = renderToStaticMarkup(
      <WorkspaceDistrictMap tilesUrl="https://tiles.example/" layer="lower" bbox={null} districts={districts} billsHref="/w/x/insights/bills?p=1" />,
    );
    const line = html.match(/<p class="kmap-leaders".*?<\/p>/)![0];
    expect(line.replace(/<[^>]+>/g, "")).toBe("4 districts have at least one. Most: Cy (D) 8, Bo (D) 6, Di (D) 2.");
    expect(line).toContain('href="/w/x/insights/bills?p=1&amp;district=3&amp;measure=sponsored"');
  });

  it("says so when no district has one", () => {
    expect(districtLeaders(districts, "against_us")).toEqual({ reached: 0, top: [] });
  });
});

describe("the folder's filters", () => {
  const draw = (query: Record<string, string>) =>
    renderToStaticMarkup(
      <FolderToolbar base="/w/x" query={folderQuery(query, "table")} defaultView="table" chambers={[]} filters={{ owners: [], clients: [] }} />,
    );

  it("stay closed until one is on, and then say how many", () => {
    expect(draw({})).toMatch(/<details class="more-filters"><summary class="btn">Filters<\/summary>/);
    expect(draw({ review: "due" })).toMatch(/<details class="more-filters" open=""><summary class="btn">Filters \(1\)<\/summary>/);
  });

  it("post their fields while closed", () => {
    expect(draw({})).toContain('name="pos"');
  });
});
