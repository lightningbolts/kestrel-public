// Kentucky lobbying in the pages' words (K-1099, decision 0948).
import { describe, expect, it } from "vitest";
import {
  amountNote,
  basisWords,
  filerNouns,
  filingKind,
  filingLabel,
  firstDueOn,
  nextDue,
  noAmountCell,
  placeParam,
  reportedThrough,
  showsFilerId,
  SOURCE_NAMES_BILLS,
  spendingNotes,
  totalLabel,
} from "../lib/data/lobbyingLabels";
import { sourceName } from "../lib/sources";

describe("Kentucky's periods", () => {
  it("are months until April and then four months at once, due the 15th after", () => {
    expect(filingLabel("ky", "2026-02-01", "2026-02-28")).toBe("February 2026");
    expect(filingLabel("ky", "2026-05-01", "2026-08-31")).toBe("May to August 2026");
    expect(filingLabel("ky", "2025-09-01")).toBe("September to December 2025");
    expect(reportedThrough("ky", "2026-05-01")).toBe("2026-08-31");
    expect(reportedThrough("ky", "2026-04-01")).toBe("2026-04-30");
    expect(nextDue("ky", "2026-01-01", "2026-12-31", "2026-03-01")).toEqual({ label: "February", due: "2026-03-15" });
    expect(nextDue("ky", "2026-01-01", "2026-12-31", "2026-06-01")).toEqual({ label: "May to August 2026", due: "2026-09-15" });
    expect(nextDue("ky", "2026-01-01", "2026-12-31", "2026-12-24")).toEqual({ label: "September to December 2026", due: "2027-01-15" });
    expect(firstDueOn("ky", "2026-01-01", "2026-12-31")).toBe("2026-02-15");
  });
});

describe("Kentucky's words", () => {
  it("say who reported an amount, and never call an employer's report a missing one", () => {
    expect(placeParam("ky")).toBe("ky");
    expect(filerNouns("ky").many).toBe("lobbyists and employers");
    expect(filingKind("ky", 500)).toBe("Report");
    expect(noAmountCell("ky")).toBeUndefined();
    expect(amountNote({ exact: null }, 0, "ky")).toBeNull();
    expect(totalLabel("ky")).toBe("Compensation and expenses reported");
    expect(basisWords("state-reports", "ky")).toBe("Its own and its lobbyists' reports");
    expect(spendingNotes("ky").total).toContain("counted once");
    expect(spendingNotes("ky").total).toContain("out of pocket is not loaded");
    expect(spendingNotes("ky").total).not.toContain("lobbying firm");
    expect(showsFilerId("ky")).toBe(false);
    expect(SOURCE_NAMES_BILLS.ky).toBe(true);
    expect(sourceName("ky-klec-lobby")).toBe("the Kentucky Legislative Ethics Commission's lobbying reports");
  });

  it("leaves other places' words as they were", () => {
    expect(filingLabel("co", "2026-05-01", "2026-05-31")).toBe("May 2026");
    expect(noAmountCell("co")).toBeUndefined();
    expect(reportedThrough("wa", "2026-05-01")).toBe("2026-05-31");
  });
});
