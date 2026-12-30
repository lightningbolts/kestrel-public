// K-995 (decision 0885): the words for California, whose organizations report each quarter for
// themselves, by the last day of the next month. Every other place reads as before.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import {
  basisWords,
  comparableAfter,
  filerKindLabel,
  filerNouns,
  filingDueOn,
  filingLabel,
  firstDueOn,
  nextDue,
  periodComplete,
  periodStarted,
  reportedThrough,
  reportsInParts,
  spendersCsv,
  spendingNotes,
  type OrgPeriod,
  type Spender,
} from "@/lib/data/lobbyingPublic";
import { sourceName } from "@/lib/sources";
import { SpendOverTime } from "@/components/lobbying/SpendOverTime";

const year = ["2026-01-01", "2026-12-31"] as const;

describe("California's filing calendar", () => {
  it("names a filing by its quarter and a period by its year", () => {
    expect(["2025-01-01", "2025-04-01", "2025-07-01", "2025-10-01"].map((d) => filingLabel("ca", d))).toEqual(["Q1 2025", "Q2 2025", "Q3 2025", "Q4 2025"]);
    expect(filingLabel("co", "2025-04-01")).toBe("April 2025");
    expect(filingLabel("us", "2025-04-01")).toBe("Q2 2025");
    expect(filingLabel("tx", "2025-04-01")).toBe("2025");
  });

  it("is due on the last day of the month after the quarter", () => {
    expect(["2026-03-31", "2026-06-30", "2026-09-30", "2026-12-31"].map((d) => filingDueOn("ca", d))).toEqual(["2026-04-30", "2026-07-31", "2026-10-31", "2027-01-31"]);
    expect(firstDueOn("ca", ...year)).toBe("2026-04-30");
    expect(periodStarted("ca", ...year, "2026-04-30")).toBe(false);
    expect(periodStarted("ca", ...year, "2026-05-01")).toBe(true);
    expect(periodComplete("ca", year[1], "2027-01-31")).toBe(false);
    expect(periodComplete("ca", year[1], "2027-02-01")).toBe(true);
  });

  it("says which quarter comes due next", () => {
    expect(nextDue("ca", ...year, "2026-02-10")).toEqual({ label: "Q1 2026", due: "2026-04-30" });
    expect(nextDue("ca", ...year, "2026-10-31")).toEqual({ label: "Q3 2026", due: "2026-10-31" });
    expect(nextDue("ca", ...year, "2026-12-23")).toEqual({ label: "Q4 2026", due: "2027-01-31" });
    expect(nextDue("ca", ...year, "2027-02-01")).toBeNull();
    expect(reportsInParts("ca") && reportsInParts("wa") && reportsInParts("co")).toBe(true);
    expect(reportsInParts("us") || reportsInParts("tx")).toBe(false);
  });

  it("compares years only once the newest quarter's reports are all due", () => {
    expect(comparableAfter("ca", "2026-07-31", "2026-10-31")).toBe("2026-10-31");
    expect(comparableAfter("ca", "2026-07-31", "2026-11-01")).toBeNull();
    expect(comparableAfter("ca", "2026-10-31", "2027-01-15")).toBe("2027-01-31");
    expect(comparableAfter("co", "2026-10-31", "2026-11-01")).toBeNull();
    expect(comparableAfter("wa", "2026-10-31", "2026-11-01")).toBeNull();
  });

  it("compares whole quarters", () => {
    // The totals give the end of the last quarter's first month.
    expect(reportedThrough("ca", "2026-07-31")).toBe("2026-09-30");
    expect(reportedThrough("ca", "2026-10-31")).toBe("2026-12-31");
    expect(reportedThrough("wa", "2026-07-31")).toBe("2026-07-31");
  });
});

describe("California's amounts", () => {
  const row = { orgId: "0190a000-0000-7000-8000-000000000001", name: "Google LLC", spend: 480258.55, spendLow: null, spendHigh: null, noAmount: 0, basis: "state-reports", reports: 3, filers: 3, bills: 2 } as unknown as Spender;

  it("are counted from the organization's own reports", () => {
    expect(basisWords("state-reports", "ca")).toBe("Its own reports");
    expect(basisWords("state-reports", "co")).toBe("Its lobbyists' reports");
    expect(basisWords("pdc-l2", "wa")).toBe("Its lobbyists' L-2 reports");
    expect(spendersCsv("ca", "2025-01-01", [row], "https://x.example")).toContain("Google LLC,https://x.example/lobbying/orgs/");
    expect(spendersCsv("ca", "2025-01-01", [row], "https://x.example")).toContain(",2025,480258.55,Its own reports,3,3,2");
    expect(spendersCsv("co", "2025-01-01", [row], "https://x.example")).toContain(",Its lobbyists' reports,");
    const html = renderToStaticMarkup(<SpendOverTime place="ca" bills={2} periods={[{ ...row, place: "ca", start: "2025-01-01", end: "2025-12-31", employerTotal: null, one: null } as unknown as OrgPeriod]} />);
    expect(html).toContain("Its own reports");
    expect(html).toContain("$480,259");
  });

  it("are explained in the overview's own words", () => {
    expect(spendingNotes("ca").total).toContain("Lobbying firms report the same payments again");
    expect(spendingNotes("co").total).toContain("Pay from a lobbying firm to its own people is not counted");
    expect(filerNouns("ca")).toEqual({ one: "organization or firm", many: "organizations and firms", head: "Organizations or firms" });
    expect(filerNouns("co")).toEqual({ one: "lobbyist or firm", many: "lobbyists and firms", head: "Lobbyists or firms" });
    expect(filerNouns("us").head).toBe("Registrants");
  });

  it("are not said to be a lobbyist's where an organization filed for itself", () => {
    expect(filerKindLabel("state", "California", "ca")).toBe("California organization or firm");
    expect(filerKindLabel("state", "Colorado", "co")).toBe("Colorado lobbyist or firm");
    const head = (place: string) => spendersCsv(place, "2025-01-01", [row], "https://x.example").split(/\r?\n/)[0];
    expect(head("ca")).toBe("Organization,Kestrel page,Period,Spending,Counted from,Reports,Organizations or firms,Bills");
    for (const place of ["co", "wa"]) expect(head(place)).toContain(",Reports,Lobbyists or firms,Bills");
  });

  it("cite the Secretary of State", () => {
    expect(sourceName("ca-sos-lobby")).toBe("the California Secretary of State's lobbying reports");
  });
});
