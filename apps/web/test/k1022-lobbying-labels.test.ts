// Oregon and Louisiana lobbying in the pages' words (K-1022, decision 0890).
import { describe, expect, it } from "vitest";
import {
  amountNote,
  amountWords,
  basisWords,
  comparableAfter,
  comparesBothYears,
  filerAmountHead,
  filerNouns,
  filingDueOn,
  filingKind,
  filingLabel,
  listedByFilers,
  noAmountCell,
  noSpendingCell,
  rangeTotalLabel,
  reportNouns,
  reportsInParts,
  showsFilerId,
  spendingNotes,
  totalLabel,
} from "../lib/data/lobbyingLabels";
import { sourceName } from "../lib/sources";

describe("Oregon", () => {
  it("names a report by its quarter and a registration by its year", () => {
    expect(filingLabel("or", "2026-07-01", undefined, 1200)).toBe("Q3 2026");
    expect(filingLabel("or", "2026-07-01", undefined, 0)).toBe("Q3 2026");
    expect(filingLabel("or", "2026-01-01", undefined, null)).toBe("2026");
    expect(filingLabel("ca", "2026-01-01", undefined, null)).toBe("Q1 2026");
    expect([filingKind("or", 0), filingKind("or", null)]).toEqual(["Expenditure report", "Registration"]);
  });
  it("is due on the 15th after each quarter, and is not compared before that", () => {
    expect(["2026-03-31", "2026-06-30", "2026-09-30", "2026-12-31"].map((d) => filingDueOn("or", d))).toEqual(["2026-04-15", "2026-07-15", "2026-10-15", "2027-01-15"]);
    expect(comparableAfter("or", "2026-07-31", "2026-10-10")).toBe("2026-10-15");
    expect(comparableAfter("or", "2026-07-31", "2026-12-23")).toBeNull();
    expect(reportsInParts("or")).toBe(true);
  });
  it("calls the amounts expenditures, and a registration no missing amount", () => {
    expect(filerAmountHead("or")).toBe("Expenditures");
    expect(totalLabel("or")).toBe("Expenditures clients and lobbyists reported");
    expect(spendingNotes("or").list).toContain("its lobbyists' pay included");
    expect(basisWords("state-reports", "or")).toBe("Its own reports");
    expect(filerNouns("or").many).toBe("lobbyists and employers");
    expect(reportNouns("or").many).toBe("filings");
    expect(amountNote({ exact: 10 }, 4, "or")).toBeNull();
    expect(noAmountCell("or")).toBe("None: a registration");
    expect(noSpendingCell("or")).toBe("No report");
    expect([comparesBothYears("or"), comparesBothYears("md"), comparesBothYears("ca")]).toEqual([true, true, false]);
    expect([listedByFilers("or", "exact", null), listedByFilers("or", "exact", 5)]).toEqual([true, false]);
    expect(showsFilerId("or")).toBe(true);
  });
});

describe("Louisiana", () => {
  it("shows registrations for the year with pay as a range", () => {
    expect(filingKind("la", null)).toBe("Registration");
    expect(filingLabel("la", "2026-03-01")).toBe("2026");
    expect(reportsInParts("la")).toBe(false);
    expect(rangeTotalLabel("la")).toBe("Compensation, reported in ranges");
    expect(rangeTotalLabel("tx")).toBe("Compensation and expenses, reported in ranges");
    expect(amountWords({ exact: null, low: 250000, high: null })).toBe("$250,000 or more");
    expect(amountNote({ exact: null, low: 0, high: 24999 }, 2, "la")).toBe("2 reports gave no amount.");
    expect(filerAmountHead("la")).toBe("Compensation");
    expect(showsFilerId("la")).toBe(false);
  });
});

describe("the sources' names", () => {
  it("names each", () => {
    expect(sourceName("or-ogec-lobby")).toBe("the Oregon Government Ethics Commission's lobbying records");
    expect(sourceName("la-ethics-lobby")).toBe("the Louisiana Board of Ethics' list of current lobbyists");
  });
});
