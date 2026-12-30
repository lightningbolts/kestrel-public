// Idaho and Alabama lobbying in the pages' words (K-1061, decision 0926).
import { describe, expect, it } from "vitest";
import {
  comparesBothYears,
  filerAmountHead,
  filerNouns,
  filingCalendar,
  filingDueOn,
  filingKind,
  filingLabel,
  noAmountCell,
  noSpendingCell,
  reportNouns,
  showsFilerId,
  SOURCE_NAMES_BILLS,
  spendingNotes,
  totalLabel,
} from "../lib/data/lobbyingLabels";
import { sourceName } from "../lib/sources";

describe("Idaho", () => {
  it("names a report by the time it covers", () => {
    expect(filingLabel("id", "2026-02-01", "2026-02-28")).toBe("February 2026");
    expect(filingLabel("id", "2025-07-01", "2025-12-31")).toBe("July to December 2025");
    expect(filingLabel("id", "2025-01-01", "2025-12-31")).toBe("2025");
    expect([filingKind("id", 0), filingKind("id", null)]).toEqual(["Expenditure report", "Registration"]);
    expect(filingDueOn("id", "2026-02-28")).toBe("2026-03-15");
  });
  it("calls the amounts lobbyists' expenditures and claims no pay", () => {
    expect(filerAmountHead("id")).toBe("Expenditures");
    expect(totalLabel("id")).toBe("Expenditures lobbyists reported");
    expect(spendingNotes("id").total).toContain("Their pay is not reported");
    expect(spendingNotes("id").list).toContain("does not include their pay");
    expect(noAmountCell("id")).toBe("None: a registration");
    expect(noSpendingCell("id")).toBe("No report");
    expect(reportNouns("id").many).toBe("filings");
    expect(filerNouns("id").many).toBe("lobbyists");
    expect(comparesBothYears("id")).toBe(true);
    expect([showsFilerId("id"), SOURCE_NAMES_BILLS.id]).toEqual([false, true]);
  });
});

describe("Alabama", () => {
  it("shows registrations for the year, which name no bill", () => {
    expect(filingCalendar("al").unit).toBe("year");
    expect(filingKind("al", null)).toBe("Registration");
    expect(filingLabel("al", "2026-01-01", "2026-12-31")).toBe("2026");
    expect([showsFilerId("al"), SOURCE_NAMES_BILLS.al]).toEqual([false, false]);
  });
});

describe("the sources' names", () => {
  it("names each", () => {
    expect(sourceName("id-sos-lobby")).toBe("the Idaho Secretary of State's lobbyist registrations and reports");
    expect(sourceName("al-ethics-lobby")).toBe("the Alabama Ethics Commission's lists of registered lobbyists");
  });
});
