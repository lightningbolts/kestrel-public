// K-996 (decision 0886): the words for New York, whose organizations report each half year for
// themselves, by the 15th of the next month. Every other place reads as before.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import {
  basisWords,
  comparedThrough,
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
import { OneReport } from "@/components/lobbying/OneReport";
import { SpendOverTime } from "@/components/lobbying/SpendOverTime";

const year = ["2026-01-01", "2026-12-31"] as const;

describe("New York's filing calendar", () => {
  it("names a filing by the months it states", () => {
    // A client's half year, and a public corporation's two months of it.
    expect(filingLabel("ny", "2024-07-01", "2024-12-31")).toBe("July to December 2024");
    expect(filingLabel("ny", "2024-07-01", "2024-08-31")).toBe("July to August 2024");
    expect(filingLabel("ny", "2024-07-01", "2024-07-31")).toBe("July 2024");
    // Every other place keeps the words of its calendar, whatever end is stored.
    expect(filingLabel("co", "2025-04-01", "2025-04-30")).toBe("April 2025");
    expect(filingLabel("us", "2025-04-01", "2025-06-30")).toBe("Q2 2025");
    expect(filingLabel("tx", "2025-01-01", "2025-12-31")).toBe("2025");
  });

  it("names the one large report by the months it states", () => {
    const html = renderToStaticMarkup(<OneReport place="ny" report={{ amount: 50000, start: "2024-07-01", end: "2024-08-31", url: "https://x.example" }} />);
    expect(html).toContain("one report, July to August 2024");
  });

  it("names the half year that is due", () => {
    expect(["2025-01-01", "2025-05-01", "2025-07-01"].map((d) => filingLabel("ny", d))).toEqual(["January to June 2025", "January to June 2025", "July to December 2025"]);
    expect(filingLabel("co", "2025-04-01")).toBe("April 2025");
    expect(filingLabel("us", "2025-04-01")).toBe("Q2 2025");
    expect(filingLabel("tx", "2025-04-01")).toBe("2025");
  });

  it("is due on July 15 and January 15", () => {
    expect(["2026-06-30", "2026-12-31"].map((d) => filingDueOn("ny", d))).toEqual(["2026-07-15", "2027-01-15"]);
    expect(firstDueOn("ny", ...year)).toBe("2026-07-15");
    expect(periodStarted("ny", ...year, "2026-07-15")).toBe(false);
    expect(periodStarted("ny", ...year, "2026-07-16")).toBe(true);
    expect(periodComplete("ny", year[1], "2027-01-15")).toBe(false);
    expect(periodComplete("ny", year[1], "2027-01-16")).toBe(true);
  });

  it("says which half comes due next", () => {
    expect(nextDue("ny", ...year, "2026-02-10")).toEqual({ label: "January to June 2026", due: "2026-07-15" });
    expect(nextDue("ny", ...year, "2026-12-23")).toEqual({ label: "July to December 2026", due: "2027-01-15" });
    expect(nextDue("ny", ...year, "2027-01-16")).toBeNull();
    expect(nextDue("co", ...year, "2026-12-23")).toEqual({ label: "December", due: "2027-01-15" });
    expect(["ny", "wa", "co"].every(reportsInParts)).toBe(true);
    expect(["us", "tx", "il"].some(reportsInParts)).toBe(false);
  });

  it("compares through the last month every report reaches", () => {
    // The totals state it: with the corporations' July and August read, that is August.
    expect(comparedThrough("ny", "2026-08-31")).toBe("2026-08-31");
    expect(comparedThrough("ny", "2026-06-30")).toBe("2026-06-30");
    expect(comparedThrough("ca", "2026-07-31")).toBe("2026-09-30");
    expect(comparedThrough("co", "2026-07-31")).toBe("2026-07-31");
  });

  it("is due by whole halves", () => {
    expect(reportedThrough("ny", "2026-01-31")).toBe("2026-06-30");
    expect(reportedThrough("ny", "2026-07-31")).toBe("2026-12-31");
    expect(reportedThrough("wa", "2026-07-31")).toBe("2026-07-31");
  });
});

describe("New York's amounts", () => {
  const row = { orgId: "0190a000-0000-7000-8000-000000000001", name: "Genting New York LLC", spend: 3213000, spendLow: null, spendHigh: null, noAmount: 0, basis: "state-reports", reports: 14, filers: 7, bills: 2 } as unknown as Spender;

  it("are counted from the organization's own reports", () => {
    expect(basisWords("state-reports", "ny")).toBe("Its own reports");
    expect(basisWords("state-reports", "co")).toBe("Its lobbyists' reports");
    expect(spendersCsv("ny", "2024-01-01", [row], "https://x.example")).toContain(",2024,3213000.00,Its own reports,14,7,2");
    const html = renderToStaticMarkup(<SpendOverTime place="ny" bills={2} periods={[{ ...row, place: "ny", start: "2024-01-01", end: "2024-12-31", employerTotal: null, one: null } as unknown as OrgPeriod]} />);
    expect(html).toContain("Its own reports");
    expect(html).toContain("$3,213,000");
  });

  it("are explained in the overview's own words", () => {
    expect(spendingNotes("ny").total).toContain("Lobbying firms report the same payments again");
    expect(spendingNotes("co").total).toContain("Pay from a lobbying firm to its own people is not counted");
    expect(filerNouns("ny")).toEqual(filerNouns("ca"));
    expect(filerNouns("co")).not.toEqual(filerNouns("ny"));
  });

  it("cite the Commission", () => {
    expect(sourceName("ny-coelig-lobby")).toBe("the New York Commission on Ethics and Lobbying in Government's reports");
  });
});
