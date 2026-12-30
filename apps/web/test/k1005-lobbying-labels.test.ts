// Ohio, Maryland and Nevada lobbying in the pages' words (K-1005, decision 0887).
import { describe, expect, it } from "vitest";
import {
  NO_ORG_AMOUNTS,
  amountNote,
  bareWords,
  basisWords,
  filerAmountHead,
  filerNouns,
  filingCalendar,
  filingDueOn,
  filingKind,
  filingLabel,
  listedByFilers,
  nextDue,
  noAmountCell,
  reportNouns,
  reportsInParts,
  showsFilerId,
  spendingNotes,
  totalLabel,
  wholeSpendingYear,
} from "../lib/data/lobbyingLabels";
import { sourceName } from "../lib/sources";

describe("Ohio's reporting periods", () => {
  it("names a filing by its four months", () => {
    expect(filingLabel("oh", "2026-05-01")).toBe("May to August 2026");
    expect(filingLabel("oh", "2026-09-01")).toBe("September to December 2026");
    expect(filingCalendar("oh").unit).toBe("third");
  });
  it("is due at the end of the month after each", () => {
    expect(filingDueOn("oh", "2026-04-30")).toBe("2026-05-31");
    expect(filingDueOn("oh", "2026-08-31")).toBe("2026-09-30");
    expect(filingDueOn("oh", "2026-12-31")).toBe("2027-01-31");
    expect(reportsInParts("oh")).toBe(true);
    expect(nextDue("oh", "2026-01-01", "2026-12-31", "2026-12-23")).toEqual({ label: "September to December 2026", due: "2027-01-31" });
  });
  it("says it gives no amounts, and is not called registrations", () => {
    const words = bareWords("oh", "Ohio");
    expect(words.label).toBe("No amounts");
    expect(words.note).toContain("name the employer");
    expect(words.note).not.toContain("registered");
    expect(bareWords("il", "Illinois").label).toBe("Registrations only");
    expect(filerNouns("oh").many).toBe("lobbyists and employers");
  });
});

describe("Maryland's totals", () => {
  it("are the employers' own, and registrations are not counted as missing amounts", () => {
    expect(totalLabel("md")).toBe("Expenditures employers reported");
    expect(spendingNotes("md").list).toContain("lobbying year");
    expect(basisWords("state-reports", "md")).toBe("Its own reports");
    expect(amountNote({ exact: 10 }, 4, "md")).toBeNull();
    expect(amountNote({ exact: 10 }, 4, "co")).toBe("4 reports gave no amount.");
  });
});

describe("Nevada's spending", () => {
  it("is the lobbyists' and never an organization's", () => {
    expect(NO_ORG_AMOUNTS.has("nv")).toBe(true);
    expect(totalLabel("nv")).toBe("Expenditures lobbyists reported");
    expect(spendingNotes("nv").list).toContain("by lobbyist, not by client");
    expect(amountNote({ exact: null }, 2, "nv")).toBeNull();
    expect(totalLabel("tx")).toBe("Compensation and expenses reported");
  });
});

describe("the sources' names", () => {
  it("names each", () => {
    for (const adapter of ["oh-jlec-lobby", "md-ethics-lobby", "nv-lcb-lobby"]) {
      expect(sourceName(adapter)).not.toBe(sourceName("unknown-adapter"));
    }
  });
});

describe("what a filing and an amount are called", () => {
  it("comes from the row in the three states, and stays as it was elsewhere", () => {
    expect(filingKind("md", 5)).toBe("Expenditure total");
    expect(filingKind("md", null)).toBe("Registration");
    expect(filingKind("nv", null)).toBe("Registration");
    expect(["oh", "ca", "co", "wa"].map((p) => filingKind(p, 5))).toEqual(["Report", "Report", "Report", "Report"]);
    expect(["il", "tx"].map((p) => filingKind(p, null))).toEqual(["Registration", "Registration"]);
    expect(["md", "nv"].map(filerAmountHead)).toEqual(["Expenditures", "Expenditures"]);
    expect(["us", "wa", "co", "ca", "tx"].map(filerAmountHead)).toEqual(["Income", "Compensation", "Compensation", "Compensation", "Compensation"]);
    expect(["wa", "us", "co", "ca", "tx", "il"].map((p) => [reportNouns(p).one, noAmountCell(p), showsFilerId(p), wholeSpendingYear(p, null)])).toEqual(Array(6).fill(["report", undefined, true, true]));
  });
  it("lists by lobbyists only where an organization has no amount", () => {
    expect(listedByFilers("nv", "exact", 10)).toBe(true);
    expect(listedByFilers("md", "exact", null)).toBe(true);
    expect(listedByFilers("md", "exact", 10)).toBe(false);
    expect(["wa", "us", "co", "ca"].map((p) => listedByFilers(p, "exact", null))).toEqual([false, false, false, false]);
    expect(listedByFilers("il", "none", null)).toBe(true);
  });
  it("knows half a Maryland year", () => {
    expect(wholeSpendingYear("md", "2026-10-31")).toBe(true);
    expect(wholeSpendingYear("md", "2026-04-30")).toBe(false);
    expect(wholeSpendingYear("md", null)).toBe(false);
  });
});
